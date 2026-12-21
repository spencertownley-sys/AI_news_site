"""Hype vs. news: over the past week, what got loud without the press reporting it, and what the press reported
that nobody much talked about.

Reads the published editions of the last 7 days (their Hype entries and The News items) and writes
data/hype/gap.json for the Hype page. Counts only; nothing anyone posted is quoted. Never fails a run.
"""
from __future__ import annotations

import sys
from datetime import date, timedelta

from . import core
from .core import log
from .score import hype_score, outlet_name

from collectors.common import canonical_url, domain_of  # noqa: E402

DAYS = 7
LIMIT = 5
NEWS_SECTIONS = {"top"}  # The News
TALK_TIERS = {"social", "forum", "podcast"}


def stage(msg: str) -> None:
    log(msg, stage="hypegap")


def is_press(url: str) -> bool:
    """The entry is itself an article by a news organisation on our press list."""
    host = domain_of(url)
    return bool(host) and outlet_name(host) != host


def build(today: date, editions: list[str] | None = None) -> dict:
    since = today - timedelta(days=DAYS - 1)
    eids = [e for e in (editions if editions is not None else core.list_edition_ids())
            if not e.endswith("-weekly") and since.isoformat() <= e[:10] <= today.isoformat()]
    hype: dict[str, dict] = {}
    news: dict[str, dict] = {}
    news_urls: set[str] = set()
    for eid in eids:
        meta = core.read_json(core.EDITIONS / eid / "edition.json", {}) or {}
        for h in meta.get("hype") or []:
            key = canonical_url(h.get("url")) or h.get("title", "")
            sig = h.get("signals") or {}
            score = hype_score(sig)
            prev = hype.get(key)
            if not prev or score > prev["score"]:
                hype[key] = {"title": h.get("title", ""), "url": h.get("url", ""), "publisher": h.get("publisher", ""),
                             "signals": sig, "score": round(score, 3), "discussion_url": h.get("discussion_url", ""),
                             "editions": (prev or {}).get("editions", [])}
            hype[key]["editions"] = sorted(set(hype[key]["editions"]) | {eid})
        for it in core.read_jsonl(core.EDITIONS / eid / "items.jsonl"):
            if it.get("section") not in NEWS_SECTIONS:
                continue
            srcs = it.get("sources") or []
            urls = {canonical_url(s.get("url")) for s in srcs} - {""}
            press = {s.get("publisher") for s in srcs if s.get("tier") == "press"}
            news_urls |= {canonical_url(s.get("url")) for s in srcs if s.get("tier") == "press"} - {""}
            key = it.get("thread", {}).get("started") and it["thread"]["earlier"][0]["id"] or it["id"]
            cur = news.get(key)
            entry = {"id": it["id"], "edition": eid, "title": it.get("title", ""), "outlets": sorted(p for p in press if p),
                     "urls": urls, "talk": any(s.get("tier") in TALK_TIERS for s in srcs)}
            if not cur or len(entry["outlets"]) > len(cur["outlets"]):
                if cur:
                    entry["talk"] = entry["talk"] or cur["talk"]
                news[key] = entry
            else:
                cur["talk"] = cur["talk"] or entry["talk"]

    hype_urls = {canonical_url(h["url"]) for h in hype.values()} - {""}

    loud = []
    for key, h in hype.items():
        sig = h["signals"]
        if (sig.get("news_outlets") or 0) > 0 or key in news_urls or is_press(h["url"]):
            continue
        loud.append(h)
    loud.sort(key=lambda h: h["score"], reverse=True)

    quiet = []
    for n in news.values():
        if len(n["outlets"]) < 2 or n["talk"] or n["urls"] & hype_urls:
            continue
        quiet.append({"id": n["id"], "edition": n["edition"], "title": n["title"], "outlets": n["outlets"]})
    quiet.sort(key=lambda n: len(n["outlets"]), reverse=True)

    return {"from": since.isoformat(), "to": today.isoformat(), "editions": len(eids),
            "loud_unreported": loud[:LIMIT], "reported_quiet": quiet[:LIMIT]}


def main() -> None:
    data = build(core.now_utc().date())
    core.write_json(core.DATA / "hype" / "gap.json", data)
    stage(f"{len(data['loud_unreported'])} loud but unreported, {len(data['reported_quiet'])} reported but quiet "
          f"over {data['editions']} editions")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # never fail an edition over this note
        stage(f"skipped: {exc}")
    sys.exit(0)
