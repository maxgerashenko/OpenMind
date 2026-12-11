// JSON API over the OpenMind D1 database.
// Everything except /api/health needs a Google sign-in from an allowed email (ALLOWED_EMAILS
// secret, see auth.js). Writes: the `sources` table, canvas connections (`flow_edges`) and
// custom boards (`presets`), and "Run crawl" (crawl.js: Mac pull-based by default, GitHub workflow_dispatch optional); see flow.js and worker/FLOW_API.md. All SQL is parameterized and
// CORS is limited to env.ALLOWED_ORIGIN. The D1 binding keeps credentials server-side.
import presetData from "./presets.json" with { type: "json" };
import { authorize } from "./auth.js";
import { createCustom, deleteCustom, updateCustom } from "./custom.js";
import { CrawlError, getCrawlStatus, startCrawl } from "./crawl.js";
import { deleteBookmark, deleteLike, getSocial, getSocialVersion, putBookmark, putLike, putProfile } from "./saved.js";
import { handleRunner } from "./runner.js";
import methodology from "./methodology.json" with { type: "json" };
import {
  ApiError, createBoard, deleteBoard, getBoards, getFlow, getIdea, getResults, getSignals,
  getStats, previewCustom, setConnection, updateBoard,
} from "./flow.js";

const FALLBACK_PRESET = "bootstrapped_micro_saas";

export function normalizeWeights(weights, criteria) {
  const pos = {};
  let total = 0;
  for (const [k, v] of Object.entries(weights)) {
    if (v > 0 && criteria.includes(k)) { pos[k] = Number(v); total += Number(v); }
  }
  if (total <= 0) return Object.fromEntries(criteria.map(c => [c, 1 / criteria.length]));
  return Object.fromEntries(Object.entries(pos).map(([k, v]) => [k, v / total]));
}

// Port of openmind.presets.evaluate_idea_with_preset (kept in sync by tests).
export function evaluate(scoreMap, preset, criteria = presetData.criteria) {
  const w = normalizeWeights(preset.weights, criteria);
  let sum10 = 0;
  for (const [id, weight] of Object.entries(w)) sum10 += (scoreMap[id] ?? 5.0) * weight;
  const score = Math.round(Math.min(100, Math.max(0, sum10 * 10)) * 10) / 10;
  // A minimum on a criterion with no score is unscored, not failed (the total counts the gap as 5).
  const failed = [], unscored = [];
  for (const [id, min] of Object.entries(preset.min_criterion_scores)) {
    const actual = scoreMap[id];
    if (actual == null) unscored.push(`${id}: not scored (min ${Number(min).toFixed(1)})`);
    else if (actual < min) failed.push(`${id}: ${actual.toFixed(1)} < min ${Number(min).toFixed(1)}`);
  }
  const notAssessable = (preset.requires_measured ?? []).filter(id => presetData.unmeasured_criteria.includes(id));
  let verdict = "rejected";
  if (notAssessable.length) verdict = "not_assessable";
  else if (score >= preset.min_selected_score && failed.length === 0 && unscored.length === 0) verdict = "selected";
  else if (score >= preset.min_validate_score && failed.length <= 1) verdict = "validate_first";
  return { score, verdict, failed, unscored, not_assessable: notAssessable };
}

const parse = (s, fallback) => { try { return JSON.parse(s); } catch { return fallback; } };

async function loadHistory(db) {
  const [runs, ideas, custom] = await Promise.all([
    db.prepare("SELECT id, query, sources_json, preset_id, created_at FROM runs").all(),
    db.prepare("SELECT * FROM ideas ORDER BY created_at DESC").all(),
    db.prepare("SELECT * FROM presets").all(),
  ]);
  const presets = { ...presetData.presets };
  for (const p of custom.results) {
    presets[p.id] = {
      name: p.name,
      weights: parse(p.weights_json, {}),
      min_criterion_scores: parse(p.min_criterion_scores_json, {}),
      min_selected_score: p.min_selected_score,
      min_validate_score: p.min_validate_score,
    };
  }
  const runById = new Map(runs.results.map(r => [r.id, r]));
  const rows = [];
  for (const idea of ideas.results) {
    const run = runById.get(idea.run_id);
    if (!run) continue;
    const preset = presets[run.preset_id] ?? presets[FALLBACK_PRESET];
    const scores = parse(idea.criterion_scores_json, []);
    const scoreMap = Object.fromEntries(scores.map(s => [s.criterion_id, Number(s.score)]));
    const ev = evaluate(scoreMap, preset);
    const row = {
      run_id: run.id,
      run_created_at: run.created_at,
      query: run.query,
      sources: parse(run.sources_json, []).join("|"),
      preset_id: run.preset_id,
      idea_id: idea.id,
      title: idea.title,
      one_liner: idea.one_liner,
      target_icp: idea.target_icp,
      problem: idea.problem_statement,
      solution: idea.solution_concept,
      monetization: idea.monetization_model,
      distribution_wedge: idea.distribution_wedge,
      mvp_scope: idea.mvp_scope,
      tags: parse(idea.tags_json, []).join("|"),
      source_urls: parse(idea.source_urls_json, []).join("|"),
      score: ev.score.toFixed(1),
      verdict: ev.verdict,
      failed_thresholds: ev.failed.length ? JSON.stringify(ev.failed) : "",
    };
    for (const [id, s] of Object.entries(scoreMap)) row[`c_${id}`] = s.toFixed(1);
    rows.push(row);
  }
  rows.sort((a, b) => (b.run_created_at.localeCompare(a.run_created_at)) || (parseFloat(b.score) - parseFloat(a.score)));
  return rows;
}

export async function loadSources(db) {
  const [sources, stats, setting] = await Promise.all([
    db.prepare("SELECT id, name, description, url, enabled FROM sources ORDER BY created_at, id").all(),
    db.prepare("SELECT source, COUNT(*) AS n, MAX(crawled_at) AS last FROM signals GROUP BY source").all(),
    db.prepare("SELECT value FROM settings WHERE key = 'crawl_query'").all(),
  ]);
  const byId = new Map(stats.results.map(r => [r.source, r]));
  return {
    query: setting.results[0]?.value ?? null,
    sources: sources.results.map(s => ({
      id: s.id, name: s.name, description: s.description, url: s.url,
      enabled: !!s.enabled,
      signals: byId.get(s.id)?.n ?? 0,
      last_crawled_at: byId.get(s.id)?.last ?? null,
    })),
  };
}

const SLUG = /^[a-z0-9][a-z0-9_-]{1,39}$/;

// Validates a source payload. Returns { value } or { error }. `partial` allows missing fields (PATCH).
export function validateSource(body, partial = false) {
  if (!body || typeof body !== "object" || Array.isArray(body)) return { error: "JSON object expected" };
  const v = {};
  if ("id" in body) {
    if (typeof body.id !== "string" || !SLUG.test(body.id)) return { error: "id must be 2-40 chars: a-z, 0-9, _ or -" };
    v.id = body.id;
  } else if (!partial) return { error: "id is required" };
  if ("name" in body) {
    if (typeof body.name !== "string" || !body.name.trim() || body.name.length > 80) return { error: "name must be 1-80 chars" };
    v.name = body.name.trim();
  } else if (!partial) return { error: "name is required" };
  if ("description" in body) {
    if (typeof body.description !== "string" || body.description.length > 500) return { error: "description max 500 chars" };
    v.description = body.description.trim();
  }
  if ("url" in body) {
    if (typeof body.url !== "string" || body.url.length > 300) return { error: "url too long" };
    if (body.url !== "" && !/^https?:\/\/[^\s]+$/i.test(body.url)) return { error: "url must start with http(s)://" };
    v.url = body.url;
  }
  if ("enabled" in body) {
    if (typeof body.enabled !== "boolean") return { error: "enabled must be true or false" };
    v.enabled = body.enabled ? 1 : 0;
  }
  return { value: v };
}

async function writeSource(request, env, method, id, json) {
  let body = null;
  if (method !== "DELETE") {
    try { body = await request.json(); } catch { return json({ error: "invalid JSON" }, 400); }
  }
  const db = env.DB;
  if (method === "POST") {
    const { value: v, error } = validateSource(body);
    if (error) return json({ error }, 400);
    const r = await db.prepare(
      "INSERT OR IGNORE INTO sources (id, name, description, url, enabled, config_json, created_at) VALUES (?, ?, ?, ?, ?, '{}', ?)")
      .bind(v.id, v.name, v.description ?? "", v.url ?? "", v.enabled ?? 1, new Date().toISOString()).run();
    if (!r.meta?.changes) return json({ error: "a source with this id already exists" }, 409);
    return json({ ok: true }, 201);
  }
  if (!id) return json({ error: "source id required in path" }, 400);
  if (method === "PATCH") {
    const { value: v, error } = validateSource(body, true);
    if (error) return json({ error }, 400);
    delete v.id;
    const cols = Object.keys(v);
    if (!cols.length) return json({ error: "nothing to update" }, 400);
    const r = await db.prepare(`UPDATE sources SET ${cols.map(c => c + " = ?").join(", ")} WHERE id = ?`)
      .bind(...cols.map(c => v[c]), id).run();
    return r.meta?.changes ? json({ ok: true }) : json({ error: "source not found" }, 404);
  }
  const r = await db.prepare("DELETE FROM sources WHERE id = ?").bind(id).run();
  return r.meta?.changes ? json({ ok: true }) : json({ error: "source not found" }, 404);
}

function corsHeaders(request, env) {
  const h = { "Vary": "Origin" };
  if (request.headers.get("Origin") === env.ALLOWED_ORIGIN) {
    h["Access-Control-Allow-Origin"] = env.ALLOWED_ORIGIN;
    h["Access-Control-Allow-Methods"] = "GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS";
    h["Access-Control-Allow-Headers"] = "Authorization, Content-Type";
    h["Access-Control-Max-Age"] = "86400";
  }
  return h;
}

export default {
  async fetch(request, env, _ctx, fetchImpl = fetch) {
    const cors = corsHeaders(request, env);
    const json = (body, status = 200, extra = {}) =>
      new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json; charset=utf-8", ...cors, ...extra },
      });

    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    const url = new URL(request.url);
    const { pathname } = url;
    const noStore = { "Cache-Control": "private, no-store" };
    // The Mac crawl runner has its own key and its own few endpoints (runner.js); it is not a browser.
    if (pathname.startsWith("/api/runner/")) return handleRunner(request, env, pathname);
    if (request.method !== "GET" && request.method !== "HEAD") {
      // Saved ideas, likes and my display name: each call only ever touches the caller's own rows.
      const sm = /^\/api\/(saved|likes)\/([^/]+)$/.exec(pathname);
      if (sm || pathname === "/api/profile") {
        const method = request.method;
        if (!(pathname === "/api/profile" ? method === "PUT" : method === "PUT" || method === "DELETE"))
          return json({ error: "method not allowed" }, 405, { Allow: "GET, HEAD, PUT, DELETE, OPTIONS" });
        if (request.headers.get("Origin") !== env.ALLOWED_ORIGIN) return json({ error: "forbidden origin" }, 403);
        const email = await authorize(request, env, fetchImpl);
        if (!email) return json({ error: "sign in with an allowed Google account" }, 401);
        try {
          let body = {};
          if (method === "PUT") { try { body = await request.json(); } catch { body = pathname === "/api/profile" ? null : {}; } }
          if (pathname === "/api/profile") return json(await putProfile(env.DB, email, body));
          const ideaId = decodeURIComponent(sm[2]);
          if (sm[1] === "saved") return json(method === "PUT" ? await putBookmark(env.DB, ideaId, email, body) : await deleteBookmark(env.DB, ideaId, email));
          return json(method === "PUT" ? await putLike(env.DB, ideaId, email) : await deleteLike(env.DB, ideaId, email));
        } catch (e) {
          if (e instanceof ApiError) return json({ error: e.message }, e.status);
          console.error("D1 write failed", e);
          return json({ error: "database unavailable" }, 502);
        }
      }
      const m = /^\/api\/(sources|boards|connections|crawl|hypotheses)(?:\/([^/]+))?$/.exec(pathname);
      const method = request.method, id = m?.[2] ? decodeURIComponent(m[2]) : null;
      const allowed = m && (
        m[1] === "connections" ? !id && (method === "POST" || method === "DELETE")
          : m[1] === "crawl" ? !id && method === "POST"
          : m[1] === "hypotheses" ? (method === "POST" && (!id || id === "preview")) || ((method === "PATCH" || method === "DELETE") && !!id && id !== "preview")
          : (method === "POST" && !id) || ((method === "PATCH" || method === "DELETE") && !!id));
      if (!allowed) return json({ error: "method not allowed" }, 405, { Allow: "GET, HEAD, POST, PATCH, DELETE, OPTIONS" });
      // Browser writes must come from the Pages origin; the bearer token is the real gate.
      if (request.headers.get("Origin") !== env.ALLOWED_ORIGIN) return json({ error: "forbidden origin" }, 403);
      const email = await authorize(request, env, fetchImpl);
      if (!email) return json({ error: "sign in with an allowed Google account" }, 401);
      try {
        if (m[1] === "sources") return await writeSource(request, env, method, id, json);
        if (m[1] === "crawl") {
          let body = {};
          try { body = await request.json(); } catch { /* no body = default query */ }
          return json(await startCrawl(env, env.DB, body, email, fetchImpl), 202);
        }
        let body = {};
        if (method !== "DELETE") {
          try { body = await request.json(); } catch { return json({ error: "invalid JSON" }, 400); }
        }
        if (m[1] === "connections") {
          const from = method === "DELETE" ? url.searchParams.get("from") : body?.from;
          const to = method === "DELETE" ? url.searchParams.get("to") : body?.to;
          return json(await setConnection(env.DB, from, to, method === "POST", email, body ?? {}));
        }
        if (m[1] === "hypotheses") {
          if (method === "POST" && id === "preview") return json(await previewCustom(env.DB, body), 200, noStore);
          if (method === "POST") return json(await createCustom(env.DB, body, email), 201);
          if (method === "PATCH") return json(await updateCustom(env.DB, id, body, email));
          return json(await deleteCustom(env.DB, id, email));
        }
        if (method === "POST") return json(await createBoard(env.DB, body), 201);
        if (method === "PATCH") return json(await updateBoard(env.DB, id, body));
        return json(await deleteBoard(env.DB, id));
      } catch (e) {
        if (e instanceof ApiError || e instanceof CrawlError) return json({ error: e.message }, e.status);
        console.error("D1 write failed", e);
        return json({ error: "database unavailable" }, 502);
      }
    }

    try {
      if (pathname === "/api/health") return json({ ok: true });
      if (pathname !== "/api/me" && !(await authorize(request, env, fetchImpl)))
        return json({ error: "sign in with an allowed Google account" }, pathname.startsWith("/api/") ? 401 : 404);
      if (pathname === "/api/me") {
        const email = await authorize(request, env, fetchImpl);
        return json({ can_edit: !!email, email }, 200, { "Cache-Control": "no-store" });
      }
      if (pathname === "/api/methodology") {
        return json(methodology, 200, { "Cache-Control": "private, no-store" });
      }
      if (pathname === "/api/sources") {
        return json({ ...(await loadSources(env.DB)), generated_at: new Date().toISOString() }, 200, {
          "Cache-Control": "private, no-store",
        });
      }
      if (pathname === "/api/crawl/status") return json(await getCrawlStatus(env, fetchImpl, env.DB), 200, noStore);
      if (pathname === "/api/flow") return json({ ...(await getFlow(env.DB)), generated_at: new Date().toISOString() }, 200, noStore);
      if (pathname === "/api/social/version") { await authorize(request, env, fetchImpl); return json(await getSocialVersion(env.DB), 200, noStore); }
      if (pathname === "/api/social") return json({ ...(await getSocial(env.DB, env, await authorize(request, env, fetchImpl))), generated_at: new Date().toISOString() }, 200, noStore);
      if (pathname === "/api/boards") return json(await getBoards(env.DB), 200, noStore);
      if (pathname === "/api/results") return json({ ...(await getResults(env.DB, url.searchParams)), generated_at: new Date().toISOString() }, 200, noStore);
      if (pathname === "/api/stats") return json({ ...(await getStats(env.DB, url.searchParams)), generated_at: new Date().toISOString() }, 200, noStore);
      if (pathname === "/api/signals") return json(await getSignals(env.DB, url.searchParams), 200, noStore);
      const ideaMatch = /^\/api\/ideas\/([^/]+)$/.exec(pathname);
      if (ideaMatch) return json(await getIdea(env.DB, decodeURIComponent(ideaMatch[1]), url.searchParams), 200, noStore);
      if (pathname === "/api/ideas") {
        const ideas = await loadHistory(env.DB);
        return json({ ideas, generated_at: new Date().toISOString() }, 200, {
          "Cache-Control": "private, no-store",
        });
      }
    } catch (e) {
      if (e instanceof ApiError || e instanceof CrawlError) return json({ error: e.message }, e.status);
      console.error("D1 query failed", e);
      return json({ error: "database unavailable" }, 502);
    }
    return json({ error: "not found" }, 404);
  },
};
