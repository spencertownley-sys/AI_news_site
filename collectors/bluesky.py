"""Bluesky: keyword search plus author feeds for the people and orgs watchlists.

Uses the public AppView API with no authentication. The spec'd host
(public.api.bsky.app) refuses searchPosts for some networks, so search falls
back to api.bsky.app, which serves the same public XRPC method.
Only public post text and engagement counts are stored.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, FetchError, looks_junk, parse_date, run_collector

NAME = "bluesky"
HOSTS = ["https://public.api.bsky.app", "https://api.bsky.app"]
MIN_ENGAGEMENT_SEARCH = 15
KEEP = 140


def xrpc(ctx: Ctx, method: str, params: dict, state: dict) -> dict:
    hosts = HOSTS[state.get(method, 0):]
    last: FetchError | None = None
    for i, host in enumerate(hosts):
        try:
            return ctx.get(f"{host}/xrpc/{method}", params=params, api=True, min_interval=0.35).json()
        except FetchError as e:
            last = e
            if e.status in (401, 403) and i + 1 < len(hosts):
                state[method] = state.get(method, 0) + 1  # remember: this host refuses the method
                continue
            raise
    raise last or FetchError("no host")


def post_to_item(ctx: Ctx, post: dict, via: str) -> tuple[float, dict] | None:
    record = post.get("record") or {}
    text = (record.get("text") or "").strip()
    author = post.get("author") or {}
    handle = author.get("handle") or ""
    uri = post.get("uri") or ""
    if not text or not handle or not uri or record.get("reply") or looks_junk(text):
        return None
    if record.get("langs") and "en" not in record["langs"]:
        return None
    if any((l.get("val") or "") in ("porn", "sexual", "nudity", "graphic-media", "!hide", "!warn", "spam")
           for l in (post.get("labels") or []) + (author.get("labels") or [])):
        return None
    dt = parse_date(record.get("createdAt") or post.get("indexedAt"))
    if not ctx.in_window(dt):
        return None
    rkey = uri.rsplit("/", 1)[-1]
    url = f"https://bsky.app/profile/{handle}/post/{rkey}"
    likes, reposts, replies, quotes = (post.get(k) or 0 for k in ("likeCount", "repostCount", "replyCount", "quoteCount"))
    engagement = likes + 2 * reposts + replies + 2 * quotes
    hours = max((ctx.window_end - dt).total_seconds() / 3600, 0.5)
    links = []
    embed = (record.get("embed") or {}).get("external") or {}
    if embed.get("uri"):
        links.append(embed["uri"])
    for facet in record.get("facets") or []:
        for feat in facet.get("features") or []:
            if feat.get("uri"):
                links.append(feat["uri"])
    name = author.get("displayName") or handle
    item = ctx.item(
        id=f"bluesky:{uri}", url=url, title=text[:140], summary=text, author=f"{name} (@{handle})",
        published_at=dt, tier="social", publisher=f"Bluesky @{handle}",
        raw={"handle": handle, "likes": likes, "reposts": reposts, "replies": replies, "quotes": quotes,
             "points": engagement, "velocity": round(engagement / hours, 2), "links": links[:3], "via": via,
             "link_title": (embed.get("title") or "")[:200]},
    )
    # Relevance counts the linked article's title too ("worth a read" + an AI link).
    item["raw"]["relevance"] = ctx.watch.match(f"{text}. {embed.get('title') or ''}")["strength"]
    return engagement, item


def collect(ctx: Ctx) -> list[dict]:
    state: dict = {}
    found: dict[str, tuple[float, dict]] = {}
    since = ctx.window_start.strftime("%Y-%m-%dT%H:%M:%SZ")

    handles: list[tuple[str, str]] = []
    for p in ctx.watch.people:
        if p.get("bluesky"):
            handles.append((p["bluesky"], p["name"]))
    for o in ctx.watch.orgs:
        if o.get("bluesky"):
            handles.append((o["bluesky"], o["name"]))

    # 1. Author feeds for the watchlists: everything they posted about AI.
    failures = 0
    for handle, name in handles:
        try:
            data = xrpc(ctx, "app.bsky.feed.getAuthorFeed",
                        {"actor": handle, "limit": 30, "filter": "posts_no_replies"}, state)
        except FetchError as e:
            failures += 1
            if failures <= 3:
                ctx.note(f"author feed {handle}: {e}")
            continue
        for row in data.get("feed", []):
            if row.get("reason"):  # a repost of someone else
                continue
            res = post_to_item(ctx, row.get("post") or {}, f"watchlist:{name}")
            if not res:
                continue
            engagement, item = res
            if item["raw"]["relevance"] < 2:
                continue
            item["entities"] = list(dict.fromkeys([name] + item["entities"]))
            item["raw"]["watchlisted"] = True
            found[item["id"]] = (engagement + 50, item)
    if failures > 3:
        ctx.note(f"{failures} author feeds failed in total")

    # 2. Keyword search: what the wider network is saying.
    for term in ctx.watch.search_terms:
        try:
            data = xrpc(ctx, "app.bsky.feed.searchPosts",
                        {"q": term, "sort": "top", "limit": 40, "since": since, "lang": "en"}, state)
        except FetchError as e:
            ctx.note(f"search {term!r}: {e}")
            if e.status in (401, 403):
                ctx.note("Bluesky search is refusing unauthenticated requests; keeping author feeds only.")
                break
            continue
        for post in data.get("posts", []):
            res = post_to_item(ctx, post, f"search:{term}")
            if not res:
                continue
            engagement, item = res
            if engagement < MIN_ENGAGEMENT_SEARCH or item["raw"]["relevance"] < 3:
                continue
            if item["id"] not in found:
                found[item["id"]] = (engagement, item)

    ranked = sorted(found.values(), key=lambda t: t[0], reverse=True)
    return [it for _, it in ranked[:KEEP]]


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="social")
