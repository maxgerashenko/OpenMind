# OpenMind API (Cloudflare Worker)

Serves `GET /api/ideas` (same flat rows as `docs/data/ideas.csv`, scored with each run's preset) and `GET /api/health` from the D1 database `openmind` via a D1 binding. Reads are public. The only writes are `POST /api/sources`, `PATCH|DELETE /api/sources/:id`, which need a Google ID token (`Authorization: Bearer`) from an email on the allowlist; `GET /api/me` reports whether the token may edit. CORS only for `ALLOWED_ORIGIN` (the GitHub Pages origin).

Built-in presets live in `src/presets.json`, generated from Python: `uv run python scripts/gen_worker_presets.py` (a pytest fails if it drifts).

## Deploy
Automatic: `.github/workflows/deploy-worker.yml` deploys on pushes to `main` that touch `worker/`, writes the Worker URL into `docs/config.js`, and redeploys the site. One-time setup in the browser: create a Cloudflare API token with **Workers Scripts: Edit** and add repo secrets `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` (`4735e5a50676da117b009b2d9551b2d4`). Then run the workflow once from the Actions tab (or merge).

If your Pages origin differs from `https://maxgerashenko.github.io`, edit `ALLOWED_ORIGIN` in `wrangler.toml`.

Tests: `npm test`.

## Sources endpoint

`GET /api/sources` returns the rows of the `sources` table with per-source signal counts and the latest crawl query. After changing the Worker, redeploy it via the Cloudflare MCP/dashboard or the `deploy-worker.yml` workflow. The `sources` table is created and seeded automatically by `Database` (idempotent), or apply the `CREATE TABLE IF NOT EXISTS sources ...` from `src/openmind/storage/db.py` by hand.

## Google sign-in (editing sources)

The site uses Google Identity Services; the Worker (`src/auth.js`) verifies the ID token signature, issuer, audience, expiry and verified email. Two Worker secrets (never committed; they survive `wrangler deploy`):

- `GOOGLE_CLIENT_ID`: the OAuth Web client ID (also public, in `docs/auth-config.js`).
- `ALLOWED_EMAILS`: comma-separated Google emails allowed to edit.

Set them in Cloudflare dashboard, Workers, openmind-api, Settings, Variables and Secrets, or via the Cloudflare MCP. Without them every write returns 401.
