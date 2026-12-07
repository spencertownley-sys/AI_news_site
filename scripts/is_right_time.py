#!/usr/bin/env python3
"""First step of the edition workflow: is an edition due right now?

GitHub cron runs in UTC and knows nothing about daylight saving, so the
workflow fires at every UTC hour that could be a slot in either season and
this script decides, in America/Los_Angeles time, whether one actually is.

An edition is due when its local slot (Morning Brief 6:00, Evening Edition
17:00, Weekly Roll-up Sunday 8:00) passed within the last GRACE (ten hours) and
it has not been produced yet. The grace period absorbs cron runs that GitHub
starts hours late and lets every later run act as a retry if an earlier one failed.

Prints nothing when no edition is due. Always exits 0. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("TCW_DATA_DIR") or ROOT / "data")
TZ = ZoneInfo("America/Los_Angeles")
SLOTS = {"am": time(6, 0), "pm": time(17, 0), "weekly": time(8, 0)}
GRACE = timedelta(hours=10)
DONE = {"published", "held", "paused"}
EMPTY_ATTEMPTS = 2   # an edition that came out empty is tried once more, then left alone
ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-(am|pm|weekly)$")


def now_utc() -> datetime:
    override = os.environ.get("TCW_NOW")
    if override:
        return datetime.fromisoformat(override.replace("Z", "+00:00")).astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def slot_time(kind: str, day: date) -> datetime:
    return datetime.combine(day, SLOTS[kind], tzinfo=TZ)


def slots_between(start: datetime, end: datetime) -> list[tuple[datetime, str, str]]:
    """Every slot with start < slot <= end, oldest first, as (slot, kind, edition id)."""
    out = []
    day = start.astimezone(TZ).date() - timedelta(days=1)
    last = end.astimezone(TZ).date()
    while day <= last:
        for kind in SLOTS:
            if kind == "weekly" and day.weekday() != 6:
                continue
            s = slot_time(kind, day)
            if start < s <= end:
                out.append((s, kind, f"{day.isoformat()}-{kind}"))
        day += timedelta(days=1)
    return sorted(out)


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def last_run(edition_id: str) -> dict:
    for run in read_json(DATA / "health.json").get("history") or []:
        if run.get("edition") == edition_id:
            return run
    return {}


def outcome_of(edition_id: str) -> str:
    """What happened to an edition: its status on disk, or the outcome recorded by the heartbeat."""
    status = read_json(DATA / "editions" / edition_id / "edition.json").get("status", "")
    return status or last_run(edition_id).get("outcome", "")


def is_done(edition_id: str) -> bool:
    """Produced already, or came out empty often enough that another run would not help."""
    outcome = outcome_of(edition_id)
    if outcome == "empty":
        return int(last_run(edition_id).get("attempts") or 1) >= EMPTY_ATTEMPTS
    return outcome in DONE


def due(now: datetime, min_late: int = 0) -> tuple[str, str] | None:
    """(edition id, kind) for the newest slot inside the grace period that is not done yet.

    min_late skips slots that passed fewer than that many minutes ago, for callers that
    only want to step in once the regular run has had its chance."""
    for _slot, kind, eid in reversed(slots_between(now - GRACE, now - timedelta(minutes=min_late))):
        if not is_done(eid):
            return eid, kind
    return None


def emit(**pairs: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            for k, v in pairs.items():
                f.write(f"{k}={v}\n")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--edition", default="auto", help="auto | am | pm | weekly | YYYY-MM-DD-(am|pm|weekly)")
    p.add_argument("--force", action="store_true", help="manual run: skip the clock check")
    p.add_argument("--only-if-pending", action="store_true",
                   help="with a full edition id: run only if that edition has not been produced since the gate ran")
    p.add_argument("--min-late", type=int, default=0, metavar="MINUTES",
                   help="auto mode: only report an edition whose slot passed at least this long ago")
    args = p.parse_args()
    now = now_utc()
    local = now.astimezone(TZ)
    arg = (args.edition or "auto").strip()

    if args.only_if_pending:
        pending = bool(ID_RE.match(arg)) and not is_done(arg)
        if not pending:
            print(f"{arg} was already produced by another run; nothing to do.")
        emit(run="true" if pending else "false")
        return 0

    if args.force or arg != "auto":
        if ID_RE.match(arg):
            eid, kind = arg, arg.rsplit("-", 1)[1]
        else:
            if arg == "auto":
                kind = "weekly" if local.weekday() == 6 and 8 <= local.hour < 12 else ("am" if 3 <= local.hour < 12 else "pm")
            elif arg in SLOTS:
                kind = arg
            else:
                print(f"Unknown edition {arg!r}; nothing to do.")
                emit(run="false")
                return 0
            eid = f"{local.date().isoformat()}-{kind}"
        print(f"Manual run: building {eid} (local time {local:%Y-%m-%d %H:%M %Z}).")
        emit(run="true", edition=eid, kind=kind)
        return 0

    hit = due(now, args.min_late)
    if not hit:
        emit(run="false")
        return 0
    eid, kind = hit
    print(f"Edition {eid} is due (local time {local:%Y-%m-%d %H:%M %Z}).")
    emit(run="true", edition=eid, kind=kind)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
