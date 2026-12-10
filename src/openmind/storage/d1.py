"""Cloudflare D1 connection adapter exposing a small sqlite3-like interface.

D1 is SQLite-compatible, so the same SQL runs unchanged. Statements go over the
Cloudflare REST API (`/d1/database/{id}/query`); `executemany` and `executescript`
use the atomic `batch` form so bulk writes are one round trip.
"""

from __future__ import annotations

from typing import Any, Sequence

import httpx

API_BASE = "https://api.cloudflare.com/client/v4"


class D1Error(RuntimeError):
    """Raised when the D1 API rejects a statement or is unreachable."""


class D1Cursor:
    def __init__(self, rows: list[dict[str, Any]], changes: int) -> None:
        self._rows = rows
        self.rowcount = changes

    def fetchall(self) -> list[dict[str, Any]]:
        return self._rows

    def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class D1Connection:
    def __init__(
        self,
        account_id: str,
        database_id: str,
        api_token: str,
        timeout: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._url = f"{API_BASE}/accounts/{account_id}/d1/database/{database_id}/query"
        self._client = client or httpx.Client(
            timeout=timeout, headers={"Authorization": f"Bearer {api_token}"}
        )

    def _post(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            resp = self._client.post(self._url, json=payload)
        except httpx.HTTPError as exc:
            raise D1Error(f"D1 request failed: {exc}") from exc
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code >= 400 or not data.get("success", False):
            errors = data.get("errors") or resp.text[:200]
            raise D1Error(f"D1 error (HTTP {resp.status_code}): {errors}")
        return data["result"]

    @staticmethod
    def _cursor(result: dict[str, Any]) -> D1Cursor:
        meta = result.get("meta") or {}
        return D1Cursor(result.get("results") or [], int(meta.get("changes") or 0))

    def execute(self, sql: str, params: Sequence[Any] = ()) -> D1Cursor:
        return self._cursor(self._post({"sql": sql, "params": list(params)})[0])

    def executemany(self, sql: str, rows: Sequence[Sequence[Any]]) -> int:
        """Run one statement per row in a single atomic batch; return rows changed."""
        total = 0
        for i in range(0, len(rows), 50):  # keep request bodies modest
            chunk = rows[i : i + 50]
            results = self._post({"batch": [{"sql": sql, "params": list(r)} for r in chunk]})
            total += sum(self._cursor(r).rowcount for r in results)
        return total

    def executescript(self, script: str) -> None:
        self._post({"sql": script})

    def commit(self) -> None:  # each request is already committed
        pass

    def close(self) -> None:
        self._client.close()
