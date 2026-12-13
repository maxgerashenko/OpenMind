"""TrustMRR crawler, built on TrustMRR's official API (https://trustmrr.com/docs/api).

TrustMRR's Terms of Service forbid scraping its pages and "systematically reconstruct[ing]" its
database, and its API Acceptable Use Policy allows an API key for "private acquisition research,
internal analysis, and internal tools". So this crawler:

* never reads the HTML pages; it only calls the documented `GET /api/v1/startups` list endpoint
  with the owner's API key (10 startups a page, no per-startup detail calls);
* stays under the documented limit (10 requests a minute for a standard key): at least
  MIN_INTERVAL seconds between requests, plus the API's own X-RateLimit headers are honoured;
* takes only a small slice per run (`pages_per_run`, default 10 pages = 100 startups), and the seed
  row limits it to startups listed for sale (`on_sale_only`), rotating by date;
* stops at the first 401/403/429 and reports it (never retries around a block);
* keeps the data internal: it is stored as listing signals (never used for pain-point
  extraction) and is not part of the public CSV export.

No key = "TrustMRR is not connected", the same way Reddit behaves without credentials.
"""

import asyncio
from datetime import date, datetime
import logging
import random

import httpx

from openmind.discovery.base import BaseCrawler
from openmind.models import RawSignal, SignalKind, SourceType

logger = logging.getLogger(__name__)

API_URL = "https://trustmrr.com/api/v1/startups"
PAGE_SIZE = 10  # API maximum
NOT_CONNECTED = (
    "TrustMRR is not connected: add the TRUSTMRR_API_KEY secret (a key starting with tmrr_) "
    "to enable this source."
)


def _usd(cents: object) -> float | None:
    """API money is USD cents; metadata is USD."""
    return round(cents / 100, 2) if isinstance(cents, (int, float)) and not isinstance(cents, bool) else None


class TrustMRRCrawler(BaseCrawler):
    source_type = SourceType.TRUSTMRR

    MIN_INTERVAL = 7.0     # seconds between requests: under 10 a minute, the standard key's limit
    JITTER = 8.0           # plus up to this much random: 7 to 15 s between requests, never faster
    DEFAULT_PAGES = 10     # pages per run (100 startups, under 3 minutes): small volume until TrustMRR confirms
    DEFAULT_TOTAL = 3000   # catalogue size at 2026-12-13 (live meta.total); meta.total replaces it after the first answer

    def __init__(self, user_agent: str, timeout: float = 20.0, api_key: str = "") -> None:
        super().__init__(user_agent, timeout)
        self.api_key = api_key.strip()
        self.sleep = asyncio.sleep  # replaced in tests
        # Where the next run should start: set by crawl(), saved by the pipeline as the source's
        # page cursor, so every run (nightly or extra) continues with startups it has not read.
        self.next_cursor: int | None = None

    def _start_page(self, pages: int, total: int, today: date | None = None, hour: int = 0) -> int:
        """Rotate through the catalogue: each day continues where the previous day's slice ended, and
        `hour` (0 to 23) moves a further slice along so two runs in one day do not repeat each other."""
        all_pages = max(1, -(-total // PAGE_SIZE))
        return (((today or date.today()).toordinal() * pages) + hour * pages) % all_pages + 1

    @staticmethod
    def _gap(config: dict) -> tuple[int, int]:
        """(low, high) pages to skip between one run's end and the next run's start. Default 2 to 10."""
        raw = config.get("page_gap")
        try:
            lo, hi = int(raw[0]), int(raw[1])
        except (TypeError, ValueError, IndexError, KeyError):
            lo, hi = 2, 10
        lo = max(0, lo)
        return lo, max(lo, hi)

    def to_signal(self, row: dict, query: str) -> RawSignal | None:
        slug = str(row.get("slug") or "").strip()
        name = str(row.get("name") or "").strip()
        if not slug or not name:
            return None
        rev = row.get("revenue") if isinstance(row.get("revenue"), dict) else {}
        monthly = _usd(rev.get("last30Days"))
        asking = _usd(row.get("askingPrice"))
        margin = row.get("profitMarginLast30Days")
        profit = round(monthly * margin / 100, 2) if monthly is not None and isinstance(margin, (int, float)) else None
        category = row.get("category")
        facts = [f"{name}: verified revenue startup"]
        if category:
            facts.append(f"category {category}")
        if monthly is not None:
            facts.append(f"${monthly:,.0f} revenue in the last 30 days")
        if asking:
            facts.append(f"for sale at ${asking:,.0f}")
        body = ". ".join(filter(None, [str(row.get("description") or "").strip(), "; ".join(facts)]))
        meta = {
            "signal_kind": SignalKind.LISTING,
            "category": category,
            "monthly_revenue": monthly,
            "mrr": _usd(rev.get("mrr")),
            "total_revenue": _usd(rev.get("total")),
            "monthly_profit": profit,
            "asking_price": asking,
            "multiple": row.get("multiple"),
            "customer_count": row.get("customers"),
            "active_subscriptions": row.get("activeSubscriptions"),
            "growth_30d": row.get("growth30d"),
            "visitors_30d": row.get("visitorsLast30Days"),
            "rank": row.get("rank"),
            "on_sale": row.get("onSale"),
            "first_listed_for_sale_at": row.get("firstListedForSaleAt"),
            "founded": row.get("foundedDate"),
            "country": row.get("country"),
            "payment_provider": row.get("paymentProvider"),
            "target_audience": row.get("targetAudience"),
            "website": row.get("website"),
            "x_handle": row.get("xHandle"),
        }
        return RawSignal(
            source=self.source_type,
            external_id=slug,                                   # dedupe key: source + slug
            title=f"{name} ({category})" if category else name,
            body=body[:2000],
            url=f"https://trustmrr.com/startup/{slug}",
            author=str(row.get("xHandle") or ""),
            community="trustmrr",
            # No publish date on purpose: this is a snapshot of the directory, not a feed. A dated
            # signal would be dropped by the since-last-run cut. Dates stay in metadata.
            published_at=None,
            query=query,
            metadata={k: v for k, v in meta.items() if v is not None},
        )

    async def _pause(self, resp: httpx.Response | None) -> None:
        wait = self.MIN_INTERVAL + random.uniform(0, self.JITTER)
        if resp is not None:
            try:
                remaining = int(resp.headers.get("X-RateLimit-Remaining", "9"))
                reset = int(resp.headers.get("X-RateLimit-Reset", "0"))
            except ValueError:
                remaining, reset = 9, 0
            if remaining <= 1 and reset:
                import time
                wait = max(wait, min(90.0, reset - time.time() + 1))
        await self.sleep(wait)

    async def crawl(self, client, query, limit=15, **kwargs):
        if not self.api_key:
            self.errors.append(NOT_CONNECTED)
            return []
        config = kwargs.get("config") if isinstance(kwargs.get("config"), dict) else {}
        try:
            pages = max(1, min(200, int(config.get("pages_per_run") or self.DEFAULT_PAGES)))
        except (TypeError, ValueError):
            pages = self.DEFAULT_PAGES
        excluded = {str(c).strip().lower() for c in config.get("exclude_categories") or []}
        params_extra = {}
        if config.get("on_sale_only"):
            params_extra["onSale"] = "true"
        total = self.DEFAULT_TOTAL
        if str(config.get("start_page") or "").isdigit():
            page = int(config["start_page"])
        elif str(config.get("cursor") or "").isdigit():
            page = max(1, int(config["cursor"]))  # continue after the previous run
        else:
            page = self._start_page(pages, total, hour=datetime.now().hour)
        gap_lo, gap_hi = self._gap(config)
        self.next_cursor = None
        last_ok = None
        out: list[RawSignal] = []
        seen: set[str] = set()
        visited: set[int] = set()
        resp = None
        for _ in range(pages):
            if page in visited:
                break
            visited.add(page)
            if len(visited) > 1:  # pace every request after the first
                await self._pause(resp)
            try:
                resp = await client.get(
                    API_URL,
                    params={"page": page, "limit": PAGE_SIZE, "sort": "revenue-desc", **params_extra},
                    headers={"User-Agent": self.user_agent, "Accept": "application/json",
                             "Authorization": f"Bearer {self.api_key}"},
                    timeout=self.timeout,
                )
            except Exception as exc:
                logger.warning("trustmrr request failed: %s", exc.__class__.__name__)
                self.note_error(exc)
                break
            if resp.status_code in (401, 403, 429):
                # Blocked or rate limited: stop here, never retry or work around it.
                reason = "API key rejected" if resp.status_code == 401 else "rate limited or API access disabled"
                self.errors.append(f"TrustMRR HTTP {resp.status_code}: {reason}; stopped after {len(out)} startups")
                break
            try:
                resp.raise_for_status()
                body = resp.json()
            except Exception as exc:
                self.note_error(exc)
                break
            last_ok = page
            rows = body.get("data") if isinstance(body, dict) else None
            meta = (body.get("meta") if isinstance(body, dict) else None) or {}
            for row in rows or []:
                if excluded and str(row.get("category") or "").lower() in excluded:
                    continue  # categories Max does not want: dropped before anything is stored
                sig = self.to_signal(row, query) if isinstance(row, dict) else None
                if sig and sig.external_id not in seen:
                    seen.add(sig.external_id)
                    out.append(sig)
            if isinstance(meta.get("total"), int) and meta["total"] > 0:
                total = meta["total"]
            if not rows or meta.get("hasMore") is False:
                page = 1  # end of the directory: wrap round to the top
            else:
                page += 1
        if last_ok is not None:
            # Next run starts a random 2 to 10 pages past where this one stopped (config page_gap),
            # wrapping round the catalogue, so runs keep landing on startups not read yet.
            all_pages = max(1, -(-total // PAGE_SIZE))
            if page == 1:  # reached the end of the directory
                self.next_cursor = 1 + random.randint(0, gap_hi - 1)
            else:
                self.next_cursor = (page - 1 + random.randint(gap_lo, gap_hi)) % all_pages + 1
        return out
