"""AI press and newsletters via RSS. Headlines only for paywalled sources.

A feed marked `aggregator: true` (Techmeme) is an editor-curated list of the day's
news: each entry links to its own page, and the first outside link in the entry
is the original article. That article becomes the item, credited to the outlet
that published it, and the aggregator's headline is used as the title. Nothing
from the aggregator's excerpt is kept.
"""
import re
import sys
from html import unescape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import (Ctx, FetchError, domain_of, entry_date, entry_summary, read_feed,
                               run_collector)

NAME = "press_rss"
MAX_PER_FEED = 25
HREF_RE = re.compile(r"""href=["'](https?://[^"']+)["']""", re.I)

# Outlets that commonly appear as the source of an aggregator entry, by domain. Names match
# feeds.yaml so a story from both the outlet's feed and the aggregator counts as one publisher.
OUTLETS = {
    "bloomberg.com": "Bloomberg", "reuters.com": "Reuters", "apnews.com": "Associated Press",
    "nytimes.com": "The New York Times", "wsj.com": "The Wall Street Journal", "ft.com": "Financial Times",
    "washingtonpost.com": "The Washington Post", "theinformation.com": "The Information",
    "cnbc.com": "CNBC", "axios.com": "Axios", "businessinsider.com": "Business Insider",
    "theverge.com": "The Verge", "techcrunch.com": "TechCrunch", "wired.com": "WIRED",
    "arstechnica.com": "Ars Technica", "semafor.com": "Semafor", "theguardian.com": "The Guardian",
    "bbc.co.uk": "BBC News", "bbc.com": "BBC News", "fortune.com": "Fortune", "cnn.com": "CNN",
    "nikkei.com": "Nikkei Asia", "latimes.com": "Los Angeles Times", "npr.org": "NPR", "scmp.com": "South China Morning Post", "404media.co": "404 Media",
    "platformer.news": "Platformer", "theatlantic.com": "The Atlantic", "economist.com": "The Economist",
    "venturebeat.com": "VentureBeat", "zdnet.com": "ZDNET", "engadget.com": "Engadget",
    "9to5mac.com": "9to5Mac", "macrumors.com": "MacRumors", "theregister.com": "The Register",
    "x.com": "X", "twitter.com": "X", "bsky.app": "Bluesky", "threads.com": "Threads",
}
# Where an aggregator links to a personal blog, a preprint or a code host, the page is the author's own, not a
# newsroom's report, so it is not press. (A research organisation's site goes in orgs.yaml as a primary source.)
NON_NEWS_HOSTS = ("substack.com", "medium.com", "github.io", "github.com", "lesswrong.com", "alignmentforum.org",
                  "arxiv.org", "huggingface.co", "wordpress.com", "blogspot.com", "ghost.io")
SOCIAL_HOSTS = {"x.com", "twitter.com", "bsky.app", "threads.com", "threads.net", "linkedin.com",
                "youtube.com", "facebook.com", "instagram.com"}


def outlet_name(url: str) -> str:
    host = domain_of(url)
    for dom, name in OUTLETS.items():
        if host == dom or host.endswith("." + dom):
            return name
    return host


def aggregated_link(entry, own_host: str) -> str | None:
    """The original article an aggregator entry points to: the first link off the aggregator's site."""
    html = entry.get("summary") or ""
    for c in entry.get("content") or []:
        html += c.get("value", "")
    for url in HREF_RE.findall(html):
        url = unescape(url)
        host = domain_of(url)
        if host and host != own_host and not host.endswith("." + own_host):
            return url
    return None


def collect_feeds(ctx: Ctx, feeds: list[dict], source_name: str, default_tier: str = "press") -> list[dict]:
    items: list[dict] = []
    for feed in feeds:
        try:
            entries = read_feed(ctx, feed["url"])
        except FetchError as e:
            ctx.note(f"{feed['name']}: feed failed ({e})")
            continue
        kept = 0
        aggregator = bool(feed.get("aggregator"))
        own_host = domain_of(feed["url"])
        for e in entries:
            dt = entry_date(e)
            link = e.get("link")
            if not link or not ctx.in_window(dt):
                continue
            title = e.get("title", "")
            publisher, raw = feed["name"], {"feed": feed["url"], "paywalled": bool(feed.get("paywalled"))}
            if aggregator:
                link = aggregated_link(e, own_host)
                if not link or domain_of(link) in SOCIAL_HOSTS:
                    continue
                publisher = outlet_name(link)
                raw.update({"via": feed["name"], "paywalled": True})
                host = domain_of(link)
                if host.endswith((".edu", ".gov")) or any(host == h or host.endswith("." + h) for h in NON_NEWS_HOSTS):
                    raw["unvetted"] = True
                summary = ""
            else:
                summary = "" if feed.get("paywalled") else entry_summary(e)
            if feed.get("filter") and not ctx.watch.is_relevant(f"{title}. {summary}"):
                continue
            items.append(ctx.item(
                id=f"{source_name}:{link}", url=link, title=title, summary=summary,
                author=e.get("author", "") or publisher, published_at=dt,
                tier=("social" if raw.get("unvetted") and ctx.watch.tier_for(link, "x") == "x"
                      else ctx.watch.tier_for(link, feed.get("tier", default_tier))) if aggregator
                else feed.get("tier", default_tier), publisher=publisher, raw=raw,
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
