// Local preview of the site (docs/) against the real Worker code, with an in-memory SQLite
// database (node:sqlite stands in for D1) filled with MADE-UP sample data. Nothing here talks
// to Cloudflare or Google.
//
//   node scripts/dev-site.mjs            # http://localhost:8788, full sample data
//   SEED=bare node scripts/dev-site.mjs  # runs and ideas only, no input values (like
//                                              # production before the first Canvas-era crawl)
//
// Sign-in: open http://localhost:8788/?dev_token=1 once (?dev_token=friend signs in as a second editor, for the Saved page); the page stores a token signed by this
// server (the Worker verifies it against this server's key instead of Google's).
import { createServer } from "node:http";
import { readFileSync, existsSync } from "node:fs";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import { DatabaseSync } from "node:sqlite";
import worker from "../worker/src/index.js";
import presets from "../worker/src/presets.json" with { type: "json" };

const PORT = Number(process.env.PORT || 8788);
const ORIGIN = `http://localhost:${PORT}`;
const CLIENT = "dev-client.apps.googleusercontent.com";
const EMAIL = "you@example.com";
const DOCS = fileURLToPath(new URL("../docs/", import.meta.url));

// ---- a signing key the Worker will accept instead of Google's ----
const b64 = o => Buffer.from(JSON.stringify(o)).toString("base64url");
const { publicKey, privateKey } = await crypto.subtle.generateKey(
  { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
const jwk = { ...(await crypto.subtle.exportKey("jwk", publicKey)), kid: "dev" };
// Google keys plus a pretend GitHub: a dispatched crawl shows as "running" for 15 s, then finishes.
let fakeRunStart = 0;
const fetchKeys = async (url, init = {}) => {
  if (String(url).startsWith("https://api.github.com/")) {
    if (init.method === "POST") { fakeRunStart = Date.now(); return new Response(null, { status: 204 }); }
    const running = Date.now() - fakeRunStart < 15000;
    return new Response(JSON.stringify({ workflow_runs: [{ status: running ? "in_progress" : "completed", conclusion: running ? null : "success", event: "workflow_dispatch", html_url: "https://github.com/", created_at: new Date().toISOString(), updated_at: new Date().toISOString() }] }));
  }
  return new Response(JSON.stringify({ keys: [jwk] }));
};
async function token(email = EMAIL) {
  const head = b64({ alg: "RS256", kid: "dev" });
  const body = b64({ iss: "https://accounts.google.com", aud: CLIENT, email, email_verified: true, exp: Math.floor(Date.now() / 1000) + 3600 });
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

// ---- made-up sample data ----
function seed(sqlite, bare) {
  const run = (sql, ...a) => sqlite.prepare(sql).run(...a);
  const C = presets.criteria;
  run("INSERT INTO settings VALUES ('crawl_query', 'small business pain points')");
  run("INSERT INTO settings VALUES ('backfill_to:hackernews', ?)", new Date(Date.now() - 40 * 864e5).toISOString()); // sample: backfill 21% done
  const sources = [
    ["hackernews", "Hacker News", "Ask HN and Show HN threads", "https://news.ycombinator.com", 1],
    ["reddit", "Reddit", "Small business and freelance subreddits", "https://www.reddit.com", 1, "Waiting for Reddit API approval"],
    ["web", "Web search", "Blog posts and forum threads", "", 1],
    ["rss", "RSS feeds", "Founder blogs", "", 0, "No feeds added yet"],
    ["flippa", "Flippa", "Business marketplace. Not crawled: the terms of service forbid it.", "https://flippa.com/search", 0, "Terms forbid crawling without written permission"],
    ["dealslide", "DealSlide (mobile apps)", "Mobile apps for sale.", "https://dealslide.com", 0, "Blocked by the site's bot check"],
    ["microns", "Microns.io", "Micro-startups for sale", "https://www.microns.io", 1],
    ["empireflippers", "Empire Flippers", "Online businesses for sale", "https://empireflippers.com", 1],
    ["sample-forum", "Sample Forum", "Added by hand, no crawler yet", "https://forum.example.com", 1],
  ];
  sources.forEach(([id, name, desc, url, on, why = ""], i) =>
    run("INSERT INTO sources (id, name, description, url, enabled, config_json, created_at, inactive_reason) VALUES (?, ?, ?, ?, ?, '{}', ?, ?)", id, name, desc, url, on, `2026-12-0${1 + i}T00:00:00Z`, why));
  const days = ["05", "06", "07", "08", "09", "10"];
  days.forEach((d, i) => run(
    "INSERT INTO runs (id, query, sources_json, preset_id, status, llm_provider, signal_count, pain_point_count, idea_count, created_at) VALUES (?, 'small business pain points', '[]', 'bootstrapped_micro_saas', 'completed', 'heuristic', ?, 6, 6, ?)",
    `run_${i + 1}`, 18 + i * 2, `2026-12-${d}T06:00:00+00:00`));
  const last = `run_${days.length}`;
  const posts = [
    ["hackernews", "Ask: how do you chase late invoices without losing clients?", "Frustrated with manual reminders. We pay $40/mo for a tool that barely works.", "ask_hn", 214, 88],
    ["hackernews", "Our scheduling spreadsheet is wasting hours every week", "Manual and tedious. Team of six, would pay for a fix.", "ask_hn", 131, 47],
    ["reddit", "Tired of copy-pasting client reports every month", "Every agency I know has this problem. Subscription tools are overpriced.", "r/agency", 96, 52],
    ["reddit", "Inventory counts never match the shop system", "Annoying, slow, manual. Paying $99/mo already.", "r/smallbusiness", 77, 31],
    ["web", "Why booking software fails small clinics", "Legacy tools, expensive, clunky workflow.", "blog", 0, 0],
    ["web", "Field notes: quoting jobs by hand", "Hours lost each week on quotes and invoices.", "forum", 0, 0],
  ];
  const listings = [
    ["microns", "Sample listing: niche invoicing tool", 2500, 60000],
    ["empireflippers", "Sample listing: appointment reminder service", 8200, 240000],
  ];
  let n = 0;
  const ins = (id, runId, src, title, body, comm, up, com, meta) => run(
    "INSERT INTO signals (id, run_id, source, external_id, title, body, url, author, community, engagement_score, comment_count, crawled_at, query, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, 'small business pain points', ?)",
    id, runId, src, id, title, body, `https://example.com/post/${id}`, comm, up, com, "2026-12-10T06:00:00Z", meta);
  const words = ["frustrated", "manual", "hours", "tedious", "slow"];
  for (const [i] of days.entries()) {
    const runId = `run_${i + 1}`;
    posts.forEach(([src, title, body, comm, up, com], k) => {
      const id = `sig_${++n}`;
      ins(id, runId, src, title, body, comm, up + i * 3, com + i, "{}");
      if (bare) return;
      const pw = 1 + (k + i) % 4, bw = (k + i) % 3;
      const put = (input, num, text = "") => run("INSERT INTO signal_inputs VALUES (?, ?, ?, ?, ?, ?)", id, runId, src, input, num, text);
      put("pain_words", pw, words.slice(0, pw).join(", ")); put("budget_words", bw, ["invoice", "subscription", "team"].slice(0, bw).join(", "));
      put("community", 1, comm); put("money_mentioned", /\$/.test(body) ? 1 : 0, (body.match(/\$\d+\/mo/) || [""])[0]);
      if (src !== "web") { put("upvotes", up + i * 3); put("comments", com + i); }
    });
    listings.forEach(([src, title, rev, ask]) => {
      const id = `sig_${++n}`;
      ins(id, runId, src, title, "For sale.", "", 0, 0, '{"signal_kind":"listing"}');
      if (bare) return;
      run("INSERT INTO signal_inputs VALUES (?, ?, ?, 'revenue', ?, ?)", id, runId, src, rev, `$${rev.toLocaleString("en")}/mo`);
      run("INSERT INTO signal_inputs VALUES (?, ?, ?, 'capital', ?, ?)", id, runId, src, ask, `$${ask.toLocaleString("en")}`);
    });
    if (!bare) {
      for (const [sid, st, cnt, err] of [["hackernews", "ok", 2, ""], ["reddit", i === days.length - 1 ? "failed" : "ok", i === days.length - 1 ? 0 : 2, i === days.length - 1 ? "HTTP 403" : ""], ["web", "ok", 2, ""], ["microns", "ok", 1, ""], ["empireflippers", "partial", 1, "1 page timed out"]])
        // made-up health numbers: returned / with dates / with engagement
        run("INSERT INTO run_sources VALUES (?, ?, ?, ?, ?, ?, ?, ?)", runId, sid, st, cnt, err,
          ...(sid === "hackernews" ? [40, 40, 38] : sid === "reddit" ? [0, 0, 0] : sid === "web" ? [25, 6, 0] : sid === "microns" ? [12, 12, 0] : [9, 9, 9]));
      run("INSERT INTO run_flow VALUES (?, 'heuristic', ?)", runId, JSON.stringify({ pain_urgency: ["pain_words", "upvotes", "comments"], market_demand: ["upvotes", "comments"], willingness_to_pay: ["budget_words"], distribution_access: ["community"], time_to_revenue: ["budget_words"], retention_potential: ["pain_words"], competition_moat: ["pain_words"], build_feasibility: [] }));
    }
  }
  const ideas = [
    ["Invoice chaser for freelancers", "Automatic, polite payment reminders", "Freelancers and small studios", [9.2, 8.1, 8.6, 6.4, 7.9, 8.8, 8.2, 7.1], "sig_1"],
    ["Shift planner for small clinics", "Scheduling that staff can fix from a phone", "Clinics with 5 to 20 staff", [8.4, 7.2, 7.5, 6.1, 6.8, 7.4, 7.0, 8.3], "sig_2"],
    ["Client report builder for agencies", "Monthly reports assembled from connected tools", "Marketing agencies under 15 people", [7.6, 7.9, 8.0, 5.2, 7.5, 6.9, 7.2, 8.6], "sig_3"],
    ["Stock count reconciler", "Finds why counts and the shop system disagree", "Independent retail shops", [7.1, 6.0, 6.6, 6.8, 5.4, 6.2, 6.1, 7.4], "sig_4"],
    ["Quote generator for trades", "Turns site notes into a priced quote", "Plumbers, electricians, builders", [6.3, 6.8, 5.1, 5.9, 6.4, 8.1, 7.3, 5.6], "sig_6"],
    ["Booking add-on for legacy clinic software", "A modern front end over old systems", "Clinics locked into legacy tools", [5.2, 4.8, 5.5, 7.6, 4.1, 3.9, 4.4, 6.0], "sig_5"],
  ];
  for (const [i] of days.entries()) {
    const runId = `run_${i + 1}`, drift = (i - (days.length - 1)) * 0.25;
    ideas.forEach(([title, one, icp, vals, sig], k) => {
      const pid = `pain_${runId}_${k}`, iid = `idea_${runId}_${k}`;
      run("INSERT INTO pain_points (id, run_id, title, summary, target_persona, severity, frequency_signal, existing_workarounds_json, evidence_quotes_json, signal_ids_json, source_urls_json) VALUES (?, ?, ?, 's', ?, 7, '', '[]', '[]', ?, '[]')",
        pid, runId, title, icp, JSON.stringify(runId === last ? [sig] : []));
      const scores = JSON.stringify(C.map((c, j) => ({ criterion_id: c, score: Math.max(1, Math.round((vals[j] + drift + ((k + i + j) % 3 - 1) * 0.2) * 10) / 10), confidence: 0.6, rationale: `Sample rationale for ${c.replaceAll("_", " ")}.` })));
      run("INSERT INTO ideas (id, run_id, pain_point_id, title, one_liner, problem_statement, target_icp, solution_concept, monetization_model, distribution_wedge, mvp_scope, assumptions_json, experiments_json, kill_criteria_json, tags_json, criterion_scores_json, source_urls_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', '[]', '[]', ?, ?, ?, ?)",
        iid, runId, pid, title, one, `People describe this as slow and manual. (${title})`, icp, one + ".", "Monthly subscription per team", "Answer the threads where people complain about it", "One workflow, email only, no integrations", '["b2b","sample"]', scores, JSON.stringify([`https://example.com/post/${sig}`]), `2026-12-${days[i]}T06:01:00Z`);
      if (!bare) {
        run("INSERT INTO idea_inputs VALUES (?, ?, 'pain_words', ?, 'frustrated, manual, hours')", iid, runId, 3 - (k % 3));
        run("INSERT INTO idea_inputs VALUES (?, ?, 'upvotes', ?, '')", iid, runId, 214 - k * 30);
        run("INSERT INTO idea_inputs VALUES (?, ?, 'budget_words', ?, 'invoice, team')", iid, runId, 2 - (k % 2));
        run("INSERT INTO idea_inputs VALUES (?, ?, 'comments', ?, '')", iid, runId, 40 - k * 6);
        run("INSERT INTO idea_inputs VALUES (?, ?, 'post_type', ?, '')", iid, runId, [1, 0.33, 1, -0.5, 0, 1][k % 6]);
        run("INSERT INTO idea_inputs VALUES (?, ?, 'post_age_years', ?, '')", iid, runId, [0.2, 0.8, 1.6, 2.5, 4, 0.1][k % 6]);
        run("INSERT INTO idea_inputs VALUES (?, ?, 'threads', ?, '')", iid, runId, 1 + (k % 4));
        run("INSERT INTO idea_inputs VALUES (?, ?, 'community', ?, '')", iid, runId, 1 + (k % 3));
      }
    });
  }
}

const sqlite = new DatabaseSync(":memory:");
sqlite.exec(readFileSync(new URL("../worker/test/schema.sql", import.meta.url), "utf8"));
seed(sqlite, process.env.SEED === "bare");
const env = { GITHUB_TOKEN: "dev", ALLOWED_ORIGIN: ORIGIN, GOOGLE_CLIENT_ID: CLIENT, ALLOWED_EMAILS: EMAIL + ",friend@example.com", DB: d1(sqlite) };

const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml" };
createServer(async (req, res) => {
  const url = new URL(req.url, ORIGIN);
  try {
    if (url.pathname.startsWith("/api/")) {
      const chunks = []; for await (const c of req) chunks.push(c);
      const r = await worker.fetch(new Request(ORIGIN + req.url, {
        method: req.method, headers: req.headers, body: chunks.length ? Buffer.concat(chunks) : undefined,
      }), env, {}, fetchKeys);
      res.writeHead(r.status, Object.fromEntries(r.headers)); res.end(Buffer.from(await r.arrayBuffer())); return;
    }
    if (url.pathname === "/dev/token") { res.writeHead(200, { "Content-Type": "text/plain" }); res.end(await token(url.searchParams.get("email") || EMAIL)); return; }
    // Point the site at this server instead of the deployed Worker and the real Google client.
    if (url.pathname === "/config.js") { res.writeHead(200, { "Content-Type": TYPES[".js"] }); res.end(`window.OPENMIND_API_URL = ${JSON.stringify(ORIGIN)};`); return; }
    if (url.pathname === "/auth-config.js") {
      res.writeHead(200, { "Content-Type": TYPES[".js"] });
      res.end(`window.OPENMIND_GOOGLE_CLIENT_ID = ${JSON.stringify(CLIENT)};
if (new URLSearchParams(location.search).has("dev_token")) { const x = new XMLHttpRequest(); x.open("GET", "/dev/token" + (new URLSearchParams(location.search).get("dev_token") === "friend" ? "?email=friend@example.com" : ""), false); x.send(); sessionStorage.setItem("om_id_token", x.responseText); }`);
      return;
    }
    const file = normalize(join(DOCS, url.pathname === "/" ? "index.html" : url.pathname));
    if (!file.startsWith(DOCS) || !existsSync(file)) { res.writeHead(404); res.end("not found"); return; }
    res.writeHead(200, { "Content-Type": TYPES[extname(file)] || "application/octet-stream", "Cache-Control": "no-store" });
    res.end(readFileSync(file));
  } catch (e) { console.error(e); res.writeHead(500); res.end(String(e)); }
}).listen(PORT, () => console.log(`OpenMind preview with sample data: ${ORIGIN}/?dev_token=1`));
