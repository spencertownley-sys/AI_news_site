"""Hacker News (Algolia API): AI stories in the window, by keyword and comment velocity."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, FetchError, parse_date, run_collector, strip_html

NAME = "hn"
API = "https://hn.algolia.com/api/v1/search_by_date"
MIN_POINTS = 15
KEEP = 60


def collect(ctx: Ctx) -> list[dict]:
    start = int(ctx.window_start.timestamp())
    hits: dict[str, dict] = {}
    for page in range(6):
        try:
            data = ctx.get(API, params={"tags": "story", "hitsPerPage": 200, "page": page,
                                        "numericFilters": f"created_at_i>{start},points>={MIN_POINTS}"},
                           api=True, min_interval=1.0).json()
        except FetchError as e:
            ctx.note(f"page {page} failed ({e})")
            break
        for h in data.get("hits", []):
            hits[h["objectID"]] = h
        if page + 1 >= data.get("nbPages", 0):
            break
    ranked = []
    for oid, h in hits.items():
        title = h.get("title") or ""
        text = strip_html(h.get("story_text") or "")
        if not ctx.watch.is_relevant(f"{title}. {text[:400]}", min_strength=2):
            continue
        dt = parse_date(h.get("created_at_i"))
        hours = max((ctx.window_end - dt).total_seconds() / 3600, 0.5) if dt else 12
        points, comments = h.get("points") or 0, h.get("num_comments") or 0
        velocity = (points + 2 * comments) / hours
        thread = f"https://news.ycombinator.com/item?id={oid}"
        ranked.append((velocity, ctx.item(
            id=f"hn:{oid}", url=h.get("url") or thread, title=title,
            summary=text or f"Hacker News discussion: {points} points, {comments} comments.",
            author=h.get("author", ""), published_at=dt, tier="social", publisher="Hacker News",
            raw={"points": points, "comments": comments, "velocity": round(velocity, 2), "discussion_url": thread,
                 "is_self_post": not h.get("url")},
        )))
    ranked.sort(key=lambda t: t[0], reverse=True)
    return [it for _, it in ranked[:KEEP]]


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="social")
