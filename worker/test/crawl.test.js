import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";
import { resetKeyCache } from "../src/auth.js";
import { cleanQuery, mapRun } from "../src/crawl.js";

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
  const env = { ALLOWED_ORIGIN: ORIGIN, GOOGLE_CLIENT_ID: CLIENT, ALLOWED_EMAILS: "me@example.com", DB: db, ...(secret ? { GITHUB_TOKEN: secret } : {}) };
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
