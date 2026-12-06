"""Stage 1: run every collector in parallel, each with a timeout.

A collector that fails or times out is recorded and skipped; it never blocks
the edition. Output: data/raw/<edition>/<source>.jsonl plus _status.json.
"""
from __future__ import annotations

import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from . import core
from .core import log


def run_one(name: str, edition_id: str, timeout: int) -> dict:
    script = core.ROOT / "collectors" / f"{name}.py"
    started = time.monotonic()
    status = {"collector": name, "ok": False, "count": 0, "error": "", "notes": []}
    if not script.exists():
        status["error"] = "collector script not found"
        return status
    try:
        proc = subprocess.run([sys.executable, str(script), "--edition", edition_id],
                              cwd=core.ROOT, timeout=timeout, capture_output=True, text=True)
        tail = (proc.stdout or "")[-3000:]
        for line in tail.splitlines():
            print(line, flush=True)
        saved = core.read_json(core.RAW / edition_id / "_status" / f"{name}.json")
        if saved:
            status.update(saved)
        elif proc.returncode != 0:
            status["error"] = f"exit code {proc.returncode}: {(proc.stderr or '')[-300:]}"
    except subprocess.TimeoutExpired:
        status["error"] = f"timed out after {timeout}s"
        log(f"TIMEOUT after {timeout}s", stage=name)
    status["seconds"] = round(time.monotonic() - started, 1)
    return status


def main(argv: list[str] | None = None) -> int:
    edition_arg, args = core.edition_from_args(argv, __doc__ or "")
    edition = core.resolve_edition(edition_arg.id, fresh=True)
    edition.raw_dir.mkdir(parents=True, exist_ok=True)
    core.save_edition_meta(edition)
    cfg = core.pipeline_config().get("collect", {})
    log(f"edition {edition.id} ({edition.label}); window {edition.window_start} to {edition.window_end}", stage="collect")

    if edition.kind == "weekly":
        log("weekly roll-up is built from the week's published editions; nothing to collect", stage="collect")
        core.write_json(edition.raw_dir / "_status.json", {"edition": edition.id, "collectors": [], "total": 0})
        return 0

    names = cfg.get("collectors") or sorted(p.stem for p in (core.ROOT / "collectors").glob("*.py")
                                             if p.stem not in ("common", "__init__"))
    timeout = int(cfg.get("timeout_seconds", 420))
    with ThreadPoolExecutor(max_workers=len(names)) as pool:
        statuses = list(pool.map(lambda n: run_one(n, edition.id, timeout), names))

    total = sum(s["count"] for s in statuses)
    core.write_json(edition.raw_dir / "_status.json", {
        "edition": edition.id, "collected_at": core.to_iso(core.now_utc()), "total": total, "collectors": statuses})

    lines = ["### Collect", "", "| Collector | Items | Seconds | Note |", "|---|---:|---:|---|"]
    for s in statuses:
        note = s["error"] or "; ".join(s.get("notes", [])[-2:])
        lines.append(f"| {s['collector']} | {s['count']} | {s.get('seconds', '')} | {note[:160].replace('|', '/')} |")
        log(f"{s['collector']:16s} {s['count']:4d} items  {'ERROR: ' + s['error'] if s['error'] else ''}", stage="collect")
    core.job_summary("\n".join(lines))
    log(f"total {total} items from {sum(1 for s in statuses if s['count'])} of {len(statuses)} collectors", stage="collect")
    return 0


if __name__ == "__main__":
    sys.exit(main())
