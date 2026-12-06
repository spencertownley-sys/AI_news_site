#!/usr/bin/env python3
"""Publish held editions that have reached main.

A held edition only arrives on main when a person merges its review pull
request, so its presence here is the approval. Runs at the start of the site
workflow. Prints the ids it promoted.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import assemble, core  # noqa: E402


def main() -> int:
    promoted = []
    for eid in core.list_edition_ids(include_unpublished=True):
        edition = core.resolve_edition(eid)
        meta, items = assemble.load(edition)
        if meta.get("status") != "held" or not items:
            continue
        now = core.to_iso(core.now_utc())
        meta["status"] = "published"
        meta["published_at"] = now
        verifier = meta.get("verifier") or {}
        verifier["reviewed_at"] = now
        verifier["summary"] = ("Held by the automated verifier, then approved by a human reviewer. "
                               + verifier.get("summary", "")).strip()
        meta["verifier"] = verifier
        meta["podcast"] = {"status": "pending", "reason": "waiting for the next scheduled run"} \
            if meta.get("mode") != "digest" else {"status": "skipped", "reason": "headline digest"}
        assemble.save(edition, meta, items)
        promoted.append(eid)
        print(f"promoted {eid}")
    core.gh_output(promoted=" ".join(promoted))
    return 0


if __name__ == "__main__":
    sys.exit(main())
