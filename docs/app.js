"use strict";
// Loads ideas live from the Cloudflare Worker API (worker/), falling back to
// data/ideas.csv (written by `openmind export-csv`), and renders them.
// All CSV content is crawled/LLM text, so it is only ever inserted via textContent.

function parseCSV(text) {
  const rows = []; let row = [], field = "", inQ = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (inQ) {
      if (c === '"') { if (text[i + 1] === '"') { field += '"'; i++; } else inQ = false; }
      else field += c;
    } else if (c === '"') inQ = true;
    else if (c === ",") { row.push(field); field = ""; }
    else if (c === "\n") { row.push(field); rows.push(row); row = []; field = ""; }
    else if (c !== "\r") field += c;
  }
  if (field !== "" || row.length) { row.push(field); rows.push(row); }
  if (!rows.length) return [];
  const [head, ...body] = rows;
  return body.filter(r => r.length === head.length)
    .map(r => Object.fromEntries(head.map((h, i) => [h, r[i]])));
}

const $ = id => document.getElementById(id);
function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  kids.forEach(k => e.append(k));
  return e;
}
const safeUrl = u => /^https?:\/\//i.test(u) ? u : null;
const fmtDate = iso => iso.slice(0, 16).replace("T", " ");

let ideas = [], runs = [];

function buildRuns() {
  const byRun = new Map();
  for (const r of ideas) {
    if (!byRun.has(r.run_id)) byRun.set(r.run_id, { id: r.run_id, at: r.run_created_at, query: r.query, scores: [] });
    byRun.get(r.run_id).scores.push(parseFloat(r.score));
  }
  runs = [...byRun.values()].sort((a, b) => a.at.localeCompare(b.at));
}

function drawChart() {
  const box = $("chart"); box.textContent = "";
  if (!runs.length) return;
  const W = 900, H = 260, P = 40, ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const x = i => P + (runs.length === 1 ? (W - 2 * P) / 2 : i * (W - 2 * P) / (runs.length - 1));
  const y = v => H - P - (v / 100) * (H - 2 * P);
  const add = (tag, attrs, text) => {
    const n = document.createElementNS(ns, tag);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    if (text) n.textContent = text;
    svg.append(n); return n;
  };
  [0, 25, 50, 75, 100].forEach(v => {
    add("line", { x1: P, x2: W - P, y1: y(v), y2: y(v), stroke: "currentColor", "stroke-opacity": .15 });
    add("text", { x: 6, y: y(v) + 4, "font-size": 11, fill: "currentColor", "fill-opacity": .6 }, String(v));
  });
  const series = [["Best", r => Math.max(...r.scores), "#2457d6"], ["Average", r => r.scores.reduce((a, b) => a + b, 0) / r.scores.length, "#d6812f"]];
  series.forEach(([name, f, color], s) => {
    add("polyline", { points: runs.map((r, i) => `${x(i)},${y(f(r))}`).join(" "), fill: "none", stroke: color, "stroke-width": 2 });
    runs.forEach((r, i) => add("circle", { cx: x(i), cy: y(f(r)), r: 4, fill: color }))
      ;
    add("text", { x: W - P - 80, y: 16 + s * 14, "font-size": 12, fill: color }, name);
  });
  runs.forEach((r, i) => {
    if (runs.length <= 12 || i % Math.ceil(runs.length / 12) === 0)
      add("text", { x: x(i), y: H - 14, "font-size": 10, "text-anchor": "middle", fill: "currentColor", "fill-opacity": .6 }, r.at.slice(5, 10));
  });
  box.append(svg);
}

function fillRunSelect() {
  const sel = $("run"); sel.textContent = "";
  sel.append(el("option", { value: "", textContent: "Latest run" }), el("option", { value: "all", textContent: "All runs" }));
  [...runs].reverse().forEach(r => sel.append(el("option", { value: r.id, textContent: `${fmtDate(r.at)} — ${r.query}` })));
}

function renderIdeas() {
  const box = $("ideas"); box.textContent = "";
  const runSel = $("run").value, verdict = $("verdict").value, q = $("q").value.trim().toLowerCase();
  const latest = runs.length ? runs[runs.length - 1].id : "";
  let list = ideas.filter(r => runSel === "all" || r.run_id === (runSel || latest));
  if (verdict) list = list.filter(r => r.verdict === verdict);
  if (q) list = list.filter(r => [r.title, r.one_liner, r.target_icp, r.tags, r.query].join(" ").toLowerCase().includes(q));
  list.sort((a, b) => parseFloat(b.score) - parseFloat(a.score));
  if (!list.length) { box.append(el("p", { className: "empty", textContent: "No ideas match." })); return; }
  list.forEach((r, i) => {
    const d = el("details");
    d.append(el("summary", { textContent: "Details" }));
    [["Problem", r.problem], ["Solution", r.solution], ["Target ICP", r.target_icp], ["Monetization", r.monetization],
     ["Distribution", r.distribution_wedge], ["MVP scope", r.mvp_scope], ["Tags", r.tags.split("|").join(", ")]]
      .filter(([, v]) => v).forEach(([k, v]) => d.append(el("p", {}, el("strong", { textContent: k + ": " }), v)));
    const links = r.source_urls.split("|").map(safeUrl).filter(Boolean);
    if (links.length) {
      const p = el("p", {}, el("strong", { textContent: "Sources: " }));
      links.forEach((u, j) => p.append(el("a", { href: u, textContent: String(j + 1), rel: "noopener noreferrer" }), j < links.length - 1 ? ", " : ""));
      d.append(p);
    }
    box.append(el("div", { className: "card" },
      el("div", { className: "row" },
        el("h3", { textContent: `${i + 1}. ${r.title}` }),
        el("span", { className: "score", textContent: `${r.score}/100` })),
      el("span", { className: "badge " + r.verdict, textContent: r.verdict.replace("_", " ") }),
      el("p", { textContent: r.one_liner }), d));
  });
}

// Set after deploying the Worker (see worker/README.md). Empty = CSV only.
const API_URL = (window.OPENMIND_API_URL || "").replace(/\/$/, "");

async function loadLive() {
  const resp = await fetch(API_URL + "/api/ideas", { signal: AbortSignal.timeout(8000) });
  if (!resp.ok) throw new Error("HTTP " + resp.status);
  return (await resp.json()).ideas;
}

async function loadCsv() {
  const resp = await fetch("data/ideas.csv", { cache: "no-cache" });
  if (!resp.ok) throw new Error("HTTP " + resp.status);
  return parseCSV(await resp.text());
}

async function loadSources() {
  try {
    if (!API_URL) throw new Error("no API configured");
    const resp = await fetch(API_URL + "/api/sources", { signal: AbortSignal.timeout(8000) });
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    return await resp.json();
  } catch (e) {
    const resp = await fetch("data/sources.json", { cache: "no-cache" });
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    return await resp.json();
  }
}

// ---- Google sign-in (editing sources). Reads stay public; the Worker checks the token + allowlist. ----
const CLIENT_ID = window.OPENMIND_GOOGLE_CLIENT_ID || "";
let idToken = sessionStorage.getItem("om_id_token") || "";
let canEdit = false;
// Cosmetic gate: with sign-in configured, the page stays hidden until an allowed account signs in.
// The data files are still public, so this hides the UI only.
const GATED = !!(CLIENT_ID && API_URL);
const applyGate = () => document.body.classList.toggle("locked", GATED && !canEdit);
applyGate();

async function api(method, path, body) {
  const resp = await fetch(API_URL + path, {
    method,
    headers: { Authorization: "Bearer " + idToken, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await resp.json().catch(() => ({}));
  if (resp.status === 401) signOut();
  if (!resp.ok) throw new Error(data.error || "HTTP " + resp.status);
  return data;
}

function signOut() {
  idToken = ""; canEdit = false; applyGate();
  sessionStorage.removeItem("om_id_token");
  if (window.google?.accounts?.id) google.accounts.id.disableAutoSelect();
  renderAuth(); renderSources();
}

async function refreshAuth() {
  canEdit = false;
  if (idToken && API_URL) {
    try {
      const resp = await fetch(API_URL + "/api/me", { headers: { Authorization: "Bearer " + idToken } });
      canEdit = resp.ok && (await resp.json()).can_edit === true;
      if (!canEdit) { idToken = ""; sessionStorage.removeItem("om_id_token"); }
    } catch { /* offline: stay read-only */ }
  }
  applyGate(); renderAuth(); renderSources();
}

function renderAuth() {
  const box = $("auth");
  if (!box || !CLIENT_ID || !API_URL) return;
  box.textContent = "";
  if (canEdit) {
    box.append(el("span", { className: "hint", textContent: "Signed in, editing enabled " }),
      el("button", { textContent: "Sign out", onclick: signOut }));
  } else if (window.google?.accounts?.id) {
    const slot = el("span");
    box.append(slot);
    google.accounts.id.renderButton(slot, { type: "standard", size: "medium", text: "signin_with" });
    if (idToken === "" && sessionStorage.getItem("om_denied")) box.append(el("span", { className: "hint", textContent: " That account is not allowed to edit." }));
  }
}

function initAuth() {
  if (!CLIENT_ID || !API_URL) return;
  const s = document.createElement("script");
  s.src = "https://accounts.google.com/gsi/client"; s.async = true;
  s.onload = () => {
    google.accounts.id.initialize({
      client_id: CLIENT_ID,
      callback: async resp => {
        idToken = resp.credential;
        sessionStorage.setItem("om_id_token", idToken);
        sessionStorage.removeItem("om_denied");
        await refreshAuth();
        if (!canEdit) { sessionStorage.setItem("om_denied", "1"); renderAuth(); }
      },
    });
    refreshAuth();
  };
  document.head.append(s);
}

function sourceForm() {
  const f = {
    id: el("input", { placeholder: "id (a-z, 0-9, -)", required: true, pattern: "[a-z0-9][a-z0-9_-]{1,39}" }),
    name: el("input", { placeholder: "Name", required: true, maxLength: 80 }),
    url: el("input", { placeholder: "https://…", type: "url" }),
    description: el("input", { placeholder: "Description", maxLength: 500 }),
  };
  const msg = el("span", { className: "hint" });
  const form = el("form", { className: "controls" }, f.id, f.name, f.url, f.description,
    el("button", { type: "submit", textContent: "Add source" }), msg);
  form.addEventListener("submit", async ev => {
    ev.preventDefault();
    try {
      await api("POST", "/api/sources", { id: f.id.value, name: f.name.value, url: f.url.value, description: f.description.value });
      renderSources();
    } catch (e) { msg.textContent = e.message; }
  });
  return form;
}

async function renderSources() {
  const box = $("sources");
  try {
    const data = await loadSources();
    $("sources-meta").textContent = data.query
      ? `Current crawl query: "${data.query}". Signals are the raw posts and pages collected so far.`
      : "Where the crawler looks for pain points.";
    box.textContent = "";
    if (canEdit) box.append(sourceForm());
    for (const s of data.sources) {
      const link = safeUrl(s.url);
      box.append(el("div", { className: "card" },
        el("div", { className: "row" },
          link ? el("h3", {}, el("a", { href: link, textContent: s.name, rel: "noopener noreferrer" })) : el("h3", { textContent: s.name }),
          el("span", { className: "score", textContent: `${s.signals} signals` })),
        el("span", { className: "badge " + (s.enabled ? "selected" : "rejected"), textContent: s.enabled ? "in use" : "not in use" }),
        el("p", { textContent: s.description }),
        canEdit ? el("div", { className: "controls" },
          el("button", { textContent: s.enabled ? "Disable" : "Enable", onclick: () => edit("PATCH", s.id, { enabled: !s.enabled }) }),
          el("button", { textContent: "Remove", onclick: () => confirm(`Remove source "${s.name}"?`) && edit("DELETE", s.id) })) : ""));
    }
  } catch (e) {
    box.textContent = "Could not load sources: " + e.message;
  }
}

async function edit(method, id, body) {
  try { await api(method, "/api/sources/" + encodeURIComponent(id), body); } catch (e) { alert(e.message); }
  renderSources();
}

async function loadMethodology() {
  try {
    if (!API_URL) throw new Error("no API configured");
    const resp = await fetch(API_URL + "/api/methodology", { signal: AbortSignal.timeout(8000) });
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    return await resp.json();
  } catch (e) {
    const resp = await fetch("data/methodology.json", { cache: "no-cache" });
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    return await resp.json();
  }
}

async function renderMethodology() {
  try {
    const m = await loadMethodology();
    $("method-pipeline").textContent = "";
    $("method-pipeline").append(el("ol", {}, ...m.pipeline.map(t => el("li", { textContent: t }))));
    const inp = $("method-inputs"); inp.textContent = "";
    inp.append(el("ul", {}, ...m.signal_fields.map(([k, v]) => el("li", {}, el("strong", { textContent: k + ": " }), v))));
    inp.append(el("p", { className: "hint", textContent: "Pain keywords (heuristic): " + m.pain_keywords.join(", ") }));
    inp.append(el("p", { className: "hint", textContent: "Budget keywords (heuristic): " + m.budget_keywords.join(", ") }));
    const sc = $("method-scoring"); sc.textContent = "";
    sc.append(el("ol", {}, ...m.scoring.map(t => el("li", { textContent: t }))));
    const cr = $("method-criteria"); cr.textContent = "";
    for (const c of m.criteria) {
      const anchors = el("ul");
      Object.entries(c.scoring_anchors).forEach(([k, v]) => anchors.append(el("li", {}, el("strong", { textContent: k + ": " }), v)));
      const signals = el("ul", {}, ...c.evidence_signals.map(t => el("li", { textContent: t })));
      const d = el("details", {}, el("summary", { textContent: "Evidence and scoring anchors" }),
        el("p", {}, el("strong", { textContent: "Look for" })), signals,
        el("p", {}, el("strong", { textContent: "Score anchors" })), anchors,
        el("p", {}, el("strong", { textContent: "Heuristic input (no-LLM mode): " }), c.heuristic_input));
      cr.append(el("div", { className: "card" },
        el("div", { className: "row" }, el("h3", { textContent: c.name }),
          el("span", { className: "score", textContent: `default weight ${Math.round(c.default_weight * 100)}%` })),
        el("p", { className: "tags", textContent: c.category + (c.is_killer_risk ? " · killer risk" : "") }),
        el("p", { textContent: c.description }), d));
    }
    const names = Object.fromEntries(m.criteria.map(c => [c.id, c.name]));
    const pr = $("method-presets"); pr.textContent = "";
    for (const p of m.presets) {
      const total = Object.values(p.weights).reduce((a, b) => a + b, 0) || 1;
      const table = el("table", { className: "weights" },
        el("tr", {}, el("th", { textContent: "Criterion" }), el("th", { textContent: "Weight" }), el("th", { textContent: "Minimum score" })));
      for (const id of Object.keys(names)) {
        const w = p.weights[id] || 0, min = p.min_criterion_scores[id];
        table.append(el("tr", {}, el("td", { textContent: names[id] }),
          el("td", { textContent: Math.round(w / total * 100) + "%" }),
          el("td", { textContent: min === undefined ? "-" : String(min) })));
      }
      pr.append(el("div", { className: "card" },
        el("div", { className: "row" }, el("h3", { textContent: p.name }),
          el("span", { className: "score", textContent: `selected ≥ ${p.min_selected_score}, validate ≥ ${p.min_validate_score}` })),
        el("p", { className: "tags", textContent: "For: " + p.target_builder }),
        el("p", { textContent: p.description }), table));
    }
  } catch (e) {
    $("method-scoring").textContent = "Could not load methodology: " + e.message;
  }
}

const TABS = ["sources", "hypotheses", "ideas"];
function showTab() {
  const name = TABS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "ideas";
  TABS.forEach(t => { $("tab-" + t).hidden = t !== name; });
  document.querySelectorAll(".tabs a").forEach(a => {
    const on = a.dataset.tab === name;
    a.classList.toggle("active", on);
    a.setAttribute("aria-selected", String(on));
  });
}
window.addEventListener("hashchange", showTab);
showTab();

async function main() {
  renderSources();
  renderMethodology();
  initAuth();
  let source = "live";
  try {
    if (!API_URL) throw new Error("no API configured");
    ideas = await loadLive();
    if (!ideas.length) throw new Error("live API returned no ideas");
  } catch (e) {
    source = "CSV snapshot";
    try { ideas = await loadCsv(); }
    catch (e2) { $("meta").textContent = "Could not load data: " + e2.message; return; }
  }
  if (!ideas.length) { $("meta").textContent = "No data yet. The first scheduled crawl will populate this page."; return; }
  buildRuns();
  const last = runs[runs.length - 1];
  $("meta").textContent = `${ideas.length} ideas across ${runs.length} runs. Last updated ${fmtDate(last.at)} UTC. Source: ${source}.`;
  drawChart(); fillRunSelect(); renderIdeas();
  ["run", "verdict"].forEach(id => $(id).addEventListener("change", renderIdeas));
  $("q").addEventListener("input", renderIdeas);
}
main();
