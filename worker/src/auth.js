// Google ID-token verification (Google Identity Services) for the write endpoints.
// Checks signature (RS256 against Google's published keys), issuer, audience, expiry and
// verified email, then matches the email against an allowlist kept in a Worker secret.
const JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs";
const ISSUERS = ["https://accounts.google.com", "accounts.google.com"];

let jwksCache = { keys: null, expires: 0 };

async function getKeys(fetchImpl = fetch) {
  if (jwksCache.keys && Date.now() < jwksCache.expires) return jwksCache.keys;
  const resp = await fetchImpl(JWKS_URL);
  if (!resp.ok) throw new Error("could not fetch Google keys");
  const { keys } = await resp.json();
  jwksCache = { keys, expires: Date.now() + 3600_000 };
  return keys;
}

export function resetKeyCache() { jwksCache = { keys: null, expires: 0 }; }

const b64urlToBytes = s => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(s.length / 4) * 4, "=")), c => c.charCodeAt(0));
const b64urlToJson = s => JSON.parse(new TextDecoder().decode(b64urlToBytes(s)));

export function parseAllowlist(raw) {
  return new Set(String(raw ?? "").split(/[,\s]+/).map(e => e.trim().toLowerCase()).filter(Boolean));
}

// Returns the verified email, or null for any failure (never throws on bad input).
export async function verifyGoogleToken(token, env, fetchImpl = fetch) {
  try {
    if (!token || !env.GOOGLE_CLIENT_ID) return null;
    const parts = token.split(".");
    if (parts.length !== 3) return null;
    const header = b64urlToJson(parts[0]);
    if (header.alg !== "RS256") return null;
    const jwk = (await getKeys(fetchImpl)).find(k => k.kid === header.kid);
    if (!jwk) return null;
    const key = await crypto.subtle.importKey("jwk", jwk, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
    const ok = await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, b64urlToBytes(parts[2]),
      new TextEncoder().encode(parts[0] + "." + parts[1]));
    if (!ok) return null;
    const p = b64urlToJson(parts[1]);
    const now = Math.floor(Date.now() / 1000);
    if (!ISSUERS.includes(p.iss) || p.aud !== env.GOOGLE_CLIENT_ID) return null;
    if (typeof p.exp !== "number" || p.exp < now - 30) return null;
    if (p.email_verified !== true && p.email_verified !== "true") return null;
    return typeof p.email === "string" ? p.email.toLowerCase() : null;
  } catch {
    return null;
  }
}

// Returns the email when the request carries a valid token for an allowlisted user, else null.
export async function authorize(request, env, fetchImpl = fetch) {
  const m = /^Bearer (.+)$/.exec(request.headers.get("Authorization") ?? "");
  if (!m) return null;
  const email = await verifyGoogleToken(m[1], env, fetchImpl);
  return email && parseAllowlist(env.ALLOWED_EMAILS).has(email) ? email : null;
}
