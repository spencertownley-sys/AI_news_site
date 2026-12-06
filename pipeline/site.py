"""Stage 7: build the static site (Astro, then the Pagefind search index).

Copies episode audio from data/audio into the site's public folder first, so
the MP3s are served from the same origin as the pages.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

from . import core
from .core import log


def sync_audio() -> int:
    dest = core.SITE_PUBLIC / "audio"
    dest.mkdir(parents=True, exist_ok=True)
    wanted = {p.name: p for p in core.AUDIO_DIR.glob("*.mp3")} if core.AUDIO_DIR.exists() else {}
    for old in dest.glob("*.mp3"):
        if old.name not in wanted:
            old.unlink()
    for name, src in wanted.items():
        target = dest / name
        if not target.exists() or target.stat().st_size != src.stat().st_size:
            shutil.copyfile(src, target)
    return len(wanted)


def main(argv: list[str] | None = None) -> int:
    core.load_env()
    n = sync_audio()
    env = dict(os.environ, TCW_DATA_DIR=str(core.DATA), TCW_PUBLIC_DIR=str(core.SITE_PUBLIC),
               TCW_OUT_DIR=str(core.SITE_DIST), ASTRO_TELEMETRY_DISABLED="1")
    if not (core.SITE / "node_modules").exists():
        log("installing site dependencies (npm ci)", stage="site")
        subprocess.run(["npm", "ci", "--no-audit", "--no-fund"], cwd=core.SITE, check=True)
    log(f"building site into {core.SITE_DIST} ({n} audio file(s))", stage="site")
    proc = subprocess.run(["npm", "run", "build"], cwd=core.SITE, env=env, capture_output=True, text=True)
    tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-25:])
    if proc.returncode != 0:
        print(proc.stdout[-6000:], proc.stderr[-6000:], sep="\n")
        core.fail("the site build failed")
    for line in tail.splitlines():
        if "[tcw]" in line or "page(s) built" in line or "Indexed" in line:
            log(line.strip(), stage="site")
    pages = sum(1 for _ in core.SITE_DIST.rglob("index.html"))
    log(f"built {pages} pages", stage="site")
    core.job_summary(f"### Site\n\nBuilt {pages} pages.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
