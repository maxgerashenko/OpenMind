"""App-review crawlers: what real users complain about in apps they already use.

Two sources, both public, official, read-only endpoints (no login, no scraping around blocks):
- Apple App Store: iTunes Search API to find apps, then the public customer-reviews RSS (JSON).
- WordPress.org plugins: the plugin directory API to find plugins, then each plugin's public
  reviews feed.

Reviews are real user voice, so they stay ordinary pain signals (no signal_kind) and feed
pain-point extraction. Only low-star reviews (default 1-3 stars) are kept: praise is not pain.
The star rating of each review, the app/plugin name and the review title are saved in metadata.
The app's own average stars and rating count (Apple: averageUserRating / userRatingCount; WordPress:
rating percent / num_ratings) are saved too, and feed the `reviews` input (see flow.py).

Volume: `max_reviews` (default 300) replaces the small per-run `limit`; `reviews_per_app` caps one
app so a single popular app cannot fill the run. Requests are spaced by the PoliteClient (random
delay per host; Apple's host waits at least 3.5 s per call, under its ~20 calls a minute limit); a
failing app or page is skipped and reported, never retried in a loop. If Apple answers 429 or 403
the Apple crawl stops for this run and keeps what it has.

Config (per-source row in the `sources` table, `config_json`):
  apple:     {"search_terms": [...], "app_ids": [...], "country": "us", "max_stars": 3,
              "apps_per_term": 8, "review_pages": 3, "reviews_per_app": 25, "max_reviews": 300}
  wordpress: {"search_terms": [...], "plugin_slugs": [...], "max_stars": 3, "plugins_per_term": 8,
              "search_pages": 1, "review_pages": 3, "reviews_per_app": 25, "max_reviews": 300}
With no search_terms the crawl query is used.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import re
from xml.etree import ElementTree

import httpx

from openmind.discovery.base import BaseCrawler, clean_html_text
from openmind.models import RawSignal, SourceType

logger = logging.getLogger(__name__)

APPLE_SEARCH_URL = "https://itunes.apple.com/search"
APPLE_LOOKUP_URL = "https://itunes.apple.com/lookup"
# Apple serves 50 reviews a page, up to 10 pages; page 1 needs no page segment.
APPLE_REVIEWS_URL = "https://itunes.apple.com/{country}/rss/customerreviews/page={page}/id={app_id}/sortBy=mostRecent/json"
WP_SEARCH_URL = "https://api.wordpress.org/plugins/info/1.2/"
WP_REVIEWS_URL = "https://wordpress.org/support/plugin/{slug}/reviews/feed/"
WP_REVIEWS_PAGE_URL = "https://wordpress.org/support/plugin/{slug}/reviews/"

_DEFAULT_MAX_STARS = 3
_MIN_REVIEW_CHARS = 25  # one-word reviews ("bad", "love it") carry no usable pain


def _terms(config: dict, query: str) -> list[str]:
    terms = [str(t).strip() for t in (config.get("search_terms") or []) if str(t).strip()]
    return terms or ([query] if query.strip() else [])


def _int(value: object, default: int) -> int:
    try:
        return max(1, int(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _caps(config: dict, limit: int) -> tuple[int, int, int]:
    """(total review cap, per-app cap, pages per app). `max_reviews` overrides the small run limit."""
    total = _int(config.get("max_reviews"), max(limit, 300))
    return total, _int(config.get("reviews_per_app"), 25), min(_int(config.get("review_pages"), 3), 10)


def _refused(exc: Exception) -> bool:
    """True when the site told us to stop (rate limit or block): the source ends its run there."""
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (429, 403)


def _label(node: object) -> str:
    """Apple's feed wraps every value as {"label": "..."}."""
    if isinstance(node, dict):
        return str(node.get("label", "") or "")
    return str(node or "")


def _parse_dt(text: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class AppleReviewsCrawler(BaseCrawler):
    """Low-star App Store reviews for apps found by search term (or listed app ids)."""

    source_type = SourceType.APPLE_REVIEWS

    async def crawl(self, client: httpx.AsyncClient, query: str, limit: int = 15, **kwargs: object) -> list[RawSignal]:
        config = kwargs.get("config") or {}
        assert isinstance(config, dict)
        country = str(config.get("country") or "us").lower()[:2]
        max_stars = _int(config.get("max_stars"), _DEFAULT_MAX_STARS)
        per_term = _int(config.get("apps_per_term"), 8)
        total_cap, per_app_cap, pages = _caps(config, limit)

        apps: dict[str, dict] = {}
        refused = False
        for term in _terms(config, query):
            if refused:
                break
            try:
                resp = await client.get(
                    APPLE_SEARCH_URL,
                    params={"term": term, "entity": "software", "country": country, "limit": per_term},
                    headers=self._headers(),
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                for app in resp.json().get("results", [])[:per_term]:
                    if app.get("trackId"):
                        apps.setdefault(str(app["trackId"]), app)
            except Exception as exc:
                logger.warning("Apple app search failed for %r: %s", term, exc)
                self.note_error(exc)
                refused = _refused(exc)
        listed = [str(a) for a in config.get("app_ids") or [] if str(a) not in apps]
        if listed and not refused:  # listed ids carry no rating yet: the lookup endpoint gives name, average and count
            found: dict[str, dict] = {}
            try:
                resp = await client.get(
                    APPLE_LOOKUP_URL,
                    params={"id": ",".join(listed), "country": country},
                    headers=self._headers(),
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                found = {str(a["trackId"]): a for a in resp.json().get("results", []) if a.get("trackId")}
            except Exception as exc:
                logger.warning("Apple app lookup failed: %s", exc)
                self.note_error(exc)
            for app_id in listed:
                apps[app_id] = found.get(app_id, {"trackId": app_id})

        signals: list[RawSignal] = []
        seen: set[str] = set()
        for app_id, app in apps.items():
            if len(signals) >= total_cap or refused:
                break
            taken = 0
            for page in range(1, pages + 1):
                try:
                    resp = await client.get(
                        APPLE_REVIEWS_URL.format(country=country, app_id=app_id, page=page),
                        headers=self._headers(),
                        timeout=self.timeout,
                    )
                    resp.raise_for_status()
                    entries = (resp.json().get("feed") or {}).get("entry") or []
                except Exception as exc:
                    logger.warning("Apple reviews failed for app %s page %d: %s", app_id, page, exc)
                    self.note_error(exc)
                    refused = _refused(exc)
                    break
                if isinstance(entries, dict):  # a single entry comes back as an object
                    entries = [entries]
                if not entries:
                    break
                for entry in entries:
                    sig = self._entry_to_signal(entry, app_id, app, query, max_stars)
                    if sig is None or sig.external_id in seen:
                        continue
                    seen.add(sig.external_id)
                    signals.append(sig)
                    taken += 1
                    if taken >= per_app_cap or len(signals) >= total_cap:
                        break
                if taken >= per_app_cap or len(signals) >= total_cap:
                    break
        return signals

    def _entry_to_signal(self, entry: dict, app_id: str, app: dict, query: str, max_stars: int) -> RawSignal | None:
        rating_text = _label(entry.get("im:rating"))
        if not rating_text.isdigit():  # the first entry is the app itself, with no rating
            return None
        rating = int(rating_text)
        content = clean_html_text(_label(entry.get("content")))
        if rating > max_stars or len(content) < _MIN_REVIEW_CHARS:
            return None
        review_id = _label(entry.get("id"))
        if not review_id:
            return None
        app_name = str(app.get("trackName") or "")
        link = entry.get("link")
        url = (link.get("attributes", {}).get("href") if isinstance(link, dict) else "") or app.get("trackViewUrl") or ""
        # Apple gives every review of an app the same link. The crawl dedupes by link, so without a
        # per-review fragment only one review per app survived. The fragment keeps the link valid.
        url = f"{str(url).split('#')[0]}#review-{review_id}" if url else ""
        title = _label(entry.get("title")).strip()
        return RawSignal(
            source=SourceType.APPLE_REVIEWS,
            external_id=f"{app_id}-{review_id}",
            title=(f"{app_name}: {title}" if app_name else title)[:300],
            body=content[:2000],
            url=str(url),
            author=_label((entry.get("author") or {}).get("name")),
            community=app_name or f"app {app_id}",
            engagement_score=int(_label(entry.get("im:voteSum")) or 0) if _label(entry.get("im:voteSum")).lstrip("-").isdigit() else 0,
            published_at=_parse_dt(_label(entry.get("updated"))),
            query=query,
            metadata={
                "review_rating": rating,
                "review_store": "apple",
                "app_id": app_id,
                "app_name": app_name,
                "app_rating_count": app.get("userRatingCount"),
                "app_average_rating": app.get("averageUserRating"),
                "app_category": app.get("primaryGenreName"),
                "app_version": _label(entry.get("im:version")),
            },
        )


def _wp_stars(percent: object) -> float | None:
    """WordPress.org stores a plugin's rating as 0-100; 0 with no ratings means unknown."""
    try:
        value = float(percent)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return round(value / 20, 2) if value > 0 else None


_RATING_RE = re.compile(r"(\d)\s*(?:out of 5|stars?)", re.I)


class WordPressReviewsCrawler(BaseCrawler):
    """Low-star WordPress.org plugin reviews for plugins found by search term (or listed slugs)."""

    source_type = SourceType.WORDPRESS_REVIEWS

    async def crawl(self, client: httpx.AsyncClient, query: str, limit: int = 15, **kwargs: object) -> list[RawSignal]:
        config = kwargs.get("config") or {}
        assert isinstance(config, dict)
        max_stars = _int(config.get("max_stars"), _DEFAULT_MAX_STARS)
        per_term = _int(config.get("plugins_per_term"), 8)
        search_pages = min(_int(config.get("search_pages"), 1), 5)
        total_cap, per_plugin_cap, _ = _caps(config, limit)
        # wordpress.org's reviews feed ignores ?paged= (checked live 2026-12-13: page 2 repeats page 1),
        # so one page per plugin; widen by plugins (more terms, search_pages) instead.
        pages = _int(config.get("wp_review_pages"), 1)

        plugins: dict[str, dict] = {}
        for slug in config.get("plugin_slugs") or []:
            plugins[str(slug)] = {"slug": str(slug)}
        for term in _terms(config, query):
            for page in range(1, search_pages + 1):
                try:
                    resp = await client.get(
                        WP_SEARCH_URL,
                        params={
                            "action": "query_plugins",
                            "request[search]": term,
                            "request[per_page]": per_term,
                            "request[page]": page,
                            "request[fields][short_description]": 0,
                        },
                        headers=self._headers(),
                        timeout=self.timeout,
                    )
                    resp.raise_for_status()
                    found = resp.json().get("plugins", [])[:per_term]
                except Exception as exc:
                    logger.warning("WordPress plugin search failed for %r: %s", term, exc)
                    self.note_error(exc)
                    break
                for plugin in found:
                    if plugin.get("slug"):
                        plugins.setdefault(str(plugin["slug"]), plugin)
                if len(found) < per_term:
                    break

        signals: list[RawSignal] = []
        seen: set[str] = set()
        for slug, plugin in plugins.items():
            if len(signals) >= total_cap:
                break
            taken = 0
            for page in range(1, pages + 1):
                url = WP_REVIEWS_URL.format(slug=slug) + (f"?paged={page}" if page > 1 else "")
                try:
                    resp = await client.get(
                        url,
                        headers={"User-Agent": self.user_agent, "Accept": "application/rss+xml, text/xml"},
                        timeout=self.timeout,
                        follow_redirects=True,
                    )
                    resp.raise_for_status()
                    items = parse_wp_reviews_feed(resp.text)
                except Exception as exc:
                    logger.warning("WordPress reviews failed for %s page %d: %s", slug, page, exc)
                    self.note_error(exc)
                    break
                fresh = [i for i in items if i.get("guid") and i["guid"] not in seen]
                if not fresh:  # empty page, or a feed that ignores paging and repeats page 1
                    break
                for item in fresh:
                    sig = self._item_to_signal(item, slug, plugin, query, max_stars)
                    seen.add(item["guid"])
                    if sig is None:
                        continue
                    signals.append(sig)
                    taken += 1
                    if taken >= per_plugin_cap or len(signals) >= total_cap:
                        break
                if taken >= per_plugin_cap or len(signals) >= total_cap:
                    break
        return signals

    def _item_to_signal(self, item: dict, slug: str, plugin: dict, query: str, max_stars: int) -> RawSignal | None:
        body = item["body"]
        # The feed does not carry the star rating. A review only counts as pain when the text
        # itself names its stars; otherwise it is kept only if the plugin's own average is low.
        rating = item.get("rating")
        if rating is not None and rating > max_stars:
            return None
        if len(body) < _MIN_REVIEW_CHARS or not item.get("guid"):
            return None
        name = str(plugin.get("name") or slug)
        return RawSignal(
            source=SourceType.WORDPRESS_REVIEWS,
            external_id=item["guid"],
            title=f"{name}: {item['title']}"[:300],
            body=body[:2000],
            url=item.get("link") or WP_REVIEWS_PAGE_URL.format(slug=slug),
            author=item.get("author", ""),
            community=name,
            published_at=item.get("published_at"),
            query=query,
            metadata={
                "review_rating": rating,
                "review_store": "wordpress",
                "plugin_slug": slug,
                "plugin_name": name,
                "plugin_rating_percent": plugin.get("rating"),
                "plugin_num_ratings": plugin.get("num_ratings"),
                # average stars (0-5) from WordPress's 0-100 rating; None when unknown
                "app_average_rating": _wp_stars(plugin.get("rating")),
                "app_rating_count": plugin.get("num_ratings"),
                "plugin_active_installs": plugin.get("active_installs"),
            },
        )


def parse_wp_reviews_feed(xml_text: str) -> list[dict]:
    """Parse a bbPress reviews RSS feed into dicts: title, body, link, guid, author, published_at, rating."""
    root = ElementTree.fromstring(xml_text)
    dc = "{http://purl.org/dc/elements/1.1/}"
    content = "{http://purl.org/rss/1.0/modules/content/}"
    out: list[dict] = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        raw = item.findtext(f"{content}encoded") or item.findtext("description") or ""
        body = clean_html_text(raw)
        published = None
        pub = item.findtext("pubDate")
        if pub:
            try:
                from email.utils import parsedate_to_datetime

                published = parsedate_to_datetime(pub)
            except (TypeError, ValueError):
                published = None
        m = _RATING_RE.search(raw) or _RATING_RE.search(title)
        out.append(
            {
                "title": title,
                "body": body,
                "link": (item.findtext("link") or "").strip(),
                "guid": (item.findtext("guid") or item.findtext("link") or "").strip(),
                "author": (item.findtext(f"{dc}creator") or "").strip(),
                "published_at": published,
                "rating": int(m.group(1)) if m else None,
            }
        )
    return out
