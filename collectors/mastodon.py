"""Mastodon: trending links and AI hashtag posts from a few public instances.

Mastodon's public API needs no key or account. Two reads per instance:

* /api/v1/trends/links: the articles most shared on that instance today, with how many
  posts and accounts shared each. An AI-related one becomes an item whose URL is the
  article itself, so it joins the news story it is about and counts toward The Hype.
* /api/v1/timelines/tag/<tag>: recent public posts under AI hashtags. Bots, replies and
  posts nobody engaged with are skipped.

Posts are discussion, never reporting: everything is collected at the social tier. Only the
post text, its link and its counts are kept, as for Bluesky.
"""
import re
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import (Ctx, FetchError, canonical_url, domain_of, looks_junk, parse_date, run_collector,
                               strip_html)

NAME = "mastodon"
TAG_PAGES = 2               # 40 posts a page
MIN_ENGAGEMENT = 3          # favourites + 2 x boosts + replies
MIN_TREND_SHARES = 3
KEEP = 120
HREF = re.compile(r'<a\s[^>]*href="([^"]+)"[^>]*>', re.I)


def api(ctx: Ctx, host: str, path: str, params: dict | None = None):
    return ctx.get(f"https://{host}{path}", params=params or {}, api=True, min_interval=0.5).json()


def links_in(status: dict) -> list[str]:
    """Links a post shares: its preview card, then plain links in the text (not mentions or hashtags)."""
    out = []
    card = status.get("card") or {}
    if card.get("url"):
        out.append(card["url"])
    for tag in re.finditer(r"<a\s[^>]*>", status.get("content") or "", re.I):
        a = tag.group(0)
        if 'class="mention' in a or "hashtag" in a or 'rel="tag"' in a:
            continue
        m = HREF.search(a)
        if m and m.group(1).startswith("http"):
            out.append(m.group(1))
    return list(dict.fromkeys(out))[:3]


def status_item(ctx: Ctx, s: dict, host: str, tag: str) -> tuple[float, dict] | None:
    s = s.get("reblog") or s
    acct = (s.get("account") or {})
    if acct.get("bot") or s.get("in_reply_to_id") or s.get("sensitive") or s.get("visibility") != "public":
        return None
    if s.get("language") not in (None, "en"):
        return None
    text = strip_html(s.get("content") or "")
    if not text or looks_junk(text):
        return None
    dt = parse_date(s.get("created_at"))
    if not ctx.in_window(dt):
        return None
    likes, boosts, replies = (int(s.get(k) or 0) for k in ("favourites_count", "reblogs_count", "replies_count"))
    engagement = likes + 2 * boosts + replies
    if engagement < MIN_ENGAGEMENT:
        return None
    card = s.get("card") or {}
    handle = acct.get("acct") or ""
    if "@" not in handle:
        handle = f"{handle}@{host}"
    hours = max((ctx.window_end - dt).total_seconds() / 3600, 0.5)
    item = ctx.item(
        id=f"mastodon:{s.get('uri') or s.get('url')}", url=s.get("url") or s.get("uri"), title=text[:140],
        summary=text, author=f"{acct.get('display_name') or handle} (@{handle})", published_at=dt,
        tier="social", publisher=f"Mastodon @{handle}",
        raw={"handle": handle, "likes": likes, "reposts": boosts, "replies": replies, "points": engagement,
             "velocity": round(engagement / hours, 2), "links": links_in(s), "via": f"#{tag} on {host}",
             "link_title": (card.get("title") or "")[:200], "kind": "post"},
    )
    item["raw"]["relevance"] = ctx.watch.match(f"{text}. {card.get('title') or ''}")["strength"]
    if item["raw"]["relevance"] < 2:
        return None
    return engagement, item


def trend_items(ctx: Ctx, host: str) -> list[dict]:
    out = []
    for link in api(ctx, host, "/api/v1/trends/links", {"limit": 20}) or []:
        url = canonical_url(link.get("url"))
        title = (link.get("title") or "").strip()
        if not url or not title:
            continue
        if ctx.watch.match(f"{title}. {link.get('description') or ''}")["strength"] < 2:
            continue
        # history: one row per day, newest first; the last two days are what is trending now.
        hist = (link.get("history") or [])[:2]
        shares = sum(int(h.get("uses") or 0) for h in hist)
        accounts = sum(int(h.get("accounts") or 0) for h in hist)
        if shares < MIN_TREND_SHARES:
            continue
        dt = parse_date(link.get("published_at"))
        if not ctx.in_window(dt, slack_hours=48):
            dt = ctx.window_end - timedelta(minutes=1)  # trending now, whenever it was published
        out.append(ctx.item(
            id=f"mastodon-trend:{host}:{url}", url=url, title=title,
            summary=(link.get("description") or "")[:300], published_at=dt, tier="social",
            publisher=f"Mastodon trending on {host}",
            raw={"links": [url], "link_title": title[:200], "shares": shares, "accounts": accounts,
                 "points": shares, "via": f"trending links on {host}", "kind": "trend",
                 "outlet": link.get("provider_name") or domain_of(url)},
        ))
    return out


def collect(ctx: Ctx) -> list[dict]:
    cfg = ctx.watch.feeds.get("mastodon") or {}
    items: list[dict] = []
    for host in cfg.get("trend_instances") or []:
        try:
            items += trend_items(ctx, host)
        except FetchError as e:
            ctx.note(f"{host} trending links: {e}")

    found: dict[str, tuple[float, dict]] = {}
    for host in cfg.get("tag_instances") or []:
        for tag in cfg.get("hashtags") or []:
            max_id = None
            for _ in range(TAG_PAGES):
                params = {"limit": 40, **({"max_id": max_id} if max_id else {})}
                try:
                    page = api(ctx, host, f"/api/v1/timelines/tag/{tag}", params) or []
                except FetchError as e:
                    ctx.note(f"#{tag} on {host}: {e}")
                    break
                for s in page:
                    res = status_item(ctx, s, host, tag)
                    if res and (res[1]["id"] not in found or res[0] > found[res[1]["id"]][0]):
                        found[res[1]["id"]] = res
                oldest = parse_date(page[-1].get("created_at")) if page else None
                if oldest is None or oldest < ctx.window_start:
                    break
                max_id = page[-1]["id"]
    posts = [it for _, it in sorted(found.values(), key=lambda p: -p[0])[:KEEP]]
    return items + posts


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="social")
