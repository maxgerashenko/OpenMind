// Canvas flow API against a real SQLite database (node:sqlite stands in for D1) built from
// the generated schema, so the SQL in flow.js is exercised for real.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import worker from "../src/index.js";
import { evaluate } from "../src/index.js";
import { evaluateBoard, backfillProgress } from "../src/flow.js";
import { scoreSpec, validateSpec } from "../src/custom.js";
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
  run("INSERT INTO run_sources VALUES ('run_2', 'hackernews', 'ok', 1, '', 40, 30, 10)");
  run("INSERT INTO run_sources (run_id, source_id, status, signal_count, error) VALUES ('run_2', 'flippa', 'failed', 0, 'HTTP 403')");
  run("UPDATE sources SET inactive_reason = 'Terms forbid crawling without written permission' WHERE id = 'flippa'");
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
  for (const [m, p] of [["POST", "/api/connections"], ["DELETE", "/api/connections?from=a&to=b"], ["POST", "/api/boards"], ["PATCH", "/api/boards/x"], ["DELETE", "/api/boards/x"],
    ["POST", "/api/hypotheses"], ["POST", "/api/hypotheses/preview"], ["PATCH", "/api/hypotheses/custom_x"], ["DELETE", "/api/hypotheses/custom_x"]])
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
  assert.deepEqual([hn.last_run.returned, hn.last_run.dated, hn.last_run.engaged], [40, 30, 10]);
  assert.equal(body.sources.find(s => s.id === "flippa").last_run.returned, null); // run made before the flags
  assert.equal(body.dataset.signals, 2);
  assert.equal(body.inputs.length, 16);
  const reviews = body.inputs.find(i => i.id === "reviews");
  assert.deepEqual([reviews.status, reviews.enabled, reviews.signals_with_value], ["collected", true, 0]);
  assert.deepEqual(reviews.provided_by, ["applereviews", "wordpressreviews"]);
  assert.equal(body.inputs.find(i => i.id === "revenue").signals_with_value, 1);
  assert.deepEqual(body.inputs.find(i => i.id === "revenue").provided_by, ["empireflippers", "microns", "buymicrostartups", "appacquire", "trustmrr"]);
  assert.equal(body.hypotheses.filter(h => !h.is_custom).length, 8);
  assert.deepEqual(body.hypotheses.filter(h => h.is_custom).map(h => h.id), ["custom_fresh_demand", "custom_real_user_voice", "custom_repeat_pain"]);
  const pay = body.hypotheses.find(h => h.id === "willingness_to_pay");
  assert.deepEqual(pay.inputs, ["budget_words"]);
  assert.equal(pay.terms.find(t => t.input === "money_mentioned").connected, false);
  assert.equal(pay.avg_score, 6.5);
  assert.equal(body.boards.length, 5);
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
  assert.equal((await api(env, "POST", "/api/connections", { from: "dataset:signals", to: "input:reviews" })).status, 200); // collected now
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
  assert.equal((await api(env, "GET", "/api/boards")).body.boards.length, 6);
});

test("GET /api/results: ranked ideas, score by crawl run, per-idea breakdown", async () => {
  const { env } = makeEnv();
  const { body } = await api(env, "GET", "/api/results");
  assert.equal(body.board.id, "bootstrapped_micro_saas");
  assert.deepEqual(body.score_by_run.map(r => [r.run_id, r.ideas, r.best, r.avg]), [["run_1", 1, 60, 60], ["run_2", 2, 83.4, 64.9]]);
  assert.deepEqual(body.ideas.map(i => i.rank), [1, 2, 3]);
  assert.deepEqual(body.summary, { ideas: 3, selected: 1, validate_first: 1, rejected: 1, not_assessable: 0, top: { idea_id: "idea_hi", title: "Strong idea", score: 83.4 } });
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
  assert.deepEqual(body.evidence[0].inputs.pain_words, { value: 2, detail: "frustrated, invoice" });
  assert.deepEqual(Object.keys(body.evidence[0].inputs).sort(), ["money_mentioned", "pain_words", "upvotes"]);
  assert.equal(body.on_boards.length, 5);
  assert.deepEqual([body.linked_apps, body.linked_apps_checked], [[], false]);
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
  assert.equal(Object.keys(stats.ideas_across_boards[0].boards).length, 5);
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


// ---------- custom hypotheses ----------

const spec = over => ({ base: 5, terms: [{ inputs: ["post_type"], fn: "linear", coef: 3 }], ...over });

test("formula model: only named inputs and fixed functions, strictly validated", () => {
  assert.ok(validateSpec(spec()));
  const bad = [
    [spec({ terms: [] }), /1 to 6 terms/],
    [spec({ terms: Array(7).fill({ inputs: ["upvotes"], fn: "linear", coef: 1 }) }), /1 to 6 terms/],
    [spec({ terms: [{ inputs: ["nope"], fn: "linear", coef: 1 }] }), /not an input/],
    [spec({ terms: [{ inputs: ["money_mentioned"], fn: "linear", coef: 1 }] }), /not an input/],
    [spec({ terms: [{ inputs: ["revenue"], fn: "linear", coef: 1 }] }), /not an input/],
    [spec({ terms: [{ inputs: ["upvotes"], fn: "eval", coef: 1 }] }), /fn must be/],
    [spec({ terms: [{ inputs: ["upvotes"], fn: "linear", coef: 99 }] }), /coef/],
    [spec({ terms: [{ inputs: ["upvotes"], fn: "linear", coef: 1, run: "process.exit()" }] }), /unknown field/],
    [spec({ terms: [{ inputs: ["upvotes"], fn: "tiers", coef: 1, tiers: [{ lt: 1, add: 1 }] }] }), /do not take a coef/],
    [spec({ terms: [{ inputs: ["upvotes"], fn: "tiers", tiers: [] }] }), /tiers/],
    [spec({ base: 11 }), /base/],
    ["1 + 1", /object/],
  ];
  for (const [input, re] of bad) assert.throws(() => validateSpec(input), re);
});

test("scoring the three seeded formulas", () => {
  const specs = Object.fromEntries([
    ["voice", { base: 5, terms: [{ inputs: ["post_type"], fn: "linear", coef: 3 }] }],
    ["fresh", { base: 2, terms: [{ inputs: ["upvotes", "comments"], fn: "log", coef: 2 }, { inputs: ["post_age_years"], fn: "tiers", tiers: [{ lt: 1, add: 3 }, { lt: 3, add: 1.5 }] }] }],
    ["repeat", { base: 2, terms: [{ inputs: ["threads"], fn: "linear", coef: 1.5, offset: -1, input_min: 0 }, { inputs: ["community"], fn: "linear", coef: 1, offset: -1, input_min: 0 }] }],
  ]);
  assert.deepEqual([1, 0, -1].map(v => scoreSpec(specs.voice, { post_type: v }).score), [8, 5, 2]);
  assert.equal(scoreSpec(specs.fresh, { upvotes: 90, comments: 9, post_age_years: 0.5 }).score, 9);   // 2 + 2*2 + 3
  assert.equal(scoreSpec(specs.fresh, { upvotes: 0, comments: 0, post_age_years: 5 }).score, 2);       // old and ignored
  assert.equal(scoreSpec(specs.fresh, { upvotes: 9, comments: 0 }).score, 4);                          // no age: that term is skipped, not zeroed
  assert.equal(scoreSpec(specs.repeat, { threads: 1, community: 1 }).score, 2);
  assert.equal(scoreSpec(specs.repeat, { threads: 5, community: 3 }).score, 10);                       // 2 + 6 + 2
  assert.equal(scoreSpec(specs.repeat, { threads: 0, community: 0 }).score, 2);                        // never below the base through negatives
  assert.equal(scoreSpec(specs.repeat, {}).score, null);                                               // nothing recorded = not scored
  assert.equal(scoreSpec({ base: 9, terms: [{ inputs: ["upvotes"], fn: "linear", coef: 5 }] }, { upvotes: 10 }).score, 10); // clamped to 10
});

test("seeded custom hypotheses are listed, scored from stored inputs, and marked custom", async () => {
  const { env, sqlite } = makeEnv();
  sqlite.prepare("INSERT INTO idea_inputs VALUES ('idea_hi', 'run_2', 'post_type', 1, ''), ('idea_hi', 'run_2', 'threads', 3, ''), ('idea_hi', 'run_2', 'community', 2, '')").run();
  const flow = (await api(env, "GET", "/api/flow")).body;
  const voice = flow.hypotheses.find(h => h.id === "custom_real_user_voice");
  assert.deepEqual([voice.is_custom, voice.category, voice.avg_score, voice.scored_ideas, voice.ideas], [true, "custom", 8, 1, 2]);
  assert.match(voice.formula, /Post type/);
  assert.equal(flow.hypotheses.find(h => h.id === "custom_repeat_pain").avg_score, 6);
  assert.ok(flow.edges.some(e => e.id === "input:post_type>hypothesis:custom_real_user_voice" && e.custom));
  const idea = (await api(env, "GET", "/api/ideas/idea_hi")).body;
  assert.equal(idea.breakdown.find(b => b.id === "custom_real_user_voice"), undefined); // built-in boards do not weight it
  assert.equal(idea.breakdown.length, 8);
});

test("custom hypotheses never change built-in board results", async () => {
  const { env, sqlite } = makeEnv();
  const before = (await api(env, "GET", "/api/results?board=bootstrapped_micro_saas&run=all")).body;
  sqlite.prepare("INSERT INTO idea_inputs VALUES ('idea_hi', 'run_2', 'post_type', -1, ''), ('idea_lo', 'run_2', 'post_type', 1, '')").run();
  const mid = (await api(env, "GET", "/api/results?board=bootstrapped_micro_saas&run=all")).body;
  sqlite.prepare("UPDATE custom_hypotheses SET deleted = 1").run();
  const gone = (await api(env, "GET", "/api/results?board=bootstrapped_micro_saas&run=all")).body;
  const strip = r => r.ideas.map(i => [i.idea_id, i.score, i.verdict, i.breakdown.map(b => b.id)]);
  assert.deepEqual(strip(mid), strip(before));
  assert.deepEqual(strip(gone), strip(before));
  for (const b of mid.ideas[0].breakdown) assert.ok(!b.custom);
});

test("create, preview, edit and delete a custom hypothesis (editors only)", async () => {
  const { env, sqlite } = makeEnv();
  sqlite.prepare("INSERT INTO idea_inputs VALUES ('idea_hi', 'run_2', 'upvotes', 120, ''), ('idea_lo', 'run_2', 'upvotes', 2, '')").run();
  const body = { name: "Loud thread", description: "Busy post", spec: { base: 3, terms: [{ inputs: ["upvotes"], fn: "log", coef: 2 }] } };
  const stranger = await token("stranger@example.com");
  assert.equal((await api(env, "POST", "/api/hypotheses", body, stranger)).status, 401);

  const preview = await api(env, "POST", "/api/hypotheses/preview", { spec: body.spec });
  assert.equal(preview.status, 200);
  assert.deepEqual([preview.body.ideas, preview.body.scored, preview.body.not_scored, preview.body.built_in_boards_changed], [2, 2, 0, 0]);
  assert.equal(preview.body.samples[0].idea_id, "idea_hi");
  assert.equal(sqlite.prepare("SELECT COUNT(*) AS n FROM custom_hypotheses").get().n, 3); // preview saves nothing
  assert.equal((await api(env, "POST", "/api/hypotheses/preview", { spec: { base: 3, terms: [{ inputs: ["upvotes"], fn: "boom", coef: 1 }] } })).status, 400);

  const created = await api(env, "POST", "/api/hypotheses", body);
  assert.deepEqual([created.status, created.body.id], [201, "custom_loud_thread"]);
  assert.equal((await api(env, "POST", "/api/hypotheses", body)).body.id, "custom_loud_thread_2");
  let flow = (await api(env, "GET", "/api/flow")).body;
  assert.equal(flow.hypotheses.find(h => h.id === "custom_loud_thread").avg_score, 5.6);

  // use it on a custom copy of a board, with a minimum
  const copy = (await api(env, "POST", "/api/boards", { copy_of: "bootstrapped_micro_saas" })).body.board;
  const put = await api(env, "PATCH", `/api/boards/${copy.id}`, { weights: { ...copy.weights, custom_loud_thread: 10 }, min_criterion_scores: { custom_loud_thread: 6 } });
  assert.equal(put.status, 200);
  assert.ok(put.body.board.weights_pct.custom_loud_thread > 0);
  const edit = await api(env, "POST", "/api/hypotheses/preview", { id: "custom_loud_thread", spec: { base: 1, terms: [{ inputs: ["upvotes"], fn: "linear", coef: 0.01 }] } });
  assert.equal(edit.body.boards[0].id, copy.id);
  assert.ok(edit.body.avg_before > edit.body.avg_after);

  assert.equal((await api(env, "PATCH", "/api/hypotheses/custom_loud_thread", { name: "Loud" })).status, 200);
  assert.equal((await api(env, "PATCH", "/api/hypotheses/pain_urgency", { name: "x" })).status, 409);
  assert.equal((await api(env, "DELETE", "/api/hypotheses/pain_urgency")).status, 409);
  assert.equal((await api(env, "DELETE", "/api/hypotheses/custom_loud_thread")).status, 200);
  assert.equal(sqlite.prepare("SELECT deleted FROM custom_hypotheses WHERE id = 'custom_loud_thread'").get().deleted, 1);
  flow = (await api(env, "GET", "/api/flow")).body;
  assert.ok(!flow.hypotheses.some(h => h.id === "custom_loud_thread"));
  // the board that weighted it keeps working without it
  const res = await api(env, "GET", `/api/results?board=${copy.id}&run=all`);
  assert.equal(res.status, 200);
  assert.ok(!("custom_loud_thread" in res.body.board.weights));
});

test("a minimum on a custom hypothesis: unscored ideas are not failed, but cannot be selected until scored", () => {
  const board = { weights: { pain_urgency: 1, custom_real_user_voice: 1 }, min_criterion_scores: { custom_real_user_voice: 7 }, min_selected_score: 50, min_validate_score: 40, extra: ["custom_real_user_voice"] };
  const old = evaluateBoard({ pain_urgency: 8 }, board);                                     // scored before the hypothesis existed
  assert.deepEqual([old.failed, old.unscored.map(u => u.id), old.verdict], [[], ["custom_real_user_voice"], "validate_first"]);
  const low = evaluateBoard({ pain_urgency: 8, custom_real_user_voice: 3 }, board);          // scored and low: fails the minimum
  assert.deepEqual(low.failed.map(f => f.id), ["custom_real_user_voice"]);
  const good = evaluateBoard({ pain_urgency: 8, custom_real_user_voice: 8 }, board);
  assert.deepEqual([good.failed.length, good.unscored.length, good.verdict], [0, 0, "selected"]);
});

test("a custom hypothesis cannot be rewired like a built-in one, and built-in boards stay read-only", async () => {
  const { env } = makeEnv();
  const r = await api(env, "DELETE", "/api/connections?from=input:post_type&to=hypothesis:custom_real_user_voice");
  assert.equal(r.status, 422);
  assert.match(r.body.error, /Edit the formula/);
  const w = await api(env, "PATCH", "/api/boards/bootstrapped_micro_saas", { weights: { custom_real_user_voice: 1 } });
  assert.equal(w.status, 409);
  const bad = await api(env, "POST", "/api/boards", { name: "X", weights: { custom_nope: 1 } });
  assert.equal(bad.status, 400);
});

test("verdict rules of 2026-12-10: not assessable, unscored minimums", () => {
  const P = presets.presets;
  const all = v => Object.fromEntries(C.map(c => [c, v]));
  // A custom Measured Only board (pain 40, pay 35, demand 25) ignores the other five hypotheses.
  const measured = { weights: { pain_urgency: 40, willingness_to_pay: 35, market_demand: 25 }, min_criterion_scores: {}, min_selected_score: 70, min_validate_score: 60 };
  const m = evaluateBoard({ ...all(1), pain_urgency: 8, market_demand: 6, willingness_to_pay: 7 }, measured);
  assert.deepEqual([m.score, m.verdict], [71.5, "selected"]);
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

test("GET /api/ideas/:id lists linked real apps with method and confidence", async () => {
  const { env, sqlite } = makeEnv();
  sqlite.prepare("INSERT INTO idea_matches VALUES ('idea_hi', 'run_2', 'sig_a', 'existing_app', 'Nichestarter', 'https://example.com/n', 'hackernews', 'launch_post', 0.9, 'because', '', '{}', '2026-12-10')").run();
  sqlite.prepare("INSERT INTO idea_matches VALUES ('idea_hi', 'run_2', 'sig_l', 'for_sale_listing', 'Invoice app', 'https://example.com/l', 'microns', 'listing_keywords', 0.45, 'weak', 'invoice, billing', '{\"revenue\":1200}', '2026-12-10')").run();
  sqlite.prepare("INSERT INTO idea_match_checks VALUES ('idea_hi', 'run_2', 1, 4, 2, '2026-12-10')").run();
  const body = (await api(env, "GET", "/api/ideas/idea_hi")).body;
  assert.equal(body.linked_apps_checked, true);
  assert.deepEqual(body.linked_apps.map(a => [a.name, a.method, a.confidence]), [["Nichestarter", "launch_post", 0.9], ["Invoice app", "listing_keywords", 0.45]]);
  assert.equal(body.linked_apps[1].details.revenue, 1200);
});

test("backfill progress counts back from today over 6 months", () => {
  const now = Date.parse("2026-12-13T00:00:00Z");
  const iso = days => new Date(now - days * 864e5).toISOString();
  const get = o => ({ get: k => o[k] });
  assert.deepEqual(backfillProgress("reddit", get({}), now).state, "not_applicable");
  assert.equal(backfillProgress("hackernews", get({}), now).percent, 0);
  assert.equal(backfillProgress("hackernews", get({ "backfill_to:hackernews": iso(30) }), now).percent, 16);
  const done = backfillProgress("hackernews", get({ "last_crawl:hackernews": iso(1), "backfill_to:hackernews": iso(100) }), now);
  assert.equal(done.percent, 100); assert.equal(done.state, "done");
});

test("GET /api/flow exposes backfill per source", async () => {
  const { env, sqlite } = makeEnv();
  sqlite.prepare("INSERT INTO settings VALUES ('backfill_to:hackernews', ?)").run(new Date(Date.now() - 30 * 864e5).toISOString());
  const { body } = await api(env, "GET", "/api/flow");
  const by = Object.fromEntries(body.sources.map(s => [s.id, s.backfill]));
  assert.equal(by.hackernews.state, "running"); assert.equal(by.hackernews.percent, 16);
  assert.equal(by.microns.applies, false);
  const flags = Object.fromEntries(body.sources.map(s => [s.id, s.supports_history]));
  assert.equal(flags.hackernews, true); assert.equal(flags.microns, false);
});

test("GET /api/flow gives each source its stored reason for not collecting", async () => {
  const { env, sqlite } = makeEnv();
  const { body } = await api(env, "GET", "/api/flow");
  assert.equal(body.sources.find(s => s.id === "flippa").inactive_reason, "Terms forbid crawling without written permission");
  assert.equal(body.sources.find(s => s.id === "hackernews").inactive_reason, "");
  // A database that has not had migration 0015 yet still answers, with no reasons.
  sqlite.exec("ALTER TABLE sources DROP COLUMN inactive_reason");
  const old = await api(env, "GET", "/api/flow");
  assert.equal(old.status, 200);
  assert.equal(old.body.sources.find(s => s.id === "flippa").inactive_reason, "");
});

test("estimated total bar fills collected / total for sources without history", async () => {
  const { totalProgress } = await import("../src/flow.js");
  const get = o => ({ get: k => o[k] });
  assert.equal(totalProgress("businessesforsale", 41, get({})).percent, 49);
  assert.equal(totalProgress("businessesforsale", 41, get({})).origin, "default");
  assert.equal(totalProgress("businessesforsale", 80, get({ "estimated_total:businessesforsale": "100" })).percent, 80);
  assert.equal(totalProgress("empireflippers", 500, get({})).percent, 100);
  assert.equal(totalProgress("web", 5, get({})).applies, false);
  assert.equal(totalProgress("hackernews", 5, get({ "estimated_total:hackernews": "10" })).applies, false);
});
