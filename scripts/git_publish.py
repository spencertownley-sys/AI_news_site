#!/usr/bin/env python3
"""Commit what a run produced and push it.

    python scripts/git_publish.py --edition <id> --outcome published   # commit data to main
    python scripts/git_publish.py --edition <id> --outcome held        # branch + draft pull request
    python scripts/git_publish.py --message "Heartbeat ..."            # commit whatever changed to main

A held edition never reaches main: its files go to the branch hold/<id> and a
draft pull request is opened for a person to review. Merging that pull request
publishes it (see scripts/promote_held.py). If the pull request cannot be
created, an issue that links to the branch is opened instead.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATHS = ["data", "site/public/feed.xml", "site/public/atom.xml", "site/public/feed.json", "site/public/podcast.xml"]
TRAILER = os.environ.get("TCW_COMMIT_TRAILER", "")


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, check=check, capture_output=True, text=True)


def ensure_identity() -> None:
    if not git("config", "user.email", check=False).stdout.strip():
        git("config", "user.name", "context-window-bot")
        git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")


def stage() -> bool:
    for p in PATHS:
        if (ROOT / p).exists():
            git("add", "-A", "--", p)
    return git("diff", "--cached", "--quiet", check=False).returncode != 0


def deleted_podcast_files() -> list[str]:
    """Episode audio and scripts are kept forever: a staged deletion of one is a bug, never a clean-up."""
    out = git("diff", "--cached", "--name-status", "--diff-filter=D").stdout.splitlines()
    return [ln.split("\t", 1)[1] for ln in out
            if ln.split("\t", 1)[1].startswith("data/audio/") or ln.endswith("/script.json")]


def commit(message: str) -> bool:
    if not stage():
        print("nothing to commit")
        return False
    gone = deleted_podcast_files()
    if gone:
        git("reset", "-q")
        raise SystemExit("refusing to commit: podcast files would be deleted (they are kept forever): " + ", ".join(gone))
    git("commit", "-q", "-m", message + (f"\n\n{TRAILER}" if TRAILER else ""))
    return True


def push_main() -> None:
    for attempt in range(4):
        r = git("push", "origin", "HEAD:main", check=False)
        if r.returncode == 0:
            print("pushed to main")
            return
        print(f"push rejected (attempt {attempt + 1}): {r.stderr.strip()[-200:]}")
        pulled = git("pull", "--rebase", "origin", "main", check=False)
        if pulled.returncode != 0:
            git("rebase", "--abort", check=False)
            raise SystemExit(f"could not rebase onto main: {pulled.stderr.strip()[-300:]}")
    raise SystemExit("could not push to main after several attempts")


def api(method: str, path: str, body: dict) -> dict:
    repo, token = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_TOKEN", "")
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}{path}", method=method, data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "the-context-window"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"{}")


def hold(edition_id: str) -> str:
    """Move the held edition to its own branch and ask for a review. Returns the review URL."""
    branch = f"hold/{edition_id}"
    ed_dir = ROOT / "data" / "editions" / edition_id
    meta = json.loads((ed_dir / "edition.json").read_text()) if (ed_dir / "edition.json").exists() else {}
    verifier = meta.get("verifier") or {}
    notes = "\n".join(f"- {n}" for n in (verifier.get("notes") or [])[:20]) or "- (no notes recorded)"
    body = (f"The verifier put **{meta.get('title', edition_id)}** on hold, so it was not published.\n\n"
            f"**Headline:** {meta.get('headline', '')}\n\n**Verifier summary:** {verifier.get('summary', '')}\n\n"
            f"**Findings**\n{notes}\n\n"
            f"Read `data/editions/{edition_id}/edition.md`, fix or delete anything wrong in `items.jsonl`, then merge "
            "this pull request to publish the edition. Close it without merging to discard the edition.")
    git("checkout", "-q", "-B", branch)
    git("add", "-A", "--", f"data/editions/{edition_id}", f"data/raw/{edition_id}")
    git("commit", "-q", "-m", f"Held edition {edition_id}: {meta.get('headline', '')[:60]}" + (f"\n\n{TRAILER}" if TRAILER else ""),
        check=False)
    pushed = git("push", "-f", "origin", f"{branch}:{branch}", check=False)
    git("checkout", "-q", "main", check=False) if git("rev-parse", "--verify", "main", check=False).returncode == 0 \
        else git("checkout", "-q", "-")
    if pushed.returncode != 0:
        print(f"could not push {branch}: {pushed.stderr.strip()[-200:]}")
        return ""
    url = ""
    title = f"Held for review: {meta.get('title', edition_id)}"
    if os.environ.get("GITHUB_TOKEN") and os.environ.get("GITHUB_REPOSITORY"):
        try:
            url = api("POST", "/pulls", {"title": title, "head": branch, "base": "main", "body": body,
                                         "draft": True}).get("html_url", "")
            print(f"opened draft pull request: {url}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            print(f"could not open a pull request (HTTP {e.code}: {detail}); opening an issue instead")
            try:
                repo = os.environ["GITHUB_REPOSITORY"]
                link = f"https://github.com/{repo}/compare/main...{branch}?expand=1"
                url = api("POST", "/issues", {"title": title, "labels": ["held-edition"],
                                              "body": body.replace("merge this pull request", f"open a pull request "
                                                                   f"from [`{branch}`]({link}) and merge it")}
                          ).get("html_url", "")
                print(f"opened issue: {url}")
            except (urllib.error.URLError, KeyError) as e2:
                print(f"could not open an issue either: {e2}")
        except urllib.error.URLError as e:
            print(f"could not reach GitHub: {e}")
    else:
        print(f"pushed {branch}; no GITHUB_TOKEN, so no pull request was opened")
    return url


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--edition", default="")
    p.add_argument("--outcome", default="")
    p.add_argument("--headline", default="")
    p.add_argument("--message", default="")
    p.add_argument("--no-push", action="store_true")
    args = p.parse_args()
    if os.environ.get("TCW_DRY_RUN") == "1":
        print("dry run: not committing or pushing")
        return 0
    ensure_identity()
    if args.outcome == "held":
        url = hold(args.edition)
        out = os.environ.get("GITHUB_OUTPUT")
        if out:
            with open(out, "a", encoding="utf-8") as f:
                f.write(f"review_url={url}\n")
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as f:
                f.write(f"### Held\n\nThe edition was not published. Review: {url or 'branch hold/' + args.edition}\n")
    message = args.message or {
        "published": f"Edition {args.edition}: {args.headline}".rstrip(": "),
        "paused": f"Edition {args.edition} written but not deployed (paused)",
        "held": f"Collector state after held edition {args.edition}",
    }.get(args.outcome, f"Pipeline run {args.edition} ({args.outcome or 'no outcome'})")
    if commit(message[:200]) and not args.no_push:
        push_main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
