"""Stage 3: score every cluster and pick candidates for each section.

Score = weighted sum of source tier, independent source count, breadth,
novelty and discussion velocity. Weights live in pipeline/weights.yaml.
Output: data/raw/<edition>/scored.json
"""
from __future__ import annotations

import math
import sys
from datetime import timedelta

from . import core
from .cluster import FAMILY, SOCIAL
from .core import clip, log
from .textsim import Neighbors, TfidfIndex, tokenize

sys.path.insert(0, str(core.ROOT))
from collectors.common import canonical_url, domain_of  # noqa: E402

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


TALK_SOURCES = {"bluesky", "threads", "mastodon", "podcasts", "youtube", "ainews", "techmeme"}


def is_news(m: dict) -> bool:
    """Reported by a news organisation: a press-tier article, not a video, podcast or social post.

    A Hacker News or Reddit link to a known news site counts, because the linked article is the report.
    """
    return m["raw"].get("tier") == "press" and m["source"] not in TALK_SOURCES


def pillar_of(cluster: dict) -> str:
    """Section for a story. News organisations' reporting goes to The News (top) whatever the topic;
    a company's own announcement goes to From the Companies; official filings and government documents,
    papers and repositories keep their own sections."""
    members = cluster["members"]
    sources = {m["source"] for m in members}
    fams = set(cluster.get("families") or [])
    if any(is_news(m) for m in members):
        return "top"
    if "sec_filings" in sources:
        return "money"
    if "policy" in sources:
        return "policy"
    if fams <= SOCIAL:
        return "pulse"
    if fams & {"paper"} and "lab" not in fams:
        return "research"
    if fams & {"code"} and "lab" not in fams:
        return "projects"
    if any(m["raw"].get("tier") == "primary" for m in members):
        return "company"
    if "paper" in fams:
        return "research"
    return "quick"


def linked_headline(m: dict) -> tuple[str, str, str] | None:
    """(title, url, publisher) of the article a social post links to, when it links to one.

    That is the linked page's own title, not anything the poster wrote, so it can name a story in The Hype.
    """
    raw = m["raw"]
    title = (raw.get("link_title") or "").strip()
    link = next((u for u in raw.get("links") or [] if u and domain_of(u) not in SOCIAL_LINK_HOSTS), "")
    if not title or not link:
        return None
    return title, link, outlet_name(domain_of(link))


_OUTLETS: dict[str, str] | None = None


def outlet_name(host: str) -> str:
    """'The Guardian' for theguardian.com, using the press list in feeds.yaml; the bare domain otherwise."""
    global _OUTLETS
    if _OUTLETS is None:
        feeds = core.load_yaml(core.ROOT / "data" / "watchlists" / "feeds.yaml", {}) or {}
        _OUTLETS = {}
        for f in feeds.get("press") or []:
            parts = domain_of(f.get("url", "")).split(".")
            if len(parts) >= 2 and f.get("name") and not f.get("aggregator"):
                _OUTLETS.setdefault(".".join(parts[-2:]), f["name"])
    parts = host.split(".")
    return _OUTLETS.get(".".join(parts[-2:]), host)


SOCIAL_LINK_HOSTS = {"bsky.app", "threads.net", "threads.com", "x.com", "twitter.com", "news.ycombinator.com",
                     "reddit.com", "www.reddit.com", "youtube.com", "youtu.be", ""}


def hype_name(members: list[dict], loud: dict) -> tuple[str, str, str, str] | None:
    """(title, url, publisher, tier) naming a Hype entry, never from a social post's own words. In order:
    a news report; Techmeme's headline; a company or project page; the article a post links to; a busy
    Hacker News or Reddit thread's title; AINews' short topic label for a much-discussed recap item."""
    def first(pred, key=None):
        found = [m for m in members if pred(m)]
        return sorted(found, key=key)[0] if found and key else (found[0] if found else None)

    longest = lambda m: -len(m.get("summary") or "")
    m = first(is_news, longest)
    if m:
        return m["title"], m["url"], publisher_of(m), "press"
    m = first(lambda m: m["raw"].get("kind") == "techmeme")
    if m:
        return m["title"], m["url"], m["raw"].get("outlet") or outlet_name(domain_of(m["url"])), "techmeme"
    m = first(lambda m: m["raw"].get("tier") in ("press", "primary") and m["source"] not in TALK_SOURCES, longest)
    if m:
        return m["title"], m["url"], publisher_of(m), m["raw"].get("tier", "press")
    linked = next((h for h in (linked_headline(m) for m in members if m["source"] in ("bluesky", "threads", "mastodon"))
                   if h), None)
    if linked:
        return (*linked, "linked")
    # A busy forum thread with no article behind it (an Ask HN, say): its title names it.
    m = first(lambda m: m["source"] in ("hn", "reddit") or m["raw"].get("kind") == "reddit_recap",
              lambda m: -int(m["raw"].get("points") or 0))
    if m:
        pts = int(m["raw"].get("points") or 0)
        if m["source"] == "hn" and pts >= loud["hn_points"] or m["source"] != "hn" and pts >= loud["reddit_points"]:
            return (m["title"], m["raw"].get("discussion_url") or m["url"],
                    "Hacker News" if m["source"] == "hn" else "Reddit", "forum")
    m = first(lambda m: m["raw"].get("kind") == "x_recap", lambda m: -int(m["raw"].get("x_posts") or 0))
    if m and int(m["raw"].get("x_posts") or 0) >= loud["x_posts"] and len(m["title"].split()) >= 2:
        return m["title"], m["raw"].get("issue") or m["url"], "AINews: AI Twitter Recap", "recap"
    return None


# Kinds of attention; a story in The Hype needs two of them, or one loud one.
CHANNELS = ("news_outlets", "social_posts", "mastodon_shares", "x_posts", "linkedin_posts", "hn_points",
            "reddit_points", "videos", "podcast_episodes")


def hype_signals(members: list[dict]) -> dict:
    """Attention counts for one story, from its cluster's members.

    X and LinkedIn posts are only ever counted from the links Techmeme's editors and AINews cite (this
    site reads neither network); a post cited by both counts once. Reddit activity comes from Reddit
    itself when reachable, or from AINews' Reddit recap.
    """
    raw = [m["raw"] for m in members]
    tm = [r for r in raw if r.get("kind") == "techmeme"]
    own_social = {m["url"] for m in members if m["source"] in ("bluesky", "threads", "mastodon")}
    cited_social = {u for r in tm for u in r.get("social_links") or []} - own_social
    return {
        "news_outlets": max([len({publisher_of(m).lower() for m in members if is_news(m)})]
                            + [int(r.get("outlets") or 0) for r in tm]),
        "social_posts": sum(1 for m in members if m["source"] in ("bluesky", "threads")) + len(cited_social),
        "social_engagement": sum(int(m["raw"].get("likes") or 0) + int(m["raw"].get("reposts") or 0)
                                 for m in members if m["source"] in ("bluesky", "threads", "mastodon")),
        # Posts sharing it on Mastodon: counted posts plus each instance's trending-link share count.
        "mastodon_shares": sum(int(m["raw"].get("shares") or 0) if m["raw"].get("kind") == "trend" else 1
                               for m in members if m["source"] == "mastodon"),
        "x_posts": len({x for r in raw for x in r.get("x_ids") or []}),
        "linkedin_posts": sum(int(r.get("linkedin_posts") or 0) for r in tm),
        "hn_points": sum(int(m["raw"].get("points") or 0) for m in members if m["source"] == "hn"),
        "hn_comments": sum(int(m["raw"].get("comments") or 0) for m in members if m["source"] == "hn"),
        "reddit_points": sum(int(m["raw"].get("points") or 0) for m in members if m["source"] == "reddit")
                         + sum(int(r.get("activity") or 0) for r in raw if r.get("kind") == "reddit_recap"),
        "videos": sum(1 for m in members if m["source"] == "youtube"),
        "podcast_episodes": sum(1 for m in members if m["source"] == "podcasts"),
    }


def hype_score(signals: dict) -> float:
    """How loud a story is. Logs and caps keep one huge count (Techmeme can list 20 outlets) from swamping the rest."""
    sig = {k: signals.get(k, 0) or 0 for k in (*CHANNELS, "social_engagement")}
    channels = sum(1 for k in CHANNELS if sig[k])
    return (4.0 * math.log10(1 + sig["news_outlets"]) + 0.5 * min(sig["social_posts"], 10)
            + 0.8 * math.log10(1 + sig["social_engagement"]) + 0.8 * math.log10(1 + sig["mastodon_shares"])
            + 0.25 * min(sig["x_posts"], 20) + 0.3 * min(sig["linkedin_posts"], 5)
            + 1.0 * math.log10(1 + sig["hn_points"]) + 0.8 * math.log10(1 + sig["reddit_points"])
            + 1.0 * sig["videos"] + 1.2 * sig["podcast_episodes"] + 0.5 * channels)


def hype_of(clusters: list[dict], limit: int, min_channels: int = 2, loud: dict | None = None) -> list[dict]:
    """The stories people are talking about most, across news, social posts, forums, videos and podcasts.

    Each entry counts its signals; nothing a social post or episode says is quoted. A story needs a headline from
    a news organisation, a company, the article a post links to, or a busy forum thread's title (never a
    social post's own words), and either
    `min_channels` kinds of signal or one channel that is loud on its own (`loud` thresholds).
    """
    loud = loud or {"social_engagement": 300, "mastodon_shares": 40, "x_posts": 6, "hn_points": 150,
                    "reddit_points": 300, "news_outlets": 3}
    out = []
    for c in clusters:
        members = c["members"]
        name = hype_name(members, loud)
        if not name:
            continue
        title, url, publisher, tier = name
        sig = hype_signals(members)
        channels = sum(1 for k in CHANNELS if sig[k])
        if channels < min_channels and not any(sig.get(k, 0) >= v for k, v in loud.items()):
            continue
        score = hype_score(sig)
        discussion = next((m["raw"].get("discussion_url") for m in members if m["raw"].get("discussion_url")), "")
        out.append({
            "cluster_id": c["id"], "title": clip(title, 140), "url": url, "tier": tier,
            "publisher": outlet_name(publisher) if "." in publisher and " " not in publisher else publisher,
            "score": round(score, 3), "channels": channels,
            "signals": {k: v for k, v in sig.items() if v}, "discussion_url": discussion,
        })
    out.sort(key=lambda h: h["score"], reverse=True)
    return out[:limit]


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
        # The News leads every edition, so only a story a news organisation reported can lead.
        lead_eligible = any(is_news(m) for m in members)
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
    hcfg = core.pipeline_config().get("hype", {}) or {}
    hype = hype_of(clusters, int(hcfg.get("count", 6)), int(hcfg.get("min_channels", 2)))
    core.write_json(edition.raw_dir / "scored.json", {
        "edition": edition.id, "scored_at": core.to_iso(core.now_utc()), "stats": stats,
        "candidates": candidates, "hype": hype,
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
