import { test } from "node:test";
import assert from "node:assert/strict";
import worker, { validateSource } from "../src/index.js";
import { resetKeyCache } from "../src/auth.js";

const ORIGIN = "https://maxgerashenko.github.io";
const CLIENT = "client-123.apps.googleusercontent.com";
const b64 = o => Buffer.from(typeof o === "string" ? o : JSON.stringify(o)).toString("base64url");

const { publicKey, privateKey } = await crypto.subtle.generateKey(
  { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
const jwk = { ...(await crypto.subtle.exportKey("jwk", publicKey)), kid: "k1" };
const fetchKeys = async () => new Response(JSON.stringify({ keys: [jwk] }));

async function token(over = {}, signWith = privateKey) {
  const head = b64({ alg: "RS256", kid: "k1" });
  const body = b64({ iss: "https://accounts.google.com", aud: CLIENT, email: "Me@Example.com", email_verified: true,
    exp: Math.floor(Date.now() / 1000) + 600, ...over });
  const sig = Buffer.from(await crypto.subtle.sign("RSASSA-PKCS1-v1_5", signWith, new TextEncoder().encode(`${head}.${body}`))).toString("base64url");
  return `${head}.${body}.${sig}`;
}

function makeEnv() {
  const calls = [];
  const db = { prepare: sql => ({ bind: (...args) => ({ run: async () => { calls.push({ sql, args }); return { meta: { changes: 1 } }; } }) }) };
  return { env: { ALLOWED_ORIGIN: ORIGIN, GOOGLE_CLIENT_ID: CLIENT, ALLOWED_EMAILS: "me@example.com, other@example.com", DB: db }, calls };
}
const req = (method, path, tok, body) => new Request("https://w" + path, {
  method, headers: { Origin: ORIGIN, ...(tok ? { Authorization: "Bearer " + tok } : {}), "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});
const call = (r, env) => worker.fetch(r, env, {}, fetchKeys);

test("anonymous and bad tokens cannot write", async () => {
  resetKeyCache();
  const { env, calls } = makeEnv();
  const body = { id: "foo", name: "Foo" };
  assert.equal((await call(req("POST", "/api/sources", null, body), env)).status, 401);
  assert.equal((await call(req("POST", "/api/sources", "a.b.c", body), env)).status, 401);
  const other = (await crypto.subtle.generateKey({ name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign"])).privateKey;
  assert.equal((await call(req("POST", "/api/sources", await token({}, other), body), env)).status, 401);
  assert.equal((await call(req("POST", "/api/sources", await token({ aud: "evil" }), body), env)).status, 401);
  assert.equal((await call(req("POST", "/api/sources", await token({ exp: 1 }), body), env)).status, 401);
  assert.equal((await call(req("POST", "/api/sources", await token({ email_verified: false }), body), env)).status, 401);
  assert.equal((await call(req("POST", "/api/sources", await token({ email: "stranger@example.com" }), body), env)).status, 401);
  assert.equal(calls.length, 0);
});

test("wrong origin is refused even with a valid token", async () => {
  const { env } = makeEnv();
  const r = new Request("https://w/api/sources", { method: "POST", headers: { Origin: "https://evil.example", Authorization: "Bearer " + await token() }, body: "{}" });
  assert.equal((await call(r, env)).status, 403);
});

test("allowed user can add, toggle and delete with parameterized SQL", async () => {
  const { env, calls } = makeEnv();
  const t = await token();
  assert.equal((await call(req("POST", "/api/sources", t, { id: "my-src", name: "My", url: "https://x.example" }), env)).status, 201);
  assert.match(calls[0].sql, /VALUES \(\?, \?, \?, \?, \?, '\{\}', \?\)/);
  assert.equal((await call(req("PATCH", "/api/sources/my-src", t, { enabled: false }), env)).status, 200);
  assert.deepEqual(calls[1].args, [0, "my-src"]);
  assert.equal((await call(req("DELETE", "/api/sources/my-src", t), env)).status, 200);
  const me = await call(req("GET", "/api/me", t), env);
  assert.deepEqual(await me.json(), { can_edit: true, email: "me@example.com" });
  const anon = await call(req("GET", "/api/me"), env);
  assert.equal((await anon.json()).can_edit, false);
});

test("validateSource rejects bad input", () => {
  assert.ok(validateSource({ id: "A b", name: "x" }).error);
  assert.ok(validateSource({ id: "ok", name: "x", url: "javascript:alert(1)" }).error);
  assert.ok(validateSource({ id: "ok", name: "" }).error);
  assert.ok(validateSource({ enabled: "yes" }, true).error);
  assert.ok(validateSource({ id: "ok", name: "x", url: "https://a.b" }).value);
});

test("reads need a valid sign-in; only health is public", async () => {
  const { env } = makeEnv();
  env.DB = { prepare: () => ({ all: async () => ({ results: [] }) }) };
  for (const path of ["/api/ideas", "/api/sources", "/api/methodology"]) {
    assert.equal((await call(req("GET", path), env)).status, 401, path);
    assert.equal((await call(req("GET", path, await token({ email: "stranger@example.com" })), env)).status, 401, path);
  }
  assert.equal((await call(req("GET", "/api/health"), env)).status, 200);
  const ok = await call(req("GET", "/api/methodology", await token()), env);
  assert.equal(ok.status, 200);
  assert.equal(ok.headers.get("Cache-Control"), "private, no-store");
});
