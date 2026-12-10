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
    ("reddit", "Reddit", "Public JSON search across the configured subreddits.",
     "https://www.reddit.com", 1,
     json.dumps({"subreddits": ["SaaS", "Entrepreneur", "smallbusiness"]}), _SEED_AT),
    ("web", "DuckDuckGo", "DuckDuckGo HTML search for complaints, pain points and alternatives.",
     "https://duckduckgo.com", 0, "{}", _SEED_AT),
    ("rss", "RSS feeds", "Any RSS/Atom feeds listed in this source's config (rss_urls).",
     "", 0, json.dumps({"rss_urls": []}), _SEED_AT),
]


class Source(BaseModel):
    id: str
    name: str
    description: str = ""
    url: str = ""
    enabled: bool = True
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
            created_at=datetime.fromisoformat(row["created_at"]) if row["created_at"] else None,
        )
