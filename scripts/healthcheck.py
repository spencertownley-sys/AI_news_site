#!/usr/bin/env python3
"""Health check, run twice an hour. Opens a GitHub issue when

  * the latest scheduled edition is more than three hours late,
  * a collector has failed three runs in a row, or
  * editions are going out as headline digests because AI drafting is not running,

and closes those issues again once the problem is gone. Reads only
data/health.json and data/editions. Standard library only.

    python scripts/healthcheck.py            # act (needs GITHUB_TOKEN and GITHUB_REPOSITORY)
    python scripts/healthcheck.py --dry-run  # print what it would do
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from is_right_time import DATA, TZ, now_utc, outcome_of, read_json, slots_between  # noqa: E402

LATE_AFTER = timedelta(hours=3)
LOOKBACK = timedelta(hours=30)
HANDLED = {"published", "held", "paused", "empty"}
LABEL = "healthcheck"


def parse(ts: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat((ts or "").replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def find_problems(now: datetime) -> tuple[dict[str, str], str]:
    """Returns ({issue title: body}, note). Titles are stable so issues are not duplicated."""
    health = read_json(DATA / "health.json")
    problems: dict[str, str] = {}
    if not health:
        return problems, "no data/health.json yet: the pipeline has not completed a run"
    first = parse(health.get("first_run_at")) or now
    last = health.get("last_run") or {}
    run_line = f"Last recorded run: `{last.get('edition', 'none')}` ({last.get('outcome', 'unknown')}) at {last.get('at', '?')}."
    if last.get("run_url"):
        run_line += f" [Run log]({last['run_url']})."

    note = ""
    if (DATA / "PAUSE").exists():
        note = "publishing is paused (data/PAUSE exists); not checking for late editions"
    else:
        expected = [s for s in slots_between(max(now - LOOKBACK, first), now - LATE_AFTER)]
        if expected:
            slot, _kind, eid = expected[-1]
            outcome = outcome_of(eid)
            if outcome not in HANDLED:
                hours = (now - slot).total_seconds() / 3600
                problems[f"Edition late: {eid}"] = (
                    f"The edition `{eid}` was due at {slot.astimezone(TZ):%Y-%m-%d %H:%M %Z} and has not been "
                    f"published {hours:.1f} hours later (recorded outcome: `{outcome or 'none'}`).\n\n{run_line}\n\n"
                    "Check the latest runs of the Edition workflow under the Actions tab. To publish it by hand, run "
                    f"the workflow manually with edition `{eid}`.")

    if last.get("outcome") == "published" and last.get("mode") == "digest":
        missing = ", ".join(f"`{m}`" for m in health.get("missing_secrets") or []) or "none"
        problems["Editions are headline digests: AI drafting is not running"] = (
            f"The latest edition (`{last.get('edition')}`) was published as an automated headline digest: titles and "
            "links only, with no AI-written summaries, no AI verification and no podcast audio.\n\n"
            f"Reason recorded by the draft stage: {last.get('draft_error') or 'not recorded'}\n\n"
            f"Secrets not set in the last run: {missing}\n\n"
            "To fix: add `ANTHROPIC_API_KEY` (and `ELEVENLABS_API_KEY` for audio) under Settings > Secrets and "
            "variables > Actions. The next scheduled edition picks them up; this issue closes itself once a full "
            f"edition publishes.\n\n{run_line}")

    for name, row in sorted((health.get("collectors") or {}).items()):
        n = int(row.get("consecutive_failures") or 0)
        if n >= 3:
            problems[f"Collector failing: {name}"] = (
                f"The `{name}` collector has failed {n} runs in a row.\n\nLatest note: {row.get('note') or 'none'}\n\n"
                f"Last successful run: {row.get('last_ok_at') or 'never recorded'}.\n\n{run_line}\n\n"
                "Editions keep publishing without this source. This issue closes itself when the collector recovers.")
    return problems, note


def api(method: str, path: str, body: dict | None = None):
    repo, token = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_TOKEN", "")
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "the-context-window-healthcheck"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    problems, note = find_problems(now_utc())
    if note:
        print(note)
    for title in problems:
        print(f"PROBLEM  {title}")
    if not problems:
        print("healthy: no late edition, no collector failing three runs in a row")

    can_act = bool(os.environ.get("GITHUB_TOKEN") and os.environ.get("GITHUB_REPOSITORY"))
    if args.dry_run or not can_act:
        if not args.dry_run:
            print("GITHUB_TOKEN or GITHUB_REPOSITORY is not set; not touching issues")
        return 0
    try:
        open_issues = {i["title"]: i["number"] for i in api("GET", f"/issues?state=open&labels={LABEL}&per_page=100")
                       if "pull_request" not in i}
        for title, body in problems.items():
            if title in open_issues:
                print(f"already open: #{open_issues[title]} {title}")
            else:
                made = api("POST", "/issues", {"title": title, "body": body + "\n\n_Opened automatically by the "
                                               "healthcheck workflow._", "labels": [LABEL]})
                print(f"opened #{made['number']}: {title}")
        for title, number in open_issues.items():
            if title not in problems:
                api("POST", f"/issues/{number}/comments", {"body": "Resolved: the healthcheck no longer sees this "
                                                           "problem. Closing automatically."})
                api("PATCH", f"/issues/{number}", {"state": "closed"})
                print(f"closed #{number}: {title}")
    except (urllib.error.URLError, KeyError, ValueError) as e:
        print(f"could not update issues: {e}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
