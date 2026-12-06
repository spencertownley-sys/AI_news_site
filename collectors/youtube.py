"""YouTube Data API v3: recent uploads from the channels in orgs.yaml.

Reads YOUTUBE_API_KEY. Without the key the collector logs that and writes
nothing (YouTube's robots.txt disallows the keyless channel feeds, so there
is no polite fallback). Each channel costs one quota unit per run via its
uploads playlist. Transcripts are added when auto-captions can be fetched
with the optional youtube-transcript-api package.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, FetchError, parse_date, run_collector
from pipeline import core

NAME = "youtube"
API = "https://www.googleapis.com/youtube/v3/playlistItems"
MAX_PER_CHANNEL = 5


def channels(ctx: Ctx) -> list[tuple[str, str, bool]]:
    out = []
    for org in ctx.watch.orgs:
        for cid in org.get("youtube", []) or []:
            out.append((cid, org["name"], True))
    for ch in ctx.watch.orgs_file.get("youtube_channels", []) or []:
        out.append((ch["id"], ch["name"], False))
    return out


def transcript(video_id: str) -> str:
    try:
        from youtube_transcript_api import YouTubeTranscriptApi  # optional dependency
        fetched = YouTubeTranscriptApi().fetch(video_id, languages=["en"])
        return " ".join(snippet.text for snippet in fetched)[:1500]
    except Exception:
        return ""


def collect(ctx: Ctx) -> list[dict]:
    key = core.env("YOUTUBE_API_KEY")
    if not key:
        ctx.note("YOUTUBE_API_KEY is not set; skipping YouTube.")
        return []
    items = []
    for cid, name, official in channels(ctx):
        try:
            # use_cache=False keeps the key (a query parameter) out of the cache metadata.
            data = ctx.get(API, params={"part": "snippet,contentDetails", "playlistId": "UU" + cid[2:],
                                        "maxResults": 10, "key": key}, api=True, use_cache=False).json()
        except FetchError as e:
            ctx.note(f"{name}: HTTP {e.status or 'error'}")
            if e.status in (400, 401, 403):
                ctx.note("The YouTube API refused the key or the quota is spent; skipping YouTube.")
                break
            continue
        kept = 0
        for row in data.get("items", []):
            sn = row.get("snippet") or {}
            details = row.get("contentDetails") or {}
            vid = details.get("videoId") or (sn.get("resourceId") or {}).get("videoId")
            dt = parse_date(details.get("videoPublishedAt") or sn.get("publishedAt"))
            title, desc = sn.get("title", ""), sn.get("description", "")
            if not vid or not ctx.in_window(dt):
                continue
            if not official and not ctx.watch.is_relevant(f"{title}. {desc[:400]}"):
                continue
            items.append(ctx.item(
                id=f"youtube:{vid}", url=f"https://www.youtube.com/watch?v={vid}", title=title,
                summary=desc[:500], author=name, published_at=dt,
                entities=[name] if official else [], tier="primary" if official else "press",
                publisher=f"YouTube: {name}",
                raw={"channel_id": cid, "video_id": vid, "transcript_excerpt": transcript(vid), "official": official},
            ))
            kept += 1
            if kept >= MAX_PER_CHANNEL:
                break
    return items


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="press")
