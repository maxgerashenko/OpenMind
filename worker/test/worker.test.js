import { test } from "node:test";
import assert from "node:assert/strict";
import worker, { evaluate, loadSources } from "../src/index.js";
import presets from "../src/presets.json" with { type: "json" };

test("evaluate: all 10s select, all 1s reject", () => {
  const p = presets.presets.bootstrapped_micro_saas;
  const hi = Object.fromEntries(presets.criteria.map(c => [c, 10]));
  const lo = Object.fromEntries(presets.criteria.map(c => [c, 1]));
  assert.deepEqual([evaluate(hi, p).score, evaluate(hi, p).verdict], [100, "selected"]);
  assert.equal(evaluate(lo, p).verdict, "rejected");
});

test("rejects writes and restricts CORS", async () => {
  const env = { ALLOWED_ORIGIN: "https://maxgerashenko.github.io" };
  const post = await worker.fetch(new Request("https://w/api/ideas", { method: "POST" }), env);
  assert.equal(post.status, 405);
  const ok = await worker.fetch(new Request("https://w/api/health", { headers: { Origin: env.ALLOWED_ORIGIN } }), env);
  assert.equal(ok.headers.get("Access-Control-Allow-Origin"), env.ALLOWED_ORIGIN);
  const bad = await worker.fetch(new Request("https://w/api/health", { headers: { Origin: "https://evil.example" } }), env);
  assert.equal(bad.headers.get("Access-Control-Allow-Origin"), null);
});

test("loadSources joins sources with per-source signal counts", async () => {
  const tables = {
    "FROM sources": [{ id: "hackernews", name: "Hacker News", description: "d", url: "u", enabled: 1 },
                     { id: "web", name: "DuckDuckGo", description: "d", url: "u", enabled: 0 }],
    "FROM signals": [{ source: "hackernews", n: 7, last: "2026-12-10T00:00:00Z" }],
    "FROM settings": [{ value: "pain" }],
  };
  const db = { prepare: sql => ({ all: async () => ({ results: tables[Object.keys(tables).find(k => sql.includes(k))] }) }) };
  const out = await loadSources(db);
  assert.equal(out.query, "pain");
  assert.deepEqual(out.sources.map(s => [s.id, s.enabled, s.signals]), [["hackernews", true, 7], ["web", false, 0]]);
});

test("/api/methodology serves the bundled criteria and presets", async () => {
  const resp = await worker.fetch(new Request("https://w/api/methodology"), { ALLOWED_ORIGIN: "x" });
  assert.equal(resp.status, 200);
  const body = await resp.json();
  assert.equal(body.criteria.length, 8);
  assert.ok(body.presets.length >= 1 && body.scoring.length > 0);
});
