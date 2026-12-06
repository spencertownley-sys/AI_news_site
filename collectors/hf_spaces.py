"""Hugging Face trending Spaces, ranked by likes gained since the last snapshot."""
from datetime import timedelta
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, looks_junk, run_collector
from pipeline import core

NAME = "hf_spaces"
API = "https://huggingface.co/api/spaces"
SNAPSHOT = core.STATE / "hf_spaces.json"
KEEP = 15


def collect(ctx: Ctx) -> list[dict]:
    rows = ctx.get(API, params={"sort": "trendingScore", "direction": -1, "limit": 60, "full": "false"}, api=True).json()
    snap = core.read_json(SNAPSHOT, {}) or {}
    prev = snap.get("likes", {})
    ranked = []
    for r in rows:
        sid = r.get("id")
        if not sid or r.get("private") or looks_junk(sid + " " + " ".join(r.get("tags") or [])):
            continue
        likes = r.get("likes", 0)
        if sid in prev:
            delta, basis = likes - prev[sid]["likes"], "delta"
        else:
            delta, basis = int(r.get("trendingScore", 0) or 0), "trending_score"
        ranked.append((delta, r, basis))
    ranked.sort(key=lambda t: t[0], reverse=True)
    items = []
    for delta, r, basis in ranked[:KEEP]:
        if delta <= 0:
            continue
        sid = r["id"]
        owner, _, name = sid.partition("/")
        items.append(ctx.item(
            id=f"hf_spaces:{sid}", url=f"https://huggingface.co/spaces/{sid}",
            title=f"{name.replace('-', ' ').replace('_', ' ')} (Hugging Face Space by {owner})",
            summary=f"Trending demo on Hugging Face Spaces: {r.get('likes', 0):,} likes, trending score {r.get('trendingScore', 0)}.",
            author=owner, published_at=ctx.window_end, tier="primary", publisher="Hugging Face Spaces",
            raw={"likes": r.get("likes", 0), "likes_delta": delta, "delta_basis": basis, "sdk": r.get("sdk"),
                 "created_at": r.get("createdAt"), "points": delta},
        ))
    now = core.to_iso(ctx.window_end)
    for r in rows:
        if r.get("id"):
            prev[r["id"]] = {"likes": r.get("likes", 0), "seen": now}
    cutoff = core.to_iso(ctx.window_end - timedelta(days=21))
    prev = {k: v for k, v in prev.items() if v.get("seen", "") >= cutoff}
    if rows and not core.is_dry_run():
        core.write_json(SNAPSHOT, {"updated_at": now, "likes": dict(sorted(prev.items()))})
    return items


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="primary")
