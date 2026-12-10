# OpenMind read-only API (Cloudflare Worker)

Serves `GET /api/ideas` (same flat rows as `docs/data/ideas.csv`, scored with each run's preset) and `GET /api/health` from the D1 database `openmind` via a D1 binding. No write endpoints; CORS only for `ALLOWED_ORIGIN` (the GitHub Pages origin).

Built-in presets live in `src/presets.json`, generated from Python: `uv run python scripts/gen_worker_presets.py` (a pytest fails if it drifts).

## Deploy
Automatic: `.github/workflows/deploy-worker.yml` deploys on pushes to `main` that touch `worker/`, writes the Worker URL into `docs/config.js`, and redeploys the site. One-time setup in the browser: create a Cloudflare API token with **Workers Scripts: Edit** and add repo secrets `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` (`4735e5a50676da117b009b2d9551b2d4`). Then run the workflow once from the Actions tab (or merge).

If your Pages origin differs from `https://maxgerashenko.github.io`, edit `ALLOWED_ORIGIN` in `wrangler.toml`.

Tests: `npm test`.
