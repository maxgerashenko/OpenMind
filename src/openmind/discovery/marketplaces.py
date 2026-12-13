"""Marketplace crawlers: what small software businesses are for sale, their niches and prices.

These produce *listing* signals (metadata.signal_kind == "listing"). A listing says what a
founder is selling and for how much; it is NOT a user complaining about a problem, so the
pipeline excludes listings from pain-point extraction.

Conduct: public, server-rendered pages that robots.txt allows; the crawler identifies itself with
the configured User-Agent. Paginated sites are walked page by page (the shared PoliteClient waits a
random 1-3 s between requests to a host), at most MAX_PAGES pages, and a 429/403/challenge answer
stops that source's pagination, is reported, and is never bypassed or retried. "New" means "not
seen before": the dedupe key is (source, external_id) where the external id is a hash of the
listing URL, so re-crawling the same pages adds nothing. Where a site gives a listing date
(Empire Flippers, AppAcquire) it is saved as the publish date; the since-last-run cut does not
apply to listings.
"""

from hashlib import sha1
from datetime import datetime, timezone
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
    """Walk a source's listing pages and hand each page's HTML to `parse`.

    Subclasses give `page_url` (first page) and, when the site paginates, `next_page_url`.
    Failures are logged and recorded in `errors`, not raised: listings already collected are kept.
    """

    page_url: str
    MAX_PAGES = 8          # hard stop so a pagination loop can never run away
    MAX_LISTINGS = 300     # listings are few; the per-source post limit does not apply to them

    def parse(self, html: str, query: str) -> list[RawSignal]:
        raise NotImplementedError

    def next_page_url(self, html: str, url: str, page: int) -> str | None:
        """URL of the page after `page` (1-based), or None when this was the last one."""
        return None

    async def fetch(self, client, url: str) -> str | None:
        try:
            resp = await client.get(
                url,
                headers={"User-Agent": self.user_agent, "Accept": "text/html"},
                timeout=self.timeout,
                follow_redirects=True,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.warning("%s crawl failed: %s", self.source_type.value, exc)
            self.note_error(exc)
            return None
        return resp.text

    async def crawl(self, client, query, limit=15, **kwargs):
        out: list[RawSignal] = []
        seen: set[str] = set()
        url: str | None = self.page_url
        for page in range(1, self.MAX_PAGES + 1):
            html = await self.fetch(client, url)
            if html is None:
                break  # 403/429/timeout: keep what we have, do not retry or push on
            fresh = [sig for sig in self.parse(html, query) if sig.external_id not in seen]
            seen.update(sig.external_id for sig in fresh)
            out.extend(fresh)
            if not fresh or len(out) >= self.MAX_LISTINGS:
                break
            url = self.next_page_url(html, url, page)
            if not url:
                break
        return out[: self.MAX_LISTINGS]


class EmpireFlippersCrawler(ListingCrawler):
    """Empire Flippers software-like listings from its public listings API: for sale now, plus the
    sold-listings history read a few pages per run.

    Config: {"sold_pages_per_run": 5}  (0 turns the sold history off)
    """

    source_type = SourceType.EMPIRE_FLIPPERS
    page_url = "https://empireflippers.com/marketplace/application-businesses-for-sale/"
    # The marketplace page only server-renders 4 listings; the full list is in Empire Flippers'
    # public listings API (robots.txt allows it; one request per 100 listings).
    api_url = "https://api.empireflippers.com/api/v1/listings/list"
    API_PAGE_SIZE = 100
    # Sold history: about 2,700 listings of every business type (27 pages of 100, checked live
    # 2026-12-13). Read SOLD_PAGES_PER_RUN pages a run and remember the next page (`next_cursor`,
    # stored by the pipeline), so the whole history arrives over about a week instead of in one
    # burst. After the last page it starts again at page 1, which also picks up newly sold listings.
    SOLD_PAGES_PER_RUN = 5

    # The API lists every business type (Amazon FBA, ecommerce, content sites...; 160 in all, only 4
    # tagged "Application"). Keep the software-like ones: apps and subscription businesses.
    KEEP_MONETIZATIONS = ("application", "subscription", "saas", "software", "digital product")

    def __init__(self, user_agent: str, timeout: float = 20.0) -> None:
        super().__init__(user_agent, timeout)
        self.next_cursor: int | None = None

    @staticmethod
    def _names(value: object, key: str) -> list[str]:
        """['Home', ...] from the API's [{'niche': 'Home', ...}, ...] (plain strings also accepted)."""
        out = []
        for item in value if isinstance(value, list) else []:
            name = item.get(key) if isinstance(item, dict) else item
            if name:
                out.append(str(name))
        return out

    @staticmethod
    def _date(value: object) -> datetime | None:
        if not isinstance(value, str) or not value:
            return None
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    def parse_api(self, data: object, query: str, status: str = "For Sale") -> list[RawSignal]:
        """Software-like listings with the given status from the API JSON. Numbers may be strings.

        The listing date (first_listed_at, else created_at) becomes the publish date. A sold listing
        gets its own id, so a business first stored while for sale is stored again once it sells.
        The API gives no sale date and no sale price: `asking_price` is the last list price.
        """
        body = data.get("data", data) if isinstance(data, dict) else {}
        rows = body.get("listings", []) if isinstance(body, dict) else []
        sold = status.lower() == "sold"
        out: list[RawSignal] = []
        for row in rows:
            if not isinstance(row, dict) or str(row.get("listing_status", "")).lower() != status.lower():
                continue
            monetizations = self._names(row.get("monetizations"), "monetization")
            if not any(k in m.lower() for m in monetizations for k in self.KEEP_MONETIZATIONS):
                continue
            number = row.get("listing_number") or row.get("id")
            if not number:
                continue

            def num(key: str) -> float | None:
                try:
                    return float(row[key])
                except (KeyError, TypeError, ValueError):
                    return None

            niche = ", ".join(self._names(row.get("niches"), "niche"))
            mult = row.get("annual_listing_multiple")
            listed = self._date(row.get("first_listed_at")) or self._date(row.get("created_at"))
            url = urljoin(self.page_url, f"/listing/{number}/")
            sig = _listing(
                self.source_type,
                url,
                f"Empire Flippers #{number}{' (sold)' if sold else ''}: "
                f"{niche} {' / '.join(monetizations).lower()} business",
                str(row.get("summary") or row.get("public_title") or niche),
                query,
                niche=niche or None,
                monetization=", ".join(monetizations) or None,
                asking_price=num("listing_price"),
                net_profit=num("average_annual_net_profit"),
                monthly_revenue=num("average_monthly_gross_revenue"),
                ttm_revenue=num("average_annual_gross_revenue"),
                multiple=f"{mult}x" if mult else None,
                listing_status="sold" if sold else "for_sale",
                first_listed_at=row.get("first_listed_at") or None,
                created_at=row.get("created_at") or None,
                days_on_marketplace=row.get("days_on_marketplace"),
                first_made_money_at=row.get("first_made_money_at") or None,
            )
            if sold:
                sig.external_id = sha1(f"{url}#sold".encode("utf-8")).hexdigest()[:16]
            sig.published_at = listed
            out.append(sig)
        return out

    async def _api_page(self, client, page: int, status: str) -> dict | None:
        try:
            resp = await client.get(
                self.api_url,
                params={"page": page, "limit": self.API_PAGE_SIZE, "listing_status": status},
                headers={"User-Agent": self.user_agent, "Accept": "application/json"},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            body = resp.json()
        except Exception as exc:
            logger.warning("empireflippers API failed (%s page %d): %s", status, page, exc)
            self.note_error(exc)
            return None
        return body if isinstance(body, dict) else {}

    @staticmethod
    def _last_page(body: dict, page: int) -> bool:
        data = body.get("data") if isinstance(body.get("data"), dict) else body
        pages = data.get("pages")
        return not data.get("listings") or (isinstance(pages, int) and page >= pages)

    async def crawl(self, client, query, limit=15, **kwargs):
        config = kwargs.get("config") if isinstance(kwargs.get("config"), dict) else {}
        self.next_cursor = None
        out: list[RawSignal] = []
        seen: set[str] = set()

        def add(rows: list[RawSignal]) -> None:
            fresh = [x for x in rows if x.external_id not in seen]
            seen.update(x.external_id for x in fresh)
            out.extend(fresh)

        api_ok = True
        for page in range(1, self.MAX_PAGES + 1):
            body = await self._api_page(client, page, "For Sale")
            if body is None:
                api_ok = False
                break
            add(self.parse_api(body, query))
            if self._last_page(body, page):
                break
        if not out:
            # API unreachable or unreadable: fall back to the 4 server-rendered cards.
            out = list(await super().crawl(client, query, limit, **kwargs))
        if api_ok:
            await self._crawl_sold(client, query, config, add)
        return out[: self.MAX_LISTINGS]

    async def _crawl_sold(self, client, query: str, config: dict, add) -> None:
        """Read the next few pages of the sold history; stop at the first failed page."""
        try:
            per_run = int(config.get("sold_pages_per_run", self.SOLD_PAGES_PER_RUN))
        except (TypeError, ValueError):
            per_run = self.SOLD_PAGES_PER_RUN
        per_run = max(0, min(per_run, 30))
        page = int(config["cursor"]) if str(config.get("cursor") or "").isdigit() else 1
        page = max(1, page)
        for _ in range(per_run):
            body = await self._api_page(client, page, "Sold")
            if body is None:
                return  # keep the stored cursor: the next run retries this page
            add(self.parse_api(body, query, status="Sold"))
            if self._last_page(body, page):
                page = 1
                self.next_cursor = page
                return
            page += 1
            self.next_cursor = page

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
    """BusinessesForSale.com 'apps for sale': 25 result cards a page, walked with rel=next.

    Cards give "Asking Price" and "Revenue" (annual turnover), often in the seller's currency
    ("$32,790 (CAD)"). Only amounts the card or its text marks as USD go into asking_price and
    ttm_revenue (the inputs treat them as USD); other amounts are kept as *_local with `currency`
    and never converted, because there is no exchange rate in the data.
    """

    source_type = SourceType.BUSINESSES_FOR_SALE
    page_url = "https://www.businessesforsale.com/search/apps-for-sale"
    MAX_PAGES = 6  # 83 apps at 25 a page = 4 pages today

    @staticmethod
    def _amount(text: str, label: str) -> tuple[float | None, str | None]:
        m = re.search(rf"{label}\s*:\s*([$£€])\s?([\d,]+(?:\.\d+)?)\s*([KkMm]?)\b\s*(?:\(([A-Z]{{3}})\))?", text)
        if not m:
            return None, None
        value = float(m.group(2).replace(",", "")) * {"": 1, "k": 1e3, "m": 1e6}[m.group(3).lower()]
        code = m.group(4) or {"£": "GBP", "€": "EUR"}.get(m.group(1))
        return value, code

    def next_page_url(self, html: str, url: str, page: int) -> str | None:
        link = BeautifulSoup(html, "html.parser").find("link", rel="next")
        return urljoin(url, str(link["href"])) if link and link.get("href") else None

    def parse(self, html: str, query: str) -> list[RawSignal]:
        soup = BeautifulSoup(html, "html.parser")
        out: list[RawSignal] = []
        for card in soup.select("article.result"):
            link = card.select_one("h2 a[href]")
            text = clean_html_text(str(card))
            # "Opportunity" cards are franchise or licence offers (License Fee), not businesses for sale.
            if link is None or ("Asking Price" not in text and "License Fee" in text):
                continue
            ask, ask_cur = self._amount(text, "Asking Price")
            rev, rev_cur = self._amount(text, "Revenue")
            cash, cash_cur = self._amount(text, "Cash Flow")
            # The seller often repeats the price in USD in the description.
            local_cur = next((c for c in (ask_cur, rev_cur, cash_cur) if c and c != "USD"), None)
            local_ask = ask if ask_cur and ask_cur != "USD" else None
            usd_ask = re.search(r"Asking Price:\s*\$([\d,]+)\s*USD", text)
            if usd_ask:
                ask, ask_cur = parse_money("$" + usd_ask.group(1)), "USD"
            profit = re.search(r"(\$[\d,]+)\+?\s+Monthly Profit", link.get_text())
            if profit is None:
                profit = re.search(r"Monthly Net Profit:\s*(\$[\d,]+)", text)
            loc = re.search(r"Location:\s*(.*?)\s+Details:", text)

            def usd(value: float | None, cur: str | None) -> float | None:
                return value if cur == "USD" else None

            def local(value: float | None, cur: str | None) -> float | None:
                return value if cur and cur != "USD" else None

            out.append(
                _listing(
                    self.source_type, str(link["href"]), link.get_text(" ", strip=True), text, query,
                    asking_price=usd(ask, ask_cur),
                    ttm_revenue=usd(rev, rev_cur),
                    cash_flow=usd(cash, cash_cur),
                    asking_price_local=local_ask,
                    ttm_revenue_local=local(rev, rev_cur),
                    cash_flow_local=local(cash, cash_cur),
                    currency=local_cur or ask_cur or rev_cur or cash_cur,
                    monthly_profit=parse_money(profit.group(1)) if profit else None,
                    location=loc.group(1) if loc else None,
                )
            )
        if out:
            return out
        # Fallback: the page's schema.org list (title + url only) if the card markup changes.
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
        seen: set[str] = set()
        for card in soup.select(".listing-card"):
            link = card if card.name == "a" else (card.find("a", href=True) or card.find_parent("a"))
            if link is None or not link.get("href") or link["href"] in seen:
                continue
            seen.add(str(link["href"]))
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
    """BuyMicroStartups.com marketplace (public list; Content-Signal: search=yes, ai-train=no).

    The page embeds each listing's full record as JSON (Next.js payload): asking price, monthly and
    trailing-12-month revenue and profit, customers, verified flag. Those exact numbers are used;
    the visible card text is the fallback if the payload changes. The site has no page links, so a
    single page is read (?page=N returns the same 10 listings).
    """

    source_type = SourceType.BUY_MICRO_STARTUPS
    page_url = "https://www.buymicrostartups.com/marketplace"

    @staticmethod
    def _payload_records(html: str) -> dict[str, dict]:
        """Listing records from the Next.js flight payload, keyed by the first 8 chars of their id."""
        chunks = []
        for m in re.finditer(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', html):
            try:
                chunks.append(json.loads(m.group(1)))
            except ValueError:
                continue
        blob = "".join(chunks)
        decoder = json.JSONDecoder()
        records: dict[str, dict] = {}
        for m in re.finditer(r'\{"id"\s*:\s*"([0-9a-f-]{36})"', blob):
            try:
                obj, _ = decoder.raw_decode(blob, m.start())
            except ValueError:
                continue
            if isinstance(obj, dict) and "asking_price" in obj:
                records[obj["id"][:8]] = obj
        return records

    def parse(self, html: str, query: str) -> list[RawSignal]:
        soup = BeautifulSoup(html, "html.parser")
        records = self._payload_records(html)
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
            rec = records.get(href.rsplit("-", 1)[-1])
            if rec:
                def num(key: str) -> float | None:
                    v = rec.get(key)
                    return float(v) if isinstance(v, (int, float)) else None

                out.append(
                    _listing(
                        self.source_type, urljoin(self.page_url, href), str(rec.get("name") or name or head),
                        " ".join(str(rec.get(k) or "") for k in ("description_short", "business_model")).strip() or head,
                        query,
                        category=rec.get("business_type"),
                        monthly_revenue=num("monthly_revenue"),
                        monthly_profit=num("monthly_profit"),
                        ttm_revenue=num("ttm_revenue"),
                        ttm_profit=num("ttm_profit"),
                        asking_price=num("asking_price"),
                        customer_count=num("customer_count"),
                        currency=rec.get("currency"),
                        verified=bool(rec.get("revenue_verified")),
                        created=rec.get("creation_date"),
                    )
                )
                continue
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


class AppAcquireCrawler(ListingCrawler):
    """AppAcquire.com: iOS and Android apps for sale (robots.txt: Allow /, only /admin and /api disallowed).

    The /apps page is a Next.js page that embeds every listing's record in its payload (about 185),
    so ONE request returns the whole catalogue: asking price, monthly revenue (with a verified or
    reported flag), downloads, platform, category and the real creation date. That date becomes
    published_at, so the since-last-run cutoff works. External id = the site's own listing id, so a
    renamed or moved listing is still the same row. A 429/403 stops the source and is never retried
    (see ListingCrawler); the shared PoliteClient already spaces requests to the host.
    """

    source_type = SourceType.APP_ACQUIRE
    page_url = "https://appacquire.com/apps"
    MAX_LISTINGS = 500

    @staticmethod
    def _payload_records(html: str) -> list[dict]:
        """Listing records (objects that carry an `appStoreLink`) from the Next.js flight payload."""
        chunks = []
        for m in re.finditer(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', html):
            try:
                chunks.append(json.loads(m.group(1)))
            except ValueError:
                continue
        blob = "".join(chunks)
        decoder = json.JSONDecoder()
        records: dict[str, dict] = {}
        for m in re.finditer(r'\{"id"\s*:\s*"([^"]+)"', blob):
            try:
                obj, _ = decoder.raw_decode(blob, m.start())
            except ValueError:
                continue
            if isinstance(obj, dict) and "appStoreLink" in obj and obj.get("href"):
                records[str(obj["id"])] = obj
        return list(records.values())

    @staticmethod
    def _created(value: object) -> datetime | None:
        if not isinstance(value, str):
            return None
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None

    def parse(self, html: str, query: str) -> list[RawSignal]:
        out: list[RawSignal] = []
        for rec in self._payload_records(html):
            title = str(rec.get("title") or "").strip()
            if not title:
                continue
            revenue = rec.get("monthlyRevenue") if isinstance(rec.get("monthlyRevenue"), dict) else {}

            def num(value: object) -> float | None:
                return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

            created = self._created(rec.get("createdAt"))
            body = str(rec.get("blurb") or rec.get("searchText") or "").strip()
            sig = _listing(
                self.source_type, urljoin("https://appacquire.com", str(rec["href"])), title, body, query,
                category=rec.get("category"),
                platform=rec.get("platform"),
                asking_price=num(rec.get("price")),
                monthly_revenue=num(revenue.get("value")),
                revenue_source=revenue.get("source"),
                verified=bool(rec.get("isVerified")),
                downloads=rec.get("downloads"),
                monetization=rec.get("monetization") or None,
                listing_type=rec.get("listingType"),
                created=rec.get("createdAt"),
            )
            sig.external_id = str(rec["id"])
            sig.published_at = created
            out.append(sig)
        return out
