// Canvas flow API: Sources -> Raw signals -> Inputs -> Hypotheses -> Boards.
// Reads build the views (flow graph, board results, statistics, idea breakdown, dataset);
// writes change connections and custom boards. Static definitions (inputs, formulas,
// constants) come from flow.json, generated from src/openmind/flow.py; everything a user can
// change lives in D1 (sources, flow_edges, presets).
import presetData from "./presets.json" with { type: "json" };
import methodology from "./methodology.json" with { type: "json" };
import flowDef from "./flow.json" with { type: "json" };

export const CRITERIA = presetData.criteria;
const CRITERION = Object.fromEntries(methodology.criteria.map(c => [c.id, c]));
const HYP = Object.fromEntries(flowDef.hypotheses.map(h => [h.id, h]));
const INPUT = Object.fromEntries(flowDef.inputs.map(i => [i.id, i]));
const BUILTIN = Object.fromEntries(methodology.presets.map(p => [p.id, { ...p, is_builtin: true }]));
const UNMEASURED = presetData.unmeasured_criteria;
const DEFAULT_BOARD = "bootstrapped_micro_saas";
const DATASET = flowDef.dataset.id;

const parse = (s, fallback) => { try { return JSON.parse(s); } catch { return fallback; } };
const round1 = n => Math.round(n * 10) / 10;
const round2 = n => Math.round(n * 100) / 100;
const all = async (db, sql, ...args) => (await db.prepare(sql).bind(...args).all()).results;

export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

// ---------- scoring (port of openmind.presets.evaluate_idea_with_preset) ----------

export function normalizedWeights(weights) {
  const pos = {};
  let total = 0;
  for (const [k, v] of Object.entries(weights ?? {})) {
    if (v > 0 && CRITERIA.includes(k)) { pos[k] = Number(v); total += Number(v); }
  }
  if (total <= 0) return Object.fromEntries(CRITERIA.map(c => [c, 1 / CRITERIA.length]));
  return Object.fromEntries(Object.entries(pos).map(([k, v]) => [k, v / total]));
}

// Returns score (0-100), verdict, failed minimums and the per-hypothesis points.
// `unscored`: minimums on a hypothesis the idea has no score for; they are not failed (the total
// counts the same gap as a neutral 5) but the idea cannot be selected until it is scored.
// `not_assessable`: unmeasured hypotheses the board depends on; when any, no verdict is given.
export function evaluateBoard(scores, board) {
  const w = normalizedWeights(board.weights);
  let sum10 = 0;
  const breakdown = [];
  for (const id of CRITERIA) {
    const weight = w[id] ?? 0;
    const missing = scores[id] == null;
    const score = missing ? 5.0 : scores[id];
    if (weight > 0) sum10 += score * weight;
    breakdown.push({ id, score: missing ? null : score, weight: round2(weight * 100) / 100, weight_pct: round1(weight * 100), points: round2(score * 10 * weight) });
  }
  const score = round1(Math.min(100, Math.max(0, sum10 * 10)));
  const failed = [], unscored = [];
  for (const [id, min] of Object.entries(board.min_criterion_scores ?? {})) {
    const actual = scores[id];
    if (actual == null) unscored.push({ id, min: Number(min) });
    else if (actual < min) failed.push({ id, actual, min: Number(min) });
  }
  const not_assessable = (board.requires_measured ?? []).filter(id => UNMEASURED.includes(id));
  let verdict = "rejected";
  if (not_assessable.length) verdict = "not_assessable";
  else if (score >= board.min_selected_score && failed.length === 0 && unscored.length === 0) verdict = "selected";
  else if (score >= board.min_validate_score && failed.length <= 1) verdict = "validate_first";
  return { score, verdict, failed, unscored, not_assessable, breakdown };
}

// ---------- loading ----------

function boardFromRow(p) {
  return {
    id: p.id, name: p.name, description: p.description, target_builder: p.target_builder,
    weights: parse(p.weights_json, {}), min_criterion_scores: parse(p.min_criterion_scores_json, {}),
    min_selected_score: p.min_selected_score, min_validate_score: p.min_validate_score,
    is_builtin: false, created_at: p.created_at,
  };
}

export async function loadBoards(db) {
  const custom = await all(db, "SELECT * FROM presets ORDER BY created_at, id");
  const boards = Object.values(BUILTIN).map(b => ({ ...b }));
  for (const p of custom) if (!BUILTIN[p.id]) boards.push(boardFromRow(p));
  return boards;
}

function publicBoard(b) {
  const w = normalizedWeights(b.weights);
  return {
    id: b.id, name: b.name, description: b.description ?? "", target_builder: b.target_builder ?? "",
    is_builtin: !!b.is_builtin,
    weights: Object.fromEntries(CRITERIA.map(c => [c, Number(b.weights?.[c] ?? 0)])),
    weights_pct: Object.fromEntries(CRITERIA.map(c => [c, round1((w[c] ?? 0) * 100)])),
    min_criterion_scores: b.min_criterion_scores ?? {},
    min_selected_score: b.min_selected_score, min_validate_score: b.min_validate_score,
    // Unmeasured hypotheses this board depends on; non-empty means every verdict is "not_assessable".
    requires_measured: b.requires_measured ?? [],
    not_assessable: (b.requires_measured ?? []).filter(id => UNMEASURED.includes(id)),
  };
}

function ideaFromRow(r, runById) {
  const cs = parse(r.criterion_scores_json, []);
  const run = runById.get(r.run_id);
  return {
    idea_id: r.id, run_id: r.run_id, run_created_at: run?.created_at ?? null,
    title: r.title, one_liner: r.one_liner, target_icp: r.target_icp,
    problem: r.problem_statement, solution: r.solution_concept, monetization: r.monetization_model,
    distribution_wedge: r.distribution_wedge, mvp_scope: r.mvp_scope,
    tags: parse(r.tags_json, []), source_urls: parse(r.source_urls_json, []),
    scores: Object.fromEntries(cs.filter(s => CRITERIA.includes(s.criterion_id)).map(s => [s.criterion_id, Number(s.score)])),
    _criterion_scores: cs, _pain_point_id: r.pain_point_id,
  };
}

async function loadRunsAndIdeas(db) {
  const [runs, ideas] = await Promise.all([
    all(db, "SELECT id, query, sources_json, preset_id, status, llm_provider, signal_count, pain_point_count, idea_count, error, created_at, completed_at FROM runs ORDER BY created_at"),
    all(db, "SELECT * FROM ideas ORDER BY created_at"),
  ]);
  const runById = new Map(runs.map(r => [r.id, r]));
  return { runs, ideas: ideas.filter(i => runById.has(i.run_id)).map(i => ideaFromRow(i, runById)) };
}

const strip = ({ _criterion_scores, _pain_point_id, ...rest }) => rest;

function rank(ideas, board) {
  return ideas.map(i => ({ ...strip(i), ...evaluateBoard(i.scores, board) })).sort((a, b) => b.score - a.score);
}

function verdictCounts(rows) {
  const c = { selected: 0, validate_first: 0, rejected: 0, not_assessable: 0 };
  for (const r of rows) c[r.verdict] += 1;
  return c;
}

function runSeries(runs, ideas, board) {
  return runs.map(run => {
    const rows = rank(ideas.filter(i => i.run_id === run.id), board);
    return {
      run_id: run.id, created_at: run.created_at, query: run.query, status: run.status,
      scoring_mode: run.llm_provider, signals: run.signal_count, ideas: rows.length,
      best: rows.length ? rows[0].score : null,
      avg: rows.length ? round1(rows.reduce((a, r) => a + r.score, 0) / rows.length) : null,
      ...verdictCounts(rows),
    };
  });
}

function pickBoard(boards, id) {
  if (!id) return boards.find(b => b.id === DEFAULT_BOARD) ?? boards[0];
  const b = boards.find(x => x.id === id);
  if (!b) throw new ApiError(404, "board not found");
  return b;
}

const latestRun = runs => runs.length ? runs[runs.length - 1] : null;

function pickRunId(runs, value) {
  if (!value || value === "all") return null;
  if (value === "latest") return latestRun(runs)?.id ?? "none";
  if (!runs.some(r => r.id === value)) throw new ApiError(404, "run not found");
  return value;
}

async function loadEdges(db) {
  return all(db, "SELECT from_type, from_id, to_type, to_id, active, origin, updated_at FROM flow_edges");
}

const edgeId = (ft, fi, tt, ti) => `${ft}:${fi}>${tt}:${ti}`;

// ---------- GET /api/flow ----------

export async function getFlow(db) {
  const [{ runs, ideas }, boards, edgeRows, sources, bySource, setting, inputStats, lastSources] = await Promise.all([
    loadRunsAndIdeas(db),
    loadBoards(db),
    loadEdges(db),
    all(db, "SELECT id, name, description, url, enabled FROM sources ORDER BY created_at, id"),
    all(db, "SELECT source, COUNT(*) AS n, MAX(crawled_at) AS last FROM signals GROUP BY source"),
    all(db, "SELECT value FROM settings WHERE key = 'crawl_query'"),
    all(db, "SELECT input_id, source, COUNT(*) AS n, SUM(CASE WHEN value_num > 0 THEN 1 ELSE 0 END) AS positive, AVG(value_num) AS avg FROM signal_inputs GROUP BY input_id, source"),
    all(db, "SELECT rs.* FROM run_sources rs WHERE rs.run_id = (SELECT id FROM runs ORDER BY created_at DESC LIMIT 1)"),
  ]);
  const last = latestRun(runs);
  const latestIdeas = last ? ideas.filter(i => i.run_id === last.id) : [];
  const statBySource = new Map(bySource.map(r => [r.source, r]));
  const lastBySource = new Map(lastSources.map(r => [r.source_id, r]));
  const edge = (ft, fi, tt, ti) => edgeRows.find(e => e.from_type === ft && e.from_id === fi && e.to_type === tt && e.to_id === ti);
  const inputOn = id => INPUT[id].status === "collected" && !!(edge("dataset", DATASET, "input", id)?.active ?? 1);

  const edges = [];
  const srcOut = sources.map(s => {
    const lr = lastBySource.get(s.id);
    edges.push({ id: edgeId("source", s.id, "dataset", DATASET), kind: "source_dataset", from: { type: "source", id: s.id }, to: { type: "dataset", id: DATASET }, active: !!s.enabled });
    return {
      id: s.id, name: s.name, description: s.description, url: s.url, enabled: !!s.enabled,
      has_crawler: s.id in flowDef.source_provides,
      provides: flowDef.source_provides[s.id] ?? [],
      signals: statBySource.get(s.id)?.n ?? 0,
      last_crawled_at: statBySource.get(s.id)?.last ?? null,
      last_run: lr ? { status: lr.status, signal_count: lr.signal_count, error: lr.error } : null,
    };
  });

  const inputs = flowDef.inputs.map(i => {
    const rows = inputStats.filter(r => r.input_id === i.id);
    const enabled = inputOn(i.id);
    edges.push({ id: edgeId("dataset", DATASET, "input", i.id), kind: "dataset_input", from: { type: "dataset", id: DATASET }, to: { type: "input", id: i.id }, active: enabled });
    return {
      ...i, enabled,
      signals_with_value: rows.reduce((a, r) => a + r.n, 0),
      signals_above_zero: rows.reduce((a, r) => a + (r.positive ?? 0), 0),
      by_source: rows.map(r => ({ source_id: r.source, signals: r.n, average: r.avg == null ? null : round2(r.avg) })),
      feeds: flowDef.hypotheses.filter(h => h.terms.some(t => t.input === i.id) && (edge("input", i.id, "hypothesis", h.id)?.active ?? 0) && enabled).map(h => h.id),
    };
  });

  const hypotheses = flowDef.hypotheses.map(h => {
    const c = CRITERION[h.id];
    const vals = latestIdeas.map(i => i.scores[h.id]).filter(v => v != null);
    const terms = h.terms.map(t => {
      const row = edge("input", t.input, "hypothesis", h.id);
      const connected = !!(row ? row.active : t.default);
      edges.push({ id: edgeId("input", t.input, "hypothesis", h.id), kind: "input_hypothesis", from: { type: "input", id: t.input }, to: { type: "hypothesis", id: h.id }, active: connected && inputOn(t.input), connected, effect: t.effect });
      return { ...t, connected, in_effect: connected && inputOn(t.input) };
    });
    return {
      id: h.id, name: c.name, category: c.category, description: c.description,
      is_killer_risk: c.is_killer_risk, scoring_anchors: c.scoring_anchors,
      formula: h.formula, formula_detail: h.formula_detail, terms,
      inputs: terms.filter(t => t.in_effect).map(t => t.input),
      avg_score: vals.length ? round1(vals.reduce((a, b) => a + b, 0) / vals.length) : null,
    };
  });

  const boardsOut = boards.map(b => {
    const pb = publicBoard(b);
    const rows = rank(latestIdeas, b);
    for (const c of CRITERIA) {
      if (pb.weights_pct[c] > 0) edges.push({ id: edgeId("hypothesis", c, "board", b.id), kind: "hypothesis_board", from: { type: "hypothesis", id: c }, to: { type: "board", id: b.id }, active: true, weight_pct: pb.weights_pct[c], editable: !b.is_builtin });
    }
    return { ...pb, latest: { run_id: last?.id ?? null, ideas: rows.length, ...verdictCounts(rows), top: rows.length ? { idea_id: rows[0].idea_id, title: rows[0].title, score: rows[0].score } : null } };
  });

  const constants = flowDef.constants.map(c => {
    if (c.id === "crawl_query") return { ...c, value: setting[0]?.value ?? null };
    if (c.id === "scoring_mode") return { ...c, value: last ? (last.llm_provider === "heuristic" ? "Heuristic" : `LLM (${last.llm_provider})`) : null };
    if (c.list) return { ...c, value: `${c.list.length} words` };
    return c;
  });

  return {
    constants, sources: srcOut,
    dataset: {
      id: DATASET, label: flowDef.dataset.label,
      signals: bySource.reduce((a, r) => a + r.n, 0),
      active_sources: sources.filter(s => s.enabled).length,
      runs: runs.length,
      last_run: last ? { run_id: last.id, created_at: last.created_at, status: last.status, signals: last.signal_count, scoring_mode: last.llm_provider, error: last.error } : null,
    },
    inputs, hypotheses, boards: boardsOut, edges,
    default_board: DEFAULT_BOARD,
  };
}

// ---------- GET /api/boards, /api/results, /api/ideas/:id, /api/stats, /api/signals ----------

export async function getBoards(db) {
  return { boards: (await loadBoards(db)).map(publicBoard), criteria: CRITERIA, default_board: DEFAULT_BOARD };
}

export async function getResults(db, params) {
  const [{ runs, ideas }, boards] = await Promise.all([loadRunsAndIdeas(db), loadBoards(db)]);
  const board = pickBoard(boards, params.get("board"));
  const runId = pickRunId(runs, params.get("run"));
  const rows = rank(runId ? ideas.filter(i => i.run_id === runId) : ideas, board);
  rows.forEach((r, i) => { r.rank = i + 1; });
  return {
    board: publicBoard(board),
    boards: boards.map(b => ({ id: b.id, name: b.name, is_builtin: !!b.is_builtin })),
    run: runId ?? "all",
    score_by_run: runSeries(runs, ideas, board),
    summary: { ideas: rows.length, ...verdictCounts(rows), top: rows.length ? { idea_id: rows[0].idea_id, title: rows[0].title, score: rows[0].score } : null },
    ideas: rows,
  };
}

export async function getIdea(db, ideaId, params) {
  const [{ runs, ideas }, boards] = await Promise.all([loadRunsAndIdeas(db), loadBoards(db)]);
  const idea = ideas.find(i => i.idea_id === ideaId);
  if (!idea) throw new ApiError(404, "idea not found");
  const run = runs.find(r => r.id === idea.run_id);
  const board = pickBoard(boards, params.get("board") ?? run?.preset_id ?? null);
  const [inputRows, pp, flow] = await Promise.all([
    all(db, "SELECT input_id, value_num, value_text FROM idea_inputs WHERE idea_id = ?", ideaId),
    all(db, "SELECT signal_ids_json FROM pain_points WHERE id = ?", idea._pain_point_id),
    all(db, "SELECT scoring_mode, connections_json FROM run_flow WHERE run_id = ?", idea.run_id),
  ]);
  const signalIds = parse(pp[0]?.signal_ids_json, []).slice(0, 20);
  const evidence = signalIds.length
    ? await all(db, `SELECT id, source, title, url, community, engagement_score, comment_count FROM signals WHERE id IN (${signalIds.map(() => "?").join(",")})`, ...signalIds)
    : [];
  const ev = evaluateBoard(idea.scores, board);
  const rationale = Object.fromEntries(idea._criterion_scores.map(s => [s.criterion_id, s]));
  const connections = parse(flow[0]?.connections_json, null);
  return {
    idea: { ...strip(idea), score: ev.score, verdict: ev.verdict, failed: ev.failed, unscored: ev.unscored, not_assessable: ev.not_assessable },
    board: publicBoard(board),
    breakdown: ev.breakdown.map(b => ({
      ...b, name: CRITERION[b.id].name, formula: HYP[b.id].formula,
      rationale: rationale[b.id]?.rationale ?? "", confidence: rationale[b.id]?.confidence ?? null,
      // Inputs the formula read when this idea was scored; null for runs saved before this was recorded.
      inputs_used: connections ? (connections[b.id] ?? []) : null,
    })),
    scoring_mode: flow[0]?.scoring_mode ?? run?.llm_provider ?? null,
    inputs: inputRows.map(r => ({ id: r.input_id, label: INPUT[r.input_id]?.label ?? r.input_id, unit: INPUT[r.input_id]?.unit ?? "", value: r.value_num, detail: r.value_text })),
    inputs_recorded: inputRows.length > 0,
    evidence: evidence.map(s => ({ signal_id: s.id, source: s.source, title: s.title, url: s.url, community: s.community, upvotes: s.engagement_score, comments: s.comment_count })),
    on_boards: boards.map(b => { const e = evaluateBoard(idea.scores, b); return { id: b.id, name: b.name, score: e.score, verdict: e.verdict }; }),
  };
}

export async function getStats(db, params) {
  const [{ runs, ideas }, boards, sources, bySource, runSources, inputStats] = await Promise.all([
    loadRunsAndIdeas(db),
    loadBoards(db),
    all(db, "SELECT id, name, enabled FROM sources ORDER BY created_at, id"),
    all(db, "SELECT source, COUNT(*) AS n FROM signals GROUP BY source"),
    all(db, "SELECT * FROM run_sources"),
    all(db, "SELECT input_id, COUNT(*) AS n, SUM(CASE WHEN value_num > 0 THEN 1 ELSE 0 END) AS positive, AVG(value_num) AS avg, MIN(value_num) AS min, MAX(value_num) AS max FROM signal_inputs GROUP BY input_id"),
  ]);
  const runId = pickRunId(runs, params.get("run") ?? "latest");
  const scoped = runId ? ideas.filter(i => i.run_id === runId) : ideas;
  const n = new Map(bySource.map(r => [r.source, r.n]));
  const known = new Set(sources.map(s => s.id));
  const stat = new Map(inputStats.map(r => [r.input_id, r]));
  return {
    run: runId ?? "all",
    runs: runs.map(r => ({
      run_id: r.id, created_at: r.created_at, completed_at: r.completed_at, query: r.query, status: r.status, error: r.error,
      scoring_mode: r.llm_provider, signals: r.signal_count, pain_points: r.pain_point_count, ideas: r.idea_count,
      sources: runSources.filter(s => s.run_id === r.id).map(s => ({ source_id: s.source_id, status: s.status, signals: s.signal_count, error: s.error })),
    })),
    score_by_run: Object.fromEntries(boards.map(b => [b.id, runSeries(runs, ideas, b).map(({ run_id, created_at, best, avg, ideas: count }) => ({ run_id, created_at, best, avg, ideas: count }))])),
    signals_by_source: [
      ...sources.map(s => ({ id: s.id, name: s.name, enabled: !!s.enabled, signals: n.get(s.id) ?? 0 })),
      ...bySource.filter(r => !known.has(r.source)).map(r => ({ id: r.source, name: r.source, enabled: false, signals: r.n })),
    ],
    hypothesis_scores: CRITERIA.map(id => {
      const vals = scoped.map(i => i.scores[id]).filter(v => v != null);
      return { id, name: CRITERION[id].name, ideas: vals.length, avg: vals.length ? round1(vals.reduce((a, b) => a + b, 0) / vals.length) : null, min: vals.length ? Math.min(...vals) : null, max: vals.length ? Math.max(...vals) : null };
    }),
    inputs: flowDef.inputs.map(i => {
      const s = stat.get(i.id);
      return { id: i.id, label: i.label, status: i.status, unit: i.unit, signals_with_value: s?.n ?? 0, signals_above_zero: s?.positive ?? 0, avg: s?.avg == null ? null : round2(s.avg), min: s?.min ?? null, max: s?.max ?? null };
    }),
    boards: boards.map(b => ({ id: b.id, name: b.name, is_builtin: !!b.is_builtin })),
    ideas_across_boards: scoped.map(i => ({
      idea_id: i.idea_id, run_id: i.run_id, title: i.title,
      boards: Object.fromEntries(boards.map(b => { const e = evaluateBoard(i.scores, b); return [b.id, { score: e.score, verdict: e.verdict }]; })),
    })),
  };
}

export async function getSignals(db, params) {
  const limit = Math.min(200, Math.max(1, parseInt(params.get("limit") ?? "50", 10) || 50));
  const offset = Math.max(0, parseInt(params.get("offset") ?? "0", 10) || 0);
  const where = [], args = [];
  if (params.get("run")) { where.push("run_id = ?"); args.push(params.get("run")); }
  if (params.get("source")) { where.push("source = ?"); args.push(params.get("source")); }
  if (params.get("input")) {
    if (!INPUT[params.get("input")]) throw new ApiError(400, "unknown input");
    where.push("id IN (SELECT signal_id FROM signal_inputs WHERE input_id = ? AND value_num > 0)"); args.push(params.get("input"));
  }
  const w = where.length ? ` WHERE ${where.join(" AND ")}` : "";
  const [total, rows] = await Promise.all([
    all(db, `SELECT COUNT(*) AS n FROM signals${w}`, ...args),
    all(db, `SELECT id, run_id, source, title, substr(body, 1, 300) AS snippet, url, community, engagement_score, comment_count, published_at, crawled_at, metadata_json FROM signals${w} ORDER BY crawled_at DESC, engagement_score DESC LIMIT ? OFFSET ?`, ...args, limit, offset),
  ]);
  const ids = rows.map(r => r.id);
  const vals = ids.length ? await all(db, `SELECT signal_id, input_id, value_num, value_text FROM signal_inputs WHERE signal_id IN (${ids.map(() => "?").join(",")})`, ...ids) : [];
  const bySignal = new Map();
  for (const v of vals) {
    if (!bySignal.has(v.signal_id)) bySignal.set(v.signal_id, {});
    bySignal.get(v.signal_id)[v.input_id] = { value: v.value_num, detail: v.value_text };
  }
  return {
    total: total[0]?.n ?? 0, limit, offset,
    signals: rows.map(r => ({
      signal_id: r.id, run_id: r.run_id, source: r.source, kind: parse(r.metadata_json, {}).signal_kind ?? "pain",
      title: r.title, snippet: r.snippet, url: r.url, community: r.community,
      upvotes: r.engagement_score, comments: r.comment_count, published_at: r.published_at, crawled_at: r.crawled_at,
      inputs: bySignal.get(r.id) ?? {},
    })),
  };
}

// ---------- writes: connections ----------

const NODE = /^(source|dataset|input|hypothesis|board):([A-Za-z0-9][A-Za-z0-9_-]{0,63})$/;

function parseNode(value, field) {
  const m = NODE.exec(typeof value === "string" ? value : "");
  if (!m) throw new ApiError(400, `${field} must look like "input:pain_words" (source, dataset, input, hypothesis or board)`);
  return { type: m[1], id: m[2] };
}

async function upsertEdge(db, from, to, active, email) {
  await db.prepare(
    "INSERT INTO flow_edges (from_type, from_id, to_type, to_id, active, origin, updated_at, updated_by) VALUES (?, ?, ?, ?, ?, 'user', ?, ?) " +
    "ON CONFLICT(from_type, from_id, to_type, to_id) DO UPDATE SET active = excluded.active, updated_at = excluded.updated_at, updated_by = excluded.updated_by")
    .bind(from.type, from.id, to.type, to.id, active ? 1 : 0, new Date().toISOString(), email ?? "").run();
}

async function customBoard(db, id) {
  if (BUILTIN[id]) throw new ApiError(409, "built-in boards cannot be changed; save a custom copy first (POST /api/boards with copy_of)");
  const rows = await all(db, "SELECT * FROM presets WHERE id = ?", id);
  if (!rows.length) throw new ApiError(404, "board not found");
  return boardFromRow(rows[0]);
}

// Connect (active=true) or disconnect one canvas line. `body` may carry `weight` for hypothesis -> board.
export async function setConnection(db, fromRaw, toRaw, active, email, body = {}) {
  const from = parseNode(fromRaw, "from"), to = parseNode(toRaw, "to");
  const id = edgeId(from.type, from.id, to.type, to.id);
  const pair = `${from.type}>${to.type}`;

  if (pair === "source>dataset") {
    if (to.id !== DATASET) throw new ApiError(404, "dataset not found");
    const r = await db.prepare("UPDATE sources SET enabled = ? WHERE id = ?").bind(active ? 1 : 0, from.id).run();
    if (!r.meta?.changes) throw new ApiError(404, "source not found");
    return { ok: true, id, kind: "source_dataset", active, applies: "next_crawl" };
  }
  if (pair === "dataset>input") {
    const input = INPUT[to.id];
    if (from.id !== DATASET || !input) throw new ApiError(404, "input not found");
    if (active && input.status !== "collected") throw new ApiError(422, `${input.label} is not collected yet, so it cannot be switched on`);
    await upsertEdge(db, from, to, active, email);
    return { ok: true, id, kind: "dataset_input", active, applies: "next_crawl" };
  }
  if (pair === "input>hypothesis") {
    const input = INPUT[from.id], hyp = HYP[to.id];
    if (!input || !hyp) throw new ApiError(404, "input or hypothesis not found");
    if (!hyp.terms.some(t => t.input === from.id)) {
      const ok = hyp.terms.map(t => INPUT[t.input].label).join(", ");
      throw new ApiError(422, `The ${CRITERION[to.id].name} formula has no term for ${input.label}. It can read: ${ok}.`);
    }
    if (active && input.status !== "collected") throw new ApiError(422, `${input.label} is not collected yet`);
    await upsertEdge(db, from, to, active, email);
    return { ok: true, id, kind: "input_hypothesis", active, applies: "next_crawl" };
  }
  if (pair === "hypothesis>board") {
    if (!CRITERIA.includes(from.id)) throw new ApiError(404, "hypothesis not found");
    const board = await customBoard(db, to.id);
    const weights = { ...board.weights };
    if (active) {
      const w = body.weight ?? (weights[from.id] > 0 ? weights[from.id] : 0.1);
      if (typeof w !== "number" || !(w > 0) || w > 100) throw new ApiError(400, "weight must be a number above 0");
      weights[from.id] = w;
    } else {
      weights[from.id] = 0;
      if (!Object.values(weights).some(v => v > 0)) throw new ApiError(422, "a board needs at least one hypothesis");
    }
    await db.prepare("UPDATE presets SET weights_json = ? WHERE id = ?").bind(JSON.stringify(weights), to.id).run();
    return { ok: true, id, kind: "hypothesis_board", active, applies: "now", board: publicBoard({ ...board, weights }) };
  }
  throw new ApiError(400, "connect a source to the dataset, the dataset to an input, an input to a hypothesis, or a hypothesis to a board");
}

// ---------- writes: boards ----------

const BOARD_ID = /^[a-z0-9][a-z0-9_-]{1,39}$/;

function validateBoardFields(body, base) {
  const out = { ...base };
  const text = (k, max, required) => {
    if (!(k in body)) return;
    if (typeof body[k] !== "string" || body[k].length > max || (required && !body[k].trim())) throw new ApiError(400, `${k} must be text of at most ${max} characters`);
    out[k] = body[k].trim();
  };
  text("name", 80, true); text("description", 500, false); text("target_builder", 120, false);
  if ("weights" in body) {
    const w = body.weights;
    if (!w || typeof w !== "object" || Array.isArray(w)) throw new ApiError(400, "weights must be an object of hypothesis id -> number");
    const clean = {};
    for (const [k, v] of Object.entries(w)) {
      if (!CRITERIA.includes(k)) throw new ApiError(400, `unknown hypothesis "${k}"; only the 8 criteria can be weighted`);
      if (typeof v !== "number" || !Number.isFinite(v) || v < 0 || v > 100) throw new ApiError(400, `weight for ${k} must be a number from 0 to 100`);
      clean[k] = v;
    }
    if (!Object.values(clean).some(v => v > 0)) throw new ApiError(400, "at least one weight must be above 0");
    out.weights = Object.fromEntries(CRITERIA.map(c => [c, clean[c] ?? 0]));
  }
  if ("min_criterion_scores" in body) {
    const m = body.min_criterion_scores;
    if (!m || typeof m !== "object" || Array.isArray(m)) throw new ApiError(400, "min_criterion_scores must be an object of hypothesis id -> number");
    const clean = {};
    for (const [k, v] of Object.entries(m)) {
      if (!CRITERIA.includes(k)) throw new ApiError(400, `unknown hypothesis "${k}"`);
      if (typeof v !== "number" || v < 1 || v > 10) throw new ApiError(400, `minimum for ${k} must be from 1 to 10`);
      clean[k] = v;
    }
    out.min_criterion_scores = clean;
  }
  for (const k of ["min_selected_score", "min_validate_score"]) {
    if (!(k in body)) continue;
    if (typeof body[k] !== "number" || body[k] < 0 || body[k] > 100) throw new ApiError(400, `${k} must be from 0 to 100`);
    out[k] = body[k];
  }
  if (out.min_validate_score > out.min_selected_score) throw new ApiError(400, "min_validate_score cannot be above min_selected_score");
  return out;
}

const slug = s => s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 32);

export async function createBoard(db, body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new ApiError(400, "JSON object expected");
  const boards = await loadBoards(db);
  let base = { name: "", description: "", target_builder: "", weights: null, min_criterion_scores: {}, min_selected_score: 70, min_validate_score: 55 };
  if (body.copy_of != null) {
    const src = boards.find(b => b.id === body.copy_of);
    if (!src) throw new ApiError(404, "board to copy not found");
    // A custom copy does not inherit `requires_measured` (the presets table has no column for it).
    base = { ...base, ...src, name: `${src.name} (copy)`, requires_measured: [] };
  }
  const v = validateBoardFields(body, base);
  if (!v.name) throw new ApiError(400, "name is required");
  if (!v.weights) throw new ApiError(400, "weights are required (or pass copy_of)");
  let id = body.id;
  if (id != null) {
    if (typeof id !== "string" || !BOARD_ID.test(id)) throw new ApiError(400, "id must be 2-40 chars: a-z, 0-9, _ or -");
    if (boards.some(b => b.id === id)) throw new ApiError(409, "a board with this id already exists");
  } else {
    const stem = slug(v.name) || "board";
    id = stem.length < 2 ? `${stem}_board` : stem;
    for (let n = 2; boards.some(b => b.id === id); n++) id = `${stem}_${n}`;
  }
  const created = new Date().toISOString();
  await db.prepare(
    "INSERT INTO presets (id, name, description, target_builder, weights_json, min_criterion_scores_json, min_selected_score, min_validate_score, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")
    .bind(id, v.name, v.description, v.target_builder, JSON.stringify(v.weights), JSON.stringify(v.min_criterion_scores), v.min_selected_score, v.min_validate_score, created).run();
  return { ok: true, board: publicBoard({ ...v, id, is_builtin: false }) };
}

export async function updateBoard(db, id, body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new ApiError(400, "JSON object expected");
  const board = await customBoard(db, id);
  const v = validateBoardFields(body, board);
  await db.prepare(
    "UPDATE presets SET name = ?, description = ?, target_builder = ?, weights_json = ?, min_criterion_scores_json = ?, min_selected_score = ?, min_validate_score = ? WHERE id = ?")
    .bind(v.name, v.description, v.target_builder, JSON.stringify(v.weights), JSON.stringify(v.min_criterion_scores), v.min_selected_score, v.min_validate_score, id).run();
  return { ok: true, board: publicBoard({ ...v, id, is_builtin: false }) };
}

export async function deleteBoard(db, id) {
  await customBoard(db, id);
  await db.prepare("DELETE FROM presets WHERE id = ?").bind(id).run();
  return { ok: true };
}
