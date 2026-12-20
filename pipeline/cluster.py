"""Stage 2: dedupe by canonical URL, then group near-duplicates by text similarity.

One event = one cluster. Output: data/raw/<edition>/clusters.json
"""
from __future__ import annotations

import sys
from collections import defaultdict

from . import core
from .core import log
from .textsim import Neighbors, TfidfIndex, cosine, tokenize

sys.path.insert(0, str(core.ROOT))
from collectors.common import canonical_url, domain_of  # noqa: E402

TIER_RANK = {"primary": 0, "press": 1, "social": 2}
# Catalogue-style sources: two entries from the same family are different things
# even when their titles look alike (two papers, two repos, two filings).
FAMILY = {
    "lab_blogs": "lab", "press_rss": "press", "arxiv": "paper", "hf_papers": "paper",
    "github_trending": "code", "hf_spaces": "code", "hn": "forum", "reddit": "forum",
    "bluesky": "social", "threads": "social", "mastodon": "social", "youtube": "video", "sec_filings": "filing", "policy": "policy",
    "podcasts": "podcast", "ainews": "social", "techmeme": "social",
}
CATALOG = {"paper", "code", "filing"}
SOCIAL = {"social", "forum", "podcast"}


def _site(host: str) -> str:
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def load_items(edition) -> list[dict]:
    """Read every collector's output. Link posts from forums are re-labelled by
    what they link to: an HN submission of a lab's own post is a primary source,
    one of a known news site is press, anything else stays unvetted (social)."""
    from collectors.common import Watchlists

    watch = Watchlists()
    press_sites = {_site(domain_of(f["url"])) for group in ("press", "newsletters", "policy")
                   for f in watch.feeds.get(group) or []}
    press_sites -= {"substack.com", "bloomberg.com"} - {"bloomberg.com"}
    items = []
    for path in sorted(edition.raw_dir.glob("*.jsonl")):
        for it in core.read_jsonl(path):
            if not (it.get("url") and it.get("title")):
                continue
            raw = it.setdefault("raw", {})
            host = domain_of(it["url"])
            if it["source"] in ("hn", "reddit") and host not in ("news.ycombinator.com", "reddit.com") \
                    and not host.endswith(".reddit.com"):
                via = "Hacker News" if it["source"] == "hn" else "Reddit"
                org = watch.org_for_domain(it["url"])
                if org:
                    raw["tier"], raw["publisher"] = "primary", org
                elif _site(host) in press_sites:
                    raw["tier"], raw["publisher"] = "press", host
                else:
                    raw["tier"], raw["publisher"] = "social", f"{host} (via {via})"
            items.append(it)
    return items


def item_text(it: dict) -> list[str]:
    title = tokenize(it["title"])
    body = tokenize((it.get("summary") or "")[:400])
    if it["source"] in ("bluesky", "threads", "mastodon", "ainews"):
        return title + tokenize((it["raw"].get("link_title") or "")) * 2 + body
    return title * 2 + body


def priority(it: dict) -> tuple:
    return (TIER_RANK.get(it["raw"].get("tier", "press"), 1), -len(it.get("summary") or ""),
            -(it["raw"].get("points") or 0))


class UnionFind:
    def __init__(self, n: int):
        self.p = list(range(n))

    def find(self, x: int) -> int:
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def build_clusters(items: list[dict], sim: float = 0.40, social_sim: float = 0.50) -> list[dict]:
    n = len(items)
    uf = UnionFind(n)

    # 1. Same canonical URL (or a post that links to it) is the same event.
    by_url: dict[str, int] = {}
    for i, it in enumerate(items):
        keys = [it["url"]] + [canonical_url(u) for u in it["raw"].get("links") or []]
        if it["raw"].get("arxiv_id"):
            keys.append(f"https://arxiv.org/abs/{it['raw']['arxiv_id']}")
        for k in keys:
            if not k or domain_of(k) in ("bsky.app", "threads.net", "threads.com") and k != it["url"]:
                continue
            if k in by_url:
                uf.union(i, by_url[k])
            else:
                by_url[k] = i
    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(n):
        groups[uf.find(i)].append(i)

    # 2. Near-duplicate text. Units are processed best-source-first so that a
    #    cluster's first member is its most authoritative one. A unit is compared
    #    with every member of the existing clusters; sharing named entities
    #    (the same two companies, say) lowers the bar a little, because headlines
    #    about one event are often worded very differently.
    docs = [item_text(it) for it in items]
    index = TfidfIndex(docs)
    vecs = [index.vector(d) for d in docs]
    ents = [{e.lower() for e in it.get("entities") or []} for it in items]
    units = sorted(groups.values(), key=lambda idxs: min(priority(items[i]) for i in idxs))
    nb = Neighbors()
    owner: list[int] = []          # neighbor index -> cluster index
    member_of: list[int] = []      # neighbor index -> item index
    clusters: list[list[int]] = []
    cluster_families: list[set[str]] = []
    for idxs in units:
        rep = min(idxs, key=lambda i: priority(items[i]))
        fams = {FAMILY.get(items[i]["source"], "press") for i in idxs}
        threshold = social_sim if fams <= SOCIAL else sim
        target, best = -1, 0.0
        if len(docs[rep]) >= 4:
            for ni, score in nb.all_above(vecs[rep], MIN_LEXICAL):
                ci, other = owner[ni], member_of[ni]
                if (fams & CATALOG) & (cluster_families[ci] & CATALOG):
                    continue  # two different papers / repos / filings
                if len(set(docs[rep]) & set(docs[other])) < 3:
                    continue
                shared = len(ents[rep] & ents[other])
                effective = score + (ENTITY_BOOST if shared >= 2 else ENTITY_BOOST / 3 if shared == 1 else 0.0)
                if effective >= threshold and effective > best:
                    target, best = ci, effective
        if target < 0:
            target = len(clusters)
            clusters.append([])
            cluster_families.append(set())
        clusters[target].extend(idxs)
        cluster_families[target] |= fams
        for i in idxs:
            nb.add(vecs[i])
            owner.append(target)
            member_of.append(i)

    out = []
    for ci, idxs in enumerate(clusters):
        members = sorted((items[i] for i in idxs), key=priority)
        out.append({"members": members, "families": sorted(cluster_families[ci])})
    return out


MIN_LEXICAL = 0.22   # never merge below this raw cosine, whatever the entities say
ENTITY_BOOST = 0.12  # added when two items share at least two named entities


def main(argv: list[str] | None = None) -> int:
    edition, _ = core.edition_from_args(argv, __doc__ or "")
    if edition.kind == "weekly":
        log("weekly roll-up: nothing to cluster", stage="cluster")
        return 0
    cfg = core.pipeline_config().get("cluster", {})
    items = load_items(edition)
    clusters = build_clusters(items, cfg.get("similarity", 0.40), cfg.get("social_similarity", 0.50))
    for i, c in enumerate(clusters, 1):
        c["id"] = f"c{i:03d}"
    core.write_json(edition.raw_dir / "clusters.json", {
        "edition": edition.id, "items": len(items), "clusters": clusters})
    multi = sum(1 for c in clusters if len(c["members"]) > 1)
    log(f"{len(items)} items -> {len(clusters)} clusters ({multi} with more than one member)", stage="cluster")
    core.job_summary(f"### Cluster\n\n{len(items)} items grouped into {len(clusters)} events ({multi} multi-source).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
