"""Lab and company blogs: RSS/Atom feeds (and sitemaps for labs with no feed).

Feed URLs come from data/watchlists/orgs.yaml. Items are tier "primary":
the organization is speaking for itself. An org marked `filter: true` publishes
on more than AI (IBM Research, Databricks, NVIDIA's company blog), so its posts
are kept only when they mention an AI topic from keywords.yaml.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import (Ctx, FetchError, entry_date, entry_summary, parse_date,
                               read_feed, run_collector, strip_html)

NAME = "lab_blogs"
MAX_PER_FEED = 15


def about_ai(ctx: Ctx, org: dict, title: str, summary: str) -> bool:
    """For broad company blogs: does the post mention an AI topic (not just the company)?"""
    if not org.get("filter"):
        return True
    rx = ctx.watch._topic_re
    return bool(rx and rx.search(f"{title}. {summary}"))


def from_feed(ctx: Ctx, org: dict, url: str) -> list[dict]:
    items = []
    for e in read_feed(ctx, url):
        dt = entry_date(e)
        link = e.get("link")
        if not link or not ctx.in_window(dt):
            continue
        if not about_ai(ctx, org, e.get("title", ""), entry_summary(e)):
            continue
        items.append(ctx.item(
            id=f"{NAME}:{link}", url=link, title=e.get("title", ""), summary=entry_summary(e),
            author=org["name"], published_at=dt, entities=[org["name"]],
            tier="primary", publisher=org["name"], raw={"feed": url},
        ))
        if len(items) >= MAX_PER_FEED:
            break
    return items


def from_sitemap(ctx: Ctx, org: dict, spec: dict) -> list[dict]:
    """Labs without a feed: read <lastmod> from the sitemap, then the page title."""
    xml = ctx.get(spec["url"]).text
    include = spec.get("include") or ["/"]
    found = []
    for block in re.findall(r"<url>(.*?)</url>", xml, flags=re.S):
        loc = re.search(r"<loc>\s*(.*?)\s*</loc>", block, flags=re.S)
        mod = re.search(r"<lastmod>\s*(.*?)\s*</lastmod>", block, flags=re.S)
        if not loc or not mod:
            continue
        url = loc.group(1).strip()
        path = "/" + url.split("/", 3)[-1] if url.count("/") >= 3 else "/"
        if not any(path.startswith(pfx) and len(path) > len(pfx) for pfx in include):
            continue
        dt = parse_date(mod.group(1))
        if ctx.in_window(dt):
            found.append((dt, url))
    items = []
    for dt, url in sorted(found, reverse=True)[:8]:
        title, summary = url.rstrip("/").rsplit("/", 1)[-1].replace("-", " ").title(), ""
        try:
            page = ctx.get(url, max_bytes=600_000).text
            m = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\'](.*?)["\']', page, flags=re.S | re.I)                 or re.search(r"<title[^>]*>(.*?)</title>", page, flags=re.S | re.I)
            if m:
                title = strip_html(m.group(1)).split(" | ")[0].split(" \\ ")[0]
            m = re.search(r'<meta[^>]+(?:name|property)=["\'](?:og:)?description["\'][^>]+content=["\'](.*?)["\']', page, flags=re.S | re.I)
            if m:
                summary = strip_html(m.group(1))
        except FetchError as e:
            ctx.note(f"{org['name']}: could not read {url}: {e}")
        if not about_ai(ctx, org, title, summary):
            continue
        items.append(ctx.item(
            id=f"{NAME}:{url}", url=url, title=title, summary=summary, author=org["name"],
            published_at=dt, entities=[org["name"]], tier="primary", publisher=org["name"],
            raw={"sitemap": spec["url"], "date_is_lastmod": True},
        ))
    return items


def collect(ctx: Ctx) -> list[dict]:
    items: list[dict] = []
    for org in ctx.watch.orgs:
        for url in org.get("feeds", []) or []:
            try:
                items += from_feed(ctx, org, url)
            except FetchError as e:
                ctx.note(f"{org['name']}: feed failed ({e})")
        for spec in org.get("sitemaps", []) or []:
            try:
                items += from_sitemap(ctx, org, spec)
            except FetchError as e:
                ctx.note(f"{org['name']}: sitemap failed ({e})")
    return items


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="primary")
