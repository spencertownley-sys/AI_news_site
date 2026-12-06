"""Threads: Meta Graph API keyword search.

Needs THREADS_ACCESS_TOKEN from an app that has passed review for
threads_basic and threads_keyword_search. Without the token, or without the
permissions, the collector logs why and writes nothing.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, FetchError, parse_date, run_collector
from pipeline import core

NAME = "threads"
API = "https://graph.threads.net/v1.0/keyword_search"
FIELDS = "id,text,permalink,timestamp,username,media_type,has_replies,is_quote_post"


def collect(ctx: Ctx) -> list[dict]:
    token = core.env("THREADS_ACCESS_TOKEN")
    if not token:
        ctx.note("THREADS_ACCESS_TOKEN is not set; skipping Threads.")
        return []
    since = int(ctx.window_start.timestamp())
    items: dict[str, dict] = {}
    for term in ctx.watch.search_terms:
        try:
            # use_cache=False keeps the token (a query parameter) out of the cache metadata.
            data = ctx.get(API, params={"q": term, "search_type": "TOP", "fields": FIELDS, "since": since,
                                        "limit": 25, "access_token": token},
                           api=True, min_interval=1.5, use_cache=False).json()
        except FetchError as e:
            if e.status in (400, 401, 403):
                ctx.note(f"Threads refused the request (HTTP {e.status}): token missing, expired, or the app lacks "
                         "threads_keyword_search. Skipping Threads.")
                break
            ctx.note(f"search {term!r} failed (HTTP {e.status})")
            continue
        for post in data.get("data", []):
            text = (post.get("text") or "").strip()
            user = post.get("username") or ""
            dt = parse_date(post.get("timestamp"))
            if not text or not post.get("permalink") or not ctx.in_window(dt):
                continue
            item = ctx.item(
                id=f"threads:{post['id']}", url=post["permalink"], title=text[:140], summary=text,
                author=f"@{user}", published_at=dt, tier="social", publisher=f"Threads @{user}",
                raw={"handle": user, "via": f"search:{term}", "media_type": post.get("media_type")},
            )
            if item["raw"]["relevance"] >= 2:
                items[item["id"]] = item
    return list(items.values())


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="social")
