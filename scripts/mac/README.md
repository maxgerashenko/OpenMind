# Nightly crawl on your Mac

The Mac pulls its work from the Worker API (`/api/runner/*`, its own key). Nothing connects *to* the Mac, so no tunnel is needed, and the Mac has no Cloudflare token and no direct database access.

```
site "Run crawl"  ->  Worker stores `crawl_request`  ->  Mac polls the Worker every 5 min  ->  crawls into a temp local DB  ->  uploads raw signals first, then results  ->  site
```

* **Nightly:** the same poll also checks for the 1:00 AM New York slot. If the Mac was asleep at 1:00, it runs the missed slot when it wakes (once per night).
* **Run crawl button:** the site shows "Waiting for the Mac…" until the next poll; "(Mac offline)" if the Mac has not polled for 15 minutes. The request waits.
* **Mac off or asleep:** nothing runs. Keep it on and awake, or accept the delay.
* **LLM:** `OPENMIND_LLM_PROVIDER=claude_code` runs `claude -p` (Claude Code, headless, no tools) on your Claude subscription; API-key variables are stripped so it never bills the API. Use `ollama` for a local model, `heuristic` for no LLM. The run records which one was used.
* **Secrets:** runner key, Reddit secret and the optional Claude token live in the macOS Keychain (`openmind-*`), entered through hidden dialogs by `install.sh`. The Worker URL is in `~/.config/openmind/env`. Nothing is committed.
* **Fallback:** the GitHub workflow `daily-crawl.yml` can still be started by hand. Set the Worker variable `CRAWL_BACKEND=github` to make the site button use it instead.

Install: `bash scripts/mac/install.sh` (needs `uv` and `claude` on the Mac, and `claude` logged in). Stop: `bash scripts/mac/uninstall.sh`. Log: `~/Library/Logs/openmind-runner.log`.
