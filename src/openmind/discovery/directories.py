"""Directory crawlers: what founders are building (Y Combinator companies, Build in Public projects).

Neither is user voice and neither is a for-sale listing, so both stay out of pain-point
extraction: YC companies are tagged signal_kind "company", Build in Public projects "promo"
(a maker presenting their own product).

Neither source gives a date that is safe to cut on, so signals carry no publish date and "new"
means "not stored before": the pipeline drops every (source, external_id) an earlier run saved.
"""

from datetime import datetime, timedelta, timezone
import logging
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from openmind.discovery.base import BaseCrawler
from openmind.models import RawSignal, SignalKind, SourceType

logger = logging.getLogger(__name__)


class YCombinatorCrawler(BaseCrawler):
    """Y Combinator's public company directory, read from the yc-oss mirror on GitHub.

    ONE request for one ready-made JSON file (about 6,400 launched companies, refreshed daily by the
    yc-oss/api project from YC's public search index). ycombinator.com itself is never requested:
    its terms forbid scraping and its robots.txt disallows /companies?* queries.

    The mirror can list a company a day or more after its launch date, so that date is kept in
    metadata (`launched_at`) and NOT used as published_at: a since-last-run cutoff on it would drop
    late arrivals for good. External id = YC's own company id.

    After the first load only companies launched since the last crawl, minus OVERLAP_DAYS, are
    returned (a company without a launch date is always returned). The overlap covers the mirror's
    delay; repeats inside it are dropped by the (source, id) rule. `openmind crawl --full` reads all.
    """

    source_type = SourceType.Y_COMBINATOR
    DATA_URL = "https://raw.githubusercontent.com/yc-oss/api/main/companies/all.json"
    OVERLAP_DAYS = 14

    def __init__(self, user_agent: str, timeout: float = 20.0) -> None:
        super().__init__(user_agent, timeout)
        self.directory: list[RawSignal] = []

    def parse_companies(self, data: object, query: str, newer_than: datetime | None = None) -> list[RawSignal]:
        out: list[RawSignal] = []
        seen: set[str] = set()
        for rec in data if isinstance(data, list) else []:
            if not isinstance(rec, dict):
                continue
            cid, name = rec.get("id"), str(rec.get("name") or "").strip()
            if cid is None or not name or str(cid) in seen:
                continue
            seen.add(str(cid))
            one_liner = str(rec.get("one_liner") or "").strip()
            launched = rec.get("launched_at")
            has_date = isinstance(launched, (int, float)) and not isinstance(launched, bool) and launched > 0
            if newer_than and has_date and datetime.fromtimestamp(launched, tz=timezone.utc) <= newer_than:
                continue
            meta = {
                "signal_kind": SignalKind.COMPANY,
                "batch": rec.get("batch"),
                "status": rec.get("status"),
                "stage": rec.get("stage"),
                "industry": rec.get("industry"),
                "subindustry": rec.get("subindustry"),
                "tags": rec.get("tags") or None,
                "team_size": rec.get("team_size"),
                "website": rec.get("website") or None,
                "locations": rec.get("all_locations") or None,
                "top_company": rec.get("top_company"),
                "is_hiring": rec.get("isHiring"),
                "launched_at": (
                    datetime.fromtimestamp(launched, tz=timezone.utc).isoformat()
                    if has_date else None
                ),
            }
            out.append(RawSignal(
                source=self.source_type,
                external_id=str(cid),
                title=(f"{name}: {one_liner}" if one_liner else name)[:300],
                body=str(rec.get("long_description") or one_liner).strip()[:2000],
                url=str(rec.get("url") or "") or f"https://www.ycombinator.com/companies/{rec.get('slug') or cid}",
                community=self.source_type.value,
                query=query,
                metadata={k: v for k, v in meta.items() if v is not None},
            ))
        return out

    async def crawl(self, client, query, limit=15, **kwargs):
        config = kwargs.get("config") or {}
        try:
            resp = await client.get(
                str(config.get("data_url") or self.DATA_URL),
                headers={"User-Agent": self.user_agent, "Accept": "application/json"},
                timeout=max(self.timeout, 60.0),  # one 11 MB file
                follow_redirects=True,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            logger.warning("%s crawl failed: %s", self.source_type.value, exc)
            self.note_error(exc)
            return []
        newer_than = None
        try:
            since = datetime.fromisoformat(str(config["since"])) if config.get("since") else None
        except ValueError:
            since = None
        if since:
            since = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
            newer_than = since - timedelta(days=self.OVERLAP_DAYS)
        # The whole directory stays in memory for this run: the pipeline matches new ideas against
        # it (funded companies in the idea's niche) even when only recent launches are returned.
        self.directory = self.parse_companies(data, query)
        if newer_than is None:
            return list(self.directory)
        return self.parse_companies(data, query, newer_than)


class BuildInPublicCrawler(BaseCrawler):
    """buildinpublic.com/projects: maker projects, 24 a page, newest first (about 39 pages).

    Small and polite: each run reads page 1 (the newest projects) plus the next few older pages
    from a saved page cursor, `pages_per_run` pages in all (default 3, never more than
    MAX_PAGES_PER_RUN). The cursor moves on each run and starts over at page 2 after the last
    page, so the whole list is covered over about three weeks and then only new projects are added.
    The shared PoliteClient waits a random 1-3 s between pages. A 429/403 or any failed page stops
    the run, is reported and is never retried or bypassed; the cursor then stays on that page.
    The site's robots.txt has no rules and no terms page exists (checked 2026-12-13).
    External id = "<maker handle>/<project slug>" from the project's own URL.
    """

    source_type = SourceType.BUILD_IN_PUBLIC
    BASE_URL = "https://buildinpublic.com"
    DEFAULT_PAGES_PER_RUN = 3
    MAX_PAGES_PER_RUN = 10

    def __init__(self, user_agent: str, timeout: float = 20.0) -> None:
        super().__init__(user_agent, timeout)
        self.next_cursor: int | None = None

    @staticmethod
    def _clean_site(url: str) -> str:
        """Drop the site's own ?via=buildinpublic referral tag from a project's website link."""
        parts = urlsplit(url)
        query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k != "via"])
        return urlunsplit(parts._replace(query=query))

    def parse(self, html: str, query: str) -> list[RawSignal]:
        out: list[RawSignal] = []
        seen: set[str] = set()
        soup = BeautifulSoup(html or "", "html.parser")
        for link in soup.find_all("a", href=re.compile(r"^/x/[^/?#]+/[^/?#]+$")):
            m = re.match(r"^/x/([^/]+)/([^/]+)$", link["href"])
            handle, slug = m.group(1), m.group(2)
            if slug == "hovercard" or f"{handle}/{slug}" in seen:
                continue
            name_el = link.find(class_="truncate")
            name = (name_el or link).get_text(" ", strip=True)
            if not name:
                continue
            # The card is the nearest ancestor that also holds the pitch paragraph.
            card = link
            for _ in range(5):
                if card.parent is None:
                    break
                card = card.parent
                if card.find("p"):
                    break
            pitch = card.find("p")
            site = card.find("a", href=re.compile(r"^https?://"))
            maker = card.find("a", href=f"/x/{handle}")
            seen.add(f"{handle}/{slug}")
            meta = {
                "signal_kind": SignalKind.PROMO,
                "website": self._clean_site(site["href"]) if site else None,
                "maker_name": maker.get_text(" ", strip=True) if maker else None,
                "verified": bool(link.find(string=re.compile(r"^\s*Verified\s*$"))),
            }
            out.append(RawSignal(
                source=self.source_type,
                external_id=f"{handle}/{slug}",
                title=name[:300],
                body=(pitch.get_text(" ", strip=True) if pitch else "")[:2000],
                url=f"{self.BASE_URL}/x/{handle}/{slug}",
                author=handle,
                community=self.source_type.value,
                query=query,
                metadata={k: v for k, v in meta.items() if v is not None},
            ))
        return out

    async def _page(self, client, page: int) -> str | None:
        try:
            resp = await client.get(
                f"{self.BASE_URL}/projects",
                params={"page": page} if page > 1 else None,
                headers={"User-Agent": self.user_agent, "Accept": "text/html"},
                timeout=self.timeout,
                follow_redirects=True,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.warning("%s crawl failed on page %s: %s", self.source_type.value, page, exc)
            self.note_error(exc)
            return None
        return resp.text

    async def crawl(self, client, query, limit=15, **kwargs):
        config = kwargs.get("config") or {}
        try:
            pages = int(config.get("pages_per_run") or self.DEFAULT_PAGES_PER_RUN)
        except (TypeError, ValueError):
            pages = self.DEFAULT_PAGES_PER_RUN
        pages = max(1, min(pages, self.MAX_PAGES_PER_RUN))
        cursor = int(config["cursor"]) if str(config.get("cursor") or "").isdigit() else 2
        cursor = max(2, cursor)
        self.next_cursor = None

        out: dict[str, RawSignal] = {}
        for i, page in enumerate([1] + list(range(cursor, cursor + pages - 1))):
            html = await self._page(client, page)
            if html is None:
                if i > 0:
                    self.next_cursor = page  # try this older page again next run
                break
            found = self.parse(html, query)
            for sig in found:
                out.setdefault(sig.external_id, sig)
            if i == 0:
                self.next_cursor = cursor  # page 1 alone does not move the cursor
                if not found:
                    break  # layout changed or empty site: do not walk further
            elif not found:
                self.next_cursor = 2  # past the last page: start the older pages over
                break
            else:
                self.next_cursor = page + 1
        return list(out.values())
