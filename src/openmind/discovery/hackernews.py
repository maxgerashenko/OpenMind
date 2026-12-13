"""Hacker News crawler using the public Algolia HN Search API."""

from datetime import datetime, timezone
import logging

import httpx

from openmind.discovery.base import BaseCrawler, clean_html_text
from openmind.models import RawSignal, SourceType

logger = logging.getLogger(__name__)

HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search"
SLICE_LIMIT = 60  # posts per date slice (backfill): a week of HN is far bigger than the nightly limit


class HackerNewsCrawler(BaseCrawler):
    """Crawls Hacker News stories, Ask HN threads, and pain-point comments."""

    source_type = SourceType.HACKER_NEWS

    async def crawl(
        self,
        client: httpx.AsyncClient,
        query: str,
        limit: int = 15,
        **kwargs: object,
    ) -> list[RawSignal]:
        signals: list[RawSignal] = []
        since_raw = ((kwargs.get("config") or {}) if isinstance(kwargs.get("config"), dict) else {}).get("since")
        since_ts = None
        if since_raw:
            try:
                since_ts = int(datetime.fromisoformat(since_raw).timestamp())
            except ValueError:
                pass
        until_ts = None
        if (kwargs.get("config") or {}).get("until"):
            try:
                until_ts = int(datetime.fromisoformat(kwargs["config"]["until"]).timestamp())
            except ValueError:
                pass
        seen_ids: set[str] = set()

        # A one-week slice needs a real sample; the nightly top-up keeps the small limit.
        if until_ts:
            limit = max(limit, SLICE_LIMIT)
        # Each batch gets its own share of the limit. Before, the story batch asked for the
        # whole limit and filled it, so the Ask HN and comment batches never ran.
        ask_quota = max(1, limit // 4)
        comment_quota = max(1, limit // 4)
        story_quota = max(1, limit - ask_quota - comment_quota)
        search_batches = [
            ({"query": query, "tags": "story", "hitsPerPage": story_quota}, story_quota),
            ({"query": query, "tags": "ask_hn", "hitsPerPage": ask_quota}, ask_quota),
            (
                {
                    "query": f"{query} frustrated OR alternative OR manual OR painful",
                    "tags": "comment",
                    "hitsPerPage": comment_quota,
                },
                comment_quota,
            ),
        ]

        for params, quota in search_batches:
            # Algolia matches every word of the query by default, so a phrase like "small business
            # pain points" found almost nothing in a one-week slice. Optional words give a ranked
            # match on any of them.
            params["optionalWords"] = params["query"]
            if since_ts:
                params["numericFilters"] = f"created_at_i>{since_ts}" + (
                    f",created_at_i<={until_ts}" if until_ts else ""
                )
            batch_start = len(signals)
            try:
                resp = await client.get(
                    HN_SEARCH_URL,
                    params=params,
                    headers=self._headers(),
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                payload = resp.json()
            except Exception as exc:
                logger.warning("Hacker News crawl failed for %s: %s", params, exc)
                self.note_error(exc)
                continue

            for hit in payload.get("hits", []):
                ext_id = str(hit.get("objectID", ""))
                if not ext_id or ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)

                is_comment = "comment" in (hit.get("_tags") or [])
                title = (
                    hit.get("title")
                    or hit.get("story_title")
                    or f"HN discussion on {query}"
                )
                raw_body = (
                    hit.get("comment_text")
                    if is_comment
                    else (hit.get("story_text") or "")
                )
                body = clean_html_text(raw_body or "")
                url = (
                    hit.get("url")
                    or hit.get("story_url")
                    or f"https://news.ycombinator.com/item?id={ext_id}"
                )

                published_at = None
                if created_i := hit.get("created_at_i"):
                    published_at = datetime.fromtimestamp(int(created_i), tz=timezone.utc)

                signals.append(
                    RawSignal(
                        source=SourceType.HACKER_NEWS,
                        external_id=ext_id,
                        title=title.strip(),
                        body=body[:2000],
                        url=url,
                        author=hit.get("author") or "",
                        community="ask_hn" if "ask_hn" in (hit.get("_tags") or []) else "hackernews",
                        engagement_score=int(hit.get("points") or 0),
                        comment_count=int(hit.get("num_comments") or 0),
                        published_at=published_at,
                        query=query,
                        metadata={"is_comment": is_comment},
                    )
                )
                if len(signals) - batch_start >= quota or len(signals) >= limit:
                    break

        return signals
