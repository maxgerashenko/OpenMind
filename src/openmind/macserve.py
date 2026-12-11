"""Local "start now" server for the Mac. The Worker reaches it through a Cloudflare Tunnel.

Listens on localhost only. The one action it offers (POST /run-now) needs the trigger key and only
starts the same crawl the schedule would: it cannot run commands, read files or take parameters.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import sys
import threading
from typing import Callable


def make_server(run_job: Callable[[], str], key: str, host: str = "127.0.0.1", port: int = 8787) -> ThreadingHTTPServer:
    busy = threading.Lock()

    def work() -> None:
        try:
            print(run_job(), flush=True)
        except Exception as exc:  # keep the server alive; the Worker already has the failure state
            print(f"crawl failed: {str(exc)[:200]}", file=sys.stderr, flush=True)
        finally:
            busy.release()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._send(200, {"ok": True}) if self.path == "/health" else self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/run-now":
                return self._send(404, {"error": "not found"})
            got = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            if not hmac.compare_digest(got.encode(), key.encode()):
                return self._send(401, {"error": "unauthorized"})
            if not busy.acquire(blocking=False):
                return self._send(409, {"error": "a crawl is already running"})
            threading.Thread(target=work, daemon=True).start()
            self._send(202, {"started": True})

        def log_message(self, *args) -> None:  # never log headers or keys
            pass

    return ThreadingHTTPServer((host, port), Handler)


def serve(run_job: Callable[[], str], key: str, host: str = "127.0.0.1", port: int = 8787) -> None:
    server = make_server(run_job, key, host, port)
    print(f"Listening on {host}:{port}", flush=True)
    server.serve_forever()
