"""Write the files that make up an edition: edition.json, items.jsonl,
sources.json and edition.md. Shared by the draft, verify and heartbeat stages."""
from __future__ import annotations

from . import core


def load(edition) -> tuple[dict, list[dict]]:
    return (core.read_json(edition.dir / "edition.json", {}) or {}), core.read_jsonl(edition.dir / "items.jsonl")


def renumber(edition, items: list[dict]) -> list[dict]:
    """Order items by section then rank and give them stable sequential ids."""
    order = {key: i for i, (key, _) in enumerate(core.SECTIONS)}
    items = sorted(items, key=lambda it: (order.get(it.get("section", "quick"), 99), it.get("rank", 999)))
    for n, it in enumerate(items, 1):
        it["id"] = f"{edition.id}-{n:03d}"
        it["rank"] = n
        it["edition"] = edition.id
    return items


def sections_of(items: list[dict]) -> list[dict]:
    out = []
    for key, title in core.SECTIONS:
        ids = [it["id"] for it in items if it.get("section") == key]
        if ids:
            out.append({"key": key, "title": title, "item_ids": ids})
    return out


def sources_of(edition, items: list[dict]) -> dict:
    seen: dict[str, dict] = {}
    for it in items:
        for s in it.get("sources") or []:
            row = seen.setdefault(s["url"], {"url": s["url"], "publisher": s.get("publisher", ""),
                                             "tier": s.get("tier", "press"), "item_ids": []})
            row["item_ids"].append(it["id"])
    return {"edition": edition.id, "sources": list(seen.values())}


SIGNAL_LABELS = [
    ("news_outlets", "news outlet", "news outlets"), ("social_posts", "Bluesky or Threads post", "Bluesky or Threads posts"),
    ("social_engagement", "like or repost", "likes and reposts"),
    ("mastodon_shares", "Mastodon share", "Mastodon shares"),
    ("x_posts", "X post cited by Techmeme or AINews", "X posts cited by Techmeme or AINews"),
    ("linkedin_posts", "LinkedIn post cited by Techmeme", "LinkedIn posts cited by Techmeme"),
    ("hn_points", "Hacker News point", "Hacker News points"),
    ("hn_comments", "Hacker News comment", "Hacker News comments"), ("reddit_points", "point of Reddit activity", "points of Reddit activity"),
    ("videos", "YouTube video", "YouTube videos"), ("podcast_episodes", "podcast episode", "podcast episodes"),
]


def hype_line(signals: dict) -> str:
    """'5 news outlets · 12 Bluesky or Threads posts · 340 Hacker News points'"""
    parts = []
    for key, one, many in SIGNAL_LABELS:
        n = int(signals.get(key) or 0)
        if n:
            parts.append(f"{n:,} {one if n == 1 else many}")
    return " · ".join(parts)


def hype_position(sections: list[dict]) -> int:
    """The Hype comes right after The News and From the Companies."""
    n = 0
    for sec in sections:
        if sec.get("key") in ("top", "company"):
            n += 1
        else:
            break
    return n


def hype_markdown(hype: list[dict]) -> list[str]:
    lines = ["## The Hype", "", "_What people are talking about most, counted across news, social posts, forums, "
             "videos and podcasts. Counts, not endorsements._", ""]
    for n, h in enumerate(hype, 1):
        lines += [f"{n}. [{h['title']}]({h['url']}) ({h.get('publisher') or 'source'}): {hype_line(h.get('signals') or {})}"]
    return lines + [""]


def markdown(meta: dict, items: list[dict]) -> str:
    by_id = {it["id"]: it for it in items}
    lines = [f"# {meta.get('title', '')}", ""]
    if meta.get("headline"):
        lines += [f"**{meta['headline']}**", ""]
    if meta.get("mode") == "digest":
        lines += ["> Automated headline digest. This edition was assembled without AI drafting or verification.", ""]
    if meta.get("sixty_second_read"):
        lines += ["## The 60-second read", ""] + [f"- {b}" for b in meta["sixty_second_read"]] + [""]
    hype = meta.get("hype") or []
    for n, sec in enumerate(meta.get("sections", [])):
        if hype and n == hype_position(meta.get("sections", [])):
            lines += hype_markdown(hype)
        lines += [f"## {sec['title']}", ""]
        for iid in sec["item_ids"]:
            it = by_id.get(iid)
            if not it:
                continue
            lines += [f"### {it['title']}", "", it.get("summary", ""), ""]
            if it.get("why_it_matters"):
                lines += [f"*Why it matters:* {it['why_it_matters']}", ""]
            srcs = ", ".join(f"[{s.get('publisher') or 'source'}]({s['url']})" for s in it.get("sources") or [])
            lines += [f"Confidence: {it.get('confidence', 'reported')}. Sources: {srcs}", ""]
    if hype and hype_position(meta.get("sections", [])) >= len(meta.get("sections", [])):
        lines += hype_markdown(hype)
    lines += ["## Sources", ""]
    seen = set()
    for it in items:
        for s in it.get("sources") or []:
            if s["url"] not in seen:
                seen.add(s["url"])
                lines.append(f"- {s.get('publisher') or 'source'} ({s.get('tier', 'press')}): {s['url']}")
    return "\n".join(lines).rstrip() + "\n"


def save(edition, meta: dict, items: list[dict], renumber_items: bool = False) -> None:
    if renumber_items:
        items = renumber(edition, items)
    meta["sections"] = sections_of(items)
    edition.dir.mkdir(parents=True, exist_ok=True)
    core.write_jsonl(edition.dir / "items.jsonl", items)
    core.write_json(edition.dir / "sources.json", sources_of(edition, items))
    core.write_json(edition.dir / "edition.json", meta)
    (edition.dir / "edition.md").write_text(markdown(meta, items), encoding="utf-8")
