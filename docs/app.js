"use strict";
// OpenMind "Canvas" UI: Sources -> Raw signals -> Inputs -> Hypotheses -> Boards.
// Everything shown comes from the Worker API (worker/FLOW_API.md) after Google sign-in.
// Crawled and generated text is only ever inserted as text nodes, never as HTML.

/* ---------- small helpers ---------- */
const API_URL = (window.OPENMIND_API_URL || "").replace(/\/$/, "");
const CLIENT_ID = window.OPENMIND_GOOGLE_CLIENT_ID || "";
const $ = (s, r = document) => r.querySelector(s);
const SVG_NS = "http://www.w3.org/2000/svg";

function build(e, props, kids) {
  for (const [k, v] of Object.entries(props || {})) {
    if (k === "class") e.setAttribute("class", v);
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value" && "value" in e) e.value = v;
    else if (v === true) e.setAttribute(k, "");
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(k));
  return e;
}
const h = (tag, props, ...kids) => build(document.createElement(tag), props, kids);
const s = (tag, props, ...kids) => build(document.createElementNS(SVG_NS, tag), props, kids);
const safeUrl = u => (/^https?:\/\//i.test(u || "") ? u : null);
const ext = (url, text) => (safeUrl(url) ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, text || url) : text || url || "");
const r1 = x => Math.round(x * 10) / 10, r2 = x => Math.round(x * 100) / 100;
const fx = (v, d = 1) => (v == null ? "–" : Number(v).toFixed(d));
const num = v => (v == null ? "–" : Number(v).toLocaleString("en"));
const fmtDate = v => (v ? new Date(v).toLocaleDateString("en", { month: "short", day: "numeric" }) : "never");
const fmtDateTime = v => (v ? new Date(v).toLocaleString("en", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "never");

const VERD = { selected: "Selected", validate_first: "Validate first", rejected: "Rejected", not_assessable: "Not assessable" };
const ICON = { selected: "✓", validate_first: "?", rejected: "✕", not_assessable: "–" };
const SHORT = { pain_urgency: "Pain", market_demand: "Demand", willingness_to_pay: "Pay", competition_moat: "Moat", distribution_access: "Reach", build_feasibility: "Build", time_to_revenue: "Speed", retention_potential: "Retain" };
const INPUT_ICON = { post_type: "✎", post_age_years: "⏱", threads: "≡", pain_words: "!", budget_words: "B", upvotes: "▲", comments: "“", community: "@", money_mentioned: "$", revenue: "↗", capital: "◆", reviews: "★" };
const RUN_STATUS = { ok: "OK", partial: "Partly read", empty: "Nothing found", silent: "Went quiet", failed: "Failed" };
const Verdict = v => h("span", { class: "pill " + v }, h("i", { "aria-hidden": "true" }, ICON[v]), " ", VERD[v]);

/* ---------- state ---------- */
const state = {
  auth: "out", email: "", denied: false,
  view: "flow", sel: null, selEdge: null, board: null,
  pos: loadPos(), drafts: {}, copyName: {},
  adding: false, confirm: null, toast: null, undo: null, q: "", run: "latest", verdict: "",
  fUser: "all", fSaved: false, fLiked: false, sFilter: "all", sSort: "recent", confirmUnsave: null, nameEdit: false, editing: {},
};
let flow = null, flowError = null;
let idToken = (localStorage.getItem("om_id_token") || sessionStorage.getItem("om_id_token")) || "";
const canEdit = () => state.auth === "in";

function loadPos() { try { return JSON.parse(localStorage.getItem("om_canvas_pos")) || {}; } catch { return {}; } }
function savePos() { try { localStorage.setItem("om_canvas_pos", JSON.stringify(state.pos)); } catch { /* private mode */ } }
function toast(msg, undo) { state.toast = msg; state.undo = undo || null; render(); clearTimeout(toast.t); toast.t = setTimeout(() => { state.toast = null; state.undo = null; render(); }, undo ? 8000 : 4200); }
/* ---------- routes: every page has its own # address ---------- */
// #/flow[/type/id]  #/sources[/id]  #/inputs[/id]  #/hypotheses  #/boards[/boardId[/idea/ideaId]]  #/saved  #/stats
const ROUTE_OF = { hyps: "hypotheses" }, VIEW_OF = { hypotheses: "hyps" };
function toHash() {
  const e = encodeURIComponent, sel = state.sel, v = state.view;
  if (v === "flow" && sel?.type === "sources") return "#/sources/" + e(sel.id);
  if (v === "flow" && sel?.type === "dataset") return "#/inputs/" + e(sel.id);
  if (v === "boards") return "#/boards" + (state.board ? "/" + e(state.board) : "") + (sel?.type === "idea" ? "/idea/" + e(sel.id) : "");
  return "#/" + (ROUTE_OF[v] || v) + (sel ? "/" + e(sel.type) + "/" + e(sel.id) : "");
}
function applyHash() {
  const seg = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  if (!seg.length) return;
  const [r, a, b, c] = seg;
  state.selEdge = null; state.sel = null;
  if (r === "sources" || r === "inputs") { state.view = "flow"; state.sel = { type: r === "sources" ? "sources" : "dataset", id: a || flow?.dataset.id || "signals" }; }
  else if (r === "boards") { state.view = "boards"; if (a) state.board = a; if (b === "idea" && c) state.sel = { type: "idea", id: c }; }
  else if (["flow", "hypotheses", "saved", "stats"].includes(r)) { state.view = VIEW_OF[r] || r; if (a && b) state.sel = { type: a, id: b }; }
}
function syncHash() {
  const hash = toHash();
  if (hash !== location.hash) history.pushState(null, "", hash);
}
// Click on empty page space closes the idea panel.
addEventListener("click", e => {
  if (state.sel?.type !== "idea" || !e.target.closest(".main") || e.target.closest(".srow, button, a, input, select, label, summary, .toast, dialog, .modal")) return;
  state.sel = null; render();
});
addEventListener("hashchange", () => { applyHash(); render(); });
function select(type, id) { state.selEdge = null; state.confirm = null; state.scrollSel = true; state.sel = { type, id }; render(); }

/* ---------- API ---------- */
async function api(method, path, body) {
  const resp = await fetch(API_URL + path, {
    method,
    headers: { Authorization: "Bearer " + idToken, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(20000),
  });
  const data = await resp.json().catch(() => ({}));
  if (resp.status === 401) { signOut(true); throw new Error("Your sign-in expired. Sign in again."); }
  if (!resp.ok) throw new Error(data.error || "HTTP " + resp.status);
  return data;
}

// Read cache. use(path) returns { status, value, error } and re-renders when the answer arrives.
// After a write, everything is marked stale and refetched while the old value stays on screen.
const cache = new Map();
function use(path) {
  let c = cache.get(path);
  if (!c) { c = { status: "loading" }; cache.set(path, c); }
  if (!c.pending && (c.status === "loading" || c.stale)) {
    c.stale = false;
    c.pending = api("GET", path)
      .then(v => { c.status = "ok"; c.value = v; c.error = null; }, e => { if (c.value === undefined) c.status = "error"; c.error = e.message; })
      .finally(() => { c.pending = null; render(); });
  }
  return c;
}
// Sources order: 1) collecting ones, most signals first; 2) not collecting but with a reason label; 3) not collecting, no reason.
// Same-group ties keep the server order (sort is stable).
function sourceGroup(x) {
  if (x.enabled && x.signals > 0 && x.last_run?.status !== "failed") return 0;
  return inactiveReason(x) ? 1 : 2;
}
function sortSources(list) {
  return [...list].sort((a, b) => sourceGroup(a) - sourceGroup(b) || (sourceGroup(a) === 0 ? (b.signals || 0) - (a.signals || 0) : 0));
}
async function loadFlow() {
  try {
    flow = await api("GET", "/api/flow"); flowError = null;
    flow.sources = sortSources(flow.sources);
    if (!flow.boards.some(b => b.id === state.board)) state.board = flow.default_board;
  } catch (e) { flowError = e.message; }
}
async function reload() { cache.forEach(c => { c.stale = true; }); await loadFlow(); render(); }
// One write: call the API, show what happened, refresh the canvas.
async function write(fn, okMsg, undo) {
  try { const r = await fn(); await reload(); liveSync(); toast(typeof okMsg === "function" ? okMsg(r) : okMsg, undo); return r; }
  catch (e) { await reload(); toast(e.message); return null; }
}

/* ---------- Run crawl: the Worker leaves a request in D1; the Mac picks it up (or GitHub runs it, if configured) ---------- */
const crawl = { info: null, error: "", open: false, query: "", busy: false, timer: null };
const CRAWL_LABEL = { waiting: "Waiting for the Mac…", running: "Crawl running…", finished: "Last crawl finished", failed: "Last crawl failed" };
async function loadCrawl() {
  try { crawl.info = await api("GET", "/api/crawl/status"); crawl.error = ""; }
  catch (e) { crawl.error = e.message; }
  clearTimeout(crawl.timer);
  if (["running", "waiting"].includes(crawl.info?.run?.state) && canEdit()) crawl.timer = setTimeout(loadCrawl, 20000);
  render();
}
async function startCrawl() {
  crawl.busy = true; render();
  try {
    await api("POST", "/api/crawl", crawl.query.trim() ? { query: crawl.query.trim() } : {});
    crawl.open = false; crawl.query = "";
    await loadCrawl();
    toast(crawl.info?.backend === "mac"
      ? (crawl.info.mac_online ? "Crawl requested. Your Mac was told to start." : "Crawl requested, but your Mac did not answer. It starts when the Mac is on and you log in, or at 1:00 AM.")
      : "Crawl started. It usually takes a few minutes; the status updates here.");
    clearTimeout(crawl.timer); crawl.timer = setTimeout(loadCrawl, 8000);
  } catch (e) { toast(e.message); }
  crawl.busy = false; render();
}
function CrawlControl() {
  const run = crawl.info?.run, running = run?.state === "running" || run?.state === "waiting", off = crawl.info && !crawl.info.configured;
  const status = off ? "Run crawl is not set up yet" : crawl.error ? "Status unavailable" : run ? (CRAWL_LABEL[run.state] + (run.state === "waiting" && crawl.info.mac_online === false ? " (Mac offline)" : "") + (!["running", "waiting"].includes(run.state) && run.updated_at ? " · " + fmtDateTime(run.updated_at) : "")) : null;
  return h("span", { class: "crawlc" },
    status ? (run?.url ? h("a", { class: "cstat " + (run.state || ""), href: run.url, target: "_blank", rel: "noopener noreferrer", title: "Open the run on GitHub" }, status) : h("span", { class: "cstat " + (run?.state || "") }, status)) : null,
    h("button", { class: "btn sm", disabled: running || off || crawl.busy, title: off ? "The GitHub token has not been added to the Worker yet" : running ? "A crawl is already requested or running" : "Start a crawl now", onclick: () => { crawl.open = true; render(); } }, run?.state === "waiting" ? "Requested…" : running ? "Running…" : "Run crawl"));
}
function CrawlDialog() {
  if (!crawl.open) return null;
  const close = () => { crawl.open = false; render(); };
  const q = flow.constants.find(c => c.id === "crawl_query")?.value;
  return h("div", { class: "overlay", onclick: e => { if (e.target === e.currentTarget) close(); } },
    h("div", { class: "dlg", role: "dialog", "aria-label": "Run crawl" },
      h("h3", {}, "Run a crawl now"),
      h("p", { class: "sub" }, "Collects new signals from the active sources, scores them and saves a new run. Only one crawl can run at a time. If the crawl runs on your Mac, it starts when the Mac is on and awake."),
      h("label", { class: "dlgl" }, "Search query (optional)",
        h("input", { type: "text", maxlength: 300, value: crawl.query, placeholder: q ? "Default: " + q : "Use the saved default query", oninput: e => { crawl.query = e.target.value; } })),
      h("p", { class: "fine" }, "Leave it empty to use the saved query. A query typed here applies to this run only."),
      h("div", { class: "dlga" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"), h("button", { class: "btn", disabled: crawl.busy, onclick: startCrawl }, crawl.busy ? "Starting…" : "Start crawl"))));
}

/* ---------- scoring (same rule as the Worker; used for unsaved board changes) ---------- */
const criteria = () => flow.hypotheses.map(x => x.id);
function normalized(weights) {
  const pos = {}; let total = 0;
  for (const k of criteria()) { const v = Number(weights[k]) || 0; if (v > 0) { pos[k] = v; total += v; } }
  if (total <= 0) return Object.fromEntries(criteria().map(c => [c, 1 / criteria().length]));
  return Object.fromEntries(Object.entries(pos).map(([k, v]) => [k, v / total]));
}
function evaluate(scores, board) {
  const w = normalized(board.weights); let sum10 = 0; const breakdown = [];
  for (const id of criteria()) {
    const weight = w[id] ?? 0, missing = scores[id] == null, sc = missing ? 5 : scores[id];
    if (weight > 0) sum10 += sc * weight;
    breakdown.push({ id, score: missing ? null : sc, weight_pct: r1(weight * 100), points: r2(sc * 10 * weight) });
  }
  const score = r1(Math.min(100, Math.max(0, sum10 * 10)));
  // A minimum on a hypothesis with no score is unscored, not failed; a board that depends on an
  // unmeasured hypothesis gives no verdict.
  const mins = Object.entries(board.min_criterion_scores || {}).map(([id, min]) => ({ id, actual: scores[id], min: Number(min) }));
  const failed = mins.filter(m => m.actual != null && m.actual < m.min), unscored = mins.filter(m => m.actual == null).map(({ id, min }) => ({ id, min }));
  const not_assessable = board.not_assessable || [];
  let verdict = "rejected";
  if (not_assessable.length) verdict = "not_assessable";
  else if (score >= board.min_selected_score && !failed.length && !unscored.length) verdict = "selected";
  else if (score >= board.min_validate_score && failed.length <= 1) verdict = "validate_first";
  return { score, verdict, failed, unscored, not_assessable, breakdown };
}
const rankWith = (ideas, board) => ideas.map(i => ({ ...i, ...evaluate(i.scores, board) })).sort((a, b) => b.score - a.score).map((r, i) => ({ ...r, rank: i + 1 }));
const tally = rows => ({ selected: rows.filter(x => x.verdict === "selected").length, validate_first: rows.filter(x => x.verdict === "validate_first").length, rejected: rows.filter(x => x.verdict === "rejected").length, not_assessable: rows.filter(x => x.verdict === "not_assessable").length, top: rows[0] || null, ideas: rows.length });
// Verdict pills; a board that cannot be assessed shows one pill instead of three zeros.
const Pills = (c, long) => (c.not_assessable
  ? [h("span", { class: "pill not_assessable" }, `– ${c.not_assessable} not assessable`)]
  : [h("span", { class: "pill selected" }, `✓ ${c.selected}${long ? " selected" : ""}`), h("span", { class: "pill validate_first" }, `? ${c.validate_first}${long ? " validate" : ""}`), h("span", { class: "pill rejected" }, `✕ ${c.rejected}${long ? " rejected" : ""}`)]);
const whyNot = ids => `Not assessable: ${ids.map(k => short(k)).join(", ")} has no data behind it yet, so this board gives no verdict. The score is still shown.`;

/* ---------- boards and unsaved changes ---------- */
const hyp = id => flow.hypotheses.find(x => x.id === id);
const input = id => flow.inputs.find(x => x.id === id);
const source = id => flow.sources.find(x => x.id === id);
const short = id => SHORT[id] || hyp(id)?.name || id;
const savedBoard = id => flow.boards.find(b => b.id === (id || state.board)) || flow.boards[0];
// A board with its unsaved changes applied. Weights in a draft are percentages.
function board(id) {
  const b = savedBoard(id), d = state.drafts[b.id];
  if (!d) return b;
  const w = normalized(d.weights);
  return { ...b, weights: w, weights_pct: Object.fromEntries(criteria().map(c => [c, Math.round((w[c] || 0) * 100)])), min_selected_score: d.min_selected_score, min_validate_score: d.min_validate_score, draft: true };
}
function draftOf(id) {
  const b = savedBoard(id);
  return state.drafts[b.id] || (state.drafts[b.id] = { weights: { ...b.weights_pct }, min_selected_score: b.min_selected_score, min_validate_score: b.min_validate_score });
}
const pct = (b, k) => Math.round(b.weights_pct[k] || 0);
// Ideas of the latest run with their 8 hypothesis scores (the scores do not depend on the board).
function latestIdeas() { const c = use(`/api/results?board=${encodeURIComponent(flow.default_board)}&run=latest`); return c.value ? c.value.ideas : null; }
function counts(b) {
  if (!b.draft) return b.latest;
  const ideas = latestIdeas();
  return ideas ? tally(rankWith(ideas, b)) : null;
}

/* ---------- canvas: nodes and lines ---------- */
const COLS = {
  source: { x: 20, w: 180, step: 124, label: "Sources", cls: "source" },
  dataset: { x: 228, w: 140, label: "Dataset", cls: "data" },
  input: { x: 396, w: 190, step: 108, label: "Inputs", cls: "input" },
  hypothesis: { x: 622, w: 236, step: 156, label: "Hypotheses", cls: "hyp" },
  board: { x: 898, w: 244, step: 168, label: "Boards", cls: "board" },
};
const TOP = 46, PORT = 21;
const TYPE_LABEL = { source: "Source", dataset: "Dataset", input: "Input", hypothesis: "Hypothesis", board: "Board" };
const cls = type => "t-" + (COLS[type]?.cls || type);

function nodes() {
  const n = [];
  const col = (type, list) => list.forEach((o, i) => n.push({ key: type + ":" + o.id, type, id: o.id, x: COLS[type].x, y: TOP + i * COLS[type].step }));
  col("source", flow.sources);
  n.push({ key: "dataset:" + flow.dataset.id, type: "dataset", id: flow.dataset.id, x: COLS.dataset.x, y: TOP + Math.max(0, Math.round((flow.sources.length - 1) * COLS.source.step / 2) - 20) });
  col("input", flow.inputs); col("hypothesis", flow.hypotheses); col("board", flow.boards);
  n.forEach(o => { const p = state.pos[o.key]; if (p) { o.x = p.x; o.y = p.y; } });
  return n;
}
const provides = (sid, f) => (source(sid)?.provides || []).includes(f);
// Lines to draw: all saved ones, but hypothesis -> board only for the board in view (with unsaved weights).
function edges(N) {
  const by = Object.fromEntries(N.map(n => [n.key, n]));
  const E = flow.edges.filter(e => e.kind !== "hypothesis_board").map(e => ({ key: e.id, kind: e.kind, a: e.from.type + ":" + e.from.id, b: e.to.type + ":" + e.to.id, off: !e.active, effect: e.effect }));
  const b = board();
  for (const c of criteria()) if (pct(b, c) > 0) E.push({ key: `hypothesis:${c}>board:${b.id}`, kind: "hypothesis_board", a: "hypothesis:" + c, b: "board:" + b.id, w: pct(b, c) });
  return E.map(e => ({ ...e, A: by[e.a], B: by[e.b] })).filter(e => e.A && e.B);
}
// What lights up when a node is selected. A source only reaches the inputs it provides, and an
// input only reaches back to the sources that provide it.
function related(N, E) {
  if (!state.sel) return null;
  const k = state.sel.type + ":" + state.sel.id;
  if (!N.some(n => n.key === k)) return null;
  const data = "dataset:" + flow.dataset.id, fwd = new Set([k]), back = new Set([k]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const e of E) {
      if (fwd.has(e.a) && !fwd.has(e.b)) {
        if (state.sel.type === "source" && e.a === data && !provides(state.sel.id, e.b.split(":")[1])) continue;
        fwd.add(e.b); grew = true;
      }
      if (back.has(e.b) && !back.has(e.a) && !e.a.startsWith("source:")) { back.add(e.a); grew = true; }
    }
  }
  if (back.has(data)) {
    const ins = state.sel.type === "dataset" ? flow.inputs.map(x => x.id) : [...back].filter(x => x.startsWith("input:")).map(x => x.split(":")[1]);
    for (const e of E) if (e.a.startsWith("source:") && ins.some(f => provides(e.a.split(":")[1], f))) back.add(e.a);
  }
  return new Set([...fwd, ...back]);
}
const ends = e => ({ x1: e.A.x + COLS[e.A.type].w, y1: e.A.y + PORT, x2: e.B.x, y2: e.B.y + PORT });
const curve = (x1, y1, x2, y2, min = 40) => { const dx = Math.max(min, Math.abs(x2 - x1) / 2); return `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`; };
const path = e => { const p = ends(e); return curve(p.x1, p.y1, p.x2, p.y2); };

function drawEdges(svg, N) {
  const E = edges(N), rel = related(N, E), wrap = svg.parentNode;
  svg.replaceChildren();
  for (const e of E) {
    const on = rel && rel.has(e.a) && rel.has(e.b), pick = state.selEdge === e.key;
    svg.append(s("path", { d: path(e), class: `e ${cls(e.A.type)}${e.off ? " off" : ""}${pick ? " pick" : rel ? (on ? " hi" : " dim") : ""}`, style: `stroke-width:${e.w != null ? Math.max(1, e.w / 5) : 1.5}` }));
    if (canEdit()) svg.append(s("path", { d: path(e), class: "hit", onclick: () => { state.selEdge = pick ? null : e.key; state.sel = null; render(); } }, s("title", {}, "Click to select this connection")));
  }
  svg.append(s("path", { id: "temp", class: "e temp", d: "" }));
  wrap?.querySelector(".edel")?.remove();
  const se = E.find(e => e.key === state.selEdge);
  if (se && wrap) {
    const p = ends(se);
    wrap.append(h("button", { class: "edel" + (se.off ? " add" : ""), style: `left:${(p.x1 + p.x2) / 2}px;top:${(p.y1 + p.y2) / 2}px`, onclick: () => setEdge(se, se.off) }, se.off ? "+ Connect" : "✕ Delete connection"));
  }
}

const NEXT = " It takes effect at the next crawl.";
// Connect (on = true) or delete (on = false) one line.
function setEdge(e, on) {
  const [, aid] = e.a.split(":"), [, bid] = e.b.split(":");
  state.selEdge = null;
  if (e.kind === "input_hypothesis" && hyp(bid)?.is_custom) return toast("A custom hypothesis reads the inputs in its own formula. Edit the formula to change them.");
  if (e.kind === "hypothesis_board") return setBoardWeight(bid, aid, on);
  const call = () => (on ? api("POST", "/api/connections", { from: e.a, to: e.b }) : api("DELETE", `/api/connections?from=${encodeURIComponent(e.a)}&to=${encodeURIComponent(e.b)}`));
  const what = e.kind === "source_dataset" ? `${source(aid)?.name || aid} is ${on ? "active" : "not active now"}.`
    : e.kind === "dataset_input" ? `${input(bid)?.label || bid} ${on ? "reconnected." : "disconnected. Hypotheses stop reading it."}`
    : `${input(aid)?.label || aid} ${on ? "now feeds" : "disconnected from"} ${short(bid)}.`;
  write(call, r => what + (r.applies === "next_crawl" ? NEXT : ""));
}
// Board weights are edited as an unsaved change first; "Save" in the board pane stores them.
function setBoardWeight(boardId, criterion, on) {
  const d = draftOf(boardId), b = savedBoard(boardId);
  if (!on && criteria().filter(c => d.weights[c] > 0).length <= 1) return toast("A board needs at least one hypothesis.");
  if (on && d.weights[criterion] > 0) return toast("Already connected.");
  d.weights[criterion] = on ? 10 : 0;
  state.board = boardId; state.sel = { type: "board", id: boardId };
  toast(`${short(criterion)} ${on ? "counts in" : "removed from"} ${b.name}. Other weights rebalanced. ${b.is_builtin ? "Save as a custom copy to keep it." : "Save changes to keep it."}`);
}
function connect(a, key) {
  if (!key || key === a.key) return render();
  const [tt, tid] = key.split(":");
  const ok = { source: "dataset", dataset: "input", input: "hypothesis", hypothesis: "board" }[a.type] === tt;
  if (!ok) return toast("Connect a source to the dataset, the dataset to an input, an input to a hypothesis, or a hypothesis to a board.");
  if (a.type === "hypothesis") return setBoardWeight(tid, a.id, true);
  if (a.type === "input" && hyp(tid)?.is_custom) return toast("A custom hypothesis reads the inputs in its own formula. Edit the formula to change them.");
  const kind = { source: "source_dataset", dataset: "dataset_input", input: "input_hypothesis" }[a.type];
  const cur = flow.edges.find(e => e.id === a.key + ">" + key);
  if (cur?.active) return toast("Already connected.");
  setEdge({ kind, a: a.key, b: key }, true);
}
const setSource = (x, enabled) => write(() => api("PATCH", "/api/sources/" + encodeURIComponent(x.id), { enabled }), `${x.name} is ${enabled ? "active" : "not active"}.${NEXT}`);

// Why a source is not collecting: the stored reason, shown only while the source is off, or on but
// its last crawl failed or it has never collected anything.
function inactiveReason(x) {
  if (!x.inactive_reason) return "";
  return !x.enabled || x.last_run?.status === "failed" || !x.signals ? x.inactive_reason : "";
}
function sourceIssue(x) {
  if (!x.has_crawler) return "no crawler";
  if (x.last_run?.status === "failed") return "failed";
  return "";
}
// Honest one-line state of an input: collected, waiting for the next crawl, or not collected at all.
function inputState(x) {
  if (x.status !== "collected") return { tag: "not collected", line: "no source provides it yet" };
  if (!x.enabled) return { tag: "off", line: "disconnected from the dataset" };
  if (!x.signals_with_value) return { tag: "no values", line: "filled in at the next crawl" };
  return { tag: x.per_idea ? "" : "context only", line: `in ${num(x.signals_above_zero)} of ${num(x.signals_with_value)} signals` };
}
// Backfill bar: the track is the last 6 months (left = oldest, right = today). It fills from the
// right, so 5% means only the most recent days are collected and 100% is the full 6 months.
function backfillBar(x, big) {
  const b = x.backfill;
  // Sources without history but with a countable total fill left to right: collected / estimated total.
  const t = x.estimated_total;
  if (!x.supports_history && t && t.applies) {
    const label = `${num(t.collected)} of about ${num(t.total)} collected`;
    return h("div", { class: "bkf tot" + (t.percent >= 100 ? " done" : "") + (big ? " wide" : ""), title: label + " (estimated total)" },
      h("div", { class: "bkt" }, h("i", { style: `width:${t.percent}%` })),
      h("div", { class: "bkl" }, h("span", {}, label), big ? h("span", {}, t.percent + "%") : null));
  }
  // Sources that cannot go back in history and have no known total: no bar at all.
  if (!x.supports_history || !b || !b.applies) return null;
  const label = b.state === "done" ? "6 months collected" : b.state === "not_started" ? "Backfill not started" : `Backfill ${b.percent}% of 6 months`;
  return h("div", { class: "bkf" + (b.state === "done" ? " done" : "") + (big ? " wide" : ""), title: label + (b.covered_back_to && b.state !== "done" ? ", back to " + fmtDate(b.covered_back_to) : "") },
    h("div", { class: "bkt" }, h("i", { style: `width:${b.percent}%` })),
    h("div", { class: "bkl" }, h("span", {}, big ? "6 months ago" : label), big ? h("span", {}, label) : null, big ? h("span", {}, "today") : null));
}
function nodeBody(n) {
  if (n.type === "source") {
    const x = source(n.id), issue = sourceIssue(x);
    return [h("div", { class: "nt" }, x.name),
      h("div", { class: "nm" },
        h("label", { class: "sw mini-sw", title: x.enabled ? "Active" : "Not active" },
          h("input", { type: "checkbox", checked: x.enabled, disabled: !canEdit(), "aria-label": x.name + " active", onchange: () => setSource(x, !x.enabled) }), h("span", { class: "tr" })),
        x.enabled ? "Active" : "Not active", issue ? " · " + issue : "", h("span", { class: "grow" }), h("b", {}, num(x.signals))),
      inactiveReason(x) ? h("div", { class: "nwhy", title: "Why it is not collecting: " + inactiveReason(x) }, inactiveReason(x)) : null,
      backfillBar(x)];
  }
  if (n.type === "dataset") return [h("div", { class: "nt" }, flow.dataset.label), h("div", { class: "bign" }, num(flow.dataset.signals)), h("div", { class: "nm" }, `posts, ${flow.dataset.active_sources} active sources`)];
  if (n.type === "input") {
    const x = input(n.id), st = inputState(x);
    return [h("div", { class: "nt" }, h("span", { class: "iic" }, INPUT_ICON[x.id] || x.label[0]), x.label, st.tag ? h("em", { class: "prop" }, st.tag) : null), h("div", { class: "nm" }, st.line)];
  }
  if (n.type === "hypothesis") {
    const c = hyp(n.id);
    return [h("div", { class: "nt" }, c.name, c.is_killer_risk ? h("em", { class: "risk" }, "risk") : null, c.is_custom ? h("em", { class: "prop custom" }, "custom") : null), h("div", { class: "nm fx" }, c.formula),
      h("div", { class: "nm" }, h("span", { class: "mini" }, h("i", { style: `width:${(c.avg_score || 0) * 10}%` })), h("b", {}, c.avg_score == null ? "no scores" : "avg " + fx(c.avg_score)))];
  }
  const b = board(n.id), c = counts(b);
  return [h("div", { class: "nt" }, b.name, b.is_builtin ? null : h("em", { class: "prop custom" }, "custom"), b.draft ? h("em", { class: "prop" }, "unsaved") : null),
    h("div", { class: "stack", title: "Weights" }, criteria().map((k, i) => h("i", { style: `width:${pct(b, k)}%;opacity:${1 - i * 0.09}`, title: `${short(k)} ${pct(b, k)}%` }))),
    c ? h("div", { class: "nm vc" }, Pills(c)) : null,
    h("div", { class: "nm" }, c?.top ? ["Top: " + c.top.title + " ", h("b", {}, fx(c.top.score))] : "No ideas scored yet")];
}

function Canvas() {
  const N = nodes(), E = edges(N), rel = related(N, E), edit = canEdit();
  const svg = s("svg", { class: "edges" });
  const height = Math.max(1060, ...N.map(n => n.y + 190));
  const wrap = h("div", { class: "canvas", style: `height:${height}px`, onclick: e => { if ((e.target === wrap || e.target === svg) && (state.sel || state.selEdge)) { state.sel = null; state.selEdge = null; render(); } } });
  wrap.append(svg);
  for (const [t, c] of Object.entries(COLS))
    wrap.append(h("div", { class: "collabel " + cls(t), style: `left:${c.x}px` }, c.label,
      t === "source" && edit ? h("button", { class: "plus", title: "Add source", onclick: () => { state.sel = { type: "sources" }; state.adding = true; render(); } }, "+") : null));
  for (const n of N) {
    const k = n.key, isSel = state.sel && state.sel.type + ":" + state.sel.id === k;
    const open = () => { if (n.type === "board") state.board = n.id; select(n.type, n.id); };
    const el = h("div", {
      "data-key": k, tabindex: 0, role: "button", "aria-label": TYPE_LABEL[n.type] + " " + n.id, style: `left:${n.x}px;top:${n.y}px;width:${COLS[n.type].w}px`,
      class: `node ${cls(n.type)}${isSel ? " sel" : ""}${rel && !rel.has(k) ? " dim" : ""}${n.type === "board" && n.id === state.board ? " active" : ""}${n.type === "source" && !source(n.id).enabled ? " paused" : ""}`,
      onkeydown: e => { if (e.key === "Enter" && e.target === el) open(); },
    }, h("span", { class: "port in" }), h("span", { class: "port out", title: edit ? "Drag to connect" : "" }), h("div", { class: "nh" }, h("span", { class: "nk" }, TYPE_LABEL[n.type])), nodeBody(n));
    // drag from the right port to another node = connect
    const out = $(".port.out", el); let link = false;
    out.addEventListener("pointerdown", e => { if (!edit) return; e.stopPropagation(); e.preventDefault(); link = true; out.setPointerCapture(e.pointerId); wrap.classList.add("linking"); });
    out.addEventListener("pointermove", e => { if (!link) return; const r = wrap.getBoundingClientRect(); $("#temp", svg).setAttribute("d", curve(n.x + COLS[n.type].w, n.y + PORT, e.clientX - r.left, e.clientY - r.top, 30)); });
    out.addEventListener("pointerup", e => { if (!link) return; link = false; wrap.classList.remove("linking"); out.releasePointerCapture(e.pointerId); connect(n, document.elementFromPoint(e.clientX, e.clientY)?.closest(".node")?.dataset.key); });
    // drag the node itself = move it; a click without movement = open its details
    let start = null, moved = false;
    el.addEventListener("pointerdown", e => { if (e.target.closest("button,label,.port")) return; start = { px: e.clientX, py: e.clientY, x: n.x, y: n.y }; moved = false; el.setPointerCapture(e.pointerId); });
    el.addEventListener("pointermove", e => {
      if (!start) return;
      const dx = e.clientX - start.px, dy = e.clientY - start.py;
      if (!moved && Math.abs(dx) + Math.abs(dy) < 5) return;
      moved = true; n.x = Math.max(0, start.x + dx); n.y = Math.max(30, start.y + dy); state.pos[k] = { x: n.x, y: n.y };
      el.style.left = n.x + "px"; el.style.top = n.y + "px"; drawEdges(svg, N);
    });
    el.addEventListener("pointerup", () => { if (start && !moved) open(); else if (moved) savePos(); start = null; });
    wrap.append(el);
  }
  wrap.append(h("p", { class: "hint" }, edit ? "Drag from the dot on a node’s right edge to connect. Click any line, then Delete connection (or press Delete). Dashed means not active." : "View only. Dashed means not active."));
  drawEdges(svg, N);
  requestAnimationFrame(() => packColumns(wrap, N, svg));
  return wrap;
}
// Chips differ in height (backfill bar, long names), so fixed steps can overlap. After layout,
// measure each chip and stack unplaced chips with an even gap; dragged chips are only pushed down if they touch (not saved).
const CHIP_GAP = 18;
function packColumns(wrap, N, svg) {
  if (!wrap.isConnected) return;
  const el = n => wrap.querySelector(`.node[data-key="${CSS.escape(n.key)}"]`);
  let changed = false;
  for (const type of ["source", "input", "hypothesis", "board"]) {
    const col = N.filter(n => n.type === type).sort((a, b) => a.y - b.y);
    for (let i = 1; i < col.length; i++) {
      const prev = col[i - 1], pe = el(prev), ce = el(col[i]);
      if (!pe || !ce) continue;
      const min = prev.y + pe.offsetHeight + CHIP_GAP;
      if (col[i].y < min || !state.pos[col[i].key]) { col[i].y = min; ce.style.top = min + "px"; changed = true; }
    }
  }
  if (!changed) return;
  const bottom = Math.max(...N.map(n => n.y + (el(n)?.offsetHeight || 0))) + 60;
  wrap.style.height = Math.max(parseFloat(wrap.style.height) || 0, bottom) + "px";
  drawEdges(svg, N);
}
function Consts() {
  return h("div", { class: "consts", "aria-label": "Constants" },
    h("button", { class: "btn ghost sm tidy", onclick: () => { state.pos = {}; savePos(); render(); } }, "Tidy layout"), h("span", { class: "cl" }, "Constants"),
    flow.constants.map(c => h("button", { class: "const" + (state.sel?.type === "const" && state.sel.id === c.id ? " on" : ""), onclick: () => select("const", c.id) }, h("span", {}, c.label), h("b", {}, c.value ?? "not set"))),
    h("span", { class: "grow" }), CrawlControl());
}
// Says plainly when the numbers on the canvas are still empty and why.
function FlowNotice() {
  const d = flow.dataset, when = flow.constants.find(c => c.id === "schedule")?.value;
  const next = when ? ` (${when})` : "";
  if (!d.runs) return h("div", { class: "notice" }, "No crawl has run yet. Signals, scores and results appear after the first crawl" + next + ".");
  if (flow.inputs.every(x => !x.signals_with_value)) return h("div", { class: "notice" }, `Input values are not recorded yet for the ${num(d.signals)} saved signals. They are filled in at the next crawl${next}. Scores and results below are real.`);
  return null;
}

/* ---------- right pane ---------- */
const kv = (k, v) => h("div", { class: "kv" }, h("span", {}, k), h("b", {}, v));
function HBars(items, max, dec = 0, suf = "") {
  const m = max || Math.max(1, ...items.map(i => i[1] || 0));
  return h("div", { class: "hbars" }, items.map(([l, v]) => h("div", { class: "hb" }, h("span", { title: l }, l), h("span", { class: "bt" }, h("span", { class: "bf", style: `width:${Math.min(100, (v || 0) / m * 100)}%` })), h("b", {}, v == null ? "–" : v.toFixed(dec) + suf))));
}
const Loading = c => (c.status === "error" ? h("p", { class: "warn" }, "Could not load: " + c.error) : h("p", { class: "sub" }, "Loading…"));
const inputChip = f => { const x = input(f); return h("button", { class: "chipb", onclick: () => select("input", f) }, (INPUT_ICON[f] || "") + " " + (x?.label || f)); };

// Health flags for one source in one run: what it returned, and how many of those posts carry a date / engagement.
// Numbers are measured before any filtering; null = the run predates the flags.
function healthFlags(x) {
  if (!x || x.returned == null) return null;
  const r = x.returned, share = n => (r ? Math.round(100 * n / r) : null), d = share(x.dated), e = share(x.engaged), flags = [];
  if (x.status === "failed") flags.push("Failed");
  else if (r === 0) flags.push("Returned nothing");
  if (r > 0 && d < 50) flags.push("Few dates");
  if (r > 0 && e < 50) flags.push("Little engagement");
  return { returned: r, d, e, flags };
}
const healthCell = (v, bad) => h("td", { class: "num" + (bad ? " hbad" : "") }, v == null ? "–" : v + "%");
const healthPills = f => f.flags.length ? f.flags.map(t => h("span", { class: "hflag" }, t)) : h("span", { class: "hok" }, "Healthy");

function Pane() {
  const sel = state.sel; if (!sel || !flow) return null;
  const edit = canEdit();
  const close = h("button", { class: "x", "aria-label": "Close details", onclick: () => { state.sel = null; render(); } }, "×");
  const head = (kind, title, extra) => h("header", { class: "ph2" }, h("div", {}, h("span", { class: "nk " + cls(sel.type === "sources" ? "source" : sel.type) }, kind), h("h2", {}, title)), extra, close);

  if (sel.type === "source") {
    const x = source(sel.id); if (!x) return null;
    const lr = x.last_run;
    return h("aside", { class: "pane" }, head("Source", x.name), h("p", { class: "sub" }, x.description),
      h("div", { class: "kvs" }, kv("Status", x.enabled ? "Active" : "Not active"), kv("Signals", num(x.signals)), kv("Last crawl", fmtDate(x.last_crawled_at)), kv("Id", x.id)),
      inactiveReason(x) ? h("div", { class: "why" }, h("b", {}, "Why it is not collecting"), h("span", {}, inactiveReason(x))) : null,
      h("div", {}, h("h3", {}, "Backfill"), backfillBar(x, true), h("p", { class: "sub" }, x.supports_history ? "Fills from today back to 6 months ago, one week at a time, overnight." : x.has_crawler ? (x.estimated_total?.applies ? "No history: this source only gives what is there now. The bar shows collected listings out of the estimated total." : "No history: this source only gives what is there now.") : "No crawler exists for this source yet.")),
      (() => { const f = healthFlags(lr); return f ? h("div", {}, h("h3", {}, "Health, last run"),
        h("div", { class: "kvs" }, kv("Posts returned", num(f.returned)), kv("With dates", f.returned ? f.d + "%" : "–"), kv("With engagement", f.returned ? f.e + "%" : "–")),
        h("p", {}, healthPills(f))) : null; })(),
      !x.has_crawler ? h("div", { class: "warn" }, "No crawler exists for this source yet, so it collects nothing. A crawler has to be added in code.") : null,
      lr ? (lr.status === "ok" ? h("p", { class: "sub" }, `Last run: ${num(lr.signal_count)} signals.`) : h("div", { class: "warn" }, `Last run: ${RUN_STATUS[lr.status] || lr.status}${lr.error ? " (" + lr.error + ")" : ""}, ${num(lr.signal_count)} signals.`)) : x.has_crawler ? h("p", { class: "sub" }, "Per-source crawl status is recorded from the next crawl.") : null,
      safeUrl(x.url) ? h("p", { class: "sub wrap" }, ext(x.url)) : null,
      h("h3", {}, "Provides"), x.provides.length ? h("div", {}, x.provides.map(inputChip)) : h("p", { class: "sub" }, "No inputs."),
      edit ? h("div", { class: "pact" },
        h("label", { class: "sw" }, h("input", { type: "checkbox", checked: x.enabled, onchange: () => setSource(x, !x.enabled) }), h("span", { class: "tr" }), h("span", { class: "swl" }, x.enabled ? "Crawling" : "Paused")),
        state.confirm === "source:" + x.id
          ? h("div", { class: "confirm" }, h("p", {}, `Remove ${x.name}? Its ${num(x.signals)} saved signals stay in the database.`),
            h("button", { class: "btn ghost", onclick: () => { state.confirm = null; render(); } }, "Keep source"),
            h("button", { class: "btn danger solid", onclick: () => { state.sel = { type: "sources" }; state.confirm = null; write(() => api("DELETE", "/api/sources/" + encodeURIComponent(x.id)), x.name + " removed."); } }, "Remove source"))
          : h("button", { class: "btn ghost danger", onclick: () => { state.confirm = "source:" + x.id; render(); } }, "Remove")) : h("p", { class: "note" }, "View-only account. Ask an owner to change sources."),
      h("button", { class: "linkb", onclick: () => { state.sel = { type: "sources" }; render(); } }, "See all sources"));
  }
  if (sel.type === "sources") {
    const lr = flow.dataset.last_run, failed = flow.sources.filter(x => x.last_run?.status === "failed").length;
    return h("aside", { class: "pane" }, head("Sources", "All sources", edit ? h("button", { class: "btn sm", onclick: () => { state.adding = !state.adding; render(); } }, state.adding ? "Cancel" : "Add source") : null),
      state.adding && edit ? AddForm() : null,
      h("ul", { class: "plist" }, flow.sources.map(x => h("li", {}, h("button", { class: "prow", onclick: () => select("source", x.id) }, h("span", { class: "dot" + (x.enabled ? " on" : "") }),
        h("span", { class: "grow" }, h("b", {}, x.name), h("small", {}, (x.enabled ? "Active" : "Not active") + (sourceIssue(x) ? " · " + sourceIssue(x) : "") + " · last crawl " + fmtDate(x.last_crawled_at)), inactiveReason(x) ? h("small", { class: "whyl" }, inactiveReason(x)) : null), h("b", {}, num(x.signals)))))),
      h("p", { class: "sub" }, lr ? `Crawl status: last run ${fmtDateTime(lr.created_at)}, ${lr.status}${lr.error ? " (" + lr.error + ")" : ""}. ${flow.dataset.active_sources} sources active${failed ? ", " + failed + " failed" : ""}.` : "Crawl status: no run yet."));
  }
  if (sel.type === "dataset") {
    const d = flow.dataset, sig = use("/api/signals?limit=8");
    return h("aside", { class: "pane" }, head("Dataset", d.label), h("p", { class: "sub" }, "Every crawled post is saved here before anything is scored. Hypotheses only read the inputs taken from these posts."),
      h("div", { class: "kvs" }, kv("Signals", num(d.signals)), kv("Crawl runs", num(d.runs)), kv("Active sources", num(d.active_sources)), kv("Last run", d.last_run ? fmtDate(d.last_run.created_at) + " · " + d.last_run.status : "none")),
      h("h3", {}, "Posts by source"), HBars(flow.sources.map(x => [x.name, x.signals])),
      h("h3", {}, "Information points taken from each post"),
      h("ul", { class: "plist" }, flow.inputs.map(x => h("li", {}, h("button", { class: "prow", onclick: () => select("input", x.id) }, h("span", { class: "iic" }, INPUT_ICON[x.id] || x.label[0]), h("span", { class: "grow" }, h("b", {}, x.label, inputState(x).tag ? ` (${inputState(x).tag})` : ""), h("small", {}, x.description)))))),
      h("h3", {}, "Latest signals"),
      sig.value ? (sig.value.signals.length ? h("ul", { class: "plist sigs" }, sig.value.signals.map(g => h("li", {}, h("div", { class: "prow static" }, h("span", { class: "grow" }, h("b", {}, ext(g.url, g.title || "(no title)")), h("small", {}, `${source(g.source)?.name || g.source} · ${g.kind} · ${fmtDate(g.crawled_at)}`)))))) : h("p", { class: "sub" }, "No signals saved yet.")) : Loading(sig));
  }
  if (sel.type === "input") {
    const x = input(sel.id); if (!x) return null;
    const st = inputState(x), terms = flow.hypotheses.flatMap(c => c.terms.filter(t => t.input === x.id).map(t => ({ c, t })));
    const ex = x.signals_above_zero ? use(`/api/signals?input=${encodeURIComponent(x.id)}&limit=5`) : null;
    return h("aside", { class: "pane" }, head("Input", [h("span", { class: "iic" }, INPUT_ICON[x.id] || x.label[0]), " ", x.label]), h("p", {}, x.description),
      x.status !== "collected" ? h("div", { class: "warn" }, (x.note || "Not collected yet.") + " It does not change scores today.")
        : !x.signals_with_value ? h("div", { class: "warn" }, "No values recorded yet. They are filled in at the next crawl.") : null,
      x.status === "collected" && x.note ? h("p", { class: "note" }, x.note) : null,
      h("div", { class: "kvs" }, kv("Read from", x.read_from || "–"), kv("Unit", x.unit || "–"), kv("Signals with a value", num(x.signals_with_value)), kv("Above zero", num(x.signals_above_zero))),
      x.by_source.length ? [h("h3", {}, "Average per signal, by source"), HBars(x.by_source.map(r => [source(r.source_id)?.name || r.source_id, r.average]), 0, 2)] : null,
      h("h3", {}, "Provided by"),
      x.provided_by.length ? h("ul", { class: "plist" }, x.provided_by.map(id => { const o = source(id); return h("li", {}, o ? h("button", { class: "prow", onclick: () => select("source", id) }, h("span", { class: "dot" + (o.enabled ? " on" : "") }), h("span", { class: "grow" }, h("b", {}, o.name), h("small", {}, o.enabled ? "Active" : "Not active"))) : h("div", { class: "prow static" }, h("span", { class: "dot" }), h("span", { class: "grow" }, h("b", {}, id), h("small", {}, "Not in your sources")))); })) : h("p", { class: "sub" }, "No source provides it."),
      h("h3", {}, terms.length ? `Hypotheses that can read it (${terms.filter(o => o.t.in_effect).length} connected)` : "No hypothesis formula reads it"),
      h("ul", { class: "plist" }, terms.map(({ c, t }) => h("li", {}, h("button", { class: "prow", onclick: () => select("hypothesis", c.id) }, h("span", { class: "dot" + (t.in_effect ? " on" : "") }), h("span", { class: "grow" }, h("b", {}, c.name), h("small", {}, t.effect + (t.in_effect ? "" : t.connected ? " · waiting for the input" : " · not connected"))))))),
      ex ? [h("h3", {}, "Examples"), ex.value ? h("ul", { class: "plist sigs" }, ex.value.signals.map(g => h("li", {}, h("div", { class: "prow static" }, h("span", { class: "grow" }, h("b", {}, ext(g.url, g.title || "(no title)")), h("small", {}, `${fx(g.inputs[x.id]?.value, 0)} ${x.unit || ""}${g.inputs[x.id]?.detail ? ": " + g.inputs[x.id].detail : ""}`)))))) : Loading(ex)] : null,
      terms.length && edit ? h("p", { class: "sub" }, "To connect it, drag from this node’s right dot onto a hypothesis, or click a dashed line and choose Connect. " + st.line + ".") : null);
  }
  if (sel.type === "hypothesis") {
    const c = hyp(sel.id); if (!c) return null;
    const ideas = latestIdeas();
    return h("aside", { class: "pane" }, head("Hypothesis", c.name), h("p", {}, c.description),
      c.is_custom ? h("p", { class: "sub" }, h("em", { class: "prop custom" }, "custom"), " Your own hypothesis. The 8 built-in ones are unchanged and read-only.", edit ? [" ", h("button", { class: "linkb", onclick: () => openHyp(c) }, "Edit formula")] : null) : null,
      h("h3", {}, "Formula"), h("div", { class: "formula" }, h("b", {}, "score = "), c.formula), h("p", { class: "sub" }, c.formula_detail),
      h("h3", {}, "Inputs"),
      h("ul", { class: "plist" }, c.terms.map(t => h("li", {}, h("button", { class: "prow", onclick: () => select("input", t.input) }, h("span", { class: "dot" + (t.in_effect ? " on" : "") }), h("span", { class: "grow" }, h("b", {}, input(t.input)?.label || t.input), h("small", {}, t.effect + (t.in_effect ? "" : t.connected ? " · waiting for the input" : " · not connected"))))))),
      h("h3", {}, "Score per idea, latest run"), ideas ? (ideas.length ? HBars(ideas.map(i => [i.title, i.scores[c.id]]).sort((a, b) => (b[1] || 0) - (a[1] || 0)), 10, 1) : h("p", { class: "sub" }, "No ideas scored yet.")) : h("p", { class: "sub" }, "Loading…"),
      h("h3", {}, "Weight in each board"), HBars(flow.boards.map(b => [b.name, pct(board(b.id), c.id)]), 40, 0, "%"),
      h("details", {}, h("summary", {}, "Scoring guide (1-10)"), h("ul", {}, Object.entries(c.scoring_anchors || {}).map(([k, v]) => h("li", {}, h("b", {}, k + ": "), v)))));
  }
  if (sel.type === "board") return BoardPane(sel.id, head);
  if (sel.type === "const") {
    const c = flow.constants.find(x => x.id === sel.id); if (!c) return null;
    return h("aside", { class: "pane" }, head("Constant", c.label), h("div", { class: "formula" }, c.value ?? "not set"), h("p", {}, c.note), c.list ? h("div", {}, c.list.map(w => h("span", { class: "tag" }, w))) : null, h("p", { class: "sub" }, "Constants are read-only here."));
  }
  if (sel.type === "idea") return IdeaPane(sel.id, head);
  return null;
}

function LiveList(b) {
  const ideas = latestIdeas();
  if (!ideas) return [h("p", { class: "sub" }, "Loading…")];
  if (!ideas.length) return [h("p", { class: "sub" }, "No ideas scored yet.")];
  const rows = rankWith(ideas, b), c = tally(rows);
  return [h("div", { class: "vc" }, Pills(c, true)),
    h("ol", { class: "livel" }, rows.map(r => h("li", {}, h("span", {}, r.title), h("span", { class: "vi " + r.verdict, title: VERD[r.verdict] }, ICON[r.verdict]), h("b", {}, fx(r.score)))))];
}
// Cheap update while a slider moves: numbers, the live ranking and the canvas, without rebuilding the pane.
function live(id) {
  const b = board(id);
  document.querySelectorAll("[data-w]").forEach(e => { e.textContent = pct(b, e.dataset.w) + "%"; });
  $("#live")?.replaceChildren(...LiveList(b));
  const d = $("#dirty"); if (d) d.hidden = false;
  $(".canvas")?.replaceWith(Canvas());
}
function BoardPane(id, head) {
  const saved = savedBoard(id), b = board(id), edit = canEdit(), dirty = !!b.draft;
  if (saved.id !== id) return null;
  const set = fn => { fn(draftOf(id)); live(id); };
  const copyName = () => state.copyName[id] ?? saved.name + " (custom)";
  const save = async () => {
    const d = draftOf(id), body = { weights: d.weights, min_selected_score: d.min_selected_score, min_validate_score: d.min_validate_score };
    try {
      const r = saved.is_builtin ? await api("POST", "/api/boards", { ...body, name: copyName().trim(), copy_of: id }) : await api("PATCH", "/api/boards/" + encodeURIComponent(id), body);
      delete state.drafts[id]; delete state.copyName[id];
      state.board = r.board.id; state.sel = { type: "board", id: r.board.id };
      await reload(); toast(saved.is_builtin ? `Saved as a new board: ${r.board.name}.` : `${r.board.name} saved. Scores are updated everywhere.`);
    } catch (e) { toast(e.message); }
  };
  return h("aside", { class: "pane" }, head("Board", b.name), h("p", { class: "sub" }, b.description),
    h("p", { class: "sub" }, (saved.is_builtin ? "Built-in board, read-only. Changes are saved as a custom copy." : "Custom board.") + (b.target_builder ? " For: " + b.target_builder + "." : "")),
    h("div", { class: "pact" }, h("button", { class: "btn", onclick: () => { state.board = id; state.view = "boards"; state.sel = null; render(); } }, "Open in Boards"),
      h("button", { class: "btn ghost", onclick: () => { delete state.drafts[id]; toast(b.name + " reset to its saved weights."); } }, "Reset weights")),
    h("p", { class: "warn", id: "dirty", hidden: !dirty }, "Unsaved changes. The ranking below is a preview."),
    h("h3", {}, "Hypothesis weights"), h("p", { class: "sub" }, "Drag to rebalance. Weights always add up to 100%."),
    criteria().map(c => h("label", { class: "wrow" }, h("span", {}, short(c)),
      h("input", { type: "range", min: 0, max: Math.max(40, pct(b, c)), value: pct(b, c), disabled: !edit, "aria-label": hyp(c).name + " weight", oninput: e => set(d => { d.weights[c] = +e.target.value; }) }), h("b", { "data-w": c }, pct(b, c) + "%"))),
    h("h3", {}, "Bars to clear"),
    h("div", { class: "thr2" },
      h("label", { class: "fld" }, h("span", {}, "Selected at"), h("input", { type: "number", min: 0, max: 100, value: b.min_selected_score, disabled: !edit, oninput: e => set(d => { d.min_selected_score = +e.target.value; }) })),
      h("label", { class: "fld" }, h("span", {}, "Validate first at"), h("input", { type: "number", min: 0, max: 100, value: b.min_validate_score, disabled: !edit, oninput: e => set(d => { d.min_validate_score = +e.target.value; }) }))),
    h("p", { class: "sub" }, "Minimums: " + (Object.entries(b.min_criterion_scores || {}).map(([k, v]) => short(k) + " " + v).join(", ") || "none")),
    b.not_assessable?.length ? h("p", { class: "warn" }, whyNot(b.not_assessable)) : null,
    h("h3", {}, "Result, latest run"), h("div", { id: "live" }, LiveList(b)),
    edit ? (saved.is_builtin
      ? h("div", { class: "savebox" }, h("label", { class: "fld" }, h("span", {}, "Name of the custom copy"), h("input", { value: copyName(), maxlength: 80, oninput: e => { state.copyName[id] = e.target.value; } })), h("button", { class: "btn", onclick: save }, "Save as custom copy"))
      : h("div", { class: "pact" }, h("button", { class: "btn", onclick: save }, "Save changes"),
        state.confirm === "board:" + id
          ? h("div", { class: "confirm" }, h("p", {}, `Delete the board ${saved.name}? Ideas and scores are not affected.`), h("button", { class: "btn ghost", onclick: () => { state.confirm = null; render(); } }, "Keep board"),
            h("button", { class: "btn danger solid", onclick: () => { delete state.drafts[id]; state.sel = null; state.confirm = null; state.board = flow.default_board; write(() => api("DELETE", "/api/boards/" + encodeURIComponent(id)), saved.name + " deleted."); } }, "Delete board"))
          : h("button", { class: "btn ghost danger", onclick: () => { state.confirm = "board:" + id; render(); } }, "Delete board"))) : h("p", { class: "note" }, "View-only account."));
}

// Top of the description: where the idea came from, and the real app if one is linked.
function linkLines(d, i) {
  const ev = d.evidence?.[0], src = ev ? { url: ev.url, label: ev.title || "Source post", by: source(ev.source)?.name || ev.source } : i.source_urls?.[0] ? { url: i.source_urls[0], label: "Source post" } : null;
  const app = d.linked_apps?.[0];
  if (!src && !app) return null;
  return h("p", { class: "toplinks" },
    src ? h("span", {}, h("b", {}, "Source: "), ext(src.url, src.label), src.by ? h("span", { class: "sub" }, " · " + src.by) : null) : null,
    app ? h("span", {}, h("b", {}, "App: "), ext(app.url, app.name), h("span", { class: "sub" }, app.kind === "existing_app" ? " · existing app" : " · for sale")) : null);
}
function IdeaPane(id, head) {
  use("/api/social");
  const b = board(), c = use(`/api/ideas/${encodeURIComponent(id)}?board=${encodeURIComponent(b.id)}`);
  if (!c.value) return h("aside", { class: "pane wide" }, head("Idea", "Idea"), Loading(c));
  const d = c.value, i = d.idea, sec = (t, x) => (x ? h("div", { class: "dsec" }, h("h3", {}, t), h("p", {}, x)) : null);
  // With unsaved board changes the points are recomputed here; otherwise the server's numbers are shown.
  const ev = b.draft ? evaluate(i.scores, b) : { score: i.score, verdict: i.verdict, failed: i.failed, unscored: i.unscored || [], not_assessable: i.not_assessable || [], breakdown: d.breakdown };
  const meta = Object.fromEntries(d.breakdown.map(x => [x.id, x]));
  const used = d.breakdown.every(x => x.inputs_used == null) ? null : new Set(d.breakdown.flatMap(x => x.inputs_used || []));
  // Average points per hypothesis over the latest run's ideas, on this board's weights (drawn as a line on each bar).
  const all = latestIdeas(), avg = {};
  if (all?.length) for (const o of all) for (const x of evaluate(o.scores, b).breakdown) { const t = avg[x.id] ||= { points: 0, score: 0 }; t.points += x.points / all.length; t.score += (x.score ?? 5) / all.length; }
  return h("aside", { class: "pane wide" }, head("Idea", i.title), i.target_icp ? h("p", { class: "sub" }, h("b", {}, "For: "), i.target_icp) : null, h("p", {}, i.one_liner),
    linkLines(d, i),
    h("div", { class: "scoreline" }, h("b", { class: "bigscore" }, fx(ev.score)), h("span", { class: "sub" }, `of 100 on ${b.name}${b.draft ? " (unsaved weights)" : ""}`), Verdict(ev.verdict)),
    soc() ? h("div", { class: "pact" }, SaveButtons(i.idea_id, i.title)) : null, SocialLists(i.idea_id),
    ev.not_assessable.length ? h("div", { class: "warn" }, whyNot(ev.not_assessable)) : null,
    ev.failed.length ? h("div", { class: "warn" }, "Below the minimum: " + ev.failed.map(f => `${short(f.id)} ${fx(f.actual)} (needs ${f.min})`).join(", ") + ".") : null,
    ev.unscored.length ? h("div", { class: "warn" }, "Minimum not checked, no score yet: " + ev.unscored.map(f => `${short(f.id)} (needs ${f.min})`).join(", ") + ". The idea cannot be selected until it is scored.") : null,
    h("h3", {}, "Where the score comes from"), h("p", { class: "sub" }, `Hypothesis score × weight = points. Scored on ${fmtDate(i.run_created_at)}${d.scoring_mode ? ", " + d.scoring_mode + " mode" : ""}.`),
    h("div", { class: "contrib" }, ev.breakdown.map(x => {
      const bad = ev.failed.some(f => f.id === x.id), m = meta[x.id] || {}, av = avg[x.id];
      const cmp = av ? `Average of ${all.length} ideas: ${fx(av.points)} points (score ${fx(av.score)}). This idea is ${x.points > av.points + .05 ? "above" : x.points < av.points - .05 ? "below" : "at"} average.` : null;
      return h("button", { class: "crow" + (bad ? " fail" : ""), title: [cmp, m.formula && "Formula: " + m.formula, m.rationale].filter(Boolean).join("\n"), onclick: () => { state.view = "flow"; select("hypothesis", x.id); } },
        h("span", {}, short(x.id)), h("span", { class: "cx" }, `${x.score == null ? "5.0*" : fx(x.score)} × ${Math.round(x.weight_pct)}%`), h("span", { class: "btw" }, h("span", { class: "bt" }, h("span", { class: "bf", style: `width:${Math.min(100, x.points / 20 * 100)}%` })),
          av ? h("span", { class: "avgm", style: `left:${Math.min(100, av.points / 20 * 100)}%`, "aria-label": cmp }) : null), h("b", {}, fx(x.points)));
    })),
    all?.length ? h("p", { class: "sub avgkey" }, h("span", { class: "avgm" }), `avg = average of the ${all.length} ideas in the latest run. Hover a row for the numbers.`) : null,
    ev.breakdown.some(x => x.score == null) ? h("p", { class: "sub" }, "* No score was recorded, so it counts as 5.") : null,
    h("details", { class: "why" }, h("summary", {}, "Formula and reasoning per hypothesis"), d.breakdown.map(x => h("div", { class: "dsec" }, h("h3", {}, x.name), h("p", { class: "mono" }, x.formula), x.rationale ? h("p", {}, x.rationale) : null,
      h("p", { class: "sub" }, x.inputs_used == null ? "Inputs used were not recorded for this run." : x.inputs_used.length ? "Inputs used: " + x.inputs_used.map(f => input(f)?.label || f).join(", ") : "No inputs connected when this was scored.")))),
    h("h3", {}, "Input values the formulas saw"),
    d.inputs_recorded ? h("div", { class: "kvs" }, d.inputs.map(x => kv(x.label, fx(x.value, 0) + (x.detail ? " · " + x.detail : ""))))
      : h("p", { class: "note" }, "Not recorded for this run. Input values are saved from the next crawl on."),
    sec("Who it is for", i.target_icp), sec("Problem", i.problem), sec("Solution", i.solution), sec("Money", i.monetization), sec("First customers", i.distribution_wedge), sec("MVP scope", i.mvp_scope),
    i.tags?.length ? h("div", {}, i.tags.map(t => h("span", { class: "tag" }, t))) : null,
    h("h3", {}, (n => `Signals (${n} ${n === 1 ? "post" : "posts"} behind this idea)`)(d.evidence.length || i.source_urls?.length || 0)),
    d.evidence.length ? h("p", { class: "sub" }, "Each signal is one crawled post. Its chips are the input values it carries; dimmed ones are not used by any hypothesis score.") : null,
    d.evidence.length ? h("ul", { class: "ev sigs" }, d.evidence.map(e => h("li", {}, ext(e.url, e.title || e.url), h("span", { class: "sub" }, ` · ${source(e.source)?.name || e.source}${e.upvotes ? " · " + num(e.upvotes) + " upvotes" : ""}${e.comments ? " · " + num(e.comments) + " comments" : ""}${e.published_at ? " · posted " + fmtDate(e.published_at) : ""}`), PostInputs(e, used))))
      : i.source_urls?.length ? h("ul", { class: "ev" }, i.source_urls.map(u => h("li", {}, ext(u)))) : h("p", { class: "sub" }, "No linked posts."),
    h("h3", {}, "Real apps linked to this idea"),
    d.linked_apps?.length ? h("ul", { class: "ev" }, d.linked_apps.map(a => h("li", {}, ext(a.url, a.name),
      h("span", { class: "sub" }, ` · ${a.kind === "existing_app" ? "existing app" : "for sale"} · ${source(a.source)?.name || a.source} · ${a.method === "launch_post" ? "from the launch post" : "shared words"} · ${Math.round(a.confidence * 100)}% sure`),
      h("p", { class: "sub" }, a.reason + (a.matched_terms ? " Shared: " + a.matched_terms + "." : "") + ["asking_price", "revenue", "net_profit"].filter(k => a.details?.[k] != null).map(k => ` ${k.replace("_", " ")}: $${num(a.details[k])}.`).join("")))))
      : h("p", { class: "sub" }, d.linked_apps_checked ? "No real app found for this idea" + (d.listings_considered ? ` (${d.listings_considered} for-sale listings compared).` : ". No for-sale listings were crawled in its run.") : "Not checked yet. Links are made at the next crawl."),
    h("h3", {}, "On every board"),
    h("ul", { class: "livel" }, d.on_boards.map(o => h("li", {}, h("span", {}, o.name), h("span", { class: "vi " + o.verdict, title: VERD[o.verdict] }, ICON[o.verdict]), h("b", {}, fx(o.score))))));
}

// What one linked post contributed: its own value for each input (pain words, upvotes, comments...).
function PostInputs(e, used) {
  const rows = Object.entries(e.inputs || {}).filter(([k]) => input(k));
  if (!rows.length) return null;
  return h("div", { class: "pin" }, rows.map(([k, v]) => h("span", { class: "tag" + (used && !used.has(k) ? " off" : ""), title: (used && !used.has(k) ? "Not used by any hypothesis score on this board. " : "") + (v.detail || "") }, `${input(k).label}: ${fx(v.value, 0)}${v.detail && k !== "threads" ? " (" + v.detail + ")" : ""}`)));
}

function AddForm() {
  const f = {}, small = {};
  const fld = (k, label, ph, hint, extra = {}) => h("label", { class: "fld" }, h("span", {}, label), f[k] = h("input", { placeholder: ph, ...extra }), small[k] = h("small", {}, hint || ""));
  const form = h("form", { class: "addform", novalidate: true },
    fld("name", "Name", "Indie Hackers", "", { maxlength: 80 }), fld("id", "Id", "indie_hackers", "Short and permanent."), fld("url", "Address", "https://…", "Optional"), fld("description", "What it covers", "Founder posts and complaints", "", { maxlength: 500 }),
    h("button", { class: "btn" }, "Add source"));
  form.addEventListener("submit", e => {
    e.preventDefault();
    const v = Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value.trim()])), err = {};
    if (!v.name) err.name = "Give it a name.";
    if (!/^[a-z0-9][a-z0-9_-]{1,39}$/.test(v.id)) err.id = "Use 2-40 characters: a-z, 0-9, _ or -.";
    else if (source(v.id)) err.id = "A source with this id already exists.";
    if (v.url && !/^https?:\/\/\S+$/i.test(v.url)) err.url = "Start with http:// or https://.";
    for (const k of Object.keys(f)) { f[k].parentNode.classList.toggle("bad", !!err[k]); if (err[k]) small[k].textContent = err[k]; }
    if (Object.keys(err).length) return;
    state.adding = false;
    write(() => api("POST", "/api/sources", v), () => (source(v.id)?.has_crawler ? `${v.name} added. It is read at the next crawl.` : `${v.name} added. No crawler exists for this id yet, so it collects nothing until one is written.`));
  });
  return form;
}

/* ---------- pages ---------- */
function Chart(series, note) {
  const pts = (series || []).filter(r => r.best != null);
  const fig = h("figure", { class: "chart" }, h("figcaption", {}, h("b", {}, "Score by crawl run", note ? h("span", { class: "sub" }, " · " + note) : null), h("span", { class: "key" }, h("i", { class: "k1" }), "Best", h("i", { class: "k2" }), "Average")));
  if (!pts.length) { fig.append(h("p", { class: "empty" }, "No scored ideas yet. The chart starts with the first crawl.")); return fig; }
  const W = 640, H = 130, p = 28, vals = pts.flatMap(r => [r.best, r.avg]);
  let lo = Math.max(0, Math.floor((Math.min(...vals) - 5) / 10) * 10), hi = Math.min(100, Math.ceil((Math.max(...vals) + 5) / 10) * 10);
  if (hi - lo < 20) { lo = Math.max(0, lo - 10); hi = Math.min(100, lo + 20); }
  const x = i => (pts.length === 1 ? W / 2 : p + i * (W - 2 * p) / (pts.length - 1)), y = v => H - p - (v - lo) * (H - 2 * p) / (hi - lo);
  const line = k => pts.map((r, i) => (i ? "L" : "M") + x(i) + "," + y(r[k])).join(" ");
  const every = Math.ceil(pts.length / 10);
  fig.append(s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Best and average score per crawl run" },
    [lo, (lo + hi) / 2, hi].map(v => [s("line", { x1: p, x2: W - p, y1: y(v), y2: y(v), class: "grid" }), s("text", { x: 2, y: y(v) + 4, class: "ax" }, String(v))]),
    s("path", { d: line("best"), class: "l1", fill: "none" }), s("path", { d: line("avg"), class: "l2", fill: "none" }),
    pts.map((r, i) => [
      s("circle", { cx: x(i), cy: y(r.best), r: 3.5, class: "d1" }, s("title", {}, `${fmtDateTime(r.created_at)}: best ${fx(r.best)}, average ${fx(r.avg)}, ${r.ideas} ideas`)),
      s("circle", { cx: x(i), cy: y(r.avg), r: 3, class: "d2" }),
      i % every === 0 ? s("text", { x: x(i), y: H - 6, "text-anchor": "middle", class: "ax" }, fmtDate(r.created_at)) : null])));
  return fig;
}
function BoardTabs() {
  return h("div", { class: "btabs", role: "tablist" }, flow.boards.map(b => h("button", { role: "tab", "aria-selected": String(b.id === state.board), class: b.id === state.board ? "on" : "", onclick: () => { state.board = b.id; if (state.sel?.type !== "idea") state.sel = null; render(); } }, b.name, state.drafts[b.id] ? " •" : "")));
}
function resultRows(res) {
  const b = board();
  let rows = b.draft ? rankWith(res.ideas, b) : res.ideas;
  const all = rows, q = state.q.trim().toLowerCase();
  if (state.verdict) rows = rows.filter(r => r.verdict === state.verdict);
  rows = applySocial(rows);
  if (q) rows = rows.filter(r => [r.title, r.one_liner, r.target_icp, (r.tags || []).join(" ")].join(" ").toLowerCase().includes(q));
  return { all, rows };
}
function ResultsTable(res) {
  const { rows } = resultRows(res), C = criteria();
  if (!res.ideas.length) return h("div", { class: "empty", id: "rows" }, h("b", {}, "No ideas yet"), h("p", {}, "Ideas appear here after a crawl finds and scores them."));
  if (!rows.length) return h("div", { class: "empty", id: "rows" }, h("b", {}, "No ideas match"), h("p", {}, "Clear the filters to see all ideas."), h("button", { class: "btn", onclick: () => { state.q = ""; state.verdict = ""; clearSocialFilters(); render(); } }, "Clear filters"));
  const open = id => select("idea", id), on = r => state.sel?.type === "idea" && state.sel.id === r.idea_id;
  const keyOpen = r => e => { if (e.key === "Enter" && e.target === e.currentTarget) open(r.idea_id); };
  // One summary row per idea: score, title and description, the two strongest and the weakest hypothesis, verdict, saved-by and actions. All numbers are in the side panel.
  const chip = (r, k, cls) => h("span", { class: "sch " + (r.failed.some(f => f.id === k) ? "fail" : cls), title: hyp(k)?.name || k }, short(k) + " " + fx(r.scores[k]));
  return h("div", { class: "slist", id: "rows" }, rows.map(r => {
    const ks = C.filter(k => r.scores[k] != null).sort((x, y) => r.scores[y] - r.scores[x]);
    const strong = ks.slice(0, 2), weak = ks.length > 2 ? [ks[ks.length - 1]] : [];
    const low = r.failed.map(f => f.id).filter(k => r.scores[k] != null && !strong.includes(k) && !weak.includes(k));
    return h("article", { class: "srow idea" + (on(r) ? " on" : ""), tabindex: 0, onclick: () => open(r.idea_id), onkeydown: keyOpen(r) },
      h("span", { class: "rk" }, r.rank),
      h("div", { class: "sscore" }, h("b", { class: "score" }, fx(r.score)), h("i", { class: "smeter", "aria-hidden": "true" }, h("i", { style: `width:${Math.max(0, Math.min(100, r.score || 0))}%` }))),
      h("div", { class: "smain" }, h("b", {}, r.title), state.run === "all" ? h("span", { class: "sub" }, " · " + fmtDate(r.run_created_at)) : null, h("div", { class: "subt" }, r.one_liner || r.target_icp || "")),
      h("div", { class: "ssig" },
        strong.length ? h("div", {}, h("span", {}, "Strongest"), strong.map(k => chip(r, k, "up"))) : h("div", {}, h("span", {}, "No scores yet")),
        weak.length || low.length ? h("div", {}, h("span", {}, "Weakest"), [...weak, ...low].map(k => chip(r, k, "dn"))) : null),
      h("div", { class: "sverd" }, Verdict(r.verdict)),
      h("div", { class: "send" }, soc() && socFor(r.idea_id).saved.length ? AvStack(socFor(r.idea_id).saved) : null, RowActions(r.idea_id, r.title)));
  }));
}
function Results() {
  use("/api/social");
  const b = board(), c = use(`/api/results?board=${encodeURIComponent(b.id)}&run=${encodeURIComponent(state.run)}`), res = c.value;
  const top = h("div", { class: "phrow" }, h("div", {}, h("h1", {}, "Boards"), h("p", { class: "sub" }, "Ideas ranked by the board you pick. Click an idea to see where its score comes from.")),
    h("button", { class: "btn ghost", onclick: () => { state.view = "flow"; select("board", b.id); } }, "Rebalance this board"));
  if (!res) return h("div", { class: "page" }, top, BoardTabs(), Loading(c));
  const t = tally(resultRows(res).all), runs = [...res.score_by_run].reverse();
  const sel = (label, value, opts, on) => h("label", { class: "fld" }, h("span", {}, label), h("select", { onchange: e => { on(e.target.value); render(); } }, opts.map(([v, l]) => h("option", { value: v, selected: v === value }, l))));
  return h("div", { class: "page" }, top,
    h("div", { class: "tile wide solo" }, Chart(res.score_by_run, b.draft ? "saved weights" : "")),
    BoardTabs(),
    b.draft ? h("p", { class: "warn" }, "This board has unsaved weight changes. The ranking below previews them. Save them from “Rebalance this board”.") : null,
    h("div", { class: "tiles" },
      h("div", { class: "tile" }, h("small", {}, "Top score"), h("b", {}, t.top ? fx(t.top.score) : "–"), h("span", { class: "sub" }, t.top ? t.top.title : "No ideas yet")),
      h("div", { class: "tile" }, h("small", {}, "Verdicts"), h("div", { class: "dist" }, ["selected", "validate_first", "rejected", "not_assessable"].map(v => (t[v] ? h("i", { class: v, style: `flex:${t[v]}` }, t[v]) : null))), h("span", { class: "sub" }, t.not_assessable ? `${t.not_assessable} not assessable: ${b.not_assessable?.length ? b.not_assessable.map(k => short(k)).join(", ") + " has no data yet" : ""}` : `${t.selected} selected · ${t.validate_first} validate first · ${t.rejected} rejected`))),
    h("div", { class: "filters" },
      h("label", { class: "fld search" }, h("span", {}, "Search"), h("input", { type: "search", placeholder: "Title, customer or tag", value: state.q, oninput: e => { state.q = e.target.value; $("#rows").replaceWith(ResultsTable(res)); } })),
      sel("Crawl run", state.run, [["latest", "Latest run"], ["all", "All runs"], ...runs.map(r => [r.run_id, `${fmtDateTime(r.created_at)} · ${r.ideas} ideas`])], v => { state.run = v; }),
      sel("Verdict", state.verdict, [["", "All"], ...Object.entries(VERD)], v => { state.verdict = v; })),
    SocialFilters(),
    socialFilterOn() ? h("p", { class: "count" }, `Showing ${resultRows(res).rows.length} of ${res.ideas.length} ideas`, h("button", { class: "linkb", onclick: () => { clearSocialFilters(); render(); } }, "Clear user, saved and liked filters")) : null,
    ResultsTable(res));
}
function Stats() {
  const c = use("/api/stats?run=latest"), st = c.value;
  const top = [h("h1", {}, "Statistics"), h("p", { class: "sub" }, "How the crawl and the scoring are doing across runs, sources and boards.")];
  if (!st) return h("div", { class: "page" }, top, Loading(c));
  const b = board(), bname = x => x.name.split(/ \/ | /).slice(0, 2).join(" ");
  return h("div", { class: "page" }, top,
    h("div", { class: "tile wide solo" }, Chart(st.score_by_run[b.id], b.name)), BoardTabs(),
    h("div", { class: "sgrid" },
      h("div", { class: "tile" }, h("h3", {}, "Signals by source"), st.signals_by_source.length ? HBars(st.signals_by_source.map(x => [x.name + (x.enabled ? "" : " (not active)"), x.signals])) : h("p", { class: "sub" }, "No sources.")),
      h("div", { class: "tile" }, h("h3", {}, "Average score by hypothesis, latest run"), HBars(st.hypothesis_scores.map(x => [short(x.id), x.avg]), 10, 1)),
      h("div", { class: "tile wide" }, h("h3", {}, "Inputs collected"), h("table", { class: "rank cmp" },
        h("thead", {}, h("tr", {}, h("th", {}, "Input"), h("th", {}, "Status"), h("th", { class: "num" }, "Signals with a value"), h("th", { class: "num" }, "Above zero"), h("th", { class: "num" }, "Average"), h("th", { class: "num" }, "Max"))),
        h("tbody", {}, st.inputs.map(x => h("tr", { onclick: () => { state.view = "flow"; select("input", x.id); } }, h("td", {}, x.label), h("td", {}, x.status !== "collected" ? "Not collected yet" : x.signals_with_value ? "Collected" : "No values yet (next crawl)"), h("td", { class: "num" }, num(x.signals_with_value)), h("td", { class: "num" }, num(x.signals_above_zero)), h("td", { class: "num" }, fx(x.avg, 2)), h("td", { class: "num" }, x.max == null ? "–" : num(x.max))))))),
      h("div", { class: "tile wide" }, h("h3", {}, "Source health, latest run"), (() => {
        const lastRun = st.runs.length ? st.runs[st.runs.length - 1] : null, rows = lastRun ? lastRun.sources : [];
        if (!rows.length) return h("p", { class: "sub pad" }, "Per-source health is recorded from the next crawl.");
        return h("table", { class: "rank cmp flat" },
          h("thead", {}, h("tr", {}, h("th", {}, "Source"), h("th", {}, "Status"), h("th", { class: "num" }, "Posts returned"), h("th", { class: "num" }, "With dates"), h("th", { class: "num" }, "With engagement"), h("th", {}, "Flags"))),
          h("tbody", {}, rows.map(x => { const f = healthFlags(x); return h("tr", { onclick: () => { state.view = "flow"; select("source", x.source_id); } },
            h("td", {}, source(x.source_id)?.name || x.source_id), h("td", {}, RUN_STATUS[x.status] || x.status),
            h("td", { class: "num" + (f && f.returned === 0 ? " hbad" : "") }, f ? num(f.returned) : "–"),
            f ? healthCell(f.returned ? f.d : null, f.returned && f.d < 50) : h("td", { class: "num" }, "–"),
            f ? healthCell(f.returned ? f.e : null, f.returned && f.e < 50) : h("td", { class: "num" }, "–"),
            h("td", {}, f ? healthPills(f) : h("span", { class: "sub" }, "not recorded"))); })));
      })()),
      h("div", { class: "tile wide" }, h("h3", {}, "Crawl runs"), st.runs.length ? h("table", { class: "rank cmp flat" },
        h("thead", {}, h("tr", {}, h("th", {}, "Run"), h("th", {}, "Status"), h("th", {}, "Scoring"), h("th", { class: "num" }, "Signals"), h("th", { class: "num" }, "Ideas"), h("th", {}, "Source problems"))),
        h("tbody", {}, [...st.runs].reverse().map(r => { const bad = r.sources.filter(x => x.status !== "ok"); return h("tr", {}, h("td", {}, fmtDateTime(r.created_at)), h("td", {}, r.status + (r.error ? " (" + r.error + ")" : "")), h("td", {}, r.scoring_mode || "–"), h("td", { class: "num" }, num(r.signals)), h("td", { class: "num" }, num(r.ideas)),
          h("td", { class: "sub" }, !r.sources.length ? "not recorded for this run" : bad.length ? bad.map(x => `${source(x.source_id)?.name || x.source_id}: ${RUN_STATUS[x.status] || x.status}${x.error ? " (" + x.error + ")" : ""}`).join("; ") : "none")); }))) : h("p", { class: "sub pad" }, "No crawl has run yet.")),
      h("div", { class: "tile wide" }, h("h3", {}, "Same ideas, different boards (latest run)"), st.ideas_across_boards.length ? h("table", { class: "rank cmp" },
        h("thead", {}, h("tr", {}, h("th", {}, "Idea"), st.boards.map(x => h("th", { class: "num", title: x.name }, bname(x))))),
        h("tbody", {}, st.ideas_across_boards.map(i => h("tr", { onclick: () => { state.view = "boards"; select("idea", i.idea_id); } }, h("td", {}, i.title), st.boards.map(x => { const e = i.boards[x.id]; return h("td", { class: "num" }, e ? [h("span", { class: "vi " + e.verdict, title: VERD[e.verdict] }, ICON[e.verdict]), " ", fx(e.score)] : "–"); }))))) : h("p", { class: "sub pad" }, "No ideas yet."))));
}
function Hypotheses() {
  const m = use("/api/methodology").value, look = Object.fromEntries((m?.criteria || []).map(c => [c.id, c.evidence_signals || []]));
  const nCustom = flow.hypotheses.filter(c => c.is_custom).length;
  return h("div", { class: "page" }, h("div", { class: "pagehead" }, h("h1", {}, "Hypotheses"), h("button", { class: "btn sm", onclick: () => openHyp(null) }, "+ New hypothesis")),
    h("p", { class: "sub" }, `The 8 built-in questions every idea is scored on, and ${nCustom} custom one${nCustom === 1 ? "" : "s"} you added: what each reads, its formula, and how much each board counts it. Built-in hypotheses are read-only; custom ones are marked and can be edited here.`),
    m ? h("section", { class: "hsec" }, h("h2", {}, "How an idea gets its score"), h("ol", { class: "steps" }, m.scoring.map(t => h("li", {}, t)))) : null,
    h("section", { class: "hsec crit" }, flow.hypotheses.map(c => h("details", {},
      h("summary", {}, h("span", {}, h("b", {}, c.name), c.is_killer_risk ? [" ", h("em", { class: "risk" }, "risk")] : null, c.is_custom ? [" ", h("em", { class: "prop custom" }, "custom")] : h("span", { class: "sub" }, " · " + c.category)), h("span", { class: "sub" }, c.avg_score == null ? "no scores yet" : "avg " + fx(c.avg_score) + (c.is_custom ? ` (${c.scored_ideas} of ${c.ideas} ideas)` : ""))),
      h("p", {}, c.description), h("div", { class: "formula" }, h("b", {}, "score = "), c.formula), h("p", { class: "sub" }, c.formula_detail),
      h("h4", {}, "Inputs"), h("ul", {}, c.terms.map(t => h("li", {}, h("b", {}, (input(t.input)?.label || t.input) + ": "), t.effect, h("span", { class: "sub" }, t.in_effect ? " (connected)" : t.connected ? " (connected, input not available)" : " (not connected)")))),
      look[c.id]?.length ? [h("h4", {}, "What to look for"), h("ul", {}, look[c.id].map(t => h("li", {}, t)))] : null,
      h("h4", {}, "Scoring guide (1-10)"), h("ul", {}, Object.entries(c.scoring_anchors || {}).map(([k, v]) => h("li", {}, h("b", {}, k + ": "), v))),
      h("button", { class: "linkb", onclick: () => { state.view = "flow"; select("hypothesis", c.id); } }, "Show on the canvas"), c.is_custom ? [" ", h("button", { class: "linkb", onclick: () => openHyp(c) }, "Edit")] : null))),
    h("section", { class: "hsec" }, h("h2", {}, "Weight of each hypothesis per board"),
      h("div", { class: "tile wide" }, h("table", { class: "rank cmp" },
        h("thead", {}, h("tr", {}, h("th", {}, "Board"), criteria().map(k => h("th", { class: "num", title: hyp(k).name }, short(k))), h("th", { class: "num" }, "Selected at"), h("th", { class: "num" }, "Validate at"))),
        h("tbody", {}, flow.boards.map(b => h("tr", { onclick: () => { state.view = "flow"; state.board = b.id; select("board", b.id); } }, h("td", {}, b.name, b.is_builtin ? "" : " (custom)"), criteria().map(k => h("td", { class: "num heat", style: `--v:${Math.min(1, pct(b, k) / 30)}` }, pct(b, k) + "%")), h("td", { class: "num" }, b.min_selected_score), h("td", { class: "num" }, b.min_validate_score))))))));
}

/* ---------- custom hypotheses: editor with a preview before saving ---------- */
// A custom hypothesis is a name plus a safe formula: start + terms, kept between 1 and 10. Each term reads
// named inputs through one of three fixed functions (the Worker checks and runs them; no code is stored).
const hedit = { open: false, id: null, d: null, preview: null, previewErr: "", busy: false, timer: null, seq: 0 };
const FN_LABEL = { linear: "Add per unit", log: "Add on a log scale", tiers: "Add by steps" };
const FN_HELP = {
  linear: "coefficient × (inputs + offset). Example: 1.5 × (threads − 1).",
  log: "coefficient × log10(1 + inputs + offset). Grows fast at first, then flattens. Example: 2 × log10(1 + upvotes + comments).",
  tiers: "The first step whose limit the value is below adds its points; otherwise the “otherwise” points. Example: under 1 year +3, under 3 years +1.5.",
};
const blankTerm = () => ({ fn: "linear", inputs: [], coef: "1", offset: "", input_min: "", cap: "", floor: "", tiers: [{ lt: "", add: "" }], otherwise: "" });
const sv = v => (v == null ? "" : String(v));
function draftFromHyp(c) {
  return {
    name: c.name, description: c.description || "", base: sv(c.spec.base),
    terms: c.spec.terms.map(t => ({ ...blankTerm(), fn: t.fn, inputs: [...t.inputs], coef: sv(t.coef), offset: sv(t.offset), input_min: sv(t.input_min), cap: sv(t.cap), floor: sv(t.floor), tiers: (t.tiers || [{ lt: "", add: "" }]).map(x => ({ lt: sv(x.lt), add: sv(x.add) })), otherwise: sv(t.otherwise) })),
    anchors: c.scoring_anchors || {},
  };
}
function toNum(str, what) {
  const t = String(str ?? "").trim();
  if (t === "") return undefined;
  const v = Number(t);
  if (!Number.isFinite(v)) throw new Error(`${what} must be a number`);
  return v;
}
// Draft (text fields) -> the formula object the API expects; throws a readable error.
function specOf(d) {
  const base = toNum(d.base, "Start");
  if (base === undefined) throw new Error("Give the formula a start value (for example 5).");
  if (!d.terms.length) throw new Error("Add at least one term.");
  const terms = d.terms.map((t, i) => {
    const at = `Term ${i + 1}`;
    if (!t.inputs.length) throw new Error(`${at}: choose at least one input.`);
    const o = { inputs: t.inputs, fn: t.fn };
    for (const [k, label] of [["offset", "offset"], ["input_min", "lowest input"], ["cap", "most points"], ["floor", "fewest points"]]) { const v = toNum(t[k], `${at} ${label}`); if (v !== undefined) o[k] = v; }
    if (t.fn === "tiers") {
      const tiers = t.tiers.filter(x => String(x.lt).trim() !== "" || String(x.add).trim() !== "").map(x => ({ lt: toNum(x.lt, `${at} step limit`), add: toNum(x.add, `${at} step points`) }));
      if (!tiers.length || tiers.some(x => x.lt === undefined || x.add === undefined)) throw new Error(`${at}: every step needs a limit and points.`);
      o.tiers = tiers;
      const ow = toNum(t.otherwise, `${at} otherwise`); if (ow !== undefined) o.otherwise = ow;
    } else {
      const c = toNum(t.coef, `${at} coefficient`); if (c === undefined) throw new Error(`${at}: give a coefficient.`);
      o.coef = c;
    }
    return o;
  });
  return { base, terms };
}
function openHyp(c) {
  hedit.open = true; hedit.id = c?.id || null; hedit.preview = null; hedit.previewErr = ""; hedit.busy = false;
  hedit.d = c ? draftFromHyp(c) : { name: "", description: "", base: "5", terms: [blankTerm()], anchors: {} };
  render(); queuePreview(0);
}
function closeHyp() { hedit.open = false; clearTimeout(hedit.timer); render(); }
function queuePreview(ms = 450) {
  clearTimeout(hedit.timer);
  hedit.timer = setTimeout(async () => {
    const seq = ++hedit.seq;
    let spec;
    try { spec = specOf(hedit.d); } catch (e) { hedit.preview = null; hedit.previewErr = e.message; return paintPreview(); }
    try {
      const r = await api("POST", "/api/hypotheses/preview", { id: hedit.id || undefined, spec });
      if (seq !== hedit.seq) return;
      hedit.preview = r; hedit.previewErr = "";
    } catch (e) { if (seq !== hedit.seq) return; hedit.preview = null; hedit.previewErr = e.message; }
    paintPreview();
  }, ms);
}
const paintPreview = () => $("#hprev")?.replaceChildren(...PreviewBody().filter(Boolean));
function PreviewBody() {
  if (hedit.previewErr) return [h("p", { class: "warn" }, hedit.previewErr)];
  const p = hedit.preview;
  if (!p) return [h("p", { class: "sub" }, "Working out the preview…")];
  if (!p.ideas) return [h("p", { class: "sub" }, "No ideas yet, so nothing to preview. The formula is saved and applies after the first crawl.")];
  const max = Math.max(1, ...Object.values(p.buckets));
  return [
    h("p", {}, h("b", {}, `${p.scored} of ${p.ideas}`), ` ideas in the latest run get a score${p.avg_after == null ? "." : ", average "}`, p.avg_after == null ? null : h("b", {}, fx(p.avg_after)),
      p.avg_before != null && p.avg_after != null ? ` (was ${fx(p.avg_before)})` : null, "."),
    p.note ? h("p", { class: "warn" }, p.note) : p.not_scored ? h("p", { class: "sub" }, `${p.not_scored} idea(s) have no values for these inputs yet (filled in at the next crawl); they stay unscored, never zero.`) : null,
    h("div", { class: "hbars" }, Object.entries(p.buckets).map(([k, v]) => h("div", { class: "hb" }, h("span", {}, "Score " + k), h("span", { class: "bt" }, h("span", { class: "bf", style: `width:${v / max * 100}%` })), h("b", {}, v)))),
    p.samples.length ? h("ul", { class: "plist" }, p.samples.map(x => h("li", {}, h("div", { class: "prow static" }, h("span", { class: "grow" }, h("b", {}, x.title), h("small", {}, Object.entries(x.inputs).map(([k, v]) => `${input(k)?.label || k} ${fx(v, 2)}`).join(" · "))), h("b", {}, x.before != null ? `${fx(x.before)} → ${fx(x.after)}` : fx(x.after)))))) : null,
    p.boards.length ? h("p", { class: "sub" }, "Custom boards using it: " + p.boards.map(b => `${b.name} (${b.verdict_changes} verdict change${b.verdict_changes === 1 ? "" : "s"})`).join("; ") + ".") : null,
    h("p", { class: "sub" }, "The 8 built-in hypotheses and the built-in boards are not affected."),
  ];
}
function TermEditor(t, i) {
  const f = (k, label, ph) => h("label", { class: "dlgl sm" }, label, h("input", { type: "text", inputmode: "decimal", value: t[k], placeholder: ph || "", oninput: e => { t[k] = e.target.value; queuePreview(); } }));
  return h("div", { class: "term" },
    h("div", { class: "termh" }, h("b", {}, `Term ${i + 1}`),
      h("select", { "aria-label": "Function", onchange: e => { t.fn = e.target.value; render(); queuePreview(); } }, Object.entries(FN_LABEL).map(([k, l]) => h("option", { value: k, selected: t.fn === k }, l))),
      h("button", { class: "linkb", onclick: () => { hedit.d.terms.splice(i, 1); render(); queuePreview(); } }, "Remove")),
    h("p", { class: "fine" }, FN_HELP[t.fn]),
    h("div", { class: "chks" }, (flow.custom_inputs || []).map(x => h("label", { class: "chk", title: x.description }, h("input", { type: "checkbox", checked: t.inputs.includes(x.id), onchange: e => { t.inputs = e.target.checked ? [...t.inputs, x.id] : t.inputs.filter(v => v !== x.id); queuePreview(); } }), x.label))),
    t.fn === "tiers"
      ? h("div", {}, t.tiers.map((x, j) => h("div", { class: "tier" }, "If below", h("input", { type: "text", inputmode: "decimal", "aria-label": "Limit", value: x.lt, oninput: e => { x.lt = e.target.value; queuePreview(); } }), "add", h("input", { type: "text", inputmode: "decimal", "aria-label": "Points", value: x.add, oninput: e => { x.add = e.target.value; queuePreview(); } }),
          t.tiers.length > 1 ? h("button", { class: "linkb", onclick: () => { t.tiers.splice(j, 1); render(); queuePreview(); } }, "✕") : null)),
        t.tiers.length < 6 ? h("button", { class: "linkb", onclick: () => { t.tiers.push({ lt: "", add: "" }); render(); } }, "+ Add a step") : null,
        f("otherwise", "Otherwise add", "0"))
      : h("div", { class: "grid2" }, f("coef", "Coefficient", "1.5"), f("offset", "Offset", "e.g. -1")),
    h("details", {}, h("summary", {}, "Limits (optional)"), h("div", { class: "grid2" }, f("input_min", "Lowest input value", "e.g. 0"), f("cap", "Most points this term adds", "e.g. 4"), f("floor", "Fewest points this term adds", "e.g. 0"))));
}
async function saveHyp() {
  let spec;
  try { spec = specOf(hedit.d); } catch (e) { return toast(e.message); }
  const name = hedit.d.name.trim();
  if (!name) return toast("Give the hypothesis a name.");
  hedit.busy = true; render();
  const body = { name, description: hedit.d.description.trim(), spec, ...(Object.keys(hedit.d.anchors || {}).length ? { anchors: hedit.d.anchors } : {}) };
  try {
    const r = hedit.id ? await api("PATCH", "/api/hypotheses/" + encodeURIComponent(hedit.id), body) : await api("POST", "/api/hypotheses", body);
    hedit.open = false; hedit.busy = false;
    await reload(); toast(`${name} saved. Scores update now; the 8 built-in hypotheses are unchanged.`);
    state.view = "hyps"; render();
    return r;
  } catch (e) { hedit.busy = false; render(); toast(e.message); }
}
async function deleteHyp() {
  if (!hedit.id) return;
  if (state.confirmHyp !== hedit.id) { state.confirmHyp = hedit.id; render(); return; }
  state.confirmHyp = null; hedit.busy = true; render();
  try { await api("DELETE", "/api/hypotheses/" + encodeURIComponent(hedit.id)); hedit.open = false; hedit.busy = false; await reload(); toast("Custom hypothesis deleted. Boards that used it keep working without it."); }
  catch (e) { hedit.busy = false; render(); toast(e.message); }
}
function HypDialog() {
  if (!hedit.open) return null;
  const d = hedit.d;
  return h("div", { class: "overlay", onclick: e => { if (e.target === e.currentTarget) closeHyp(); } },
    h("div", { class: "dlg wide", role: "dialog", "aria-label": hedit.id ? "Edit custom hypothesis" : "New custom hypothesis" },
      h("h3", {}, hedit.id ? "Edit custom hypothesis" : "New custom hypothesis"),
      h("p", { class: "sub" }, "A hypothesis is a name and a scoring rule that gives each idea 1 to 10. It sits next to the 8 built-in ones, marked Custom. It never changes them or the built-in boards; use it by weighting it on a custom board."),
      h("label", { class: "dlgl" }, "Name", h("input", { type: "text", maxlength: 60, value: d.name, oninput: e => { d.name = e.target.value; } })),
      h("label", { class: "dlgl" }, "What it asks (optional)", h("input", { type: "text", maxlength: 500, value: d.description, oninput: e => { d.description = e.target.value; } })),
      h("h4", {}, "Scoring rule"),
      h("label", { class: "dlgl sm" }, "Start with", h("input", { type: "text", inputmode: "decimal", value: d.base, oninput: e => { d.base = e.target.value; queuePreview(); } })),
      d.terms.map((t, i) => TermEditor(t, i)),
      d.terms.length < 6 ? h("button", { class: "btn ghost sm", onclick: () => { d.terms.push(blankTerm()); render(); } }, "+ Add a term") : null,
      h("p", { class: "fine" }, "Score = start + all terms, kept between 1 and 10. An idea with no value for any of the inputs is left unscored (never counted as 0)."),
      h("h4", {}, "Preview on the latest run (nothing is saved yet)"),
      h("div", { id: "hprev", class: "hprev" }, PreviewBody()),
      h("div", { class: "dlga" },
        hedit.id ? h("button", { class: "btn ghost danger", disabled: hedit.busy, onclick: deleteHyp }, state.confirmHyp === hedit.id ? "Click again to delete" : "Delete") : null,
        h("span", { class: "grow" }),
        h("button", { class: "btn ghost", onclick: closeHyp }, "Cancel"), h("button", { class: "btn", disabled: hedit.busy, onclick: saveHyp }, hedit.busy ? "Saving…" : "Save"))));
}

/* ---------- Saved ideas and likes ---------- */
// Bookmarks and likes belong to one person each. Removing yours never removes anyone else's, and an
// idea is never deleted from here. People appear as initials and display names, never emails.
const SIC = {
  saved: '<path d="M6.5 3.5h11a1 1 0 0 1 1 1V21l-6.5-4.2L5.5 21V4.5a1 1 0 0 1 1-1z"/>',
  like: '<path d="M12 20.5s-7.5-4.6-7.5-10.3A4.2 4.2 0 0 1 12 7.6a4.2 4.2 0 0 1 7.5 2.6c0 5.7-7.5 10.3-7.5 10.3z"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>',
  edit: '<path d="M4 20h4L19 9a2.1 2.1 0 0 0-4-4L4 16v4zM13.5 6.5l4 4"/>',
};
function icon(name, filled, size = 22) {
  const el = s("svg", { viewBox: "0 0 24 24", width: size, height: size, fill: filled ? "currentColor" : "none", stroke: "currentColor", "stroke-width": 1.7, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" });
  el.innerHTML = SIC[name]; return el;
}
const enc = encodeURIComponent;
const soc = () => cache.get("/api/social")?.value || null;
const meId = () => soc()?.me.id;
const socFor = id => ({ saved: soc()?.ideas[id]?.saved || [], liked: soc()?.ideas[id]?.liked || [] });
const myMark = id => socFor(id).saved.find(x => x.user === meId());
const iLike = id => socFor(id).liked.some(x => x.user === meId());
const personName = u => (u.id === meId() ? "you" : u.name);
const userOf = uid => soc()?.users.find(u => u.id === uid);
const names = list => { const n = list.map(x => userOf(x.user)).filter(Boolean).map(u => (u.id === meId() ? "you" : u.name)); return n.length > 1 ? n.slice(0, -1).join(", ") + " and " + n.at(-1) : n[0] || ""; };
function Av(u, cls = "") {
  const i = soc().users.findIndex(x => x.id === u.id);
  return h("span", { class: "av " + (i % 2 ? "u2 " : "") + cls, title: u.id === meId() ? u.name + " (you)" : u.name }, u.initials);
}
function AvStack(list) {
  const us = list.map(x => userOf(x.user)).filter(Boolean);
  if (!us.length) return h("span", { class: "sub" }, "–");
  return h("span", { class: "avs", role: "img", "aria-label": "Saved by " + names(list) }, us.map(u => Av(u, "sm")));
}
const ago = v => { const d = Math.floor((Date.now() - new Date(v)) / 864e5); return d <= 0 ? "today" : d === 1 ? "yesterday" : d < 14 ? d + " days ago" : fmtDate(v); };

function toggleLike(id) { const on = iLike(id); write(() => api(on ? "DELETE" : "PUT", "/api/likes/" + enc(id)), on ? "Like removed." : "Liked."); }
function saveIdea(id) { write(() => api("PUT", "/api/saved/" + enc(id), {}), "Saved. It is on your Saved page."); }
function putMark(id, body, msg) { return write(() => api("PUT", "/api/saved/" + enc(id), body), msg); }
function askUnsave(id, title) { state.confirmUnsave = { id, title }; render(); }
function doUnsave() {
  const { id, title } = state.confirmUnsave, m = myMark(id), others = socFor(id).saved.filter(x => x.user !== meId());
  state.confirmUnsave = null;
  write(() => api("DELETE", "/api/saved/" + enc(id)),
    others.length ? `Removed your bookmark. ${names(others)} still ${others.length > 1 ? "have" : "has"} it saved.` : "Removed your bookmark.",
    () => write(() => api("PUT", "/api/saved/" + enc(id), { note: m.note, labels: m.labels, links: m.links }), `Restored your bookmark on “${title}”.`));
}
const toggleSave = (id, title) => (myMark(id) ? askUnsave(id, title) : saveIdea(id));
function UnsaveDialog() {
  const c = state.confirmUnsave; if (!c || !soc()) return null;
  const others = socFor(c.id).saved.filter(x => x.user !== meId()), close = () => { state.confirmUnsave = null; render(); };
  return h("div", { class: "overlay", onclick: e => { if (e.target === e.currentTarget) close(); } },
    h("div", { class: "dlg", role: "dialog", "aria-label": "Remove your bookmark" },
      h("h3", {}, `Remove your bookmark on “${c.title}”?`),
      others.length
        ? h("p", {}, `${names(others)} also ${others.length > 1 ? "saved" : "saved"} this idea, so it stays on the Saved page as “Saved by ${names(others)}”. Only your note, labels and links are removed. The idea is never deleted.`)
        : h("p", {}, "Nobody else saved this idea, so it leaves the Saved page. It stays on Boards. Your note, labels and links are removed."),
      h("p", { class: "fine" }, "You can undo this right after."),
      h("div", { class: "dlga" }, h("button", { class: "btn ghost", onclick: close }, "Keep bookmark"), h("button", { class: "btn danger solid", onclick: doUnsave }, "Remove my bookmark"))));
}
function SaveButtons(id, title, cls = "ab") {
  if (!soc()) return null;
  const sm = !!myMark(id), lm = iLike(id), n = socFor(id).liked.length;
  return [
    h("button", { class: cls + " save" + (sm ? " on" : ""), "aria-pressed": String(sm), onclick: () => toggleSave(id, title) }, icon("saved", sm, 16), sm ? "Saved" : "Save"),
    h("button", { class: cls + " like" + (lm ? " on" : ""), "aria-pressed": String(lm), onclick: () => toggleLike(id) }, icon("like", lm, 16), lm ? "Liked" : "Like", n ? " · " + n : ""),
  ];
}
function RowActions(id, title) {
  if (!soc()) return h("span", { class: "acts" });
  const sm = !!myMark(id), lm = iLike(id), n = socFor(id).liked.length, stop = fn => e => { e.stopPropagation(); fn(); };
  return h("span", { class: "acts" },
    h("button", { class: "ib like" + (lm ? " on" : ""), "aria-pressed": String(lm), "aria-label": (lm ? "Remove your like from " : "Like ") + title, title: lm ? "Remove your like" : "Like", onclick: stop(() => toggleLike(id)) }, icon("like", lm, 17), n || ""),
    h("button", { class: "ib save" + (sm ? " on" : ""), "aria-pressed": String(sm), "aria-label": (sm ? "Remove your bookmark from " : "Save ") + title, title: sm ? "Remove your bookmark" : "Save", onclick: stop(() => toggleSave(id, title)) }, icon("saved", sm, 17)));
}
function SocialLists(id) {
  const S = soc(); if (!S) return null;
  const { saved, liked } = socFor(id), row = (label, list) => (list.length ? h("div", {}, h("h3", {}, label), h("ul", { class: "who-list" }, list.map(x => { const u = userOf(x.user); return u ? h("li", {}, Av(u, "sm"), h("span", {}, u.id === S.me.id ? u.name + " (you)" : u.name, h("span", { class: "sub" }, " · " + ago(x.created_at)))) : null; }))) : null);
  return [row("Saved by", saved), row("Liked by", liked)];
}

/* Results filters: by user, saved, liked */
function Pill(label, on, onclick, extra, count) {
  return h("button", { class: "fp" + (on ? " on" : ""), "aria-pressed": String(on), onclick }, on ? h("span", { "aria-hidden": "true" }, "✓") : null, extra, label, count != null ? h("em", {}, count) : null);
}
const socialFilterOn = () => state.fUser !== "all" || state.fSaved || state.fLiked;
function clearSocialFilters() { state.fUser = "all"; state.fSaved = false; state.fLiked = false; }
function applySocial(rows) {
  const S = soc(); if (!S || !socialFilterOn()) return rows;
  const u = state.fUser === "all" ? null : state.fUser === "me" ? S.me.id : state.fUser;
  const by = list => (u ? list.some(x => x.user === u) : list.length > 0);
  return rows.filter(r => {
    const { saved, liked } = socFor(r.idea_id);
    if (state.fSaved && !by(saved)) return false;
    if (state.fLiked && !by(liked)) return false;
    if (u && !state.fSaved && !state.fLiked) return by(saved) || by(liked);
    return true;
  });
}
function SocialFilters() {
  const S = soc(); if (!S) return null;
  const go = f => () => { f(); render(); };
  return h("div", { class: "filters" },
    h("fieldset", { class: "fgrp" }, h("legend", {}, "By user"), h("div", { class: "fpills" },
      Pill("All", state.fUser === "all", go(() => { state.fUser = "all"; })),
      Pill("Me", state.fUser === "me", go(() => { state.fUser = state.fUser === "me" ? "all" : "me"; }), Av(S.me, "sm")),
      S.users.filter(u => u.id !== S.me.id).map(u => Pill(u.name, state.fUser === u.id, go(() => { state.fUser = state.fUser === u.id ? "all" : u.id; }), Av(u, "sm"))))),
    h("fieldset", { class: "fgrp" }, h("legend", {}, "Show only"), h("div", { class: "fpills" },
      Pill("Saved", state.fSaved, go(() => { state.fSaved = !state.fSaved; }), icon("saved", state.fSaved, 12)),
      Pill("Liked", state.fLiked, go(() => { state.fLiked = !state.fLiked; }), icon("like", state.fLiked, 12)))));
}

/* Saved page */
function MarkCols(r, S) {
  const id = r.idea_id, saved = socFor(id).saved, mine = saved.find(x => x.user === S.me.id);
  const ordered = [...(mine ? [mine] : []), ...saved.filter(x => x.user !== S.me.id)];
  const readOnly = x => {
    const me = x.user === S.me.id, who = me ? "Your" : userOf(x.user).name + "’s";
    return h("div", { class: "ucol" }, UHead(x, me),
      x.labels.length ? h("div", {}, h("h4", {}, "Labels"), x.labels.map(t => h("span", { class: "tag" }, t))) : null,
      x.note ? h("div", {}, h("h4", {}, who + " note"), h("blockquote", {}, x.note)) : null,
      x.links.length ? h("div", {}, h("h4", {}, who + " links"), LinkList(x.links)) : null,
      !x.note && !x.labels.length && !x.links.length ? h("p", { class: "none" }, me ? "Nothing added yet. Use the pencil to add a note, labels or links." : "No note, labels or links yet.") : null);
  };
  const UHead = (x, mineHead) => { const u = userOf(x.user); return h("div", { class: "uh" }, Av(u, "lg"), h("div", {}, h("b", {}, u.name + (u.id === S.me.id ? " (you)" : "")), h("small", {}, "Saved " + ago(x.created_at))),
    mineHead ? [h("span", { class: "grow" }), h("button", { class: "ib", "aria-label": "Edit your note, labels and links", title: "Edit", onclick: () => { state.editing[id] = true; render(); } }, icon("edit", false, 16)),
      h("button", { class: "btn sm ghost", onclick: () => askUnsave(id, r.title) }, "Remove my bookmark")] : null); };
  const editable = x => {
    const labelIn = h("input", { type: "text", maxlength: 30, placeholder: "Add a label, e.g. talk to users", "aria-label": "New label" });
    const lt = h("input", { type: "text", maxlength: 80, placeholder: "Link title", "aria-label": "Link title" }), lu = h("input", { type: "url", maxlength: 300, placeholder: "https://…", "aria-label": "Link address" });
    const note = h("textarea", { maxlength: 2000, placeholder: "Why you saved it, what to check next…", "aria-label": "Your note", onblur: e => { if (e.target.value !== x.note) putMark(id, { note: e.target.value }, "Note saved."); } }, x.note);
    note.value = x.note;
    return h("div", { class: "ucol" },
      h("div", { class: "uh" }, Av(S.me, "lg"), h("div", {}, h("b", {}, S.me.name + " (you)"), h("small", {}, "Editing")), h("span", { class: "grow" }),
        h("button", { class: "btn sm", onclick: () => { delete state.editing[id]; render(); } }, "Done")),
      h("div", {}, h("h4", {}, "Labels"), x.labels.map(t => h("span", { class: "tag" }, t, h("button", { "aria-label": "Remove label " + t, onclick: () => putMark(id, { labels: x.labels.filter(y => y !== t) }, "Label removed.") }, "×"))),
        h("form", { class: "inl", onsubmit: e => { e.preventDefault(); const v = labelIn.value.trim(); if (v && !x.labels.includes(v)) putMark(id, { labels: [...x.labels, v] }, "Label added."); } }, labelIn, h("button", { class: "btn sm ghost" }, "Add"))),
      h("div", {}, h("h4", {}, "Your note"), note),
      h("div", {}, h("h4", {}, "Your links"), x.links.length ? LinkList(x.links, i => putMark(id, { links: x.links.filter((_, j) => j !== i) }, "Link removed.")) : null,
        h("form", { class: "inl", onsubmit: e => { e.preventDefault(); const url = lu.value.trim(); if (!safeUrl(url)) return toast("The link must start with http:// or https://."); putMark(id, { links: [...x.links, { title: lt.value.trim(), url }] }, "Link added."); } }, lt, lu, h("button", { class: "btn sm ghost" }, "Add"))));
  };
  const ghost = !mine ? h("div", { class: "ucol ghost" }, h("p", {}, "You have not saved this idea. Your own note, labels and links go here once you do."), h("button", { class: "btn sm", onclick: () => saveIdea(id) }, "Save it too")) : null;
  return h("div", { class: "sc-users" }, ordered.map(x => (x.user === S.me.id && state.editing[id] ? editable(x) : readOnly(x))), ghost);
}
function LinkList(links, onRemove) {
  return h("ul", { class: "links" }, links.map((l, i) => h("li", {}, ext(l.url, l.title || l.url.replace(/^https?:\/\//, "")), l.title ? h("small", {}, (() => { try { return new URL(l.url).hostname; } catch { return ""; } })()) : null,
    onRemove ? h("button", { class: "ib", "aria-label": "Remove link " + (l.title || l.url), onclick: () => onRemove(i) }, "×") : null)));
}
function SavedCard(r, rk, S) {
  const { saved, liked } = socFor(r.idea_id), mine = saved.some(x => x.user === S.me.id);
  const flag = saved.length > 1 ? "Saved by both" : mine ? "Saved by you" : "Saved by " + names(saved);
  const open = () => select("idea", r.idea_id);
  return h("li", { class: "scard" + (state.sel?.type === "idea" && state.sel.id === r.idea_id ? " on" : ""),
    onclick: e => { if (!e.target.closest("button, a, input, textarea, select, label, form, .ucol")) open(); } },
    h("div", { class: "sc-h" },
      h("div", {}, h("div", { class: "sc-flags" }, h("span", { class: "pill " + (mine ? "saved" : "other") }, icon("saved", mine, 12), flag), Verdict(r.verdict)),
        h("h2", {}, h("button", { "aria-label": r.title + ", open all details", onclick: open }, r.title)), r.one_liner ? h("p", { class: "sub" }, r.one_liner) : null),
      h("div", { class: "big" }, h("b", {}, fx(r.score)), h("small", {}, "of 100"), h("small", {}, `Rank ${rk.rank} of ${rk.of}`))),
    h("div", { class: "sc-meta" }, h("span", { class: "const" }, h("span", {}, "Board"), board().name), h("span", { class: "const" }, h("span", {}, "Crawl run"), fmtDate(r.run_created_at)),
      r.target_icp ? h("span", { class: "const" }, h("span", {}, "For"), r.target_icp) : null, (r.tags || []).map(t => h("span", { class: "tag" }, t))),
    h("div", { class: "sc-social" }, h("div", { class: "by" }, AvStack(saved), h("span", {}, "Saved by " + saved.map(x => `${userOf(x.user).id === S.me.id ? "you" : userOf(x.user).name} ${ago(x.created_at)}`).join(" and "))),
      h("span", { class: "grow" }), liked.length ? h("span", { class: "likes" }, "Liked by " + names(liked)) : null,
      SaveButtons(r.idea_id, r.title)),
    MarkCols(r, S));
}
function NameEditor(S) {
  if (!state.nameEdit) return h("p", { class: "namefix" }, "You appear as ", h("b", {}, S.me.name), " (", S.me.initials, "). ", h("button", { class: "linkb", onclick: () => { state.nameEdit = true; render(); } }, "Change name"));
  const inp = h("input", { type: "text", maxlength: 30, value: S.me.name, "aria-label": "Your display name" });
  return h("form", { class: "namefix", onsubmit: e => { e.preventDefault(); const v = inp.value.trim(); state.nameEdit = false; if (v) write(() => api("PUT", "/api/profile", { display_name: v }), "Name updated."); else render(); } },
    "Your display name", inp, h("button", { class: "btn sm" }, "Save"), h("button", { type: "button", class: "btn sm ghost", onclick: () => { state.nameEdit = false; render(); } }, "Cancel"));
}
function SavedPage() {
  const b = board(), c = use(`/api/results?board=${enc(b.id)}&run=all`), sc = use("/api/social"), S = sc.value, res = c.value;
  const top = h("div", {}, h("h1", {}, "Saved ideas"));
  if (!res || !S) return h("div", { class: "page" }, top, Loading(!S ? sc : c));
  const rows = b.draft ? rankWith(res.ideas, b) : res.ideas, perRun = {}, ranks = {};
  rows.forEach(r => { perRun[r.run_id] = (perRun[r.run_id] || 0) + 1; ranks[r.idea_id] = perRun[r.run_id]; });
  const rk = r => ({ rank: ranks[r.idea_id], of: perRun[r.run_id] });
  const all = rows.filter(r => socFor(r.idea_id).saved.length);
  const others = S.users.filter(u => u.id !== S.me.id), isMine = r => socFor(r.idea_id).saved.some(x => x.user === S.me.id);
  const sets = {
    all, me: all.filter(isMine), both: all.filter(r => isMine(r) && socFor(r.idea_id).saved.some(x => x.user !== S.me.id)),
    liked: all.filter(r => socFor(r.idea_id).liked.length),
    ...Object.fromEntries(others.map(u => ["u:" + u.id, all.filter(r => socFor(r.idea_id).saved.some(x => x.user === u.id))])),
  };
  const F = [["all", "All saved"], ["me", "Saved by me"], ...others.map(u => ["u:" + u.id, "Saved by " + u.name]), ...(others.length ? [["both", "Saved by both"]] : []), ["liked", "Liked"]];
  if (!sets[state.sFilter]) state.sFilter = "all";
  const list = [...sets[state.sFilter]].sort((x, y) => state.sSort === "score" ? y.score - x.score
    : Math.max(...socFor(y.idea_id).saved.map(m => +new Date(m.created_at))) - Math.max(...socFor(x.idea_id).saved.map(m => +new Date(m.created_at))));
  const go = f => () => { f(); render(); };
  return h("div", { class: "page" }, top,
    h("p", { class: "sub" }, others.length ? `Ideas you and ${others.map(u => u.name).join(", ")} bookmarked. Each of you keeps your own note, labels and links, and can read the other’s.` : "Ideas you bookmarked. Each person who saves one keeps their own note, labels and links."),
    NameEditor(S),
    h("p", { class: "rule" }, icon("info", false, 16), h("span", {}, h("b", {}, "Bookmarks are personal. "), "Removing yours never removes anyone else’s. An idea stays on this page while at least one person has it saved, and it is never deleted from Boards.")),
    h("div", { class: "sbar" },
      h("fieldset", { class: "fgrp" }, h("legend", {}, "Show"), h("div", { class: "fpills" }, F.map(([k, l]) => Pill(l, state.sFilter === k, go(() => { state.sFilter = k; }), k === "liked" ? icon("like", state.sFilter === k, 12) : null, sets[k].length)))),
      h("fieldset", { class: "fgrp" }, h("legend", {}, "Sort"), h("div", { class: "seg" }, [["recent", "Most recent"], ["score", "Highest score"]].map(([k, l]) => h("button", { class: state.sSort === k ? "on" : "", "aria-pressed": String(state.sSort === k), onclick: go(() => { state.sSort = k; }) }, l))))),
    list.length ? [h("p", { class: "count" }, `${list.length} idea${list.length === 1 ? "" : "s"} · scores from ${b.name}`), h("ul", { class: "scards" }, list.map(r => SavedCard(r, rk(r), S)))]
      : h("div", { class: "empty dashed" }, h("span", { class: "eico" }, icon("saved", false)), h("p", {}, h("b", {}, all.length ? "Nothing matches this filter" : "No saved ideas yet")),
        h("p", {}, all.length ? "Pick another filter above." : "Save an idea from Boards with the bookmark button. It will show up here with who saved it, and you can add a note, labels and links."),
        h("button", { class: "btn", onclick: () => { if (all.length) { state.sFilter = "all"; } else state.view = "boards"; render(); } }, all.length ? "Show all saved" : "Go to Boards")));
}

/* ---------- shell ---------- */
// Static icon paths (no data goes through innerHTML).
const IC = {
  flow: '<circle cx="5" cy="6" r="2.5"/><circle cx="5" cy="18" r="2.5"/><circle cx="19" cy="12" r="2.5"/><path d="M7.5 6C13 6 11 12 16.5 12M7.5 18C13 18 11 12 16.5 12"/>',
  sources: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
  data: '<path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4" cy="6" r="1"/><circle cx="4" cy="12" r="1"/><circle cx="4" cy="18" r="1"/>',
  hyps: '<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z"/>',
  boards: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 10v10"/>',
  stats: '<path d="M4 20V10M10 20V4M16 20v-7M21 20H3"/>',
  saved: SIC.saved,
};
const MENU = [["flow", "Flow", null], ["sources", "Sources", "sources"], ["data", "Inputs", "dataset"], ["hyps", "Hypotheses", null], ["boards", "Boards", null], ["saved", "Saved", null], ["stats", "Stats", null]];
const savedCount = () => { const S = soc(); return S ? Object.values(S.ideas).filter(x => x.saved.length).length : 0; };
function Menu() {
  use("/api/social");
  return h("nav", { class: "menu", "aria-label": "Main" }, h("div", { class: "brand", title: "OpenMind" }, h("span", { class: "mark" }, "◐")),
    MENU.map(([k, l, pane]) => {
      const on = pane ? state.view === "flow" && state.sel?.type === pane : state.view === k && !(k === "flow" && ["sources", "dataset"].includes(state.sel?.type));
      const mi = h("span", { class: "mi" }); mi.innerHTML = `<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${IC[k]}</svg>`;
      return h("button", { class: "mb" + (on ? " on" : ""), "aria-current": on ? "page" : null, onclick: () => { state.selEdge = null; if (pane) { state.view = "flow"; state.sel = { type: pane, id: flow?.dataset.id || "signals" }; } else { state.view = k; state.sel = null; } render(); } }, mi, h("span", { class: "ml" }, l), k === "saved" && savedCount() ? h("span", { class: "cnt", "aria-label": savedCount() + " saved" }, savedCount()) : null);
    }),
    h("div", { class: "grow" }), h("span", { class: "av", title: (state.email || "Signed in") + " · Can edit" }, (state.email || "?")[0].toUpperCase()),
    h("button", { class: "mb", onclick: () => signOut() }, h("span", { class: "ml" }, "Sign out")));
}
function SignIn() {
  const slot = h("div", { class: "gslot" });
  if (state.auth === "checking") slot.append(h("p", { class: "sub" }, "Checking your sign-in…"));
  else if (!CLIENT_ID || !API_URL) slot.append(h("p", { class: "warn" }, "Sign-in is not configured, so no data is shown."));
  else if (window.google?.accounts?.id) google.accounts.id.renderButton(slot, { type: "standard", size: "large", text: "continue_with", shape: "rectangular" });
  else slot.append(h("p", { class: "sub" }, "Loading Google sign-in…"));
  return h("main", { class: "signin" }, h("div", { class: "signin-card" }, h("div", { class: "mark" }, "◐"), h("h1", {}, "OpenMind"),
    h("p", { class: "lede" }, "Turn what people complain about online into ranked business ideas."), slot,
    state.denied ? h("p", { class: "warn" }, "That Google account is not on the allowed list.") : null,
    h("p", { class: "fine" }, "Private workspace. Only approved Google accounts can open it.")));
}

function render() {
  const root = $("#app"), main0 = $(".main"), ms = main0?.scrollTop || 0, ml = main0?.scrollLeft || 0, ps = $(".pane")?.scrollTop || 0;
  if (!canEdit()) { root.replaceChildren(SignIn()); return; }
  if (!flow) {
    root.replaceChildren(h("main", { class: "signin" }, h("div", { class: "signin-card" }, flowError
      ? [h("p", { class: "warn" }, "Could not load data: " + flowError), h("button", { class: "btn", onclick: () => { flowError = null; render(); reload(); } }, "Try again")]
      : h("p", { class: "sub" }, "Loading the flow…"))));
    return;
  }
  syncHash();
  const pane = Pane();
  const main = h("main", { class: "main" }, state.view === "flow" ? [Consts(), FlowNotice(), Canvas()] : state.view === "boards" ? Results() : state.view === "saved" ? SavedPage() : state.view === "stats" ? Stats() : Hypotheses());
  root.replaceChildren(h("div", { class: "app" + (pane ? " haspane" : "") }, Menu(), main, pane));
  if (state.lastView === state.view) { main.scrollTop = ms; main.scrollLeft = ml; }
  state.lastView = state.view;
  if (pane) pane.scrollTop = state.lastSel === JSON.stringify(state.sel) ? ps : 0;
  state.lastSel = JSON.stringify(state.sel);
  if (state.scrollSel) $(".node.sel")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  state.scrollSel = false;
  const dlg = CrawlDialog(); if (dlg) root.append(dlg);
  const hdlg = HypDialog(); if (hdlg) root.append(hdlg);
  const udlg = UnsaveDialog(); if (udlg) root.append(udlg);
  if (state.toast) root.append(h("div", { class: "toast", role: "status" }, state.toast, state.undo ? h("button", { class: "tundo", onclick: () => { const u = state.undo; state.toast = null; state.undo = null; u(); } }, "Undo") : null));
}
addEventListener("keydown", e => {
  if (e.key === "Escape" && state.sel?.type === "idea" && !state.confirmUnsave) { state.sel = null; render(); return; }
  if (e.key === "Escape" && state.confirmUnsave) { state.confirmUnsave = null; render(); return; }
  if (!state.selEdge || /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return;
  if (e.key === "Escape") { state.selEdge = null; render(); }
  if (e.key === "Delete" || e.key === "Backspace") {
    e.preventDefault();
    const se = edges(nodes()).find(x => x.key === state.selEdge);
    if (se && !se.off) setEdge(se, false);
  }
});

/* ---------- Live saves and likes: poll a tiny fingerprint while the tab is visible ---------- */
// Every 15 s the site asks /api/social/version. Only when it changed (the other person saved,
// unsaved, liked or renamed) is /api/social fetched again, and the page redraws in place.
// Nothing is polled in a hidden tab; coming back to the tab checks at once. A redraw is held back
// while you are typing in a field, so a note you are writing is never lost.
// If nobody touches the page for 5 minutes (opened and left), polling pauses; the next click, key,
// scroll or touch resumes it with an immediate check.
const IDLE_MS = 5 * 60 * 1000;
const poll = { version: null, timer: null, busy: false, held: false, last: Date.now(), paused: false };
const typing = () => /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "");
async function liveCheck() {
  clearTimeout(poll.timer);
  if (state.auth === "in" && Date.now() - poll.last > IDLE_MS) { poll.paused = true; return; }
  if (poll.busy || state.auth !== "in" || document.hidden) return liveSchedule();
  poll.busy = true;
  try {
    const { version } = await api("GET", "/api/social/version");
    if (poll.version === null) poll.version = version;
    else if (version !== poll.version) {
      if (typing()) poll.held = true;   // try again at the next check
      else { poll.version = version; poll.held = false; const c = cache.get("/api/social"); if (c) { c.stale = true; render(); } }
    }
  } catch { /* offline or signed out: try again later */ }
  poll.busy = false; liveSchedule();
}
function liveSchedule() { clearTimeout(poll.timer); if (state.auth === "in") poll.timer = setTimeout(liveCheck, 15000); }
// My own writes already refetch, so remember the new fingerprint instead of redrawing twice.
function liveSync() { poll.version = null; liveCheck(); }
document.addEventListener("visibilitychange", () => { if (!document.hidden && state.auth === "in") liveCheck(); });
for (const ev of ["pointerdown", "pointermove", "keydown", "scroll", "touchstart"]) document.addEventListener(ev, () => {
  poll.last = Date.now();
  if (poll.paused && state.auth === "in") { poll.paused = false; liveCheck(); }
}, { passive: true, capture: true });

/* ---------- Google sign-in: nothing is shown until an allowed account signs in ---------- */
function signOut(expired) {
  clearTimeout(crawl.timer); clearTimeout(poll.timer); poll.version = null; crawl.info = null; crawl.open = false;
  idToken = ""; state.auth = "out"; state.email = ""; flow = null; cache.clear(); state.drafts = {};
  localStorage.removeItem("om_id_token");
  if (window.google?.accounts?.id) { if (expired === true) google.accounts.id.prompt(); else google.accounts.id.disableAutoSelect(); }
  render();
}
async function refreshAuth() {
  if (!idToken) { state.auth = "out"; return render(); }
  state.auth = "checking"; render();
  let ok = false;
  try {
    const resp = await fetch(API_URL + "/api/me", { headers: { Authorization: "Bearer " + idToken } });
    const me = resp.ok ? await resp.json() : {};
    ok = me.can_edit === true; state.email = me.email || "";
  } catch { /* offline: stay signed out */ }
  if (!ok) { idToken = ""; localStorage.removeItem("om_id_token"); state.auth = "out"; return render(); }
  state.auth = "in"; state.denied = false; render();
  await loadFlow(); render();
  loadCrawl(); liveCheck();
}
function initAuth() {
  if (!CLIENT_ID || !API_URL) return render();
  const tag = document.createElement("script");
  tag.src = "https://accounts.google.com/gsi/client"; tag.async = true;
  tag.onload = () => {
    google.accounts.id.initialize({
      client_id: CLIENT_ID, auto_select: true, cancel_on_tap_outside: false,
      callback: async resp => {
        idToken = resp.credential; localStorage.setItem("om_id_token", idToken);
        await refreshAuth();
        if (!canEdit()) { state.denied = true; render(); }
      },
    });
    if (!canEdit()) { render(); google.accounts.id.prompt(); } // silent re-sign-in when Google remembers this account
  };
  document.head.append(tag);
  refreshAuth();
}
applyHash();
initAuth();
