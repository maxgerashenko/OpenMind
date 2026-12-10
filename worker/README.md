# OpenMind read-only API (Cloudflare Worker)

Serves `GET /api/ideas` (same flat rows as `docs/data/ideas.csv`, scored with each run's preset) and `GET /api/health` from the D1 database `openmind` via a D1 binding. No write endpoints; CORS only for `ALLOWED_ORIGIN` (the GitHub Pages origin).

Built-in presets live in `src/presets.json`, generated from Python: `uv run python scripts/gen_worker_presets.py` (a pytest fails if it drifts).

## Deploy (once)
```
cd worker && npm install
npx wrangler login      # opens browser; or export CLOUDFLARE_API_TOKEN (Workers Scripts:Edit)
npx wrangler deploy
```
Copy the printed `https://openmind-api.<subdomain>.workers.dev` URL into `docs/config.js` (`OPENMIND_API_URL`) and merge. Until then the site uses the CSV.

If your Pages origin differs from `https://maxgerashenko.github.io`, edit `ALLOWED_ORIGIN` in `wrangler.toml`.

Tests: `npm test`.
