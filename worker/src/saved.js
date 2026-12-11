// Saved ideas and likes. Every row belongs to one user (idea_id + user_email), so one person
// removing their bookmark or like never touches another person's, and an idea itself is never
// deleted from here. The API never returns an email: people appear as a short id, a display name
// and initials. Emails stay in D1 and in the ALLOWED_EMAILS secret.
import { parseAllowlist } from "./auth.js";
import { ApiError } from "./errors.js";

const all = async (db, sql, ...args) => (await db.prepare(sql).bind(...args).all()).results;
const parse = (s, fallback) => { try { return JSON.parse(s); } catch { return fallback; } };

export async function userId(email) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(String(email).toLowerCase()));
  return [...new Uint8Array(d)].slice(0, 6).map(b => b.toString(16).padStart(2, "0")).join("");
}

export const initialsOf = name => {
  const w = String(name).trim().split(/\s+/).filter(Boolean);
  return ((w[0]?.[0] ?? "?") + (w.length > 1 ? w[w.length - 1][0] : "")).toUpperCase();
};

// "m.gerashchenko@x" -> "M Gerashchenko" until the person sets their own display name.
const defaultName = email => {
  const local = String(email).split("@")[0].replace(/[._-]+/g, " ").replace(/\d+/g, " ").trim() || "Editor";
  return local.split(/\s+/).map(w => w[0].toUpperCase() + w.slice(1)).join(" ");
};

// Everyone who is on the allowlist or has ever saved or liked something.
async function loadPeople(db, env) {
  const [profiles, b, l] = await Promise.all([
    all(db, "SELECT user_email, display_name FROM user_profiles"),
    all(db, "SELECT DISTINCT user_email FROM idea_bookmarks"),
    all(db, "SELECT DISTINCT user_email FROM idea_likes"),
  ]);
  const names = new Map(profiles.map(p => [p.user_email, p.display_name]));
  const emails = new Set([...parseAllowlist(env.ALLOWED_EMAILS), ...b.map(r => r.user_email), ...l.map(r => r.user_email)]);
  const byEmail = new Map(), byId = new Map();
  for (const email of [...emails].sort()) {
    const name = names.get(email) ?? defaultName(email);
    const person = { id: await userId(email), name, initials: initialsOf(name) };
    byEmail.set(email, person); byId.set(person.id, person);
  }
  return { byEmail, byId };
}

// All bookmarks and likes in one payload (two people, so it stays small).
export async function getSocial(db, env, email) {
  const [people, marks, likes] = await Promise.all([
    loadPeople(db, env),
    all(db, "SELECT * FROM idea_bookmarks ORDER BY created_at"),
    all(db, "SELECT * FROM idea_likes ORDER BY created_at"),
  ]);
  const who = e => people.byEmail.get(e)?.id;
  const ideas = {};
  const at = id => (ideas[id] ??= { saved: [], liked: [] });
  for (const m of marks) at(m.idea_id).saved.push({
    user: who(m.user_email), created_at: m.created_at, updated_at: m.updated_at,
    note: m.note, labels: parse(m.labels_json, []), links: parse(m.links_json, []),
  });
  for (const l of likes) at(l.idea_id).liked.push({ user: who(l.user_email), created_at: l.created_at });
  const me = people.byEmail.get(email) ?? { id: await userId(email), name: defaultName(email), initials: initialsOf(defaultName(email)) };
  return { me, users: [...people.byEmail.values()], ideas };
}

// A cheap "did anything change?" fingerprint (one query, a few numbers). The site polls this and
// only fetches /api/social when it differs. Bookmarks use updated_at, likes use created_at, and
// counts catch deletions; display names are included so a rename shows up too.
export async function getSocialVersion(db) {
  const r = (await all(db, `SELECT
    (SELECT COUNT(*) || ':' || COALESCE(MAX(updated_at), '') FROM idea_bookmarks) AS b,
    (SELECT COUNT(*) || ':' || COALESCE(MAX(created_at), '') FROM idea_likes) AS l,
    (SELECT COALESCE(GROUP_CONCAT(display_name, '|'), '') FROM user_profiles) AS p`))[0];
  return { version: `${r.b}/${r.l}/${r.p}` };
}

function cleanBookmark(body) {
  if (body === null || typeof body !== "object" || Array.isArray(body)) throw new ApiError(400, "JSON object expected");
  const out = {};
  if ("note" in body) {
    if (typeof body.note !== "string" || body.note.length > 2000) throw new ApiError(400, "note must be text up to 2000 characters");
    out.note = body.note;
  }
  if ("labels" in body) {
    if (!Array.isArray(body.labels) || body.labels.length > 8 || body.labels.some(x => typeof x !== "string" || !x.trim() || x.trim().length > 30))
      throw new ApiError(400, "labels: up to 8, each 1-30 characters");
    out.labels = [...new Set(body.labels.map(x => x.trim()))];
  }
  if ("links" in body) {
    const bad = x => !x || typeof x.url !== "string" || !/^https?:\/\/[^\s]+$/i.test(x.url) || x.url.length > 300
      || (x.title != null && (typeof x.title !== "string" || x.title.length > 80));
    if (!Array.isArray(body.links) || body.links.length > 10 || body.links.some(bad))
      throw new ApiError(400, "links: up to 10, each with an http(s) url and an optional title up to 80 characters");
    out.links = body.links.map(x => ({ title: (x.title ?? "").trim(), url: x.url }));
  }
  return out;
}

async function requireIdea(db, ideaId) {
  const r = await all(db, "SELECT id FROM ideas WHERE id = ?", ideaId);
  if (!r.length) throw new ApiError(404, "idea not found");
}

// PUT /api/saved/:id  (save, or update my note/labels/links)   DELETE: remove only my bookmark
export async function putBookmark(db, ideaId, email, body) {
  await requireIdea(db, ideaId);
  const v = cleanBookmark(body ?? {});
  const now = new Date().toISOString();
  const cur = (await all(db, "SELECT * FROM idea_bookmarks WHERE idea_id = ? AND user_email = ?", ideaId, email))[0];
  const row = {
    note: v.note ?? cur?.note ?? "",
    labels_json: JSON.stringify(v.labels ?? parse(cur?.labels_json, [])),
    links_json: JSON.stringify(v.links ?? parse(cur?.links_json, [])),
  };
  if (cur) await db.prepare("UPDATE idea_bookmarks SET note = ?, labels_json = ?, links_json = ?, updated_at = ? WHERE idea_id = ? AND user_email = ?")
    .bind(row.note, row.labels_json, row.links_json, now, ideaId, email).run();
  else await db.prepare("INSERT OR IGNORE INTO idea_bookmarks (idea_id, user_email, created_at, updated_at, note, labels_json, links_json) VALUES (?, ?, ?, ?, ?, ?, ?)")
    .bind(ideaId, email, now, now, row.note, row.labels_json, row.links_json).run();
  return { ok: true, created: !cur };
}

export async function deleteBookmark(db, ideaId, email) {
  const r = await db.prepare("DELETE FROM idea_bookmarks WHERE idea_id = ? AND user_email = ?").bind(ideaId, email).run();
  return { ok: true, removed: !!r.meta?.changes };
}

export async function putLike(db, ideaId, email) {
  await requireIdea(db, ideaId);
  const r = await db.prepare("INSERT OR IGNORE INTO idea_likes (idea_id, user_email, created_at) VALUES (?, ?, ?)")
    .bind(ideaId, email, new Date().toISOString()).run();
  return { ok: true, created: !!r.meta?.changes };
}

export async function deleteLike(db, ideaId, email) {
  const r = await db.prepare("DELETE FROM idea_likes WHERE idea_id = ? AND user_email = ?").bind(ideaId, email).run();
  return { ok: true, removed: !!r.meta?.changes };
}

export async function putProfile(db, email, body) {
  const n = typeof body?.display_name === "string" ? body.display_name.trim() : "";
  if (!n || n.length > 30 || /@/.test(n)) throw new ApiError(400, "display name: 1-30 characters, not an email address");
  await db.prepare("INSERT INTO user_profiles (user_email, display_name) VALUES (?, ?) ON CONFLICT(user_email) DO UPDATE SET display_name = excluded.display_name")
    .bind(email, n).run();
  return { ok: true };
}
