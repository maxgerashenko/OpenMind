import { test } from "node:test";
import assert from "node:assert/strict";
import worker, { evaluate } from "../src/index.js";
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
