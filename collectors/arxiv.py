"""arXiv: newly announced cs.AI / cs.CL / cs.LG / cs.CV / cs.RO papers.

arXiv announces papers in daily batches one to four days after submission and
the API dates them by submission, so "in the last 24 hours" is tracked by
first sighting: ids seen on earlier runs are kept in data/state/arxiv_seen.json
and only papers not seen before (submitted within the last six days) count.

Pre-filtered to papers whose authors are on the people watchlist, whose
title or abstract names a watched organization, or that match the keywords
watchlist strongly. arXiv metadata rarely carries affiliations, so the org
match is done on title, abstract and the affiliation field when present.
"""
import re
from datetime import timedelta
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, FetchError, entry_date, run_collector, strip_html
from pipeline import core

NAME = "arxiv"
API = "https://export.arxiv.org/api/query"
CATEGORIES = ["cs.AI", "cs.CL", "cs.LG", "cs.CV", "cs.RO"]
PAGE = 200
MAX_PAGES = 6
KEEP = 60
SEEN = core.STATE / "arxiv_seen.json"


def collect(ctx: Ctx) -> list[dict]:
    import feedparser

    start = ctx.window_end - timedelta(days=6)
    seen: dict = (core.read_json(SEEN, {}) or {}).get("ids", {})
    fresh_ids: list[str] = []
    people = {p["name"].lower() for p in ctx.watch.people}
    query = " OR ".join(f"cat:{c}" for c in CATEGORIES)
    scored = []
    done = False
    for page in range(MAX_PAGES):
        try:
            res = ctx.get(API, params={"search_query": query, "sortBy": "submittedDate", "sortOrder": "descending",
                                       "start": page * PAGE, "max_results": PAGE}, api=True, min_interval=3.1, timeout=60)
        except FetchError as e:
            ctx.note(f"page {page} failed ({e})")
            break
        entries = feedparser.parse(res.content).entries
        if not entries:
            break
        for e in entries:
            dt = entry_date(e)
            if dt is None:
                continue
            if dt < start:
                done = True
                break
            m = re.search(r"abs/(\d{4}\.\d{4,5})", e.get("id", ""))
            if not m or m.group(1) in seen:
                continue
            arxiv_id = m.group(1)
            fresh_ids.append(arxiv_id)
            title = strip_html(e.get("title", ""))
            abstract = strip_html(e.get("summary", ""))
            authors = [a.get("name", "") for a in e.get("authors", [])]
            affils = " ".join(str(a.get("arxiv_affiliation", "")) for a in e.get("authors", []))
            match = ctx.watch.match(f"{title}. {abstract} {affils}")
            watched = [a for a in authors if a.lower() in people]
            score = match["strength"] + 6 * len(watched) + 3 * len([x for x in match["entities"] if x.lower() not in people])
            if score < 4:
                continue
            cats = [t.get("term") for t in e.get("tags", []) if t.get("term")]
            scored.append((score, dt, ctx.item(
                id=f"arxiv:{arxiv_id}", url=f"https://arxiv.org/abs/{arxiv_id}", title=title, summary=abstract,
                author=", ".join(authors[:4]) + (" et al." if len(authors) > 4 else ""), published_at=dt,
                entities=watched, tier="primary", publisher="arXiv",
                raw={"arxiv_id": arxiv_id, "categories": cats[:5], "watch_score": score, "n_authors": len(authors)},
            )))
        if done:
            break
    now = core.to_iso(ctx.window_end)
    cutoff = core.to_iso(ctx.window_end - timedelta(days=10))
    seen = {k: v for k, v in seen.items() if v >= cutoff}
    seen.update({i: now for i in fresh_ids})
    if fresh_ids and not core.is_dry_run():
        core.write_json(SEEN, {"updated_at": now, "ids": dict(sorted(seen.items()))})
    ctx.note(f"{len(fresh_ids)} newly announced papers, {len(scored)} match the watchlists")
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [it for _, _, it in scored[:KEEP]]


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="primary")
