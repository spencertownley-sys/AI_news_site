"""AI and tech podcasts via their public RSS feeds, as a signal of what people are talking about.

Episodes are discussion, not reporting: they are collected at the social tier, so they never
count as an independent news source or lead a story. They feed The Hype (which stories are
being talked about most). Only the episode title and the first part of its show notes are
kept. Shows publish weekly or so, so an episode counts for three days after it airs.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, FetchError, entry_date, entry_summary, read_feed, run_collector

NAME = "podcasts"
MAX_PER_FEED = 3
LOOKBACK_HOURS = 72


def collect(ctx: Ctx) -> list[dict]:
    items: list[dict] = []
    for feed in ctx.watch.feeds.get("podcasts") or []:
        try:
            entries = read_feed(ctx, feed["url"])
        except FetchError as e:
            ctx.note(f"{feed['name']}: feed failed ({e})")
            continue
        kept = 0
        for e in entries:
            dt = entry_date(e)
            # Some hosts (Megaphone) give no episode page; the episode's audio file is its stable link.
            link = e.get("link") or next((x.get("href") for x in e.get("enclosures") or [] if x.get("href")), "")
            title = e.get("title", "")
            if not link or not title or not ctx.in_window(dt, slack_hours=LOOKBACK_HOURS):
                continue
            notes = entry_summary(e)[:600]
            # General-interest shows only count when the episode is about AI.
            if feed.get("filter") and not ctx.watch.is_relevant(f"{title}. {notes}"):
                continue
            items.append(ctx.item(
                id=f"{NAME}:{e.get('id') or link}:{title[:60]}", url=link, title=title, summary=notes,
                author=feed["name"], published_at=dt, tier="social", publisher=f"Podcast: {feed['name']}",
                raw={"feed": feed["url"], "show": feed["name"], "kind": "podcast"},
            ))
            kept += 1
            if kept >= MAX_PER_FEED:
                break
    return items


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="social")
