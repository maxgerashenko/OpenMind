# Nightly crawl on your Mac

The site starts the crawl on your Mac through a Cloudflare Tunnel; the Mac sends results back through the Worker API (`/api/runner/*`). The Mac has no Cloudflare database token. There is no polling.

```
site "Run crawl" -> Worker saves a request -> Worker calls https://openmind-mac.<your domain>/run-now (key) -> tunnel -> local server on the Mac
Mac crawls into a temp local DB -> uploads raw signals first, then results -> Worker API (own key) -> site
```

* **Starts at:** 1:00 AM New York (written in the Mac's own clock by `install.sh`), at login, and when the site calls through the tunnel. If the Mac is asleep at 1:00 the crawl runs on wake. If it is off, a request waits until the Mac is on and you log in.
* **Overnight backfill:** a second job (`com.openmind.backfill`) runs every hour at :05 and crawls one 7-day slice of history (Hacker News) when it is 1:00-8:00 AM New York. The 1:00 nightly crawl does the first slice, the hourly job does about six more, so roughly 7 a night and 4 nights for 6 months. Slices wait 55 min apart; a rate limit (429/403) doubles the wait and halves the slice. Log: `~/Library/Logs/openmind-backfill.log`. Test: `bash scripts/mac/run.sh mac-backfill --force`.
* **Local server:** `openmind mac-serve` listens on `127.0.0.1:8787` only. Its one action, `POST /run-now`, needs the trigger key and cannot take parameters.
* **Tunnel:** `cloudflared` runs the tunnel `openmind-mac` from the token in the Keychain.
* **LLM:** `OPENMIND_LLM_PROVIDER=claude_code` runs `claude -p` (Claude Code, headless, no tools) on your Claude subscription; API-key variables are stripped. Use `ollama` for a local model, `heuristic` for none. Each run records which one was used.
* **Secrets:** runner key, trigger key, tunnel token, Reddit secret and the optional Claude token live in the macOS Keychain (`openmind-*`). The Worker URL is in `~/.config/openmind/env`. Nothing is committed.
* **Fallback:** the GitHub workflow `daily-crawl.yml` can be started by hand. Set the Worker variable `CRAWL_BACKEND=github` to make the site button use it.

Install from a clone **outside** Documents, Desktop and Downloads (for example `~/openmind`): macOS blocks background jobs from reading those folders. Then `bash scripts/mac/install.sh` (needs `uv`, `cloudflared` and a logged-in `claude`). Stop: `bash scripts/mac/uninstall.sh`. Logs: `~/Library/Logs/openmind-*.log`. Test now: `bash scripts/mac/run.sh mac-run --force`. One source only: `bash scripts/mac/run.sh mac-run --force --sources trustmrr`.
