// API for the crawl runner on Max's Mac. The Mac has no Cloudflare token and no direct database access:
// it only calls these few endpoints, authenticated with its own key (Worker secret RUNNER_KEY).
//   GET/PUT /api/runner/settings/:key   four fixed keys: the crawl request flag and the runner's own status
//   GET     /api/runner/config          what a crawl reads: query, sources, connections, custom boards
//   POST    /api/runner/ingest          one run's rows, uploaded in two steps (raw signals first, then results)
export const RUNNER_SETTING_KEYS = ["crawl_request", "mac_runner", "mac_heartbeat", "mac_last_nightly"];
// Per-source crawl state (last crawl time, backfill position and pace). The Mac crawls in a temporary
// database, so it reads these from /config and writes them back here after each run.
export const CRAWL_STATE_PREFIXES = ["last_crawl:", "backfill_to:", "backfill_at:", "backfill_slow:", "fetched_history:", "page_cursor:"];
export const isRunnerSettingKey = k => RUNNER_SETTING_KEYS.includes(k)
  || CRAWL_STATE_PREFIXES.some(p => k.startsWith(p) && /^[a-z0-9_]{1,40}$/.test(k.slice(p.length)));
// Tables a crawl writes. Rows may only belong to the run named in the request.
export const INGEST_TABLES = ["runs", "signals", "run_sources", "signal_inputs", "run_flow",
  "pain_points", "ideas", "idea_inputs", "idea_matches", "idea_match_checks"];
const MAX_ROWS = 20000, BATCH = 50;

export class RunnerError extends Error {
  constructor(message, status = 400) { super(message); this.status = status; }
}

async function digest(s) { return new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s))); }

export async function runnerAuthorized(request, env) {
  if (!env.RUNNER_KEY) return false;
  const got = (request.headers.get("Authorization") || "").replace(/^Bearer /, "");
  const [a, b] = await Promise.all([digest(got), digest(env.RUNNER_KEY)]);
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

async function columnsOf(db, table) {
  const r = await db.prepare(`PRAGMA table_info(${table})`).all(); // table is from INGEST_TABLES only
  return new Set((r.results ?? []).map(c => c.name));
}

export async function ingest(db, body) {
  const runId = body?.run_id;
  if (typeof runId !== "string" || !/^[\w-]{1,80}$/.test(runId)) throw new RunnerError("run_id is required");
  const tables = body?.tables;
  if (!tables || typeof tables !== "object" || Array.isArray(tables)) throw new RunnerError("tables is required");
  let total = 0;
  const stmts = [], counts = {};
  for (const [table, rows] of Object.entries(tables)) {
    if (!INGEST_TABLES.includes(table)) throw new RunnerError(`table not allowed: ${table}`);
    if (!Array.isArray(rows)) throw new RunnerError(`${table} must be a list of rows`);
    total += rows.length;
    if (total > MAX_ROWS) throw new RunnerError("too many rows in one upload", 413);
    const cols = await columnsOf(db, table);
    const ownerCol = table === "runs" ? "id" : "run_id";
    if (!cols.has(ownerCol)) throw new RunnerError(`${table} cannot be uploaded`, 500);
    for (const row of rows) {
      if (!row || typeof row !== "object" || Array.isArray(row)) throw new RunnerError(`${table}: bad row`);
      const keys = Object.keys(row);
      if (!keys.length || keys.some(k => !cols.has(k))) throw new RunnerError(`${table}: unknown column`);
      if (row[ownerCol] !== runId) throw new RunnerError(`${table}: row belongs to another run`);
      for (const v of Object.values(row)) if (v !== null && !["string", "number"].includes(typeof v)) throw new RunnerError(`${table}: bad value`);
      // REPLACE on runs would delete the row first and cascade away its signals: update in place.
      const verb = table === "runs"
        ? `INSERT INTO runs (${keys.join(",")}) VALUES (${keys.map(() => "?").join(",")}) ON CONFLICT(id) DO UPDATE SET ${keys.filter(k => k !== "id").map(k => `${k}=excluded.${k}`).join(",")}`
        : `INSERT ${table === "signals" ? "OR IGNORE" : "OR REPLACE"} INTO ${table} (${keys.join(",")}) VALUES (${keys.map(() => "?").join(",")})`;
      if (table === "signal_inputs") {
        // A post an earlier run already stored is ignored above (same source + post id, new signal id).
        // Its input rows would be orphans, so they are written only when their signal is stored.
        stmts.push(db.prepare(`INSERT OR REPLACE INTO signal_inputs (${keys.join(",")}) SELECT ${keys.map(() => "?").join(",")} WHERE EXISTS (SELECT 1 FROM signals WHERE id = ?)`)
          .bind(...keys.map(k => row[k]), row.signal_id));
        continue;
      }
      stmts.push(db.prepare(verb)
        .bind(...keys.map(k => row[k])));
    }
    counts[table] = rows.length;
  }
  for (let i = 0; i < stmts.length; i += BATCH) await db.batch(stmts.slice(i, i + BATCH));
  return { ok: true, run_id: runId, saved: counts };
}

async function config(db) {
  const all = t => db.prepare(`SELECT * FROM ${t}`).all().then(r => r.results ?? []);
  const q = await db.prepare("SELECT value FROM settings WHERE key = 'crawl_query'").all();
  const st = await db.prepare("SELECT key, value FROM settings WHERE " + CRAWL_STATE_PREFIXES.map(() => "key LIKE ?").join(" OR "))
    .bind(...CRAWL_STATE_PREFIXES.map(p => p + "%")).all();
  return {
    crawl_query: q.results?.[0]?.value ?? null,
    crawl_state: (st.results ?? []).filter(r => isRunnerSettingKey(r.key)),
    sources: await all("sources"), flow_edges: await all("flow_edges"), presets: await all("presets"),
  };
}

export async function handleRunner(request, env, pathname) {
  const json = (o, s = 200) => new Response(JSON.stringify(o), { status: s, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });
  if (!(await runnerAuthorized(request, env))) return json({ error: "unauthorized" }, 401);
  const db = env.DB, method = request.method;
  try {
    const m = /^\/api\/runner\/settings\/([\w:]+)$/.exec(pathname);
    if (m) {
      if (!isRunnerSettingKey(m[1])) throw new RunnerError("unknown setting", 404);
      if (method === "GET") {
        const r = await db.prepare("SELECT value FROM settings WHERE key = ?").bind(m[1]).all();
        return json({ value: r.results?.[0]?.value ?? null });
      }
      if (method === "PUT") {
        let body; try { body = await request.json(); } catch { throw new RunnerError("invalid JSON"); }
        if (typeof body?.value !== "string" || body.value.length > 4000) throw new RunnerError("value must be text");
        await db.prepare("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value").bind(m[1], body.value).run();
        return json({ ok: true });
      }
    }
    if (pathname === "/api/runner/config" && method === "GET") return json(await config(db));
    if (pathname === "/api/runner/ingest" && method === "POST") {
      let body; try { body = await request.json(); } catch { throw new RunnerError("invalid JSON"); }
      return json(await ingest(db, body));
    }
    return json({ error: "not found" }, 404);
  } catch (e) {
    if (e instanceof RunnerError) return json({ error: e.message }, e.status);
    console.error("runner api failed", e);
    return json({ error: "database unavailable" }, 502);
  }
}
