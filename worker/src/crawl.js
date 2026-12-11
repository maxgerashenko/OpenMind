// "Run crawl now" has two backends, chosen by the Worker variable CRAWL_BACKEND:
//   "mac" (default): the Worker writes a "crawl requested" flag, then tells the Mac to start now through
//     a Cloudflare Tunnel (MAC_TRIGGER_URL + secret MAC_TRIGGER_KEY). The Mac reports its state back
//     through /api/runner. If the Mac is off or unreachable the flag waits; the Mac also looks at it at
//     1:00 AM New York and at login. There is no polling.
//   "github": the Worker asks GitHub to start the crawl workflow (workflow_dispatch).
// The GitHub token lives only in the Worker secret GITHUB_TOKEN (fine-grained, Actions: write on this
// one repo). It is never sent to the browser. Only allowlisted editors reach these functions.
export const WORKFLOW_FILE = "daily-crawl.yml";
export const DEFAULT_REPO = "maxgerashenko/OpenMind";
const COOLDOWN_MS = 60_000; // GitHub takes a few seconds to list a new run; avoids double starts.
const MAX_QUERY = 300;

export class CrawlError extends Error {
  constructor(message, status = 400) { super(message); this.status = status; }
}

const repoOf = env => {
  const r = env.GITHUB_REPO || DEFAULT_REPO;
  if (!/^[\w.-]+\/[\w.-]+$/.test(r)) throw new CrawlError("crawl repository is misconfigured", 500);
  return r;
};

async function gh(env, fetchImpl, method, path, body) {
  if (!env.GITHUB_TOKEN) throw new CrawlError("Run crawl is not set up yet: the GITHUB_TOKEN secret is missing on the Worker.", 503);
  let resp;
  try {
    resp = await fetchImpl(`https://api.github.com/repos/${repoOf(env)}/actions/workflows/${WORKFLOW_FILE}${path}`, {
      method,
      headers: {
        Authorization: "Bearer " + env.GITHUB_TOKEN,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "openmind-api",
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new CrawlError("Could not reach GitHub. Try again in a moment.", 502);
  }
  if (resp.status === 401 || resp.status === 403 || resp.status === 404) {
    // Never forward GitHub's message; say what to check.
    throw new CrawlError("GitHub refused the request. Check that the token is valid, not expired, and has Actions: write on the repository.", 502);
  }
  if (!resp.ok && resp.status !== 204) throw new CrawlError("GitHub error " + resp.status, 502);
  return resp.status === 204 ? null : resp.json();
}

// running = queued or in progress; finished = completed successfully; failed = anything else.
export function mapRun(r) {
  if (!r) return null;
  const state = r.status !== "completed" ? "running" : r.conclusion === "success" ? "finished" : "failed";
  return {
    state, github_status: r.status, conclusion: r.conclusion ?? null, event: r.event,
    started_at: r.run_started_at || r.created_at, updated_at: r.updated_at, url: r.html_url,
  };
}

export async function getCrawlStatus(env, fetchImpl = fetch, db = env.DB) {
  if (backendOf(env) === "mac") return { configured: true, backend: "mac", ...mapMac(await readSettings(db)) };
  if (!env.GITHUB_TOKEN) return { configured: false, run: null };
  const data = await gh(env, fetchImpl, "GET", "/runs?per_page=1");
  return { configured: true, backend: "github", run: mapRun(data?.workflow_runs?.[0]) };
}

export function cleanQuery(q) {
  if (q == null || q === "") return null;
  if (typeof q !== "string") throw new CrawlError("query must be text");
  const s = q.replace(/\s+/g, " ").trim();
  if (s.length > MAX_QUERY) throw new CrawlError(`query is too long (max ${MAX_QUERY} characters)`);
  if (/[\u0000-\u001f]/.test(s)) throw new CrawlError("query has invalid characters");
  return s || null;
}

// One run at a time: refuse while a run is queued/in progress or one was started in the last minute.
export async function startCrawl(env, db, body, email, fetchImpl = fetch, now = Date.now()) {
  if (backendOf(env) === "mac") return startMacCrawl(db, body, email, now, () => notifyMac(env, fetchImpl));
  const query = cleanQuery(body?.query);
  const latest = mapRun((await gh(env, fetchImpl, "GET", "/runs?per_page=1"))?.workflow_runs?.[0]);
  if (latest?.state === "running") throw new CrawlError("A crawl is already running. Wait for it to finish.", 409);
  const last = await db.prepare("SELECT value FROM settings WHERE key = 'crawl_last_trigger'").all();
  const t = Date.parse(last.results?.[0]?.value ?? "");
  if (t && now - t < COOLDOWN_MS) throw new CrawlError("A crawl was just started. Give it a minute to appear.", 429);
  await db.prepare("INSERT INTO settings (key, value) VALUES ('crawl_last_trigger', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value")
    .bind(new Date(now).toISOString()).run();
  await gh(env, fetchImpl, "POST", "/dispatches", { ref: "main", inputs: query ? { query } : {} });
  console.log("crawl dispatched by", email);
  return { started: true, query, state: "running" };
}

// ---------- Mac backend: state lives in the settings table (see src/openmind/macrunner.py) ----------
const MAC_STALE_RUN_MS = 3 * 3600_000; // a "running" state this old means the Mac died mid-run

export const backendOf = env => (env.CRAWL_BACKEND === "github" ? "github" : "mac");

async function readSettings(db) {
  const r = await db.prepare("SELECT key, value FROM settings WHERE key IN ('crawl_request','mac_runner')").all();
  const out = {};
  for (const row of r.results ?? []) out[row.key] = row.value;
  const json = k => { try { const v = JSON.parse(out[k] || ""); return v && typeof v === "object" ? v : null; } catch { return null; } };
  return { request: json("crawl_request"), runner: json("mac_runner") };
}

// waiting = requested, not picked up yet; running; finished; failed. mac_online = the Mac accepted the start-now call.
export function mapMac({ request, runner }, now = Date.now()) {
  const age = t => (t ? now - Date.parse(t) : Infinity);
  // "online" = the Mac accepted the start-now call for the pending request (or is running right now).
  const base = { mac_online: request?.delivered === true || runner?.state === "running" };
  if (runner?.state === "running" && age(runner.updated_at) < MAC_STALE_RUN_MS)
    return { ...base, run: { state: "running", event: runner.trigger, started_at: runner.started_at, updated_at: runner.updated_at } };
  if (request?.requested_at)
    return { ...base, run: { state: "waiting", event: "requested", started_at: request.requested_at, updated_at: request.requested_at } };
  if (!runner?.state) return { ...base, run: null };
  const stale = runner.state === "running";
  return { ...base, run: {
    state: stale ? "failed" : runner.state, event: runner.trigger, started_at: runner.started_at, updated_at: runner.updated_at,
    ...(stale ? { error: "The Mac stopped reporting during this run." } : runner.error ? { error: String(runner.error).slice(0, 300) } : {}),
  } };
}

// Tell the Mac to start now. Never throws: if it cannot be reached the request simply waits.
export async function notifyMac(env, fetchImpl = fetch) {
  if (!env.MAC_TRIGGER_URL || !env.MAC_TRIGGER_KEY) return false;
  try {
    const r = await fetchImpl(env.MAC_TRIGGER_URL.replace(/\/$/, "") + "/run-now", {
      method: "POST", headers: { Authorization: "Bearer " + env.MAC_TRIGGER_KEY }, signal: AbortSignal.timeout(5000),
    });
    return r.status === 202 || r.status === 409; // 409: a crawl is already running on the Mac
  } catch { return false; }
}

export async function startMacCrawl(db, body, email, now = Date.now(), notify = async () => false) {
  const query = cleanQuery(body?.query);
  const s = await readSettings(db);
  const cur = mapMac(s, now).run;
  if (cur?.state === "running") throw new CrawlError("A crawl is already running on the Mac. Wait for it to finish.", 409);
  if (cur?.state === "waiting") throw new CrawlError("A crawl is already requested and waiting for the Mac.", 409);
  const save = value => db.prepare("INSERT INTO settings (key, value) VALUES ('crawl_request', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value")
    .bind(JSON.stringify(value)).run();
  const req = { requested_at: new Date(now).toISOString(), requested_by: email, query };
  await save(req);
  const delivered = await notify();
  if (delivered) { try { await save({ ...req, delivered: true }); } catch { /* the Mac already has the request */ } }
  console.log("crawl requested by", email, "delivered", delivered);
  return { started: true, query, state: "waiting", mac_online: delivered };
}
