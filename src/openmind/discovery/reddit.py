"""Reddit crawler using Reddit's official OAuth API (app-only, read-only).

Needs a Reddit app of type "script" (reddit.com/prefs/apps). The client id and secret come from
OPENMIND_REDDIT_CLIENT_ID / OPENMIND_REDDIT_CLIENT_SECRET. Without them the crawler does nothing
except report "not configured", so the run shows why Reddit returned no posts. No scraping
fallback: unauthenticated www.reddit.com requests are blocked and against Reddit's API terms.
"""

from datetime import datetime, timezone
import logging

import httpx

from openmind.discovery.base import BaseCrawler, clean_html_text
from openmind.models import RawSignal, SourceType

logger = logging.getLogger(__name__)

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API_BASE = "https://oauth.reddit.com"
NOT_CONFIGURED = (
    "Reddit is not connected: add the REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET "
    "repository secrets (see README, Reddit)."
)


class RedditCrawler(BaseCrawler):
    """Crawls Reddit posts across specified subreddits or global search via OAuth."""

    source_type = SourceType.REDDIT

    def __init__(
        self,
        user_agent: str,
        timeout: float = 20.0,
        client_id: str = "",
        client_secret: str = "",
    ) -> None:
        super().__init__(user_agent=user_agent, timeout=timeout)
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()

    async def _get_token(self, client: httpx.AsyncClient) -> str:
        resp = await client.post(
            TOKEN_URL,
            auth=(self.client_id, self.client_secret),
            data={"grant_type": "client_credentials"},
            headers={"User-Agent": self.user_agent},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        token = resp.json().get("access_token")
        if not token:
            raise RuntimeError("Reddit token response had no access_token")
        return str(token)

    async def crawl(
        self,
        client: httpx.AsyncClient,
        query: str,
        limit: int = 15,
        **kwargs: object,
    ) -> list[RawSignal]:
        if not (self.client_id and self.client_secret):
            self.errors.append(NOT_CONFIGURED)
            return []
        try:
            token = await self._get_token(client)
        except Exception as exc:
            logger.warning("Reddit sign-in failed: %s", exc)
            self.errors.append(f"Reddit sign-in failed: {str(exc)[:250]}")
            return []

        subreddits_arg = kwargs.get("subreddits")
        subreddits = (
            [str(s).strip().removeprefix("r/") for s in subreddits_arg if str(s).strip()]
            if isinstance(subreddits_arg, (list, tuple))
            else []
        )
        targets = subreddits or [""]
        per_target = max(3, (limit + len(targets) - 1) // len(targets))
        headers = {"User-Agent": self.user_agent, "Authorization": f"bearer {token}"}

        signals: list[RawSignal] = []
        seen_ids: set[str] = set()

        for i, sub in enumerate(targets):
            if len(signals) >= limit:
                break
            if i:
                await self.polite_delay()
            url = f"{API_BASE}/r/{sub}/search" if sub else f"{API_BASE}/search"
            params = {
                "q": query,
                "sort": "relevance",
                "t": "year",
                "limit": per_target,
                "raw_json": 1,
                "type": "link",
            }
            if sub:
                params["restrict_sr"] = "1"

            try:
                resp = await client.get(url, params=params, headers=headers, timeout=self.timeout)
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:
                logger.warning("Reddit crawl failed for r/%s (%s): %s", sub or "all", query, exc)
                self.note_error(exc)
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
                    break  # rate limited: stop, do not hammer the API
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

            # Respect Reddit's rate-limit headers: stop early when the window is used up.
            try:
                remaining = float(resp.headers.get("x-ratelimit-remaining", "100"))
            except ValueError:
                remaining = 100.0
            if remaining < 2:
                self.errors.append("Reddit rate limit reached; stopped early for this run.")
                break

        return signals
