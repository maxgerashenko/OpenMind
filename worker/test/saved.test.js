// Saved ideas and likes against a real SQLite database (node:sqlite stands in for D1).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import worker from "../src/index.js";
import { initialsOf } from "../src/saved.js";

const ORIGIN = "https://maxgerashenko.github.io";
const CLIENT = "client-123.apps.googleusercontent.com";
const b64 = o => Buffer.from(JSON.stringify(o)).toString("base64url");
const { publicKey, privateKey } = await crypto.subtle.generateKey(
  { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
const jwk = { ...(await crypto.subtle.exportKey("jwk", publicKey)), kid: "saved" };
const fetchKeys = async () => new Response(JSON.stringify({ keys: [jwk] }));
async function token(email) {
  const head = b64({ alg: "RS256", kid: "saved" });
  const body = b64({ iss: "https://accounts.google.com", aud: CLIENT, email, email_verified: true, exp: Math.floor(Date.now() / 1000) + 600 });
  const sig = Buffer.from(await crypto.subtle.sign("RSASSA-PKCS1-v1_5", privateKey, new TextEncoder().encode(`${head}.${body}`))).toString("base64url");
  return `${head}.${body}.${sig}`;
}
const d1 = sqlite => {
  const stmt = (sql, args = []) => ({
    bind: (...a) => stmt(sql, a),
    all: async () => ({ results: sqlite.prepare(sql).all(...args) }),
    run: async () => { const r = sqlite.prepare(sql).run(...args); return { meta: { changes: Number(r.changes) } }; },
  });
  return { prepare: sql => stmt(sql) };
};

function makeEnv() {
  const sqlite = new DatabaseSync(":memory:");
  sqlite.exec(readFileSync(new URL("./schema.sql", import.meta.url), "utf8"));
  sqlite.prepare("INSERT INTO runs (id, query, sources_json, preset_id, status, llm_provider, created_at) VALUES ('run_1', 'q', '[]', 'bootstrapped_micro_saas', 'completed', 'heuristic', '2026-12-10T06:00:00+00:00')").run();
  for (const id of ["idea_a", "idea_b"]) sqlite.prepare(
    "INSERT INTO ideas (id, run_id, pain_point_id, title, one_liner, problem_statement, target_icp, solution_concept, monetization_model, distribution_wedge, mvp_scope, assumptions_json, experiments_json, kill_criteria_json, tags_json, criterion_scores_json, source_urls_json, created_at) VALUES (?, 'run_1', 'p', 't', 'o', 'p', 'i', 's', 'm', 'w', 'mvp', '[]', '[]', '[]', '[]', '[]', '[]', '2026-12-10T06:01:00Z')").run(id);
  return { env: { ALLOWED_ORIGIN: ORIGIN, GOOGLE_CLIENT_ID: CLIENT, ALLOWED_EMAILS: "max.test@example.com, friend.test@example.com", DB: d1(sqlite) }, sqlite };
}
const MAX = await token("max.test@example.com"), FRIEND = await token("friend.test@example.com"), STRANGER = await token("stranger@example.com");
async function api(env, method, path, body, tok = MAX) {
  const r = await worker.fetch(new Request("https://w" + path, {
    method, headers: { Origin: ORIGIN, ...(tok ? { Authorization: "Bearer " + tok } : {}), "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  }), env, {}, fetchKeys);
  return { status: r.status, body: await r.json() };
}

test("saved and likes endpoints are locked to allowed accounts and the Pages origin", async () => {
  const { env } = makeEnv();
  for (const [m, p] of [["GET", "/api/social"], ["PUT", "/api/saved/idea_a"], ["DELETE", "/api/saved/idea_a"], ["PUT", "/api/likes/idea_a"], ["DELETE", "/api/likes/idea_a"], ["PUT", "/api/profile"]]) {
    assert.equal((await api(env, m, p, m === "PUT" ? {} : undefined, null)).status, 401, `${m} ${p} unsigned`);
    assert.equal((await api(env, m, p, m === "PUT" ? {} : undefined, STRANGER)).status, 401, `${m} ${p} stranger`);
  }
  const r = await worker.fetch(new Request("https://w/api/saved/idea_a", { method: "PUT", headers: { Authorization: "Bearer " + MAX, Origin: "https://evil.example" }, body: "{}" }), env, {}, fetchKeys);
  assert.equal(r.status, 403);
  assert.equal((await api(env, "POST", "/api/saved/idea_a", {})).status, 405);
});

test("removing one user's bookmark never removes another's, and the idea stays", async () => {
  const { env, sqlite } = makeEnv();
  assert.equal((await api(env, "PUT", "/api/saved/idea_a", { note: "talk to users", labels: ["top pick"] })).body.created, true);
  assert.equal((await api(env, "PUT", "/api/saved/idea_a", {}, FRIEND)).status, 200);
  let s = (await api(env, "GET", "/api/social")).body;
  assert.equal(s.ideas.idea_a.saved.length, 2);
  assert.equal(s.users.length, 2);
  const friendId = s.users.find(u => u.id !== s.me.id).id;
  assert.equal((await api(env, "DELETE", "/api/saved/idea_a")).body.removed, true);
  s = (await api(env, "GET", "/api/social")).body;
  assert.deepEqual(s.ideas.idea_a.saved.map(x => x.user), [friendId]);
  assert.equal(sqlite.prepare("SELECT COUNT(*) AS n FROM ideas").get().n, 2);
  // Removing a bookmark that is not mine does nothing.
  assert.equal((await api(env, "DELETE", "/api/saved/idea_a")).body.removed, false);
  assert.equal((await api(env, "GET", "/api/social")).body.ideas.idea_a.saved.length, 1);
});

test("save is idempotent, keeps the first date, and edits only my own note, labels and links", async () => {
  const { env, sqlite } = makeEnv();
  await api(env, "PUT", "/api/saved/idea_b", {});
  const first = sqlite.prepare("SELECT created_at FROM idea_bookmarks").get().created_at;
  await api(env, "PUT", "/api/saved/idea_b", { note: "n", labels: ["a", "a", "b"], links: [{ title: "Thread", url: "https://example.com/x" }] });
  await api(env, "PUT", "/api/saved/idea_b", { note: "n2" }, FRIEND);
  const s = (await api(env, "GET", "/api/social")).body;
  const mine = s.ideas.idea_b.saved.find(x => x.user === s.me.id), theirs = s.ideas.idea_b.saved.find(x => x.user !== s.me.id);
  assert.deepEqual([mine.created_at, mine.note, mine.labels, mine.links], [first, "n", ["a", "b"], [{ title: "Thread", url: "https://example.com/x" }]]);
  assert.deepEqual([theirs.note, theirs.labels, theirs.links], ["n2", [], []]);
  assert.equal(sqlite.prepare("SELECT COUNT(*) AS n FROM idea_bookmarks").get().n, 2);
});

test("likes are separate from bookmarks and per user", async () => {
  const { env } = makeEnv();
  assert.equal((await api(env, "PUT", "/api/likes/idea_a")).body.created, true);
  assert.equal((await api(env, "PUT", "/api/likes/idea_a")).body.created, false);
  await api(env, "PUT", "/api/likes/idea_a", undefined, FRIEND);
  let s = (await api(env, "GET", "/api/social")).body;
  assert.equal(s.ideas.idea_a.liked.length, 2);
  assert.equal(s.ideas.idea_a.saved.length, 0);
  await api(env, "DELETE", "/api/likes/idea_a");
  s = (await api(env, "GET", "/api/social")).body;
  assert.equal(s.ideas.idea_a.liked.length, 1);
});

test("validation: unknown idea, bad links, long notes, too many labels", async () => {
  const { env } = makeEnv();
  assert.equal((await api(env, "PUT", "/api/saved/nope", {})).status, 404);
  assert.equal((await api(env, "PUT", "/api/likes/nope")).status, 404);
  for (const bad of [{ links: [{ url: "javascript:alert(1)" }] }, { links: [{ title: "x" }] }, { note: "x".repeat(2001) },
    { labels: Array.from({ length: 9 }, (_, i) => "l" + i) }, { labels: [""] }, { note: 5 }])
    assert.equal((await api(env, "PUT", "/api/saved/idea_a", bad)).status, 400, JSON.stringify(bad).slice(0, 40));
});

test("the API never returns an email; display names are editable", async () => {
  const { env } = makeEnv();
  await api(env, "PUT", "/api/saved/idea_a", {});
  let r = await api(env, "GET", "/api/social");
  assert.ok(!JSON.stringify(r.body).includes("@"));
  assert.ok(!JSON.stringify(r.body).toLowerCase().includes("example.com"));
  assert.equal(r.body.me.name, "Max Test");
  assert.equal(r.body.me.initials, "MT");
  assert.equal((await api(env, "PUT", "/api/profile", { display_name: "Max" })).status, 200);
  assert.equal((await api(env, "PUT", "/api/profile", { display_name: "me@x.com" })).status, 400);
  r = await api(env, "GET", "/api/social");
  assert.deepEqual([r.body.me.name, r.body.me.initials], ["Max", "M"]);
  assert.equal(initialsOf("anna maria lee"), "AL");
});

test("CORS preflight allows PUT and DELETE from the Pages origin (the browser blocks the call otherwise)", async () => {
  const { env } = makeEnv();
  for (const path of ["/api/saved/idea_a", "/api/likes/idea_a", "/api/profile"]) {
    const r = await worker.fetch(new Request("https://w" + path, { method: "OPTIONS", headers: { Origin: ORIGIN, "Access-Control-Request-Method": "PUT" } }), env, {}, fetchKeys);
    assert.equal(r.status, 204);
    const methods = r.headers.get("Access-Control-Allow-Methods").split(/,\s*/);
    for (const m of ["GET", "PUT", "POST", "PATCH", "DELETE"]) assert.ok(methods.includes(m), `${path} ${m}`);
  }
});

test("the social version changes when anyone saves, likes, unsaves or renames, and is locked", async () => {
  const { env } = makeEnv();
  assert.equal((await api(env, "GET", "/api/social/version", undefined, null)).status, 401);
  assert.equal((await api(env, "GET", "/api/social/version", undefined, STRANGER)).status, 401);
  const v = async () => (await api(env, "GET", "/api/social/version", undefined, MAX)).body.version;
  const seen = [await v()];
  assert.equal(await v(), seen[0], "unchanged data gives the same version");
  for (const step of [
    () => api(env, "PUT", "/api/saved/idea_a", {}, FRIEND),
    () => api(env, "PUT", "/api/likes/idea_b", undefined, FRIEND),
    () => api(env, "PUT", "/api/profile", { display_name: "Sam" }, FRIEND),
    () => api(env, "DELETE", "/api/likes/idea_b", undefined, FRIEND),
    () => api(env, "DELETE", "/api/saved/idea_a", undefined, FRIEND),
  ]) { await step(); const n = await v(); assert.ok(!seen.slice(-1).includes(n), "version moved"); seen.push(n); }
});
