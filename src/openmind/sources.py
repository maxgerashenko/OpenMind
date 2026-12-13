"""Crawl sources live in the `sources` table; this module defines the seed rows and the model."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

SEED_SQL = (
    "INSERT OR IGNORE INTO sources (id, name, description, url, enabled, config_json, created_at) "
    "VALUES (?, ?, ?, ?, ?, ?, ?)"
)

SETTINGS_SEED_SQL = "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)"

CRAWL_QUERY_KEY = "crawl_query"
DEFAULT_CRAWL_QUERY = "small business pain points"
SETTINGS_SEED_ROWS: list[tuple[str, str]] = [(CRAWL_QUERY_KEY, DEFAULT_CRAWL_QUERY)]

_SEED_AT = "2026-12-10T00:00:00+00:00"

# id must match a SourceType value. `enabled` decides what `openmind crawl` uses by default.
# Seeded to match what the daily crawl used before sources moved into the database.
SEED_ROWS: list[tuple[Any, ...]] = [
    ("hackernews", "Hacker News", "Search of Hacker News stories and Ask/Show HN posts (Algolia API).",
     "https://news.ycombinator.com", 1, "{}", _SEED_AT),
    ("reddit", "Reddit", "Reddit official API (OAuth, read-only) search across the configured subreddits.",
     "https://www.reddit.com", 1,
     json.dumps({"subreddits": ["SaaS", "Entrepreneur", "smallbusiness"]}), _SEED_AT),
    ("web", "DuckDuckGo", "DuckDuckGo HTML search for complaints, pain points and alternatives.",
     "https://duckduckgo.com", 0, "{}", _SEED_AT),
    ("rss", "RSS feeds", "Any RSS/Atom feeds listed in this source's config (rss_urls).",
     "", 0, json.dumps({"rss_urls": []}), _SEED_AT),
]

_MKT_AT = "2026-12-10T10:30:00+00:00"
_LISTING = (" Listings are for-sale businesses (niche, price, revenue), not user pain posts: "
            "they are stored as raw signals but excluded from pain-point extraction.")
_JS = " Disabled: listings are rendered client-side with JavaScript; this crawler does not run a browser."
_BLOCKED = (" Disabled: the site serves a bot challenge / 403 to automated clients; "
            "OpenMind does not bypass anti-bot protection.")

TRUSTMRR_DESCRIPTION = (
    "Startups listed for sale on TrustMRR (about 3,000 of 14,350), read through TrustMRR's official API "
    "with an API key, under its acceptable-use policy: small volume, internal market signal only, never "
    "re-published, 100 startups a night at under 9 requests a minute."
    + _LISTING
)
TRUSTMRR_EXCLUDED = ["crypto-web3", "content-creation", "fintech", "iot-hardware", "no-code"]
TRUSTMRR_CONFIG = json.dumps({"pages_per_run": 10, "on_sale_only": True, "exclude_categories": TRUSTMRR_EXCLUDED})

YC_DESCRIPTION = (
    "Y Combinator's public company directory (about 6,400 launched companies: one-liner, industry, "
    "batch, status, team size), read as one ready-made JSON file from the unofficial yc-oss mirror on "
    "GitHub, refreshed daily. ycombinator.com itself is never requested. Companies show what founders "
    "are building; they are not user pain posts: stored as raw signals, excluded from pain-point extraction."
)
BUILDINPUBLIC_DESCRIPTION = (
    "Maker projects from the #buildinpublic community (name, pitch, website, maker). Small and polite: "
    "3 pages a night (the newest page plus two older ones), so the whole list of about 900 fills in over "
    "about three weeks. Makers presenting their own product, not user pain posts: stored as raw signals, "
    "excluded from pain-point extraction."
)
BUILDINPUBLIC_CONFIG = json.dumps({"pages_per_run": 3})

FLIPPA_DESCRIPTION = (
    "Business marketplace. Not crawled: Flippa's terms of service forbid robots, data mining and copying "
    "listings or prices without its written consent, even though robots.txt allows the pages."
)

# Marketplace and founder-content sources added after probing each site's robots.txt and page
# (2026-12-10). Enabled = a crawler exists and was verified against the live page.
MARKETPLACE_SEED_ROWS: list[tuple[Any, ...]] = [
    ("empireflippers", "Empire Flippers (apps)", "Vetted app businesses for sale." + _LISTING,
     "https://empireflippers.com/marketplace/application-businesses-for-sale/", 1, "{}", _MKT_AT),
    ("businessesforsale", "BusinessesForSale (apps)",
     "Apps for sale; page exposes titles and links only (price/profit only when in the title)." + _LISTING,
     "https://www.businessesforsale.com/search/apps-for-sale", 1, "{}", _MKT_AT),
    ("microns", "Microns.io", "Micro-startups for sale (home page 'latest' cards)." + _LISTING,
     "https://www.microns.io/", 1, "{}", _MKT_AT),
    ("buymicrostartups", "BuyMicroStartups",
     "Micro-startups for sale, Stripe-verified revenue. robots.txt: Content-Signal ai-train=no, "
     "so listing facts are stored for research only." + _LISTING,
     "https://www.buymicrostartups.com/marketplace", 1, "{}", _MKT_AT),
    ("podcast", "Nathan Latka - The Top podcast",
     "Founder interview episodes (RSS). Interviews, not pain posts: excluded from pain-point extraction.",
     "https://nathanlatkathetop.libsyn.com/", 1,
     json.dumps({"rss_urls": ["https://nathanlatkathetop.libsyn.com/rss"]}), _MKT_AT),
    ("acquire", "Acquire.com (mobile apps)", "Startup marketplace." + _JS,
     "https://acquire.com/mobile-apps-for-sale/", 0, "{}", _MKT_AT),
    ("flippa", "Flippa", FLIPPA_DESCRIPTION,
     "https://flippa.com/search", 0, "{}", _MKT_AT),
    ("dealslide", "DealSlide (mobile apps)", "Mobile apps for sale." + _BLOCKED,
     "https://dealslide.com/mobile-apps-for-sale", 0, "{}", _MKT_AT),
    ("bizbuysell", "BizBuySell (software & apps)", "Business-for-sale marketplace." + _BLOCKED,
     "https://www.bizbuysell.com/software-and-app-companies-for-sale/", 0, "{}", _MKT_AT),
    ("appacquire", "AppAcquire",
     "iOS and Android apps for sale (price, monthly revenue, downloads, platform, category, listed date). "
     "robots.txt allows crawling; one request reads the whole catalogue." + _LISTING,
     "https://appacquire.com/apps", 1, "{}", _MKT_AT),
    ("trustmrr", "TrustMRR", TRUSTMRR_DESCRIPTION, "https://trustmrr.com/", 1, TRUSTMRR_CONFIG, _MKT_AT),
    ("starterstory", "Starter Story", "Founder case studies and ideas. Disabled: content sits behind a login wall.",
     "https://www.starterstory.com/home", 0, "{}", _MKT_AT),
    ("ycombinator", "YC company directory", YC_DESCRIPTION,
     "https://github.com/yc-oss/api", 1, "{}", _MKT_AT),
    ("buildinpublic", "Build in Public (projects)", BUILDINPUBLIC_DESCRIPTION,
     "https://buildinpublic.com/projects", 1, BUILDINPUBLIC_CONFIG, _MKT_AT),
]
SEED_ROWS += MARKETPLACE_SEED_ROWS

_REV_AT = "2026-12-11T07:00:00+00:00"
_REVIEW_TERMS = [
    "invoicing", "appointment booking", "inventory management", "bookkeeping", "expense tracker",
    "time tracking", "crm", "project management", "payroll", "scheduling", "email marketing",
    "customer support", "helpdesk", "point of sale", "restaurant reservations", "fitness coaching",
    "property management", "field service", "form builder", "e-commerce shipping",
]
_REVIEW_PAGING = {"review_pages": 3, "reviews_per_app": 25, "max_reviews": 300}

# App-review sources: low-star reviews (1-3 stars) of apps/plugins found by search term. They are
# real user voice, so they feed pain-point extraction like community posts. Edit search_terms,
# app_ids / plugin_slugs and max_stars in config.
REVIEWS_SEED_ROWS: list[tuple[Any, ...]] = [
    ("applereviews", "Apple App Store reviews",
     "Low-star (1-3) customer reviews of apps found by search term, from Apple's public iTunes Search "
     "API and customer-reviews feed. Real user complaints; stored raw with star rating and app name.",
     "https://apps.apple.com/", 1,
     json.dumps({"search_terms": _REVIEW_TERMS, "country": "us", "max_stars": 3, "apps_per_term": 8, **_REVIEW_PAGING}), _REV_AT),
    ("wordpressreviews", "WordPress plugin reviews",
     "Low-star (1-3) reviews of WordPress.org plugins found by search term, from the public plugin "
     "directory API and each plugin's reviews feed. Real user complaints; stored raw.",
     "https://wordpress.org/plugins/", 1,
     json.dumps({"search_terms": _REVIEW_TERMS, "max_stars": 3, "plugins_per_term": 8, "search_pages": 1, **_REVIEW_PAGING}), _REV_AT),
]
SEED_ROWS += REVIEWS_SEED_ROWS


# Why a source is not collecting, as a short label for the Flow chip and the source pane (column
# sources.inactive_reason, migration 0015). The site shows it only while the source is off or its
# last crawl collected nothing, so a label can stay stored after the source starts working.
INACTIVE_REASONS: dict[str, str] = {
    "reddit": "Waiting for Reddit API approval",
    "web": "DuckDuckGo blocks automated requests",
    "rss": "No feeds added yet",
    "acquire": "Needs an account, no public API",
    "flippa": "Terms forbid crawling without written permission",
    "dealslide": "Blocked by the site's bot check",
    "bizbuysell": "Blocked by the site's bot check",
    "starterstory": "Content is behind a login",
}
# Only fills an empty label, so a reason edited in the table is never overwritten.
INACTIVE_REASON_SEED_SQL = "UPDATE sources SET inactive_reason = ? WHERE id = ? AND inactive_reason = ''"


class Source(BaseModel):
    id: str
    name: str
    description: str = ""
    url: str = ""
    enabled: bool = True
    inactive_reason: str = ""
    config: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None

    @classmethod
    def from_row(cls, row: Any) -> "Source":
        try:
            config = json.loads(row["config_json"] or "{}")
        except ValueError:
            config = {}
        return cls(
            id=row["id"], name=row["name"], description=row["description"], url=row["url"],
            enabled=bool(row["enabled"]), config=config,
            inactive_reason=(row["inactive_reason"] if "inactive_reason" in row.keys() else "") or "",
            created_at=datetime.fromisoformat(row["created_at"]) if row["created_at"] else None,
        )
