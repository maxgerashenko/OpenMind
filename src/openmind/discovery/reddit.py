"""Reddit crawler using Reddit's public JSON search endpoints."""

from datetime import datetime, timezone
import logging

import httpx

from openmind.discovery.base import BaseCrawler, clean_html_text
from openmind.models import RawSignal, SourceType

logger = logging.getLogger(__name__)


class RedditCrawler(BaseCrawler):
    """Crawls Reddit posts across specified subreddits or global search."""

    source_type = SourceType.REDDIT

    async def crawl(
        self,
        client: httpx.AsyncClient,
        query: str,
        limit: int = 15,
        **kwargs: object,
    ) -> list[RawSignal]:
        subreddits_arg = kwargs.get("subreddits")
        subreddits = (
            [str(s).strip().lstrip("r/") for s in subreddits_arg if str(s).strip()]
            if isinstance(subreddits_arg, (list, tuple))
            else []
        )
        targets = subreddits or [""]
        per_target = max(3, (limit + len(targets) - 1) // len(targets))

        signals: list[RawSignal] = []
        seen_ids: set[str] = set()

        for sub in targets:
            if len(signals) >= limit:
                break
            url = (
                f"https://www.reddit.com/r/{sub}/search.json"
                if sub
                else "https://www.reddit.com/search.json"
            )
            params = {
                "q": query,
                "sort": "relevance",
                "t": "year",
                "limit": per_target,
            }
            if sub:
                params["restrict_sr"] = "1"

            try:
                resp = await client.get(
                    url,
                    params=params,
                    headers=self._headers(),
                    timeout=self.timeout,
                    follow_redirects=True,
                )
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:
                logger.warning("Reddit crawl failed for r/%s (%s): %s", sub or "all", query, exc)
                self.note_error(exc)
                continue

            children = data.get("data", {}).get("children", [])
            for child in children:
                post = child.get("data", {})
                ext_id = str(post.get("id") or post.get("name") or "")
                if not ext_id or ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)

                permalink = post.get("permalink") or ""
                post_url = (
                    f"https://www.reddit.com{permalink}"
                    if permalink.startswith("/")
                    else (post.get("url") or "")
                )
                published_at = None
                if created_utc := post.get("created_utc"):
                    published_at = datetime.fromtimestamp(float(created_utc), tz=timezone.utc)

                body = clean_html_text(post.get("selftext") or "")
                signals.append(
                    RawSignal(
                        source=SourceType.REDDIT,
                        external_id=ext_id,
                        title=(post.get("title") or "").strip(),
                        body=body[:2500],
                        url=post_url,
                        author=post.get("author") or "",
                        community=f"r/{post.get('subreddit', sub or 'reddit')}",
                        engagement_score=int(post.get("score") or 0),
                        comment_count=int(post.get("num_comments") or 0),
                        published_at=published_at,
                        query=query,
                        metadata={"upvote_ratio": post.get("upvote_ratio")},
                    )
                )
                if len(signals) >= limit:
                    break

        return signals
