"""GitHub: recently pushed AI repositories ranked by stars gained in the window.

GitHub has no trending API, so this searches by topic for recently pushed
repos and compares star counts with the snapshot kept in
data/state/github_stars.json. On the first sighting of a repo there is no
delta yet; young repos are then ranked by stars per day since creation.
"""
from datetime import timedelta
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import re

from collectors.common import Ctx, FetchError, looks_junk, parse_date, run_collector
from pipeline import core

NAME = "github_trending"
API = "https://api.github.com/search/repositories"
TOPICS = ["llm", "ai-agents", "generative-ai", "large-language-models", "mcp", "machine-learning", "rag", "diffusion-models"]
SNAPSHOT = core.STATE / "github_stars.json"
KEEP = 30


def collect(ctx: Ctx) -> list[dict]:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = core.env("GITHUB_TOKEN") or core.env("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    since = (ctx.window_end - timedelta(hours=36)).strftime("%Y-%m-%dT%H:%M:%SZ")
    new_since = (ctx.window_end - timedelta(days=14)).strftime("%Y-%m-%d")
    queries = [f"topic:{t} pushed:>{since} stars:>200" for t in TOPICS]
    queries += [f"topic:{t} created:>{new_since} stars:>150" for t in TOPICS[:5]]
    repos: dict[str, dict] = {}
    for q in queries:
        try:
            data = ctx.get(API, params={"q": q, "sort": "stars", "order": "desc", "per_page": 50},
                           headers=headers, api=True, min_interval=2.2 if token else 6.5).json()
        except FetchError as e:
            ctx.note(f"query failed ({e})")
            if e.status in (401, 403, 429):
                break
            continue
        for r in data.get("items", []):
            if r.get("fork") or r.get("archived"):
                continue
            # Star-farmed spam: throwaway "name1987"-style owners and bait descriptions.
            if re.fullmatch(r"[a-z]{6,}\d{4}", r["owner"]["login"]) or looks_junk(f"{r['full_name']} {r.get('description') or ''}"):
                continue
            repos[r["full_name"]] = r

    snap = core.read_json(SNAPSHOT, {}) or {}
    prev = snap.get("stars", {})
    ranked = []
    for name, r in repos.items():
        stars = r.get("stargazers_count", 0)
        created = parse_date(r.get("created_at"))
        age_days = max((ctx.window_end - created).total_seconds() / 86400, 0.5) if created else 9999
        if name in prev:
            delta = stars - prev[name]["stars"]
            basis = "delta"
        elif age_days <= 14:
            delta = int(stars / age_days)
            basis = "per_day_since_creation"
        else:
            delta, basis = 0, "first_sighting"
        ranked.append((delta, stars, r, basis, age_days))
    ranked.sort(key=lambda t: (t[0], t[1]), reverse=True)

    items = []
    for delta, stars, r, basis, age_days in ranked[:KEEP]:
        if delta <= 0:
            continue
        desc = r.get("description") or ""
        items.append(ctx.item(
            id=f"github:{r['full_name']}", url=r["html_url"], title=f"{r['full_name']}: {desc}" if desc else r["full_name"],
            summary=f"{desc} ({stars:,} stars, +{delta:,} {'in the window' if basis == 'delta' else 'per day since creation'}; {r.get('language') or 'n/a'})",
            author=r["owner"]["login"], published_at=r.get("pushed_at"), tier="primary", publisher="GitHub",
            topics=[t for t in (r.get("topics") or [])[:4]],
            raw={"stars": stars, "stars_delta": delta, "delta_basis": basis, "language": r.get("language"),
                 "created_at": r.get("created_at"), "age_days": round(age_days, 1), "points": delta},
        ))

    # Keep the snapshot small: only repos seen in the last 21 days.
    now = core.to_iso(ctx.window_end)
    for name, r in repos.items():
        prev[name] = {"stars": r.get("stargazers_count", 0), "seen": now}
    cutoff = core.to_iso(ctx.window_end - timedelta(days=21))
    prev = {k: v for k, v in prev.items() if v.get("seen", "") >= cutoff}
    if repos and not core.is_dry_run():
        core.write_json(SNAPSHOT, {"updated_at": now, "stars": dict(sorted(prev.items()))})
    return items


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="primary")
