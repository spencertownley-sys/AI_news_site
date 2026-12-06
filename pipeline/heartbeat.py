"""Stage 10: heartbeat. Records what this run did in data/health.json.

The hourly healthcheck workflow reads that file to decide whether an edition
is late or a collector has been failing for several runs in a row.
"""
from __future__ import annotations

import argparse
import os
import re
import sys

from . import core
from .core import log
from .publish import missing_secrets

FAIL_RE = re.compile(r"HTTP \d{3}|failed|timed out|blocked|disallow|error", re.I)


def collector_state(status: dict) -> str:
    notes = " ".join(status.get("notes") or [])
    if "is not set" in notes and not status.get("count"):
        return "skipped"
    if status.get("error") or (not status.get("count") and FAIL_RE.search(notes)):
        return "failing"
    return "ok"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--deployed", default="unknown", help="true | false | unknown")
    p.add_argument("--outcome", default="", help="used when the edition is not on disk (held editions live on a branch)")
    p.add_argument("--review-url", default="")
    known, _ = p.parse_known_args(argv)
    edition, _ = core.edition_from_args(argv, __doc__ or "")
    now = core.to_iso(core.now_utc())
    health = core.read_json(core.HEALTH_FILE, {}) or {}
    meta = core.read_json(edition.dir / "edition.json", {}) or {}
    status = core.read_json(edition.raw_dir / "_status.json", {}) or {}
    pod = meta.get("podcast") or {}

    run = {
        "edition": edition.id, "kind": edition.kind, "slot": edition.slot, "at": now,
        "outcome": meta.get("status") or known.outcome or "failed", "mode": meta.get("mode", ""),
        "items": sum(len(s.get("item_ids", [])) for s in meta.get("sections", [])),
        "verifier": (meta.get("verifier") or {}).get("severity", ""),
        "audio": pod.get("status", "skipped"), "audio_reason": pod.get("reason", ""),
        "cost_usd": (meta.get("cost") or {}).get("total_usd", 0), "deployed": known.deployed,
        "collected": status.get("total", 0),
        "draft_error": ((meta.get("stats") or {}).get("errors") or {}).get("draft", ""),
    }
    earlier = next((h for h in health.get("history") or [] if h.get("edition") == edition.id), {})
    run["attempts"] = int(earlier.get("attempts") or (1 if earlier else 0)) + 1
    if known.review_url:
        run["review_url"] = known.review_url
    if os.environ.get("GITHUB_RUN_ID"):
        run["run_url"] = (f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
                          f"{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{os.environ['GITHUB_RUN_ID']}")

    collectors = health.get("collectors") or {}
    for s in status.get("collectors") or []:
        prev = collectors.get(s["collector"]) or {}
        state = collector_state(s)
        row = {"state": state, "last_count": s.get("count", 0),
               "note": (s.get("error") or "; ".join((s.get("notes") or [])[-1:]))[:200],
               "consecutive_failures": prev.get("consecutive_failures", 0) + 1 if state == "failing" else 0,
               "last_ok_at": now if state == "ok" else prev.get("last_ok_at", "")}
        collectors[s["collector"]] = row

    latest = None
    for eid in reversed(core.list_edition_ids()):
        m = core.read_json(core.EDITIONS / eid / "edition.json", {}) or {}
        if not latest or (m.get("published_at") or "") > latest["published_at"]:
            latest = {"id": eid, "published_at": m.get("published_at", ""), "mode": m.get("mode", ""),
                      "audio": (m.get("podcast") or {}).get("status", "skipped")}

    history = ([run] + [h for h in health.get("history") or [] if h.get("edition") != edition.id])[:30]
    out = {
        "updated_at": now,
        "first_run_at": health.get("first_run_at") or now,
        "paused": core.PAUSE_FILE.exists(),
        "missing_secrets": missing_secrets(),
        "last_run": run,
        "latest_published": latest,
        "collectors": collectors,
        "history": history,
    }
    if core.is_dry_run():
        log(f"dry run: would record {run['outcome']} for {edition.id}", stage="heartbeat")
    core.write_json(core.HEALTH_FILE, out)
    failing = [k for k, v in collectors.items() if v.get("consecutive_failures", 0) >= 3]
    log(f"{edition.id}: {run['outcome']}, {run['items']} items, audio {run['audio']}, ${run['cost_usd']:.2f}"
        + (f"; collectors failing 3+ runs: {', '.join(failing)}" if failing else ""), stage="heartbeat")
    core.job_summary(f"### Heartbeat\n\n`{edition.id}` {run['outcome']}; {run['items']} items; audio {run['audio']}; "
                     f"spend ${run['cost_usd']:.2f}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
