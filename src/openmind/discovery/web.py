"""Web search and RSS/Atom feed crawlers for broader trend & pain discovery."""

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha1
import logging
from urllib.parse import parse_qs, unquote, urlparse
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
import httpx

from openmind.discovery.base import BaseCrawler, clean_html_text
from openmind.models import RawSignal, SourceType

logger = logging.getLogger(__name__)

DDG_HTML_URL = "https://html.duckduckgo.com/html/"


class WebSearchCrawler(BaseCrawler):
    """Crawls DuckDuckGo HTML results for pain points, complaints, and alternatives."""

    source_type = SourceType.WEB_SEARCH

    async def crawl(
        self,
        client: httpx.AsyncClient,
        query: str,
        limit: int = 15,
        **kwargs: object,
    ) -> list[RawSignal]:
        search_query = f'{query} ("alternative" OR "frustrated" OR "pain point" OR "spreadsheet")'
        try:
            resp = await client.post(
                DDG_HTML_URL,
                data={"q": search_query},
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
                follow_redirects=True,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.warning("Web search crawl failed for %s: %s", query, exc)
            self.note_error(exc)
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        signals: list[RawSignal] = []
        seen_urls: set[str] = set()

        for result in soup.select(".result"):
            link = result.select_one("a.result__a")
            snippet = result.select_one(".result__snippet")
            if not link:
                continue
            href = str(link.get("href") or "")
            if "uddg=" in href:
                qs = parse_qs(urlparse(href).query)
                if "uddg" in qs and qs["uddg"]:
                    href = unquote(qs["uddg"][0])
            if not href or href in seen_urls:
                continue
            seen_urls.add(href)

            ext_id = sha1(href.encode("utf-8")).hexdigest()[:16]
            signals.append(
                RawSignal(
                    source=SourceType.WEB_SEARCH,
                    external_id=ext_id,
                    title=clean_html_text(link.get_text()),
                    body=clean_html_text(snippet.get_text() if snippet else ""),
                    url=href,
                    community=urlparse(href).netloc,
                    query=query,
                )
            )
            if len(signals) >= limit:
                break

        return signals


class RSSFeedCrawler(BaseCrawler):
    """Crawls RSS or Atom feeds filtered by query keywords."""

    source_type = SourceType.RSS

    async def crawl(
        self,
        client: httpx.AsyncClient,
        query: str,
        limit: int = 15,
        **kwargs: object,
    ) -> list[RawSignal]:
        urls_arg = kwargs.get("rss_urls")
        feed_urls = (
            [str(u).strip() for u in urls_arg if str(u).strip()]
            if isinstance(urls_arg, (list, tuple))
            else []
        )
        if not feed_urls:
            return []

        terms = [t.lower() for t in query.split() if len(t) > 2]
        signals: list[RawSignal] = []
        seen_ids: set[str] = set()

        for feed_url in feed_urls:
            if len(signals) >= limit:
                break
            for sig in await self._feed_signals(client, feed_url, query):
                combined = f"{sig.title} {sig.body}".lower()
                if terms and not any(term in combined for term in terms):
                    continue
                if sig.external_id in seen_ids:
                    continue
                seen_ids.add(sig.external_id)
                signals.append(sig)
                if len(signals) >= limit:
                    break

        return signals

    async def _feed_signals(self, client: httpx.AsyncClient, feed_url: str, query: str) -> list[RawSignal]:
        """Every item of one feed as a signal, in feed order, with its publish date. One request."""
        try:
            resp = await client.get(
                feed_url,
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
                follow_redirects=True,
            )
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        except Exception as exc:
            logger.warning("RSS crawl failed for %s: %s", feed_url, exc)
            self.note_error(exc)
            return []

        out: list[RawSignal] = []
        items = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
        for item in items:
            title = self._find_text(item, ["title", "{http://www.w3.org/2005/Atom}title"])
            body = clean_html_text(
                self._find_text(
                    item,
                    [
                        "description",
                        "summary",
                        "{http://www.w3.org/2005/Atom}summary",
                        "{http://www.w3.org/2005/Atom}content",
                    ],
                )
            )
            link = self._find_link(item) or feed_url
            out.append(
                RawSignal(
                    source=SourceType.RSS,
                    external_id=sha1(f"{link}:{title}".encode("utf-8")).hexdigest()[:16],
                    title=title.strip() or link,
                    body=body[:2000],
                    url=link,
                    community=urlparse(feed_url).netloc,
                    published_at=self._find_date(item),
                    query=query,
                )
            )
        return out

    @staticmethod
    def _find_date(node: ET.Element) -> datetime | None:
        """Publish date: RSS `pubDate` (RFC 822), else Atom `published` / `updated` or `dc:date` (ISO)."""
        text = RSSFeedCrawler._find_text(node, ["pubDate"]).strip()
        try:
            if text:
                dt = parsedate_to_datetime(text)
            else:
                text = RSSFeedCrawler._find_text(
                    node,
                    [
                        "{http://www.w3.org/2005/Atom}published",
                        "{http://www.w3.org/2005/Atom}updated",
                        "{http://purl.org/dc/elements/1.1/}date",
                    ],
                ).strip()
                if not text:
                    return None
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    @staticmethod
    def _find_text(node: ET.Element, tags: list[str]) -> str:
        for tag in tags:
            found = node.find(tag)
            if found is not None and found.text:
                return found.text
        return ""

    @staticmethod
    def _find_link(node: ET.Element) -> str:
        link_node = node.find("link")
        if link_node is not None and link_node.text:
            return link_node.text.strip()
        atom_link = node.find("{http://www.w3.org/2005/Atom}link")
        if atom_link is not None:
            return atom_link.attrib.get("href", "").strip()
        return ""


class PodcastCrawler(RSSFeedCrawler):
    """Founder-interview podcast feeds (config `rss_urls`); episodes are not pain posts.

    Reuses the RSS parsing but takes its feeds from the source's own config, ignores the
    pain-point query (episodes rarely match it), and tags signals as interviews so they never
    feed pain-point extraction.

    One request reads a whole feed (the Latka feed carries about 3,000 episodes back to 2016), so
    volume costs the site nothing extra. What is kept:
    - the first time (no `cursor` in config, or a full crawl): every episode from the last
      `max_age_years` (default 3, the same recency limit the pipeline applies to dated posts),
      newest first, at most `max_episodes` (default 300). The crawler then sets `next_cursor`,
      which the pipeline stores, to mark the archive as read;
    - after that: only episodes published since the last successful crawl (`since` in config).

    Config: {"rss_urls": [...], "max_age_years": 3, "max_episodes": 300}
    """

    source_type = SourceType.PODCAST
    DEFAULT_MAX_AGE_YEARS = 3.0
    DEFAULT_MAX_EPISODES = 300

    def __init__(self, user_agent: str, timeout: float = 20.0) -> None:
        super().__init__(user_agent, timeout)
        self.next_cursor: int | None = None

    @staticmethod
    def _number(value: object, default: float) -> float:
        try:
            return float(value) if float(value) > 0 else default  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return default

    async def crawl(
        self,
        client: httpx.AsyncClient,
        query: str,
        limit: int = 15,
        **kwargs: object,
    ) -> list[RawSignal]:
        config = kwargs.get("config")
        config = config if isinstance(config, dict) else {}
        feeds = [str(u).strip() for u in config.get("rss_urls") or [] if str(u).strip()]
        now = datetime.now(timezone.utc)
        floor = now - timedelta(days=365.25 * self._number(config.get("max_age_years"), self.DEFAULT_MAX_AGE_YEARS))
        cap = int(self._number(config.get("max_episodes"), self.DEFAULT_MAX_EPISODES))
        since: datetime | None = None
        if config.get("cursor") and config.get("since"):  # archive already read: only what is new
            try:
                since = datetime.fromisoformat(str(config["since"]))
                since = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
            except ValueError:
                since = None

        self.next_cursor = None
        signals: list[RawSignal] = []
        seen: set[str] = set()
        read_any = False
        for feed_url in feeds:
            episodes = await self._feed_signals(client, feed_url, query)
            read_any = read_any or bool(episodes)
            for sig in episodes:
                pub = sig.published_at
                # An episode with no readable date is kept: the already-stored check covers repeats.
                if pub and (pub < floor or (since and pub <= since)):
                    continue
                if sig.external_id in seen:
                    continue
                seen.add(sig.external_id)
                sig.source = SourceType.PODCAST
                sig.metadata["signal_kind"] = "interview"
                signals.append(sig)
        signals.sort(key=lambda s: s.published_at or now, reverse=True)
        if read_any:
            self.next_cursor = 1  # archive read: later runs take only new episodes
        if len(signals) > cap:
            self.note_error(f"{len(signals) - cap} older episodes left out (max_episodes={cap})")
        return signals[:cap]
