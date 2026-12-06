"""Reddit: hot and new posts from AI subreddits.

Uses the public JSON endpoints with the User-Agent from REDDIT_USER_AGENT.
Reddit often refuses datacenter IP addresses (HTTP 403/429) on these
endpoints; if REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET are set, the
collector uses the official OAuth API (application-only) instead. If both
routes are refused the collector logs it and the edition ships without Reddit.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requests

from collectors.common import Ctx, FetchError, parse_date, run_collector
from pipeline import core

NAME = "reddit"
KEEP_PER_SUB = 12


def oauth_token(ua: str) -> str:
    cid, secret = core.env("REDDIT_CLIENT_ID"), core.env("REDDIT_CLIENT_SECRET")
    if not (cid and secret):
        return ""
    try:
        r = requests.post("https://www.reddit.com/api/v1/access_token", auth=(cid, secret),
                          data={"grant_type": "client_credentials"}, headers={"User-Agent": ua}, timeout=20)
        return r.json().get("access_token", "") if r.status_code == 200 else ""
    except (requests.RequestException, ValueError):
        return ""


def collect(ctx: Ctx) -> list[dict]:
    ua = core.env("REDDIT_USER_AGENT", "the-context-window/1.0")
    token = oauth_token(ua)
    base = "https://oauth.reddit.com" if token else "https://www.reddit.com"
    headers = {"User-Agent": ua}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    subs = ctx.watch.feeds.get("subreddits") or ["LocalLLaMA", "MachineLearning", "OpenAI", "ClaudeAI", "singularity"]
    items: dict[str, tuple[float, dict]] = {}
    blocked = 0
    for sub in subs:
        for sort in ("hot", "new"):
            url = f"{base}/r/{sub}/{sort}" + ("" if token else ".json")
            try:
                data = ctx.get(url, params={"limit": 50, "raw_json": 1}, headers=headers, api=True, min_interval=2.0).json()
            except FetchError as e:
                blocked += 1
                ctx.note(f"r/{sub}/{sort}: {e}")
                if e.status in (403, 429) and blocked >= 2:
                    ctx.note("Reddit is refusing this network (HTTP 403/429); skipping the remaining subreddits. "
                             "Set REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET to use the OAuth API (see .env.example).")
                    return [it for _, it in items.values()]
                continue
            for child in (data.get("data") or {}).get("children", []):
                p = child.get("data") or {}
                if p.get("stickied") or p.get("over_18") or p.get("removed_by_category"):
                    continue
                dt = parse_date(p.get("created_utc"))
                if not ctx.in_window(dt):
                    continue
                score, comments = p.get("score") or 0, p.get("num_comments") or 0
                if sort == "new" and score < 20:
                    continue
                hours = max((ctx.window_end - dt).total_seconds() / 3600, 0.5)
                velocity = (score + 2 * comments) / hours
                thread = "https://www.reddit.com" + p.get("permalink", "")
                external = p.get("url_overridden_by_dest") or ""
                is_link = bool(external) and "reddit.com" not in external and "redd.it" not in external
                items[p["id"]] = (velocity, ctx.item(
                    id=f"reddit:{p['id']}", url=external if is_link else thread, title=p.get("title", ""),
                    summary=(p.get("selftext") or "")[:500] or f"r/{sub} discussion: {score} points, {comments} comments.",
                    author=f"u/{p.get('author', '')}", published_at=dt, tier="social", publisher=f"Reddit r/{sub}",
                    raw={"subreddit": sub, "points": score, "comments": comments, "velocity": round(velocity, 2),
                         "discussion_url": thread, "flair": p.get("link_flair_text") or ""},
                ))
    by_sub: dict[str, list] = {}
    for velocity, it in items.values():
        by_sub.setdefault(it["raw"]["subreddit"], []).append((velocity, it))
    out = []
    for sub, rows in by_sub.items():
        rows.sort(key=lambda t: t[0], reverse=True)
        out += [it for _, it in rows[:KEEP_PER_SUB]]
    return out


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="social")
