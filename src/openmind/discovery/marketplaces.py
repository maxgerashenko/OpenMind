"""Marketplace crawlers: what small software businesses are for sale, their niches and prices.

These produce *listing* signals (metadata.signal_kind == "listing"). A listing says what a
founder is selling and for how much; it is NOT a user complaining about a problem, so the
pipeline excludes listings from pain-point extraction.

Conduct: one GET per site per run for a public, server-rendered page that robots.txt allows;
the crawler identifies itself with the configured User-Agent, and a 403/challenge page is
reported and skipped, never bypassed.
"""

from hashlib import sha1
import json
import logging
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import httpx

from openmind.discovery.base import BaseCrawler, clean_html_text
from openmind.models import RawSignal, SignalKind, SourceType

logger = logging.getLogger(__name__)

_MONEY = r"\$[\d,]+(?:\.\d+)?[KkMm]?"


def parse_money(text: str) -> float | None:
    """'$1,065,110' -> 1065110.0, '$2.5K' -> 2500.0, no match -> None."""
    m = re.search(r"\$([\d,]+(?:\.\d+)?)([KkMm]?)", text or "")
    if not m:
        return None
    value = float(m.group(1).replace(",", ""))
    return value * {"": 1, "k": 1e3, "m": 1e6}[m.group(2).lower()]


def _listing(source: SourceType, url: str, title: str, body: str, query: str, **meta) -> RawSignal:
    return RawSignal(
        source=source,
        external_id=sha1(url.encode("utf-8")).hexdigest()[:16],
        title=title[:300],
        body=body[:2000],
        url=url,
        community=source.value,
        query=query,
        metadata={"signal_kind": SignalKind.LISTING, **{k: v for k, v in meta.items() if v is not None}},
    )


class ListingCrawler(BaseCrawler):
    """Fetch one listing page and hand the HTML to `parse`; failures are logged, not raised."""

    page_url: str

    def parse(self, html: str, query: str) -> list[RawSignal]:
        raise NotImplementedError

    async def crawl(self, client, query, limit=15, **kwargs):
        try:
            resp = await client.get(
                self.page_url,
                headers={"User-Agent": self.user_agent, "Accept": "text/html"},
                timeout=self.timeout,
                follow_redirects=True,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.warning("%s crawl failed: %s", self.source_type.value, exc)
            self.note_error(exc)
            return []
        return self.parse(resp.text, query)[:limit]


class EmpireFlippersCrawler(ListingCrawler):
    """Empire Flippers application-business listings (server-rendered cards)."""

    source_type = SourceType.EMPIRE_FLIPPERS
    page_url = "https://empireflippers.com/marketplace/application-businesses-for-sale/"

    def parse(self, html: str, query: str) -> list[RawSignal]:
        soup = BeautifulSoup(html, "html.parser")
        out: list[RawSignal] = []
        seen: set[str] = set()
        for link in soup.select('a[href^="/listing/"]'):
            href = str(link["href"])
            card = link.find_parent(class_="listing-details")
            if card is None or href in seen:
                continue
            seen.add(href)
            text = clean_html_text(str(card))
            niche_el = card.select_one(".niches")
            niche = clean_html_text(str(niche_el)) if niche_el else ""
            num = re.search(r"#(\d+)", text)

            def field(label: str) -> str:
                m = re.search(rf"{label}\s+(\$[\d,]+|[\d.]+x)", text)
                return m.group(1) if m else ""

            desc = re.search(r"First Made Money \d{4}\s+(.*?)(?:\.\.\. Read more|Profit \(12)", text)
            monetization = re.search(r"Monetization\s+(.*?)\s+(?:Price|Unlock)", text)
            out.append(
                _listing(
                    self.source_type,
                    urljoin(self.page_url, href),
                    f"Empire Flippers #{num.group(1) if num else ''}: {niche} app business",
                    (desc.group(1) if desc else text),
                    query,
                    niche=niche,
                    monetization=monetization.group(1) if monetization else None,
                    asking_price=parse_money(field("Price")),
                    net_profit=parse_money(field("Net Profit")),
                    # The card's Revenue is trailing-12-month (next to "Profit (12 ..."), not monthly.
                    ttm_revenue=parse_money(field("Revenue")),
                    multiple=field("Multiple") or None,
                )
            )
        return out


class BusinessesForSaleCrawler(ListingCrawler):
    """BusinessesForSale.com 'apps for sale' (schema.org ItemList: title + url only)."""

    source_type = SourceType.BUSINESSES_FOR_SALE
    page_url = "https://www.businessesforsale.com/search/apps-for-sale"

    def parse(self, html: str, query: str) -> list[RawSignal]:
        soup = BeautifulSoup(html, "html.parser")
        out: list[RawSignal] = []
        for tag in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(tag.string or "")
            except ValueError:
                continue
            if not isinstance(data, dict) or data.get("@type") != "SearchResultsPage":
                continue
            for item in (data.get("mainEntity") or {}).get("itemListElement", []):
                name, url = item.get("name"), item.get("url")
                if not name or not url:
                    continue
                profit = re.search(r"(\$[\d,]+)\+?\s+Monthly Profit", name)
                out.append(
                    _listing(
                        self.source_type, url, name, name, query,
                        monthly_profit=parse_money(profit.group(1)) if profit else None,
                    )
                )
        return out


class MicronsCrawler(ListingCrawler):
    """Microns.io 'Latest Startups For Sale' cards on the public home page."""

    source_type = SourceType.MICRONS
    page_url = "https://www.microns.io/"

    def parse(self, html: str, query: str) -> list[RawSignal]:
        soup = BeautifulSoup(html, "html.parser")
        out: list[RawSignal] = []
        for card in soup.select(".listing-card"):
            link = card if card.name == "a" else (card.find("a", href=True) or card.find_parent("a"))
            if link is None or not link.get("href"):
                continue
            text = clean_html_text(str(card))
            m = re.match(rf"(Micro-SaaS|Mobile app|[A-Za-z][A-Za-z \-]{{2,20}}?)\s+(.*?)\s+({_MONEY}) TTM Revenue\s+({_MONEY}) Asking Price", text)
            category = title_body = ttm = ask = None
            if m:
                category, title_body, ttm, ask = m.groups()
            slug_title = str(link["href"]).rstrip("/").rsplit("/", 1)[-1].replace("-", " ").title()
            out.append(
                _listing(
                    self.source_type, urljoin(self.page_url, str(link["href"])),
                    slug_title, title_body or text, query,
                    category=category,
                    ttm_revenue=parse_money(ttm or ""),
                    asking_price=parse_money(ask or ""),
                )
            )
        return out


class BuyMicroStartupsCrawler(ListingCrawler):
    """BuyMicroStartups.com marketplace (public list; Content-Signal: search=yes, ai-train=no)."""

    source_type = SourceType.BUY_MICRO_STARTUPS
    page_url = "https://www.buymicrostartups.com/marketplace"

    def parse(self, html: str, query: str) -> list[RawSignal]:
        soup = BeautifulSoup(html, "html.parser")
        out: list[RawSignal] = []
        seen: set[str] = set()
        for link in soup.select('a[href^="/marketplace/"]'):
            href = str(link["href"])
            text = clean_html_text(str(link))
            if href in seen or "Asking" not in text:
                continue
            seen.add(href)
            head = re.split(r"\s+Revenue\s+\$", text)[0]
            name = re.sub(r"\s+(BOOST\s+)?(Unverified|Verified).*$", "", head)
            rev = re.search(rf"Revenue\s+({_MONEY})\s*/mo", text)
            profit = re.search(rf"Profit\s+({_MONEY})\s*/mo", text)
            ask = re.search(rf"Asking\s+({_MONEY})", text)
            out.append(
                _listing(
                    self.source_type, urljoin(self.page_url, href), name or head, head, query,
                    monthly_revenue=parse_money(rev.group(1)) if rev else None,
                    monthly_profit=parse_money(profit.group(1)) if profit else None,
                    asking_price=parse_money(ask.group(1)) if ask else None,
                    verified="Unverified" not in head,
                )
            )
        return out
