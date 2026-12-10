// Canvas flow API against a real SQLite database (node:sqlite stands in for D1) built from
// the generated schema, so the SQL in flow.js is exercised for real.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import worker from "../src/index.js";
import { evaluate } from "../src/index.js";
import { evaluateBoard } from "../src/flow.js";
import presets from "../src/presets.json" with { type: "json" };

const ORIGIN = "https://maxgerashenko.github.io";
const CLIENT = "client-123.apps.googleusercontent.com";
const b64 = o => Buffer.from(JSON.stringify(o)).toString("base64url");
const { publicKey, privateKey } = await crypto.subtle.generateKey(
  { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
const jwk = { ...(await crypto.subtle.exportKey("jwk", publicKey)), kid: "flow" };
const fetchKeys = async () => new Response(JSON.stringify({ keys: [jwk] }));
async function token(email = "me@example.com") {
  const head = b64({ alg: "RS256", kid: "flow" });
  const body = b64({ iss: "https://accounts.google.com", aud: CLIENT, email, email_verified: true, exp: Math.floor(Date.now() / 1000) + 600 });
  const sig = Buffer.from(await crypto.subtle.sign("RSASSA-PKCS1-v1_5", privateKey, new TextEncoder().encode(`${head}.${body}`))).toString("base64url");
  return `${head}.${body}.${sig}`;
}

function d1(sqlite) {
  const stmt = (sql, args = []) => ({
    bind: (...a) => stmt(sql, a),
    all: async () => ({ results: sqlite.prepare(sql).all(...args) }),
    run: async () => { const r = sqlite.prepare(sql).run(...args); return { meta: { changes: Number(r.changes) } }; },
  });
  return { prepare: sql => stmt(sql) };
}

const C = presets.criteria;
const scores = vals => JSON.stringify(C.map((c, i) => ({ criterion_id: c, score: vals[i], confidence: 0.6, rationale: `why ${c}` })));

function makeEnv() {
  const sqlite = new DatabaseSync(":memory:");
  sqlite.exec(readFileSync(new URL("./schema.sql", import.meta.url), "utf8"));
  const run = (sql, ...a) => sqlite.prepare(sql).run(...a);
  run("INSERT INTO settings VALUES ('crawl_query', 'small business pain points')");
  for (const [id, name, enabled] of [["hackernews", "Hacker News", 1], ["microns", "Microns.io", 1], ["flippa", "Flippa", 0]])
    run("INSERT INTO sources (id, name, description, url, enabled, config_json, created_at) VALUES (?, ?, '', '', ?, '{}', '2026-12-10T00:00:00Z')", id, name, enabled);
  for (const [id, at] of [["run_1", "2026-12-09T06:00:00+00:00"], ["run_2", "2026-12-10T06:00:00+00:00"]])
    run("INSERT INTO runs (id, query, sources_json, preset_id, status, llm_provider, signal_count, pain_point_count, idea_count, created_at) VALUES (?, 'q', '[\"hackernews\"]', 'bootstrapped_micro_saas', 'completed', 'heuristic', 2, 1, 1, ?)", id, at);
  const sig = (id, runId, source, meta = "{}") => run(
    "INSERT INTO signals (id, run_id, source, external_id, title, body, url, author, community, engagement_score, comment_count, crawled_at, query, metadata_json) VALUES (?, ?, ?, ?, 'Frustrated with invoices', 'I pay $40/mo', 'https://example.com/' || ?, '', 'ask_hn', 120, 30, '2026-12-10T06:00:00Z', 'q', ?)",
    id, runId, source, id, id, meta);
  sig("sig_a", "run_2", "hackernews"); sig("sig_b", "run_2", "microns", '{"signal_kind":"listing"}');
  for (const [s, src, input, num, text] of [["sig_a", "hackernews", "pain_words", 2, "frustrated, invoice"], ["sig_a", "hackernews", "upvotes", 120, ""],
    ["sig_a", "hackernews", "money_mentioned", 1, "$40/mo"], ["sig_b", "microns", "revenue", 2500, "$2,500/mo"]])
    run("INSERT INTO signal_inputs VALUES (?, 'run_2', ?, ?, ?, ?)", s, src, input, num, text);
  run("INSERT INTO pain_points (id, run_id, title, summary, target_persona, severity, frequency_signal, existing_workarounds_json, evidence_quotes_json, signal_ids_json, source_urls_json) VALUES ('pain_1', 'run_2', 't', 's', 'p', 7, '', '[]', '[]', '[\"sig_a\"]', '[]')");
  const idea = (id, runId, title, vals) => run(
    "INSERT INTO ideas (id, run_id, pain_point_id, title, one_liner, problem_statement, target_icp, solution_concept, monetization_model, distribution_wedge, mvp_scope, assumptions_json, experiments_json, kill_criteria_json, tags_json, criterion_scores_json, source_urls_json, created_at) VALUES (?, ?, 'pain_1', ?, 'one', 'prob', 'icp', 'sol', 'money', 'wedge', 'mvp', '[]', '[]', '[]', '[\"b2b\"]', ?, '[\"https://example.com/sig_a\"]', '2026-12-10T06:01:00Z')",
    id, runId, title, scores(vals));
  idea("idea_old", "run_1", "Old idea", [6, 6, 6, 6, 6, 6, 6, 6]);
  idea("idea_hi", "run_2", "Strong idea", [9, 8, 9, 7, 8, 9, 8, 7]);
  idea("idea_lo", "run_2", "Weak idea", [4, 5, 4, 5, 5, 5, 5, 5]);
  run("INSERT INTO idea_inputs VALUES ('idea_hi', 'run_2', 'pain_words', 2, 'frustrated, invoice')");
  run("INSERT INTO run_sources VALUES ('run_2', 'hackernews', 'ok', 1, '')");
  run("INSERT INTO run_sources VALUES ('run_2', 'flippa', 'failed', 0, 'HTTP 403')");
  run("INSERT INTO run_flow VALUES ('run_2', 'heuristic', '{\"pain_urgency\":[\"pain_words\",\"upvotes\"]}')");
  return { env: { ALLOWED_ORIGIN: ORIGIN, GOOGLE_CLIENT_ID: CLIENT, ALLOWED_EMAILS: "me@example.com", DB: d1(sqlite) }, sqlite };
}

const T = await token();
async function api(env, method, path, body, tok = T) {
  const r = await worker.fetch(new Request("https://w" + path, {
    method, headers: { Origin: ORIGIN, ...(tok ? { Authorization: "Bearer " + tok } : {}), "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  }), env, {}, fetchKeys);
  return { status: r.status, body: await r.json() };
}

test("every flow endpoint is locked without an allowed Google account", async () => {
  const { env } = makeEnv();
  for (const p of ["/api/flow", "/api/boards", "/api/results", "/api/stats", "/api/signals", "/api/ideas/idea_hi"]) {
    assert.equal((await api(env, "GET", p, undefined, null)).status, 401, p);
    assert.equal((await api(env, "GET", p, undefined, await token("stranger@example.com"))).status, 401, p);
  }
  for (const [m, p] of [["POST", "/api/connections"], ["DELETE", "/api/connections?from=a&to=b"], ["POST", "/api/boards"], ["PATCH", "/api/boards/x"], ["DELETE", "/api/boards/x"]])
    assert.equal((await api(env, m, p, m === "DELETE" ? undefined : {}, null)).status, 401, `${m} ${p}`);
});

test("evaluateBoard matches the existing evaluate port", () => {
  for (const p of Object.values(presets.presets)) {
    for (const vals of [[9, 8, 9, 7, 8, 9, 8, 7], [4, 5, 4, 5, 5, 5, 5, 5], [6.5, 7, 5.9, 6, 6, 7, 6.4, 6]]) {
      const map = Object.fromEntries(C.map((c, i) => [c, vals[i]]));
      const a = evaluate(map, p), b = evaluateBoard(map, p);
      assert.deepEqual([b.score, b.verdict, b.failed.length, b.unscored.length, b.not_assessable], [a.score, a.verdict, a.failed.length, a.unscored.length, a.not_assessable]);
      assert.ok(Math.abs(b.breakdown.reduce((s, x) => s + x.points, 0) - b.score) < 0.1);
    }
  }
});

test("GET /api/flow returns the whole canvas graph", async () => {
  const { env } = makeEnv();
  const { status, body } = await api(env, "GET", "/api/flow");
  assert.equal(status, 200);
  assert.equal(body.constants.find(c => c.id === "crawl_query").value, "small business pain points");
  assert.equal(body.constants.find(c => c.id === "scoring_mode").value, "Heuristic");
  const hn = body.sources.find(s => s.id === "hackernews");
  assert.deepEqual([hn.enabled, hn.signals, hn.has_crawler, hn.last_run.status], [true, 1, true, "ok"]);
  assert.ok(hn.provides.includes("upvotes"));
  assert.equal(body.sources.find(s => s.id === "flippa").last_run.error, "HTTP 403");
  assert.equal(body.dataset.signals, 2);
  assert.equal(body.inputs.length, 9);
  const reviews = body.inputs.find(i => i.id === "reviews");
  assert.deepEqual([reviews.status, reviews.enabled, reviews.signals_with_value], ["not_collected", false, 0]);
  assert.equal(body.inputs.find(i => i.id === "revenue").signals_with_value, 1);
  assert.deepEqual(body.inputs.find(i => i.id === "revenue").provided_by, ["empireflippers", "microns", "buymicrostartups"]);
  assert.equal(body.hypotheses.length, 8);
  const pay = body.hypotheses.find(h => h.id === "willingness_to_pay");
  assert.deepEqual(pay.inputs, ["budget_words"]);
  assert.equal(pay.terms.find(t => t.input === "money_mentioned").connected, false);
  assert.equal(pay.avg_score, 6.5);
  assert.equal(body.boards.length, 6);
  const micro = body.boards.find(b => b.id === "bootstrapped_micro_saas");
  assert.deepEqual([micro.is_builtin, micro.weights_pct.willingness_to_pay, micro.latest.selected, micro.latest.top.title], [true, 20, 1, "Strong idea"]);
  const kinds = new Set(body.edges.map(e => e.kind));
  assert.deepEqual([...kinds].sort(), ["dataset_input", "hypothesis_board", "input_hypothesis", "source_dataset"]);
  assert.equal(body.edges.find(e => e.id === "source:flippa>dataset:signals").active, false);
});

test("connections: disconnect and reconnect an input, with clear refusals", async () => {
  const { env, sqlite } = makeEnv();
  const edge = "from=input:pain_words&to=hypothesis:pain_urgency";
  assert.equal((await api(env, "DELETE", `/api/connections?${edge}`)).body.active, false);
  let flow = (await api(env, "GET", "/api/flow")).body;
  assert.ok(!flow.hypotheses.find(h => h.id === "pain_urgency").inputs.includes("pain_words"));
  const row = sqlite.prepare("SELECT active, origin, updated_by FROM flow_edges WHERE from_id = 'pain_words' AND to_id = 'pain_urgency'").get();
  assert.deepEqual({ ...row }, { active: 0, origin: "seed", updated_by: "me@example.com" });
  // the seed (INSERT OR IGNORE) must not bring a removed connection back
  sqlite.exec(readFileSync(new URL("./schema.sql", import.meta.url), "utf8"));
  assert.equal(sqlite.prepare("SELECT active FROM flow_edges WHERE from_id = 'pain_words' AND to_id = 'pain_urgency'").get().active, 0);

  const on = await api(env, "POST", "/api/connections", { from: "input:money_mentioned", to: "hypothesis:willingness_to_pay" });
  assert.deepEqual([on.status, on.body.active, on.body.applies], [200, true, "next_crawl"]);
  flow = (await api(env, "GET", "/api/flow")).body;
  assert.ok(flow.hypotheses.find(h => h.id === "willingness_to_pay").inputs.includes("money_mentioned"));

  const noTerm = await api(env, "POST", "/api/connections", { from: "input:community", to: "hypothesis:pain_urgency" });
  assert.equal(noTerm.status, 422);
  assert.match(noTerm.body.error, /no term for Community/);
  assert.equal((await api(env, "POST", "/api/connections", { from: "dataset:signals", to: "input:reviews" })).status, 422);
  assert.equal((await api(env, "POST", "/api/connections", { from: "input:pain_words", to: "board:x" })).status, 400);
  assert.equal((await api(env, "POST", "/api/connections", { from: "nonsense", to: "input:x" })).status, 400);

  // switching an input off at the dataset stops every hypothesis from using it
  await api(env, "DELETE", "/api/connections?from=dataset:signals&to=input:budget_words");
  flow = (await api(env, "GET", "/api/flow")).body;
  assert.ok(flow.hypotheses.every(h => !h.inputs.includes("budget_words")));
  assert.equal(flow.inputs.find(i => i.id === "budget_words").enabled, false);
});

test("connections: a source line is the source switch", async () => {
  const { env, sqlite } = makeEnv();
  assert.equal((await api(env, "DELETE", "/api/connections?from=source:hackernews&to=dataset:signals")).status, 200);
  assert.equal(sqlite.prepare("SELECT enabled FROM sources WHERE id = 'hackernews'").get().enabled, 0);
  assert.equal((await api(env, "POST", "/api/connections", { from: "source:hackernews", to: "dataset:signals" })).status, 200);
  assert.equal(sqlite.prepare("SELECT enabled FROM sources WHERE id = 'hackernews'").get().enabled, 1);
  assert.equal((await api(env, "POST", "/api/connections", { from: "source:nope", to: "dataset:signals" })).status, 404);
});

test("boards: built-ins are read-only, custom copies can be rebalanced and removed", async () => {
  const { env } = makeEnv();
  assert.equal((await api(env, "PATCH", "/api/boards/balanced_default", { min_selected_score: 10 })).status, 409);
  assert.equal((await api(env, "DELETE", "/api/boards/balanced_default")).status, 409);
  assert.equal((await api(env, "DELETE", "/api/connections?from=hypothesis:pain_urgency&to=board:balanced_default")).status, 409);

  const made = await api(env, "POST", "/api/boards", { copy_of: "balanced_default", name: "My board" });
  assert.equal(made.status, 201);
  const id = made.body.board.id;
  assert.deepEqual([id, made.body.board.is_builtin, made.body.board.weights_pct.pain_urgency], ["my_board", false, 16]);
  assert.equal((await api(env, "POST", "/api/boards", { copy_of: "balanced_default", name: "My board" })).body.board.id, "my_board_2");

  const patched = await api(env, "PATCH", `/api/boards/${id}`, { weights: { pain_urgency: 3, willingness_to_pay: 1 }, min_selected_score: 80, min_criterion_scores: { pain_urgency: 8 } });
  assert.deepEqual([patched.status, patched.body.board.weights_pct.pain_urgency, patched.body.board.weights_pct.market_demand], [200, 75, 0]);
  assert.equal((await api(env, "PATCH", `/api/boards/${id}`, { weights: { made_up: 1 } })).status, 400);
  assert.equal((await api(env, "PATCH", `/api/boards/${id}`, { weights: { pain_urgency: 0 } })).status, 400);
  assert.equal((await api(env, "PATCH", `/api/boards/${id}`, { min_validate_score: 95 })).status, 400);

  // results use the new weights at once: 9 * .75 + 9 * .25 = 9 -> 90
  const res = (await api(env, "GET", `/api/results?board=${id}&run=latest`)).body;
  assert.deepEqual(res.ideas.map(i => [i.title, i.score, i.verdict]), [["Strong idea", 90, "selected"], ["Weak idea", 40, "rejected"]]);
  assert.deepEqual(res.ideas[1].failed, [{ id: "pain_urgency", actual: 4, min: 8 }]);

  const off = await api(env, "DELETE", `/api/connections?from=hypothesis:willingness_to_pay&to=board:${id}`);
  assert.deepEqual([off.status, off.body.board.weights_pct.pain_urgency, off.body.applies], [200, 100, "now"]);
  assert.equal((await api(env, "DELETE", `/api/connections?from=hypothesis:pain_urgency&to=board:${id}`)).status, 422);
  const back = await api(env, "POST", "/api/connections", { from: "hypothesis:market_demand", to: `board:${id}`, weight: 3 });
  assert.equal(back.body.board.weights_pct.market_demand, 50);

  assert.equal((await api(env, "DELETE", `/api/boards/${id}`)).status, 200);
  assert.equal((await api(env, "GET", `/api/results?board=${id}`)).status, 404);
  assert.equal((await api(env, "GET", "/api/boards")).body.boards.length, 7);
});

test("GET /api/results: ranked ideas, score by crawl run, per-idea breakdown", async () => {
  const { env } = makeEnv();
  const { body } = await api(env, "GET", "/api/results");
  assert.equal(body.board.id, "bootstrapped_micro_saas");
  assert.deepEqual(body.score_by_run.map(r => [r.run_id, r.ideas, r.best, r.avg]), [["run_1", 1, 60, 60], ["run_2", 2, 83.4, 64.9]]);
  assert.deepEqual(body.ideas.map(i => i.rank), [1, 2, 3]);
  // The idea scoring 60 is rejected now that the validate bar is 62 (was 55).
  assert.deepEqual(body.summary, { ideas: 3, selected: 1, validate_first: 0, rejected: 2, not_assessable: 0, top: { idea_id: "idea_hi", title: "Strong idea", score: 83.4 } });
  const top = body.ideas[0];
  assert.deepEqual(top.tags, ["b2b"]);
  assert.deepEqual(top.breakdown.find(b => b.id === "willingness_to_pay"), { id: "willingness_to_pay", score: 9, weight: 0.2, weight_pct: 20, points: 18 });
  assert.equal((await api(env, "GET", "/api/results?run=run_1")).body.ideas.length, 1);
  assert.equal((await api(env, "GET", "/api/results?run=nope")).status, 404);
});

test("GET /api/ideas/:id explains one idea", async () => {
  const { env } = makeEnv();
  const { status, body } = await api(env, "GET", "/api/ideas/idea_hi?board=b2b_high_ticket");
  assert.equal(status, 200);
  assert.equal(body.board.id, "b2b_high_ticket");
  assert.equal(body.breakdown.length, 8);
  const pain = body.breakdown.find(b => b.id === "pain_urgency");
  assert.deepEqual([pain.rationale, pain.inputs_used, pain.formula.startsWith("max(")], ["why pain_urgency", ["pain_words", "upvotes"], true]);
  assert.deepEqual(body.inputs, [{ id: "pain_words", label: "Pain words", unit: "distinct keywords", value: 2, detail: "frustrated, invoice" }]);
  assert.deepEqual(body.evidence.map(e => [e.signal_id, e.upvotes]), [["sig_a", 120]]);
  assert.equal(body.on_boards.length, 6);
  assert.equal((await api(env, "GET", "/api/ideas/missing")).status, 404);
  const old = (await api(env, "GET", "/api/ideas/idea_old")).body;
  assert.deepEqual([old.inputs_recorded, old.breakdown[0].inputs_used], [false, null]);
});

test("GET /api/stats and /api/signals", async () => {
  const { env } = makeEnv();
  const stats = (await api(env, "GET", "/api/stats")).body;
  assert.equal(stats.run, "run_2");
  assert.deepEqual(stats.runs[1].sources.map(s => [s.source_id, s.status]).sort(), [["flippa", "failed"], ["hackernews", "ok"]]);
  assert.deepEqual(stats.signals_by_source.map(s => [s.id, s.signals]), [["flippa", 0], ["hackernews", 1], ["microns", 1]]);
  assert.equal(stats.hypothesis_scores.find(h => h.id === "pain_urgency").avg, 6.5);
  assert.equal(stats.ideas_across_boards.length, 2);
  assert.equal(Object.keys(stats.ideas_across_boards[0].boards).length, 6);
  assert.equal(stats.score_by_run.venture_scale.length, 2);
  assert.deepEqual(stats.inputs.find(i => i.id === "reviews").signals_with_value, 0);
  assert.equal((await api(env, "GET", "/api/stats?run=all")).body.ideas_across_boards.length, 3);

  const sig = (await api(env, "GET", "/api/signals?input=money_mentioned")).body;
  assert.deepEqual([sig.total, sig.signals[0].signal_id, sig.signals[0].inputs.money_mentioned.detail], [1, "sig_a", "$40/mo"]);
  const listing = (await api(env, "GET", "/api/signals?source=microns")).body.signals[0];
  assert.deepEqual([listing.kind, listing.inputs.revenue.value], ["listing", 2500]);
  assert.equal((await api(env, "GET", "/api/signals?limit=1")).body.signals.length, 1);
  assert.equal((await api(env, "GET", "/api/signals?input=bogus")).status, 400);
});

test("board changes of 2026-12-10: measured only, bars, minimums, not assessable, unscored", () => {
  const P = presets.presets;
  const all = v => Object.fromEntries(C.map(c => [c, v]));
  // Measured only: pain 40, pay 35, demand 25 and nothing else.
  const m = evaluateBoard({ ...all(1), pain_urgency: 8, market_demand: 6, willingness_to_pay: 7 }, P.measured_only);
  assert.deepEqual([m.score, m.verdict], [71.5, "selected"]);
  for (const id of ["bootstrapped_micro_saas", "quick_cashflow", "balanced_default"]) assert.equal(P[id].min_validate_score, 62);
  assert.deepEqual(P.quick_cashflow.min_criterion_scores, { distribution_access: 6 });
  // Venture-Scale keeps its competition minimum but gives no verdict while competition is unmeasured.
  assert.equal(P.venture_scale.min_criterion_scores.competition_moat, 6.5);
  const v = evaluateBoard(all(9.5), P.venture_scale);
  assert.deepEqual([v.score, v.verdict, v.not_assessable], [95, "not_assessable", ["competition_moat"]]);
  assert.equal(evaluate(all(9.5), P.venture_scale).verdict, "not_assessable");
  // A minimum on a hypothesis with no score is unscored (not failed) and blocks "selected".
  const board = { weights: { pain_urgency: 1 }, min_criterion_scores: { willingness_to_pay: 6 }, min_selected_score: 70, min_validate_score: 55 };
  const u = evaluateBoard({ pain_urgency: 9 }, board);
  assert.deepEqual([u.score, u.verdict, u.failed, u.unscored], [90, "validate_first", [], [{ id: "willingness_to_pay", min: 6 }]]);
  assert.equal(evaluate({ pain_urgency: 9 }, board).verdict, "validate_first");
});
