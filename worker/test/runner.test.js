// Crawl runner API (the Mac's only way in): key auth, fixed setting keys, config read, two-step ingest.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import worker from "../src/index.js";

function d1(sqlite) {
  const stmt = (sql, args = []) => ({
    bind: (...a) => stmt(sql, a),
    all: async () => ({ results: sqlite.prepare(sql).all(...args) }),
    run: async () => { const r = sqlite.prepare(sql).run(...args); return { meta: { changes: Number(r.changes) } }; },
  });
  return { prepare: sql => stmt(sql), batch: async list => { for (const s of list) await s.run(); return []; } };
}
function setup() {
  const sqlite = new DatabaseSync(":memory:");
  sqlite.exec(readFileSync(new URL("./schema.sql", import.meta.url), "utf8"));
  sqlite.prepare("INSERT INTO settings VALUES ('crawl_query', 'q1')").run();
  const env = { RUNNER_KEY: "k-123", DB: d1(sqlite), ALLOWED_ORIGIN: "https://x" };
  const call = (method, path, body, key = "k-123") => worker.fetch(new Request("https://w" + path, {
    method, headers: { ...(key ? { Authorization: "Bearer " + key } : {}), "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined }), env);
  return { sqlite, call };
}
const run = id => ({ id, query: "q", sources_json: "[]", preset_id: "p", status: "running", llm_provider: "heuristic",
  signal_count: 0, pain_point_count: 0, idea_count: 0, error: "", created_at: "2026-12-11T00:00:00Z", completed_at: null });
const sig = (id, runId) => ({ id, run_id: runId, source: "hackernews", external_id: id, title: "t", body: "b", url: "u",
  author: "a", community: "c", engagement_score: 3, comment_count: 1, published_at: null, crawled_at: "2026-12-11T00:00:00Z",
  query: "q", metadata_json: "{}" });

test("needs the runner key; no key configured means closed", async () => {
  const t = setup();
  assert.equal((await t.call("GET", "/api/runner/config", null, null)).status, 401);
  assert.equal((await t.call("GET", "/api/runner/config", null, "wrong")).status, 401);
  assert.equal((await t.call("GET", "/api/runner/config")).status, 200);
  const closed = await worker.fetch(new Request("https://w/api/runner/config", { headers: { Authorization: "Bearer " } }), { DB: d1(t.sqlite) });
  assert.equal(closed.status, 401);
});

test("settings: only the four runner keys, text values", async () => {
  const t = setup();
  assert.equal((await t.call("PUT", "/api/runner/settings/mac_runner", { value: '{"state":"running"}' })).status, 200);
  assert.deepEqual(await (await t.call("GET", "/api/runner/settings/mac_runner")).json(), { value: '{"state":"running"}' });
  assert.equal((await t.call("PUT", "/api/runner/settings/crawl_request", { value: "" })).status, 200);
  assert.equal((await t.call("GET", "/api/runner/settings/crawl_query")).status, 404);
  assert.equal((await t.call("PUT", "/api/runner/settings/crawl_query", { value: "x" })).status, 404);
  assert.equal((await t.call("PUT", "/api/runner/settings/mac_runner", { value: 5 })).status, 400);
});

test("config returns what a crawl reads", async () => {
  const t = setup();
  const c = await (await t.call("GET", "/api/runner/config")).json();
  assert.equal(c.crawl_query, "q1");
  assert.ok(Array.isArray(c.sources) && Array.isArray(c.flow_edges) && Array.isArray(c.presets));
});

test("ingest: raw signals first, results second, upserts safely", async () => {
  const t = setup();
  const one = await t.call("POST", "/api/runner/ingest", { run_id: "r1", tables: { runs: [run("r1")], signals: [sig("s1", "r1"), sig("s2", "r1")] } });
  assert.equal(one.status, 200);
  assert.equal(t.sqlite.prepare("SELECT COUNT(*) n FROM signals WHERE run_id='r1'").get().n, 2);
  const done = { ...run("r1"), status: "completed", signal_count: 2 };
  const two = await t.call("POST", "/api/runner/ingest", { run_id: "r1", tables: { runs: [done], run_flow: [{ run_id: "r1", scoring_mode: "heuristic", connections_json: "[]" }] } });
  assert.equal(two.status, 200);
  assert.equal(t.sqlite.prepare("SELECT status FROM runs WHERE id='r1'").get().status, "completed");
  assert.equal(t.sqlite.prepare("SELECT COUNT(*) n FROM signals").get().n, 2);
});

test("ingest: input rows of a repeat post (ignored signal) are not written", async () => {
  const t = setup();
  const late = "2026-12-14T00:00:00Z"; // the unique rule covers rows crawled since migration 0007
  const inp = (sid, rid) => ({ signal_id: sid, run_id: rid, source: "hackernews", input_id: "upvotes", value_num: 3, value_text: "" });
  await t.call("POST", "/api/runner/ingest", { run_id: "r1", tables: { runs: [run("r1")], signals: [{ ...sig("s1", "r1"), crawled_at: late }], signal_inputs: [inp("s1", "r1")] } });
  // Same post (same source + external id) again in a later run, under a new signal id.
  const again = { ...sig("s9", "r2"), external_id: "s1", crawled_at: late };
  await t.call("POST", "/api/runner/ingest", { run_id: "r2", tables: { runs: [run("r2")], signals: [again], signal_inputs: [inp("s9", "r2")] } });
  assert.equal(t.sqlite.prepare("SELECT COUNT(*) n FROM signals").get().n, 1);
  assert.equal(t.sqlite.prepare("SELECT COUNT(*) n FROM signal_inputs").get().n, 1);
});

test("ingest refuses other runs, unknown tables/columns and bad values", async () => {
  const t = setup();
  const post = tables => t.call("POST", "/api/runner/ingest", { run_id: "r1", tables });
  assert.equal((await post({ runs: [run("other")] })).status, 400);
  assert.equal((await post({ signals: [sig("s1", "other")] })).status, 400);
  assert.equal((await post({ presets: [{ id: "x" }] })).status, 400);
  assert.equal((await post({ settings: [{ key: "k", value: "v" }] })).status, 400);
  assert.equal((await post({ runs: [{ ...run("r1"), "id) VALUES (1); DROP TABLE runs; --": 1 }] })).status, 400);
  assert.equal((await post({ runs: [{ ...run("r1"), error: { a: 1 } }] })).status, 400);
  assert.equal((await t.call("POST", "/api/runner/ingest", { run_id: "bad id;", tables: {} })).status, 400);
  assert.equal(t.sqlite.prepare("SELECT COUNT(*) n FROM runs").get().n, 0);
});

test("crawl state keys (per source) can be read, written and come with the config", async () => {
  const t = setup();
  assert.equal((await t.call("GET", "/api/runner/settings/last_crawl:hackernews")).status, 200);
  assert.deepEqual(await (await t.call("GET", "/api/runner/settings/backfill_to:hackernews")).json(), { value: null });
  assert.equal((await t.call("PUT", "/api/runner/settings/backfill_to:hackernews", { value: "2026-12-06T00:00:00+00:00" })).status, 200);
  assert.equal((await t.call("GET", "/api/runner/settings/last_crawl:Bad Source")).status, 404);
  assert.equal((await t.call("PUT", "/api/runner/settings/crawl_query:x", { value: "x" })).status, 404);
  const cfg = await (await t.call("GET", "/api/runner/config")).json();
  assert.deepEqual(cfg.crawl_state, [{ key: "backfill_to:hackernews", value: "2026-12-06T00:00:00+00:00" }]);
});
