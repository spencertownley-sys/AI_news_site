"""Stage 3: score every cluster and pick candidates for each section.

Score = weighted sum of source tier, independent source count, breadth,
novelty and discussion velocity. Weights live in pipeline/weights.yaml.
Output: data/raw/<edition>/scored.json
"""
from __future__ import annotations

import math
import re
import sys
from datetime import timedelta

from . import core
from .cluster import FAMILY, SOCIAL
from .core import clip, log
from .textsim import Neighbors, TfidfIndex, tokenize

sys.path.insert(0, str(core.ROOT))
from collectors.common import canonical_url, domain_of  # noqa: E402

RELEASE_RE = re.compile(
    r"\b(introduc\w+|launch\w*|releas\w+|announc\w+|unveil\w*|now available|generally available|open[- ]sourc\w+|"
    r"rolls? out|debuts?|ships?|preview|v\d+(\.\d+)+)\b", re.I)
MONEY_RE = re.compile(
    r"\b(rais\w+ \$|\$\d[\d.,]* ?(million|billion|m|b|bn)\b|funding|valuation|series [a-f]\b|acqui\w+|ipo\b|earnings|"
    r"revenue|merger|stake|invest\w+|layoffs?|8-k|stock|shares)\b", re.I)
POLICY_RE = re.compile(
    r"\b(regulat\w+|legislat\w+|bill\b|senate|congress|parliament|executive order|lawsuit|court|ruling|ftc|"
    r"commission|ai act|export controls?|copyright|policy|ban\b|antitrust|attorney general|governor)\b", re.I)


def publisher_of(m: dict) -> str:
    return m["raw"].get("publisher") or domain_of(m["url"]) or m["source"]


def independent_sources(members: list[dict]) -> tuple[int, int]:
    """(distinct non-social publishers, distinct social authors)."""
    pubs, social = set(), set()
    for m in members:
        if FAMILY.get(m["source"]) in SOCIAL and m["raw"].get("tier") == "social":
            social.add(m.get("author") or m["url"])
        else:
            pubs.add(publisher_of(m).lower())
    return len(pubs), len(social)


def velocity_of(members: list[dict]) -> float:
    best = 0.0
    for m in members:
        raw = m["raw"]
        v = raw.get("velocity")
        if v is None:
            v = (raw.get("points") or 0) / 12.0
        best = max(best, float(v or 0))
    total = sum(float(m["raw"].get("velocity") or 0) for m in members)
    return max(best, total * 0.6)


def pillar_of(cluster: dict) -> str:
    members = cluster["members"]
    sources = {m["source"] for m in members}
    fams = set(cluster.get("families") or [])
    text = " ".join(m["title"] for m in members[:4]) + " " + (members[0].get("summary") or "")[:300]
    topics = {t for m in members for t in m.get("topics") or []}
    if "sec_filings" in sources:
        return "money"
    if "policy" in sources:
        return "policy"
    if fams <= SOCIAL:
        return "pulse"
    if fams & {"paper"} and not fams & {"lab", "press"}:
        return "research"
    if fams & {"code"} and not fams & {"lab", "press"}:
        return "projects"
    if MONEY_RE.search(text) and len(MONEY_RE.findall(text)) >= 2:
        return "money"
    if POLICY_RE.search(text) and ("AI policy" in topics or len(POLICY_RE.findall(text)) >= 2):
        return "policy"
    if "lab" in fams and RELEASE_RE.search(members[0]["title"]):
        return "releases"
    if RELEASE_RE.search(members[0]["title"]) and (topics & {"models", "model families", "developer tools"}):
        return "releases"
    if "paper" in fams:
        return "research"
    return "top"


def recent_published(edition, lookback_days: int) -> tuple[list[dict], set[str]]:
    """Items from recently published editions, for the novelty feature."""
    cutoff = edition.local_date - timedelta(days=lookback_days)
    items, urls = [], set()
    for eid in core.list_edition_ids():
        if eid == edition.id or eid.endswith("weekly") or eid[:10] < cutoff.isoformat():
            continue
        for it in core.read_jsonl(core.EDITIONS / eid / "items.jsonl"):
            items.append(it)
            for s in it.get("sources") or []:
                urls.add(canonical_url(s.get("url", "")))
    return items, urls


def slim_member(m: dict) -> dict:
    raw = m["raw"]
    metrics = {k: raw[k] for k in ("points", "comments", "likes", "reposts", "stars", "stars_delta", "likes_delta", "upvotes")
               if raw.get(k)}
    if m["source"] not in ("hn", "reddit"):
        # Collectors store a generic "points" value for velocity scoring. Only forum
        # points are real points; do not pass the others on where they could be misread.
        metrics.pop("points", None)
    return {
        "source": m["source"], "publisher": publisher_of(m), "tier": raw.get("tier", "press"), "url": m["url"],
        "title": m["title"], "summary": clip(m.get("summary") or "", 500), "author": m.get("author", ""),
        "published_at": m.get("published_at", ""), "metrics": metrics,
        "discussion_url": raw.get("discussion_url", ""), "paywalled": bool(raw.get("paywalled")),
        "extra": clip(raw.get("transcript_excerpt") or "", 600),
    }


def main(argv: list[str] | None = None) -> int:
    edition, _ = core.edition_from_args(argv, __doc__ or "")
    if edition.kind == "weekly":
        log("weekly roll-up: candidates come from the week's editions (see draft stage)", stage="score")
        return 0
    data = core.read_json(edition.raw_dir / "clusters.json", {}) or {}
    clusters = data.get("clusters", [])
    wcfg = core.load_yaml(core.ROOT / "pipeline" / "weights.yaml", {}) or {}
    weights = wcfg.get("weights", {})
    tier_scores = wcfg.get("tier_scores", {"primary": 1.0, "press": 0.7, "social": 0.35})
    ncfg = wcfg.get("novelty", {})
    boosts = wcfg.get("source_boost", {})
    dcfg = core.pipeline_config().get("draft", {})

    past_items, past_urls = recent_published(edition, int(ncfg.get("lookback_days", 4)))
    cluster_docs = [tokenize(c["members"][0]["title"]) * 2 + tokenize((c["members"][0].get("summary") or "")[:400])
                    for c in clusters]
    past_docs = [tokenize(it.get("title", "")) * 2 + tokenize(it.get("summary", "")[:400]) for it in past_items]
    index = TfidfIndex(cluster_docs + past_docs)
    past_nb = Neighbors()
    for d in past_docs:
        past_nb.add(index.vector(d))

    scored = []
    for c, doc in zip(clusters, cluster_docs):
        members = c["members"]
        n_pubs, n_social = independent_sources(members)
        best_tier = min((m["raw"].get("tier", "press") for m in members),
                        key=lambda t: {"primary": 0, "press": 1, "social": 2}.get(t, 1))
        f_tier = max(tier_scores.get(m["raw"].get("tier", "press"), 0.5) for m in members)
        f_sources = min(1.0, math.log2(1 + n_pubs + 0.25 * min(n_social, 8)) / 3.0)
        f_breadth = min(1.0, len(c.get("families") or []) / 4.0)
        f_velocity = min(1.0, math.log10(1 + velocity_of(members)) / 2.7)
        ents = {e for m in members for e in m.get("entities") or []}
        relevance = max((m["raw"].get("relevance") or 0) for m in members)
        f_watch = min(1.0, (len(ents) + relevance) / 8.0)
        sim = past_nb.best(index.vector(doc))[1] if past_docs else 0.0
        repeat_url = any(m["url"] in past_urls for m in members)
        is_repeat = repeat_url or sim >= float(ncfg.get("repeat_similarity", 0.62))
        f_novelty = 0.0 if repeat_url else max(0.0, 1.0 - sim)
        feats = {"tier": f_tier, "sources": f_sources, "breadth": f_breadth, "novelty": f_novelty,
                 "velocity": f_velocity, "watchlist": f_watch}
        score = sum(float(weights.get(k, 0)) * v for k, v in feats.items())
        score *= max(float(boosts.get(m["source"], 1.0)) for m in members)
        if is_repeat:
            score *= float(ncfg.get("repeat_penalty", 0.15))
        score = min(score, 1.0)
        pillar = pillar_of(c)
        lead_eligible = best_tier == "primary" or n_pubs >= 2
        topics = list(dict.fromkeys(t for m in members for t in m.get("topics") or []))[:6]
        ordered = sorted(members, key=lambda m: ({"primary": 0, "press": 1, "social": 2}.get(m["raw"].get("tier"), 1),
                                                 -(m["raw"].get("points") or 0)))
        scored.append({
            "id": c["id"], "score": round(score, 4), "pillar": pillar, "lead_eligible": lead_eligible,
            "is_repeat": is_repeat, "features": {k: round(v, 3) for k, v in feats.items()},
            "independent_sources": n_pubs, "social_posts": n_social, "best_tier": best_tier,
            "title": members[0]["title"], "entities": sorted(ents)[:10], "topics": topics,
            "members": [slim_member(m) for m in ordered[:6]], "member_count": len(members),
        })
    scored.sort(key=lambda c: c["score"], reverse=True)

    # Candidate selection: per-section shortlists, sized from the quotas.
    quotas = dcfg.get("quotas", {})
    factor = float(dcfg.get("candidate_factor", 2.5))
    chosen: dict[str, dict] = {}
    for key, _ in core.SECTIONS:
        if key == "quick":
            continue
        want = math.ceil(quotas.get(key, 4) * factor)
        pool = [c for c in scored if c["pillar"] == key and not c["is_repeat"]]
        for c in pool[:want]:
            chosen[c["id"]] = c
    # Fill the rest with the best remaining clusters overall (quick-hit material).
    budget = int(dcfg.get("max_candidates", 90))
    for c in scored:
        if len(chosen) >= budget:
            break
        if c["id"] not in chosen and not c["is_repeat"] and c["pillar"] != "pulse":
            chosen[c["id"]] = c
    candidates = sorted(chosen.values(), key=lambda c: c["score"], reverse=True)[:budget]

    status = core.read_json(edition.raw_dir / "_status.json", {}) or {}
    stats = {
        "collected": data.get("items", 0), "clusters": len(clusters),
        "sources": {s["collector"]: s["count"] for s in status.get("collectors", [])},
        "gaps": [s["collector"] for s in status.get("collectors", []) if not s["count"]],
        "errors": {s["collector"]: s["error"] for s in status.get("collectors", []) if s.get("error")},
    }
    core.write_json(edition.raw_dir / "scored.json", {
        "edition": edition.id, "scored_at": core.to_iso(core.now_utc()), "stats": stats,
        "candidates": candidates,
        "ranking": [{"id": c["id"], "score": c["score"], "pillar": c["pillar"], "title": c["title"][:120]} for c in scored[:150]],
    })
    by_pillar: dict[str, int] = {}
    for c in candidates:
        by_pillar[c["pillar"]] = by_pillar.get(c["pillar"], 0) + 1
    log(f"{len(clusters)} clusters scored; {len(candidates)} candidates {by_pillar}", stage="score")
    top = "\n".join(f"{i}. `{c['score']:.2f}` [{c['pillar']}] {c['title'][:100]}" for i, c in enumerate(candidates[:10], 1))
    core.job_summary(f"### Score\n\n{len(candidates)} candidates from {len(clusters)} clusters.\n\n{top}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
