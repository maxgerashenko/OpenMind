import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";
import { resetKeyCache } from "../src/auth.js";
import { cleanQuery, mapRun, mapMac } from "../src/crawl.js";

const ORIGIN = "https://maxgerashenko.github.io";
const CLIENT = "client-123.apps.googleusercontent.com";
const b64 = o => Buffer.from(typeof o === "string" ? o : JSON.stringify(o)).toString("base64url");
const { publicKey, privateKey } = await crypto.subtle.generateKey(
  { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
const jwk = { ...(await crypto.subtle.exportKey("jwk", publicKey)), kid: "k1" };
async function token(email = "me@example.com") {
  const head = b64({ alg: "RS256", kid: "k1" });
  const body = b64({ iss: "https://accounts.google.com", aud: CLIENT, email, email_verified: true, exp: Math.floor(Date.now() / 1000) + 600 });
  const sig = Buffer.from(await crypto.subtle.sign("RSASSA-PKCS1-v1_5", privateKey, new TextEncoder().encode(`${head}.${body}`))).toString("base64url");
  return `${head}.${body}.${sig}`;
}

// Fake D1 (settings only) and a fake fetch that answers Google keys and GitHub.
function setup({ runs = [], ghStatus = 200, lastTrigger = null, secret = "ghp_secret" } = {}) {
  const store = new Map(lastTrigger ? [["crawl_last_trigger", lastTrigger]] : []);
  const gh = [];
  const db = { prepare: sql => ({
    all: async () => ({ results: sql.includes("crawl_last_trigger") && store.has("crawl_last_trigger") ? [{ value: store.get("crawl_last_trigger") }] : [] }),
    bind: v => ({ run: async () => { store.set("crawl_last_trigger", v); return {}; } }),
  }) };
  const fetchImpl = async (url, init = {}) => {
    if (String(url).includes("googleapis")) return new Response(JSON.stringify({ keys: [jwk] }));
    gh.push({ url: String(url), method: init.method, headers: init.headers, body: init.body });
    if (ghStatus !== 200) return new Response("{}", { status: ghStatus });
    if (init.method === "POST") return new Response(null, { status: 204 });
    return new Response(JSON.stringify({ workflow_runs: runs }));
  };
  const env = { ALLOWED_ORIGIN: ORIGIN, GOOGLE_CLIENT_ID: CLIENT, ALLOWED_EMAILS: "me@example.com", CRAWL_BACKEND: "github", DB: db, ...(secret ? { GITHUB_TOKEN: secret } : {}) };
  return { env, gh, store, call: async (method, path, tok, body) => {
    resetKeyCache();
    return worker.fetch(new Request("https://w" + path, { method, headers: { Origin: ORIGIN, ...(tok ? { Authorization: "Bearer " + tok } : {}), "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined }), env, {}, fetchImpl);
  } };
}

test("only signed-in allowed editors can start a crawl", async () => {
  const t = setup();
  assert.equal((await t.call("POST", "/api/crawl", null, {})).status, 401);
  assert.equal((await t.call("POST", "/api/crawl", await token("stranger@example.com"), {})).status, 401);
  assert.equal(t.gh.length, 0);
  const bad = new Request("https://w/api/crawl", { method: "POST", headers: { Origin: "https://evil.example", Authorization: "Bearer " + await token() } });
  assert.equal((await worker.fetch(bad, t.env, {}, async () => new Response("{}"))).status, 403);
});

test("starts the workflow on main with the optional query", async () => {
  const t = setup({ runs: [{ status: "completed", conclusion: "success" }] });
  const r = await t.call("POST", "/api/crawl", await token(), { query: "  freelancer   invoicing pain " });
  assert.equal(r.status, 202);
  const post = t.gh.find(c => c.method === "POST");
  assert.match(post.url, /\/repos\/maxgerashenko\/OpenMind\/actions\/workflows\/daily-crawl\.yml\/dispatches$/);
  assert.deepEqual(JSON.parse(post.body), { ref: "main", inputs: { query: "freelancer invoicing pain" } });
  assert.equal(post.headers.Authorization, "Bearer ghp_secret");
  assert.ok(t.store.has("crawl_last_trigger"));
  const none = setup();
  await none.call("POST", "/api/crawl", await token(), {});
  assert.deepEqual(JSON.parse(none.gh.find(c => c.method === "POST").body).inputs, {});
});

test("one run at a time: refuses while running and during the cooldown", async () => {
  const running = setup({ runs: [{ status: "in_progress" }] });
  const a = await running.call("POST", "/api/crawl", await token(), {});
  assert.equal(a.status, 409);
  assert.equal(running.gh.some(c => c.method === "POST"), false);
  const queued = setup({ runs: [{ status: "queued" }] });
  assert.equal((await queued.call("POST", "/api/crawl", await token(), {})).status, 409);
  const cool = setup({ lastTrigger: new Date().toISOString() });
  assert.equal((await cool.call("POST", "/api/crawl", await token(), {})).status, 429);
});

test("rejects a bad query and never leaks the token or GitHub's message", async () => {
  assert.throws(() => cleanQuery("x".repeat(301)));
  assert.throws(() => cleanQuery(5));
  assert.equal(cleanQuery("   "), null);
  const t = setup({ ghStatus: 403 });
  const r = await t.call("POST", "/api/crawl", await token(), {});
  assert.equal(r.status, 502);
  assert.doesNotMatch(await r.text(), /ghp_secret/);
  const none = setup({ secret: null });
  const s = await none.call("POST", "/api/crawl", await token(), {});
  assert.equal(s.status, 503);
});

test("status maps GitHub runs to running / finished / failed and needs sign-in", async () => {
  assert.equal(mapRun({ status: "queued" }).state, "running");
  assert.equal(mapRun({ status: "completed", conclusion: "success" }).state, "finished");
  assert.equal(mapRun({ status: "completed", conclusion: "cancelled" }).state, "failed");
  assert.equal(mapRun(undefined), null);
  const t = setup({ runs: [{ status: "completed", conclusion: "failure", event: "schedule", html_url: "https://github.com/x/y/actions/runs/1", created_at: "2026-12-10T06:00:00Z" }] });
  assert.equal((await t.call("GET", "/api/crawl/status", null)).status, 401);
  const ok = await (await t.call("GET", "/api/crawl/status", await token())).json();
  assert.deepEqual([ok.configured, ok.run.state, ok.run.event], [true, "failed", "schedule"]);
  const off = await (await setup({ secret: null }).call("GET", "/api/crawl/status", await token())).json();
  assert.equal(off.configured, false);
});

// ---- Mac backend (default): the Worker only writes/reads settings rows; no GitHub, no tunnel ----
function macSetup(initial = {}, { trigger = null } = {}) {
  const store = new Map(Object.entries(initial));
  const db = { prepare: sql => ({
    all: async () => ({ results: [...store].map(([key, value]) => ({ key, value })) }),
    bind: v => ({ run: async () => { store.set("crawl_request", v); return {}; } }),
  }) };
  const env = { ALLOWED_ORIGIN: ORIGIN, GOOGLE_CLIENT_ID: CLIENT, ALLOWED_EMAILS: "me@example.com", DB: db,
    ...(trigger ? { MAC_TRIGGER_URL: "https://mac.example/", MAC_TRIGGER_KEY: "trig-secret" } : {}) };
  let calls = 0;
  const hits = [];
  return { store, hits, calls: () => calls, call: async (method, path, tok, body) => {
    resetKeyCache();
    const fetchImpl = async (url, init = {}) => {
      calls++;
      if (String(url).startsWith("https://mac.example")) {
        hits.push({ url: String(url), method: init.method, auth: init.headers?.Authorization });
        if (trigger === "down") throw new Error("tunnel down");
        return new Response(JSON.stringify({ started: true }), { status: trigger });
      }
      return new Response(JSON.stringify({ keys: [jwk] }));
    };
    return worker.fetch(new Request("https://w" + path, { method, headers: { Origin: ORIGIN, ...(tok ? { Authorization: "Bearer " + tok } : {}), "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined }), env, {}, fetchImpl);
  } };
}
const ago = ms => new Date(Date.now() - ms).toISOString();

test("mac backend: Run crawl writes a request flag and never calls GitHub", async () => {
  const t = macSetup();
  const r = await t.call("POST", "/api/crawl", await token(), { query: " invoicing  pain " });
  assert.equal(r.status, 202);
  const body = await r.json();
  assert.deepEqual([body.state, body.mac_online], ["waiting", false]); // no trigger configured: waits
  const req = JSON.parse(t.store.get("crawl_request"));
  assert.equal(req.query, "invoicing pain");
  assert.ok(req.requested_at);
  const st = await (await t.call("GET", "/api/crawl/status", await token())).json();
  assert.deepEqual([st.configured, st.backend, st.run.state, st.mac_online], [true, "mac", "waiting", false]);
});

test("mac backend: one at a time, online flag, finished/failed/stale states", async () => {
  const waiting = macSetup({ crawl_request: JSON.stringify({ requested_at: ago(1000) }) });
  assert.equal((await waiting.call("POST", "/api/crawl", await token(), {})).status, 409);
  const running = macSetup({ mac_runner: JSON.stringify({ state: "running", updated_at: ago(60_000) }) });
  assert.equal((await running.call("POST", "/api/crawl", await token(), {})).status, 409);
  const s = await (await running.call("GET", "/api/crawl/status", await token())).json();
  assert.deepEqual([s.run.state, s.mac_online], ["running", true]);
  const done = mapMac({ runner: { state: "finished", updated_at: "2026-12-10T06:10:00Z" }, request: null });
  assert.equal(done.run.state, "finished");
  const failed = mapMac({ runner: { state: "failed", error: "boom" }, request: null });
  assert.deepEqual([failed.run.state, failed.run.error], ["failed", "boom"]);
  const stale = mapMac({ runner: { state: "running", updated_at: ago(4 * 3600_000) }, request: null });
  assert.equal(stale.run.state, "failed");
  assert.equal(mapMac({ request: null, runner: null }).run, null);
  // Mac gone for 20 minutes: request stays waiting, mac_online false.
  assert.equal(mapMac({ request: { requested_at: ago(1000) }, runner: null }).mac_online, false);
});

test("mac backend: tells the Mac to start through the tunnel with the trigger key", async () => {
  const t = macSetup({}, { trigger: 202 });
  const r = await (await t.call("POST", "/api/crawl", await token(), {})).json();
  assert.deepEqual([r.state, r.mac_online], ["waiting", true]);
  assert.deepEqual(t.hits, [{ url: "https://mac.example/run-now", method: "POST", auth: "Bearer trig-secret" }]);
  assert.equal(JSON.parse(t.store.get("crawl_request")).delivered, true);
  const st = await (await t.call("GET", "/api/crawl/status", await token())).json();
  assert.deepEqual([st.run.state, st.mac_online], ["waiting", true]);
});

test("mac backend: unreachable Mac or wrong key leaves the request waiting, never an error", async () => {
  for (const trigger of ["down", 401, 502]) {
    const t = macSetup({}, { trigger });
    const resp = await t.call("POST", "/api/crawl", await token(), {});
    assert.equal(resp.status, 202);
    assert.equal((await resp.json()).mac_online, false);
    assert.equal(JSON.parse(t.store.get("crawl_request")).delivered, undefined);
  }
});
