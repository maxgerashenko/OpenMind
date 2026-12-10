// Custom hypotheses: extra 1-10 scores that you define in the app, next to the 8 built-in criteria.
//
// A custom hypothesis is DATA, never code: `base + sum(terms)`, clamped to 1-10, where every term reads
// named inputs (see CUSTOM_INPUTS) through one of three fixed functions:
//   linear  coef x (sum of inputs + offset)         e.g. 1.5 x (threads - 1)
//   log     coef x log10(1 + sum of inputs + offset)  e.g. 2 x log10(1 + upvotes + comments)
//   tiers   first matching "less than" step adds a fixed number, else `otherwise`
// Each term can clamp its input (input_min/input_max) and its contribution (floor/cap). Nothing is
// evaluated as text, so a saved formula cannot run code.
//
// Scores are computed on read from the values stored per idea (`idea_inputs`), so a new or edited
// hypothesis applies to every past run at once and never touches the 8 built-in scores or the
// built-in boards (they never weight a custom hypothesis).
import flowDef from "./flow.json" with { type: "json" };
import { ApiError } from "./errors.js";

export const CUSTOM_PREFIX = "custom_";
export const MAX_CUSTOM = 20;
const MAX_TERMS = 6;
const FNS = ["linear", "log", "tiers"];

// Per-idea numeric inputs that are collected. "$ mentioned" stays out until amounts are tied to what
// someone pays (Max's decision); revenue, capital and reviews are not per-idea.
export const CUSTOM_INPUTS = flowDef.inputs.filter(i => i.per_idea && i.status === "collected" && i.id !== "money_mentioned");
const INPUT_BY_ID = Object.fromEntries(CUSTOM_INPUTS.map(i => [i.id, i]));

const round1 = n => Math.round(n * 10) / 10;
const num = (v, lo, hi, what) => {
  if (typeof v !== "number" || !Number.isFinite(v) || v < lo || v > hi) throw new ApiError(400, `${what} must be a number from ${lo} to ${hi}`);
  return v;
};
const only = (obj, keys, what) => {
  for (const k of Object.keys(obj)) if (!keys.includes(k)) throw new ApiError(400, `${what} has an unknown field "${k}"`);
};
const isObj = v => v && typeof v === "object" && !Array.isArray(v);

export function validateSpec(raw) {
  if (!isObj(raw)) throw new ApiError(400, "formula must be an object with base and terms");
  only(raw, ["base", "terms"], "formula");
  const base = num(raw.base, 0, 10, "base");
  if (!Array.isArray(raw.terms) || raw.terms.length < 1 || raw.terms.length > MAX_TERMS)
    throw new ApiError(400, `a formula needs 1 to ${MAX_TERMS} terms`);
  const terms = raw.terms.map((t, i) => {
    const at = `term ${i + 1}`;
    if (!isObj(t)) throw new ApiError(400, `${at} must be an object`);
    only(t, ["inputs", "fn", "coef", "offset", "input_min", "input_max", "cap", "floor", "tiers", "otherwise"], at);
    if (!Array.isArray(t.inputs) || t.inputs.length < 1 || t.inputs.length > 3) throw new ApiError(400, `${at} must read 1 to 3 inputs`);
    for (const id of t.inputs) if (!INPUT_BY_ID[id]) throw new ApiError(400, `${at}: "${id}" is not an input a custom hypothesis can read. Allowed: ${CUSTOM_INPUTS.map(x => x.id).join(", ")}`);
    if (new Set(t.inputs).size !== t.inputs.length) throw new ApiError(400, `${at} lists an input twice`);
    if (!FNS.includes(t.fn)) throw new ApiError(400, `${at}: fn must be one of ${FNS.join(", ")}`);
    const out = { inputs: [...t.inputs], fn: t.fn };
    if (t.offset != null) out.offset = num(t.offset, -1000, 1000, `${at} offset`);
    for (const k of ["input_min", "input_max"]) if (t[k] != null) out[k] = num(t[k], -1e6, 1e6, `${at} ${k}`);
    for (const k of ["cap", "floor"]) if (t[k] != null) out[k] = num(t[k], -10, 10, `${at} ${k}`);
    if (t.fn === "tiers") {
      if (!Array.isArray(t.tiers) || t.tiers.length < 1 || t.tiers.length > 6) throw new ApiError(400, `${at} needs 1 to 6 tiers`);
      out.tiers = t.tiers.map((s, j) => {
        if (!isObj(s)) throw new ApiError(400, `${at} tier ${j + 1} must be an object`);
        only(s, ["lt", "add"], `${at} tier ${j + 1}`);
        return { lt: num(s.lt, -1e6, 1e6, `${at} tier ${j + 1} lt`), add: num(s.add, -10, 10, `${at} tier ${j + 1} add`) };
      });
      out.otherwise = t.otherwise == null ? 0 : num(t.otherwise, -10, 10, `${at} otherwise`);
      if (t.coef != null) throw new ApiError(400, `${at}: tiers do not take a coef`);
    } else {
      out.coef = num(t.coef, -10, 10, `${at} coef`);
      if (t.tiers != null || t.otherwise != null) throw new ApiError(400, `${at}: only tiers take tiers/otherwise`);
    }
    return out;
  });
  return { base, terms };
}

// One term for one idea; null when none of its inputs has a stored value (that input is "not provided",
// which is different from a measured zero).
function evalTerm(t, values) {
  const present = t.inputs.filter(id => values[id] != null);
  if (!present.length) return null;
  let v = present.reduce((a, id) => a + values[id], 0) + (t.offset ?? 0);
  if (t.input_min != null) v = Math.max(v, t.input_min);
  if (t.input_max != null) v = Math.min(v, t.input_max);
  let c;
  if (t.fn === "linear") c = t.coef * v;
  else if (t.fn === "log") c = t.coef * Math.log10(1 + Math.max(v, 0));
  else c = (t.tiers.find(s => v < s.lt)?.add) ?? t.otherwise;
  if (t.floor != null) c = Math.max(c, t.floor);
  if (t.cap != null) c = Math.min(c, t.cap);
  return c;
}

// -> { score: 1..10 (one decimal) | null when no term had data, parts: [contribution | null] }
export function scoreSpec(spec, values) {
  const parts = spec.terms.map(t => evalTerm(t, values));
  if (parts.every(p => p == null)) return { score: null, parts };
  const sum = parts.reduce((a, p) => a + (p ?? 0), 0);
  return { score: round1(Math.min(10, Math.max(1, spec.base + sum))), parts };
}

const label = id => INPUT_BY_ID[id]?.label ?? id;
const n2 = v => String(Math.round(v * 100) / 100);
export function formulaText(spec) {
  const terms = spec.terms.map(t => {
    const names = t.inputs.map(label).join(" + ");
    const off = t.offset ? (t.offset < 0 ? ` − ${n2(-t.offset)}` : ` + ${n2(t.offset)}`) : "";
    if (t.fn === "linear") return `${n2(t.coef)} × (${names}${off})`;
    if (t.fn === "log") return `${n2(t.coef)} × log10(1 + ${names}${off})`;
    const steps = t.tiers.map(s => `${s.add >= 0 ? "+" : "−"}${n2(Math.abs(s.add))} if ${names} < ${n2(s.lt)}`);
    return `${steps.join(", else ")}${t.otherwise ? `, else ${t.otherwise >= 0 ? "+" : "−"}${n2(Math.abs(t.otherwise))}` : ""}`;
  });
  return `${n2(spec.base)} + ${terms.join(" + ")} (kept between 1 and 10)`;
}

export const inputsOf = spec => [...new Set(spec.terms.flatMap(t => t.inputs))];

// ---------- storage ----------

const parse = (s, fallback) => { try { return JSON.parse(s); } catch { return fallback; } };
const all = async (db, sql, ...args) => (await db.prepare(sql).bind(...args).all()).results;

export function customFromRow(r) {
  const spec = parse(r.spec_json, null);
  return {
    id: r.id, name: r.name, description: r.description ?? "", anchors: parse(r.anchors_json, {}), spec,
    formula: spec ? formulaText(spec) : "", inputs: spec ? inputsOf(spec) : [],
    is_custom: true, origin: r.origin, created_at: r.created_at, updated_at: r.updated_at,
  };
}

export async function loadCustom(db) {
  const rows = await all(db, "SELECT * FROM custom_hypotheses WHERE deleted = 0 ORDER BY created_at, id");
  return rows.map(customFromRow).filter(c => c.spec);
}

// idea_id -> { input_id: value }, only for the inputs the given hypotheses read.
export async function loadIdeaValues(db, customs, ideaIds = null) {
  const ids = [...new Set(customs.flatMap(c => c.inputs))];
  const map = new Map();
  if (!ids.length) return map;
  const rows = await all(db, `SELECT idea_id, input_id, value_num FROM idea_inputs WHERE input_id IN (${ids.map(() => "?").join(",")})`, ...ids);
  for (const r of rows) {
    if (r.value_num == null || (ideaIds && !ideaIds.has(r.idea_id))) continue;
    if (!map.has(r.idea_id)) map.set(r.idea_id, {});
    map.get(r.idea_id)[r.input_id] = r.value_num;
  }
  return map;
}

// Adds scores[custom.id] to every idea that has data for it. Missing stays missing (never faked).
export async function attachCustomScores(db, ideas, customs) {
  if (!customs.length || !ideas.length) return;
  const values = await loadIdeaValues(db, customs);
  for (const idea of ideas) {
    const v = values.get(idea.idea_id);
    if (!v) continue;
    for (const c of customs) {
      const s = scoreSpec(c.spec, v).score;
      if (s != null) idea.scores[c.id] = s;
    }
  }
}

const text = (v, max, what, required) => {
  if (typeof v !== "string" || v.length > max || (required && !v.trim())) throw new ApiError(400, `${what} must be text of at most ${max} characters`);
  return v.trim();
};
const slug = s => s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 30);

function cleanAnchors(a) {
  if (a == null) return {};
  if (!isObj(a)) throw new ApiError(400, "anchors must be an object like {\"1-3\": \"...\"}");
  const out = {};
  for (const [k, v] of Object.entries(a).slice(0, 6)) out[text(k, 12, "anchor range", true)] = text(v, 200, "anchor text", false);
  return out;
}

export async function createCustom(db, body, email) {
  if (!isObj(body)) throw new ApiError(400, "JSON object expected");
  const name = text(body.name, 60, "name", true);
  const spec = validateSpec(body.spec);
  const existing = await all(db, "SELECT id, deleted FROM custom_hypotheses");
  if (existing.filter(r => !r.deleted).length >= MAX_CUSTOM) throw new ApiError(409, `at most ${MAX_CUSTOM} custom hypotheses`);
  const stem = CUSTOM_PREFIX + (slug(name) || "hypothesis");
  let id = stem;
  for (let n = 2; existing.some(r => r.id === id); n++) id = `${stem}_${n}`;
  const now = new Date().toISOString();
  await db.prepare(
    "INSERT INTO custom_hypotheses (id, name, description, anchors_json, spec_json, origin, deleted, created_at, updated_at, updated_by) VALUES (?, ?, ?, ?, ?, 'user', 0, ?, ?, ?)")
    .bind(id, name, text(body.description ?? "", 500, "description", false), JSON.stringify(cleanAnchors(body.anchors)), JSON.stringify(spec), now, now, email ?? "").run();
  return { ok: true, id };
}

async function ownRow(db, id) {
  const rows = await all(db, "SELECT * FROM custom_hypotheses WHERE id = ? AND deleted = 0", id);
  if (!rows.length) throw new ApiError(id.startsWith(CUSTOM_PREFIX) ? 404 : 409, id.startsWith(CUSTOM_PREFIX) ? "custom hypothesis not found" : "the 8 built-in hypotheses cannot be changed here");
  return rows[0];
}

export async function updateCustom(db, id, body, email) {
  if (!isObj(body)) throw new ApiError(400, "JSON object expected");
  const row = await ownRow(db, id);
  const name = "name" in body ? text(body.name, 60, "name", true) : row.name;
  const description = "description" in body ? text(body.description, 500, "description", false) : row.description;
  const anchors = "anchors" in body ? cleanAnchors(body.anchors) : parse(row.anchors_json, {});
  const spec = "spec" in body ? validateSpec(body.spec) : parse(row.spec_json, null);
  await db.prepare("UPDATE custom_hypotheses SET name = ?, description = ?, anchors_json = ?, spec_json = ?, updated_at = ?, updated_by = ? WHERE id = ?")
    .bind(name, description, JSON.stringify(anchors), JSON.stringify(spec), new Date().toISOString(), email ?? "", id).run();
  return { ok: true, id };
}

// Soft delete (seeded rows must not come back when the migration is applied again). Boards that
// weighted it simply stop counting it.
export async function deleteCustom(db, id, email) {
  await ownRow(db, id);
  await db.prepare("UPDATE custom_hypotheses SET deleted = 1, updated_at = ?, updated_by = ? WHERE id = ?")
    .bind(new Date().toISOString(), email ?? "", id).run();
  return { ok: true };
}
