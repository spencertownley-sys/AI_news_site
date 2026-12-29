#!/usr/bin/env python3
"""Weekly cleanup.

  * raw collector output older than retention.raw_days (default 30) is deleted
  * episode audio older than retention.audio_days, and any beyond the newest
    retention.audio_keep, is deleted and the edition's player is retired (the
    text edition and the podcast script stay)
  * HTTP and speech caches older than three days are deleted

    python scripts/prune.py [--dry-run]
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import core  # noqa: E402


def edition_date(name: str) -> date | None:
    try:
        return date.fromisoformat(name[:10])
    except ValueError:
        return None


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    dry = args.dry_run or core.is_dry_run()
    cfg = core.pipeline_config().get("retention", {}) or {}
    today = core.now_utc().astimezone(core.TZ).date()
    raw_cut = today - timedelta(days=int(cfg.get("raw_days", 30)))
    audio_cut = today - timedelta(days=int(cfg.get("audio_days", 45)))
    removed = {"raw": 0, "audio": 0, "cache": 0}

    if core.RAW.exists():
        for d in sorted(core.RAW.iterdir()):
            when = edition_date(d.name)
            if d.is_dir() and when and when < raw_cut:
                removed["raw"] += 1
                if not dry:
                    shutil.rmtree(d)

    if core.AUDIO_DIR.exists():
        keep = int(cfg.get("audio_keep", 60))
        files = sorted(core.AUDIO_DIR.glob("*.mp3"), key=lambda f: core.edition_sort_key(f.stem), reverse=True)
        for rank, f in enumerate(files):
            when = edition_date(f.stem)
            if (when and when < audio_cut) or rank >= keep:
                removed["audio"] += 1
                if dry:
                    continue
                f.unlink()
                path = core.EDITIONS / f.stem / "edition.json"
                meta = core.read_json(path, {}) or {}
                if meta:
                    meta["podcast"] = {"status": "expired", "reason": "audio is kept for a limited time"}
                    core.write_json(path, meta)

    if core.CACHE.exists():
        cutoff = time.time() - 3 * 86400
        for d in core.CACHE.iterdir():
            if d.name == "tts":
                for f in d.glob("*.mp3"):
                    if f.stat().st_mtime < cutoff:
                        removed["cache"] += 1
                        if not dry:
                            f.unlink()
            elif d.is_dir() and d.stat().st_mtime < cutoff:
                removed["cache"] += 1
                if not dry:
                    shutil.rmtree(d, ignore_errors=True)

    msg = (f"{'would remove' if dry else 'removed'} {removed['raw']} raw folder(s) older than {raw_cut}, "
           f"{removed['audio']} audio file(s) older than {audio_cut}, {removed['cache']} cache entr(ies)")
    core.log(msg, stage="prune")
    core.job_summary(f"### Weekly cleanup\n\n{msg}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
