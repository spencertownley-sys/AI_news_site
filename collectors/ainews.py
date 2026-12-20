"""AINews (Latent Space / smol.ai): its daily AI Twitter Recap and AI Reddit Recap, as an attention signal.

AINews reads hundreds of AI accounts on X and the AI subreddits every weekday and publishes a recap
with links to the posts it cites. This site has no X or Reddit access, so these recaps stand in:

* each top-level bullet of the "AI Twitter Recap" becomes an item that carries the X post links it
  cites (counted, never quoted) and any article links (so it joins the story it is about);
* each thread in the "AI Reddit Recap" becomes an item with its Reddit link and AINews' "Activity"
  number for it.

Everything is social tier: a recap never makes a story news, and its wording is used only to match
it to stories, never shown. The feed is Latent Space's public RSS (robots.txt allows it).
"""
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, FetchError, canonical_url, domain_of, entry_date, read_feed, run_collector

NAME = "ainews"
SLACK_HOURS = 30            # a daily issue counts for the edition after it, too
MAX_BULLETS = 60
X_STATUS = re.compile(r"^https?://(?:www\.)?(?:x|twitter)\.com/[^/]+/status/(\d+)")
REDDIT_THREAD = re.compile(r"^https?://(?:www\.|old\.)?reddit\.com/r/[^/]+/comments/")
ACTIVITY = re.compile(r"\(Activity:\s*([\d,]+)\)")
OWN_HOSTS = {"latent.space", "smol.ai", "news.smol.ai", "substack.com", "substackcdn.com"}


class Bullets(HTMLParser):
    """Top-level <li> bullets under each <h1> section: their text and links."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.section, self.in_h1, self.h1_text = "", False, ""
        self.depth = 0          # <ul>/<ol> nesting
        self.cur = None         # the open top-level bullet
        self.bullets: list[dict] = []

    def handle_starttag(self, tag, attrs):
        if tag == "h1":
            self.in_h1, self.h1_text = True, ""
        elif tag in ("ul", "ol"):
            self.depth += 1
        elif tag == "li" and self.depth == 1 and self.cur is None:
            self.cur = {"section": self.section, "text": [], "bold": [], "links": [], "in_b": 0, "bold_done": False}
        elif tag in ("b", "strong") and self.cur is not None:
            self.cur["in_b"] += 1
        elif tag == "a" and self.cur is not None:
            href = dict(attrs).get("href") or ""
            if href.startswith("http"):
                self.cur["links"].append(href)

    def handle_endtag(self, tag):
        if tag == "h1":
            self.in_h1, self.section = False, self.h1_text.strip()
        elif tag in ("ul", "ol"):
            self.depth = max(0, self.depth - 1)
        elif tag == "li" and self.depth == 1 and self.cur is not None:
            self.bullets.append(self.cur)
            self.cur = None
        elif tag in ("b", "strong") and self.cur is not None:
            self.cur["in_b"] = max(0, self.cur["in_b"] - 1)
            if not self.cur["in_b"] and self.cur["bold"]:
                self.cur["bold_done"] = True  # the lead is the first bold run only

    def handle_data(self, data):
        if self.in_h1:
            self.h1_text += data
        if self.cur is not None:
            self.cur["text"].append(data)
            if self.cur["in_b"] and not self.cur["bold_done"]:
                self.cur["bold"].append(data)


def issue_html(entry) -> str:
    for c in entry.get("content") or []:
        if c.get("value"):
            return c["value"]
    return entry.get("summary") or ""


def clean(parts: list[str]) -> str:
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def collect(ctx: Ctx) -> list[dict]:
    cfg = (ctx.watch.feeds.get("ainews") or {})
    url = cfg.get("url") or "https://www.latent.space/feed"
    try:
        entries = read_feed(ctx, url)
    except FetchError as e:
        ctx.note(f"AINews feed failed ({e})")
        return []
    items: list[dict] = []
    for e in entries:
        title = e.get("title") or ""
        dt = entry_date(e)
        if not title.startswith("[AINews]") or not ctx.in_window(dt, slack_hours=SLACK_HOURS):
            continue
        issue = (e.get("link") or "").split("?")[0]
        p = Bullets()
        p.feed(issue_html(e))
        n = 0
        for b in p.bullets:
            section = b["section"].lower()
            text, lead = clean(b["text"]), clean(b["bold"]) or clean(b["text"])[:140]
            links = list(dict.fromkeys(b["links"]))
            articles = [canonical_url(u) for u in links
                        if not X_STATUS.match(u) and not REDDIT_THREAD.match(u)
                        and not any(domain_of(u) == h or domain_of(u).endswith("." + h) for h in OWN_HOSTS)]
            if "twitter recap" in section:
                x_ids = sorted({m.group(1) for m in (X_STATUS.match(u) for u in links) if m})
                if not x_ids:
                    continue
                n += 1
                items.append(ctx.item(
                    id=f"ainews:{issue}?recap=x{n}", url=f"{issue}?recap=x{n}", title=lead[:200], summary=text[:500],
                    published_at=dt, tier="social", publisher="AINews: AI Twitter Recap",
                    raw={"kind": "x_recap", "x_ids": x_ids, "x_posts": len(x_ids), "links": articles[:5],
                         "points": len(x_ids), "issue": issue},
                ))
            elif "reddit recap" in section or section.startswith("/r/") or "subreddit" in section:
                thread = next((u for u in links if REDDIT_THREAD.match(u)), "")
                m = ACTIVITY.search(text)
                if not thread or not m:
                    continue
                activity = int(m.group(1).replace(",", ""))
                lead = re.sub(r"\(Activity:.*", "", lead).strip() or text[:140]
                items.append(ctx.item(
                    id=f"ainews:{canonical_url(thread)}", url=canonical_url(thread), title=lead[:200],
                    summary=text[:500], published_at=dt, tier="social", publisher="AINews: AI Reddit Recap",
                    raw={"kind": "reddit_recap", "activity": activity, "points": activity,
                         "links": articles[:5], "issue": issue},
                ))
            if len(items) >= MAX_BULLETS * 2:
                break
    return items


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="social")
