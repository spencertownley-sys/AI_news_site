#!/usr/bin/env python3
"""Run the whole pipeline once, locally, in the same order as the workflow.

    python scripts/run_once.py --edition pm --dry-run   # touches nothing tracked, publishes nothing
    python scripts/run_once.py --edition pm             # real run: commits and pushes to main

A dry run writes to .dryrun/ (data, site input and site output), uses the
model if ANTHROPIC_API_KEY is set, replaces speech with placeholder tones so it
never spends ElevenLabs credits, and never commits, pushes or deploys. Open
.dryrun/dist/index.html afterwards, or serve the folder, to look at the result.

A real run commits the edition to main and pushes; the Site workflow then
builds and deploys it.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def prepare_dry_run(keep_raw: bool) -> None:
    dry = ROOT / ".dryrun"
    data, public, out = dry / "data", dry / "public", dry / "dist"
    for d in (data, public, out):
        shutil.rmtree(d, ignore_errors=True)
    data.mkdir(parents=True)
    real = ROOT / "data"
    for name in ("editions", "state", "audio") + (("raw",) if keep_raw else ()):
        if (real / name).exists():
            shutil.copytree(real / name, data / name)
    for name in ("corrections.yaml", "health.json"):
        if (real / name).exists():
            shutil.copyfile(real / name, data / name)
    shutil.copytree(ROOT / "site" / "public", public, ignore=shutil.ignore_patterns("*.mp3"))
    os.environ.update(TCW_DRY_RUN="1", TCW_DATA_DIR=str(data), TCW_PUBLIC_DIR=str(public), TCW_OUT_DIR=str(out))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--edition", default="auto", help="am | pm | weekly | auto | YYYY-MM-DD-(am|pm|weekly)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--skip-collect", action="store_true", help="reuse data/raw/<edition> from an earlier run")
    p.add_argument("--no-push", action="store_true", help="real run, but leave the commits local")
    p.add_argument("--no-site", action="store_true", help="skip the site build")
    args = p.parse_args()

    if args.dry_run:
        prepare_dry_run(args.skip_collect)
    sys.path.insert(0, str(ROOT))
    from pipeline import core  # imported after the environment is set

    core.load_env()
    edition = core.resolve_edition(args.edition, fresh=not args.skip_collect)
    eid = edition.id
    py = [sys.executable, "-m"]
    started = time.monotonic()

    def run(label: str, cmd: list[str], allow_fail: bool = False) -> int:
        t = time.monotonic()
        print(f"\n=== {label} ===", flush=True)
        code = subprocess.run(cmd, cwd=ROOT).returncode
        print(f"--- {label}: {'ok' if code == 0 else 'exit ' + str(code)} in {time.monotonic() - t:.0f}s", flush=True)
        if code != 0 and not allow_fail:
            print(f"\nStopped at {label}.")
            raise SystemExit(code)
        return code

    if not args.skip_collect:
        run("collect", py + ["pipeline.collect", "--edition", eid])
    run("pause check", py + ["pipeline.publish", "--edition", eid, "--check-pause"])
    run("cluster", py + ["pipeline.cluster", "--edition", eid])
    run("score", py + ["pipeline.score", "--edition", eid])
    run("draft", py + ["pipeline.draft", "--edition", eid])
    run("verify", py + ["pipeline.verify", "--edition", eid])
    run("audio", py + ["podcast.render", "--edition", eid], allow_fail=True)
    run("publish decision", py + ["pipeline.publish", "--edition", eid])

    meta = core.read_json(edition.dir / "edition.json", {}) or {}
    outcome = meta.get("status", "failed")
    if edition.kind == "weekly" and not args.dry_run:
        run("weekly cleanup", [sys.executable, "scripts/prune.py"], allow_fail=True)
    if not args.dry_run:
        cmd = [sys.executable, "scripts/git_publish.py", "--edition", eid, "--outcome", outcome,
               "--headline", meta.get("headline", "")]
        run("commit", cmd + ["--no-push"])
    if not args.no_site:
        run("site", py + ["pipeline.site"])
    run("feeds", py + ["pipeline.feeds"])
    run("heartbeat", py + ["pipeline.heartbeat", "--edition", eid, "--outcome", outcome, "--deployed",
                           "false" if args.dry_run else "by-site-workflow"])
    if not args.dry_run:
        cmd = [sys.executable, "scripts/git_publish.py", "--message", f"Heartbeat and feeds for {eid}"]
        run("commit heartbeat", cmd + (["--no-push"] if args.no_push else []))

    print(f"\n{eid}: {outcome} ({meta.get('mode', '?')} mode), "
          f"audio {(meta.get('podcast') or {}).get('status', 'skipped')}, {time.monotonic() - started:.0f}s total.")
    if args.dry_run:
        print(f"Dry run output: {ROOT / '.dryrun'} (site in .dryrun/dist). Nothing was committed or published.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
