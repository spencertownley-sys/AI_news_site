"""AI press and newsletters via RSS. Headlines only for paywalled sources."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, FetchError, entry_date, entry_summary, read_feed, run_collector

NAME = "press_rss"
MAX_PER_FEED = 25


def collect_feeds(ctx: Ctx, feeds: list[dict], source_name: str, default_tier: str = "press") -> list[dict]:
    items: list[dict] = []
    for feed in feeds:
        try:
            entries = read_feed(ctx, feed["url"])
        except FetchError as e:
            ctx.note(f"{feed['name']}: feed failed ({e})")
            continue
        kept = 0
        for e in entries:
            dt = entry_date(e)
            link = e.get("link")
            if not link or not ctx.in_window(dt):
                continue
            title = e.get("title", "")
            summary = "" if feed.get("paywalled") else entry_summary(e)
            if feed.get("filter") and not ctx.watch.is_relevant(f"{title}. {summary}"):
                continue
            items.append(ctx.item(
                id=f"{source_name}:{link}", url=link, title=title, summary=summary,
                author=e.get("author", "") or feed["name"], published_at=dt,
                tier=feed.get("tier", default_tier), publisher=feed["name"],
                raw={"feed": feed["url"], "paywalled": bool(feed.get("paywalled"))},
            ))
            kept += 1
            if kept >= MAX_PER_FEED:
                break
    return items


def collect(ctx: Ctx) -> list[dict]:
    feeds = (ctx.watch.feeds.get("press") or []) + (ctx.watch.feeds.get("newsletters") or [])
    return collect_feeds(ctx, feeds, NAME)


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="press")
