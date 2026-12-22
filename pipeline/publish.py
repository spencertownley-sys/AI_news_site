"""Stage 6b: decide what happens to the edition that was just built.

    verified            -> published        (normal case)
    verified + PAUSE    -> paused           (kept in the repo, never deployed)
    held                -> held             (goes to a draft pull request)
    empty               -> empty            (nothing to publish)

Also reports missing secrets and gives up on audio that has waited too long.
`--check-pause` only reports whether data/PAUSE exists (run right after collect).
"""
from __future__ import annotations

import argparse
import sys
from datetime import timedelta

from . import assemble, core, threads
from .core import log

SECRETS = [
    ("ANTHROPIC_API_KEY", "AI drafting and verification (editions fall back to a headline digest without it)"),
    ("ELEVENLABS_API_KEY", "podcast audio"),
    ("YOUTUBE_API_KEY", "the YouTube collector"),
    ("THREADS_ACCESS_TOKEN", "the Threads collector"),
]


def _needed_secrets() -> list[tuple[str, str]]:
    """All of SECRETS, minus the ElevenLabs key when the podcast is not voiced by ElevenLabs."""
    provider = str((core.load_yaml(core.ROOT / "podcast" / "config.yaml", {}) or {}).get("provider", "elevenlabs")).lower()
    return [(n, w) for n, w in SECRETS if not (n == "ELEVENLABS_API_KEY" and provider != "elevenlabs")]


def missing_secrets() -> list[str]:
    return [name for name, _ in _needed_secrets() if not core.env(name)]


def report_secrets() -> None:
    lines = [f"- `{name}` is not set: running without {what}." for name, what in _needed_secrets() if not core.env(name)]
    if lines:
        core.job_summary("### Missing secrets\n\n" + "\n".join(lines))
        for line in lines:
            log(line.lstrip("- "), stage="publish")


def expire_stale_audio() -> None:
    pcfg = core.load_yaml(core.ROOT / "podcast" / "config.yaml", {}) or {}
    cutoff = core.now_utc() - timedelta(hours=float(pcfg.get("retry_pending_hours", 36)))
    for eid in core.list_edition_ids():
        path = core.EDITIONS / eid / "edition.json"
        meta = core.read_json(path, {}) or {}
        pod = meta.get("podcast") or {}
        when = core.parse_iso(meta.get("published_at"))
        if pod.get("status") == "pending" and when and when < cutoff:
            pod.update(status="skipped", reason=(pod.get("reason") or "audio was not generated") + " (gave up retrying)")
            meta["podcast"] = pod
            core.write_json(path, meta)
            log(f"{eid}: audio was never generated; no longer retrying", stage="publish")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check-pause", action="store_true")
    known, _ = p.parse_known_args(argv)
    edition, _ = core.edition_from_args(argv, __doc__ or "")
    paused = core.PAUSE_FILE.exists()

    if known.check_pause:
        if paused:
            log("data/PAUSE is present: the edition will be written but not deployed", stage="publish")
            core.job_summary("### Paused\n\n`data/PAUSE` is present. The edition is written to the repository but not "
                             "deployed. Delete the file to resume publishing.")
        core.gh_output(paused=paused)
        return 0

    report_secrets()
    meta, items = assemble.load(edition)
    status = meta.get("status") or "missing"
    if status == "verified":
        if paused and not core.is_dry_run():
            status = "paused"
        else:
            status = "published"
            meta["published_at"] = core.to_iso(core.now_utc())
    if status == "published" and not items:
        status = "empty"
    if status == "published":
        threads.safe_link(edition.id, items)
    if meta:
        meta["status"] = status
        if status != "published" and (meta.get("podcast") or {}).get("status") == "pending":
            meta["podcast"] = {"status": "skipped", "reason": f"edition is {status}"}
        assemble.save(edition, meta, items)
    expire_stale_audio()

    log(f"{edition.id}: {status}" + (f" ({meta.get('mode')} mode, {len(items)} items)" if meta else ""), stage="publish")
    headline = (meta.get("headline") or "").replace("\n", " ")[:120]
    core.gh_output(outcome=status, edition=edition.id, headline=headline, mode=meta.get("mode", ""),
                   audio=(meta.get("podcast") or {}).get("status", "skipped"))
    icon = {"published": "Published", "held": "Held for review", "paused": "Paused", "empty": "Empty"}.get(status, status)
    core.job_summary(f"## {icon}: {edition.label}, {edition.title()}\n\n{headline}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
