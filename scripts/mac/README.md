# Nightly crawl on your Mac

The Mac pulls its work from Cloudflare D1. Nothing connects *to* the Mac, so no tunnel is needed.

```
site "Run crawl"  ->  Worker writes `crawl_request` in D1  ->  Mac polls D1 every 5 min  ->  crawl  ->  results + status in D1  ->  site
```

* **Nightly:** the same poll also checks for the 1:00 AM New York slot. If the Mac was asleep at 1:00, it runs the missed slot when it wakes (once per night).
* **Run crawl button:** the site shows "Waiting for the Mac…" until the next poll; "(Mac offline)" if the Mac has not polled for 15 minutes. The request waits.
* **Mac off or asleep:** nothing runs. Keep it on and awake, or accept the delay.
* **LLM:** `OPENMIND_LLM_PROVIDER=claude_code` runs `claude -p` (Claude Code, headless, no tools) on your Claude subscription; API-key variables are stripped so it never bills the API. Use `ollama` for a local model, `heuristic` for no LLM. The run records which one was used.
* **Secrets:** D1 token, Reddit secret and the optional Claude token live in the macOS Keychain (`openmind-*`), entered through hidden dialogs by `install.sh`. Non-secret ids are in `~/.config/openmind/env`. Nothing is committed.
* **Fallback:** the GitHub workflow `daily-crawl.yml` can still be started by hand. Set the Worker variable `CRAWL_BACKEND=github` to make the site button use it instead.

Install: `bash scripts/mac/install.sh` (needs `uv` and `claude` on the Mac, and `claude` logged in). Stop: `bash scripts/mac/uninstall.sh`. Log: `~/Library/Logs/openmind-runner.log`.
