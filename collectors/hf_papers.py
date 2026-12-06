"""Hugging Face Daily Papers: community-upvoted papers in the window."""
from datetime import timedelta
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, FetchError, parse_date, run_collector

NAME = "hf_papers"
API = "https://huggingface.co/api/daily_papers"
KEEP = 25


def collect(ctx: Ctx) -> list[dict]:
    papers: dict[str, dict] = {}
    day = ctx.window_end.date()
    first = min(ctx.window_start, ctx.window_end - timedelta(hours=30)).date()
    while day >= first:
        try:
            rows = ctx.get(API, params={"date": day.isoformat(), "limit": 100}, api=True).json()
        except FetchError as e:
            ctx.note(f"{day}: {e}")
            rows = []
        for row in rows if isinstance(rows, list) else []:
            p = row.get("paper") or {}
            if p.get("id"):
                papers[p["id"]] = row
        day -= timedelta(days=1)
    items = []
    for pid, row in papers.items():
        p = row["paper"]
        dt = parse_date(row.get("publishedAt") or p.get("submittedOnDailyAt") or p.get("publishedAt"))
        authors = [a.get("name", "") for a in p.get("authors", []) if a.get("name")]
        items.append((p.get("upvotes", 0), ctx.item(
            id=f"hf_papers:{pid}", url=f"https://huggingface.co/papers/{pid}", title=p.get("title", ""),
            summary=p.get("ai_summary") or p.get("summary", ""),
            author=", ".join(authors[:4]) + (" et al." if len(authors) > 4 else ""), published_at=dt,
            tier="primary", publisher="arXiv (via Hugging Face Daily Papers)",
            raw={"arxiv_id": pid, "upvotes": p.get("upvotes", 0), "comments": row.get("numComments", 0),
                 "discussion_url": f"https://huggingface.co/papers/{pid}",
                 "github": p.get("githubRepo") or "", "points": p.get("upvotes", 0)},
        )))
    items.sort(key=lambda t: t[0], reverse=True)
    return [it for _, it in items[:KEEP]]


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="primary")
