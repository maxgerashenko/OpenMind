"""Web search and RSS/Atom feed crawlers for broader trend & pain discovery."""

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

        for i, feed_url in enumerate(feed_urls):
            if len(signals) >= limit:
                break
            if i:
                await self.polite_delay()
            try:
                resp = await client.get(
                    feed_url,
                    headers={"User-Agent": self.user_agent},
                    timeout=self.timeout,
                    follow_redirects=True,
                )
                resp.raise_for_status()
                root = ET.fromstring(resp.text)
            except Exception as exc:
                logger.warning("RSS crawl failed for %s: %s", feed_url, exc)
                self.note_error(exc)
                continue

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
                combined = f"{title} {body}".lower()
                if terms and not any(term in combined for term in terms):
                    continue

                ext_id = sha1(f"{link}:{title}".encode("utf-8")).hexdigest()[:16]
                if ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)

                signals.append(
                    RawSignal(
                        source=SourceType.RSS,
                        external_id=ext_id,
                        title=title.strip() or link,
                        body=body[:2000],
                        url=link,
                        community=urlparse(feed_url).netloc,
                        query=query,
                    )
                )
                if len(signals) >= limit:
                    break

        return signals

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
    """

    source_type = SourceType.PODCAST

    async def crawl(
        self,
        client: httpx.AsyncClient,
        query: str,
        limit: int = 15,
        **kwargs: object,
    ) -> list[RawSignal]:
        config = kwargs.get("config")
        feeds = config.get("rss_urls", []) if isinstance(config, dict) else []
        signals = await super().crawl(client, "", limit=limit, rss_urls=feeds)
        for sig in signals:
            sig.source = SourceType.PODCAST
            sig.query = query
            sig.metadata["signal_kind"] = "interview"
        return signals
