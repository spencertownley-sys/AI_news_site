"""Techmeme's front page: how many outlets cover each story, and which X, Bluesky, Threads, LinkedIn and
Mastodon posts Techmeme's editors list as reactions to it.

Techmeme's RSS feed (in press_rss) gives the stories; its front page adds, under each one, a "More:"
list of other outlets and lists of social reactions. That is the site's only window onto X and
LinkedIn: the posts are counted (by their links), never fetched or quoted.

Each AI-related front-page story becomes one social-tier item whose URL is the lead article's, with
every outlet link in `links`, so it joins the matching news story. robots.txt allows the front page.
"""
import re
import sys
from html import unescape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, FetchError, canonical_url, domain_of, run_collector, strip_html

NAME = "techmeme"
URL = "https://www.techmeme.com/"
HEAD = re.compile(r'<A CLASS="ourh" HREF="([^"]+)">(.*?)</A>', re.I | re.S)
SECTION = re.compile(r'<SPAN CLASS="drhed">([^<:]+):</SPAN>(?:&nbsp;|\s)*<span class="bls">(.*?)</span>', re.I | re.S)
HREF = re.compile(r'HREF="([^"]+)"', re.I)
CITE = re.compile(r"<CITE>(.*?)</CITE>", re.I | re.S)
# Techmeme is general tech: a story counts as AI news when the watchlists match it, or its headline plainly
# says AI (the watchlists treat a bare "AI" as too weak on its own for general feeds).
AI_WORDS = re.compile(r"\bAI\b|\bA\.I\.|artificial intelligence|\bLLMs?\b|\bAGI\b|chatbot|data cent(?:er|re)s?", re.I)
NETWORKS = {"x": "x", "bluesky": "bluesky", "threads": "threads", "linkedin": "linkedin", "mastodon": "mastodon"}


def parse(html: str) -> list[dict]:
    stories = []
    for block in re.split(r'<DIV CLASS="clus">', html, flags=re.I)[1:]:
        m = HEAD.search(block)
        if not m:
            continue
        cite = CITE.search(block[:m.start()])
        # "Jake Conley / Yahoo Finance:" -> "Yahoo Finance"
        outlet = strip_html(unescape(cite.group(1))).rstrip(":").split("/")[-1].strip() if cite else ""
        story = {"url": unescape(m.group(1)), "title": strip_html(unescape(m.group(2))), "outlet": outlet, "more": [],
                 **{k: [] for k in NETWORKS.values()}}
        for name, body in SECTION.findall(block):
            key = name.strip().lower()
            links = [unescape(u) for u in HREF.findall(body)]
            if key == "more":
                story["more"] += links
            elif key in NETWORKS:
                story[NETWORKS[key]] += links
        stories.append(story)
    return stories


def collect(ctx: Ctx) -> list[dict]:
    try:
        html = ctx.get(URL, min_interval=2.0).text
    except FetchError as e:
        ctx.note(f"front page failed ({e})")
        return []
    items = []
    for s in parse(html):
        url = canonical_url(s["url"])
        more = [canonical_url(u) for u in s["more"]]
        if not url or (ctx.watch.match(s["title"])["strength"] < 2 and not AI_WORDS.search(s["title"])):
            continue
        outlets = len({domain_of(u) for u in [url] + more if u})
        items.append(ctx.item(
            id=f"techmeme:{url}", url=url, title=s["title"], published_at=ctx.window_end, tier="social",
            publisher="Techmeme front page",
            raw={"kind": "techmeme", "outlet": s["outlet"][:80], "links": [url] + more[:30], "outlets": outlets,
                 "x_ids": sorted({u.rstrip("/").rsplit("/", 1)[-1] for u in s["x"] if "/status/" in u}),
                 "social_links": sorted({canonical_url(u) for u in s["bluesky"] + s["threads"] + s["mastodon"]}),
                 "linkedin_posts": len(set(s["linkedin"])), "points": outlets},
        ))
    return items


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="social")
