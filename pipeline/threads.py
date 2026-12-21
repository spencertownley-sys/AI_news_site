"""Story threads: link an item to earlier coverage of the same story.

An item continues a story when an earlier edition (within LOOKBACK_DAYS) carried an item that cites the same
article, or whose headline is close and names the same company or person. The link is stored on the item as
`thread`, and the site shows "Day N of this story" with links to the earlier items. Never raises: a failure
only means no thread links for this edition.
"""
from __future__ import annotations

import re
from datetime import date

from . import core
from .core import log
from .textsim import TfidfIndex, cosine, tokenize

from collectors.common import canonical_url  # noqa: E402

LOOKBACK_DAYS = 10
STRONG = 0.55   # headline similarity that links on its own
WITH_ENTITY = 0.45  # headline similarity that links when the items also share a named entity
MAX_EARLIER = 5
# Sources that point at a whole site or a feed rather than a story don't prove two items are the same story.
GENERIC_URL = re.compile(r"(news\.smol\.ai|latent\.space|techmeme\.com|news\.ycombinator\.com)/?$|\?recap=")


def day_of(eid: str) -> date:
    return date.fromisoformat(eid[:10])


def story_urls(item: dict) -> set[str]:
    out = set()
    for s in item.get("sources") or []:
        if s.get("tier") == "social":
            continue
        u = canonical_url(s.get("url"))
        if u and not GENERIC_URL.search(u):
            out.add(u)
    return out


# Words that headlines about different launches share ("Meta launches X model", "Meta launches Y model").
GENERIC = set(tokenize("""launch launches launched release releases released unveil unveils introduce introduces
debut debuts model models ai agent agents tool tools open weight weights new llm llms preview update updates
announce adds add plan plans""")) | {"ai", "llm"}


def text_of(item: dict) -> list[str]:
    return [t for t in tokenize(item.get("title") or "") if t not in GENERIC]


def history(edition_id: str) -> list[dict]:
    """Items from published, non-weekly editions in the lookback window, oldest first."""
    today = day_of(edition_id)
    out: list[dict] = []
    for eid in core.list_edition_ids():
        if eid == edition_id or eid.endswith("-weekly") or core.edition_sort_key(eid) >= core.edition_sort_key(edition_id):
            continue
        if (today - day_of(eid)).days > LOOKBACK_DAYS:
            continue
        out.extend(core.read_jsonl(core.EDITIONS / eid / "items.jsonl"))
    return out


SKIP_TYPES = {"project", "paper"}  # trending repos and papers recur without being developing stories


def match(item: dict, earlier: list[dict], vecs: dict[str, dict], urls: dict[str, set[str]]) -> dict | None:
    """The most recent earlier item about the same story, or None."""
    mine_urls = story_urls(item)
    mine_vec = vecs[item["id"]]
    mine_ents = {e.lower() for e in item.get("entities") or []}
    best = None
    if item.get("type") in SKIP_TYPES:
        return None
    for old in earlier:
        if old.get("type") in SKIP_TYPES:
            continue
        sim = cosine(mine_vec, vecs[old["id"]])
        shared_url = bool(mine_urls & urls[old["id"]])
        shared_ent = bool(mine_ents & {e.lower() for e in old.get("entities") or []})
        if shared_url or sim >= STRONG or (shared_ent and sim >= WITH_ENTITY):
            best = old  # earlier is oldest first, so the last hit is the most recent
    return best


def link(edition_id: str, items: list[dict], earlier: list[dict] | None = None) -> int:
    """Set `thread` on items that continue a story. Returns how many were linked."""
    if edition_id.endswith("-weekly"):
        return 0
    earlier = history(edition_id) if earlier is None else earlier
    if not earlier:
        return 0
    corpus = earlier + items
    index = TfidfIndex([text_of(i) for i in corpus])
    vecs = {i["id"]: index.vector(text_of(i)) for i in corpus}
    urls = {i["id"]: story_urls(i) for i in corpus}
    by_id = {i["id"]: i for i in earlier}
    today = day_of(edition_id)
    linked = 0
    for item in items:
        item.pop("thread", None)
        prev = match(item, earlier, vecs, urls)
        if not prev:
            continue
        chain = list((prev.get("thread") or {}).get("earlier") or [])
        chain = [c for c in chain if c.get("id") in by_id or c.get("edition")]
        chain.append({"id": prev["id"], "edition": prev["edition"], "title": prev.get("title", "")})
        # one entry per edition, newest last
        seen, uniq = set(), []
        for c in chain:
            if c["edition"] not in seen:
                seen.add(c["edition"])
                uniq.append(c)
        started = (prev.get("thread") or {}).get("started") or prev["edition"]
        item["thread"] = {
            "started": started,
            "day": (today - day_of(started)).days + 1,
            "earlier": uniq[-MAX_EARLIER:],
        }
        linked += 1
    return linked


def safe_link(edition_id: str, items: list[dict]) -> None:
    try:
        n = link(edition_id, items)
        if n:
            log(f"{n} item(s) continue an earlier story", stage="threads")
    except Exception as exc:  # never fail an edition over thread links
        log(f"thread links skipped: {exc}", stage="threads")


def backfill() -> None:
    """Link every published edition in order, as if each had been linked when it was published."""
    for eid in core.list_edition_ids():
        path = core.EDITIONS / eid / "items.jsonl"
        items = core.read_jsonl(path)
        n = link(eid, items)
        core.write_jsonl(path, items)
        if n:
            log(f"{eid}: {n} item(s) continue an earlier story", stage="threads")


if __name__ == "__main__":
    import sys
    if "--backfill" in sys.argv:
        backfill()
