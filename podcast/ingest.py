"""The manual NotebookLM route, part 2: publish an uploaded episode.

    python -m podcast.ingest

Looks for audio in two places:
  data/audio/inbox/            a file added through GitHub's "Add file > Upload files" (25 MB limit there)
  the release tagged `inbox`   files attached to it (up to 2 GB; used when the download is too big for the repo)

A file is matched to an edition by an id in its name (2026-12-21-pm.mp3); a file with any other name goes to the
newest edition that is waiting for audio. It is converted to a mono MP3, tagged, stored like any other episode,
the edition is marked ready, and the upload is removed. Runs from the Site workflow, so the feed and site update
in the same run.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from pipeline import assemble, core
from pipeline.core import log

from . import notebooklm
from .render import FF, load_config, set_podcast, store, tag_mp3

EXTS = {".mp3", ".m4a", ".mp4", ".wav", ".ogg", ".oga", ".opus", ".aac", ".flac", ".webm"}
ID_RE = re.compile(r"\d{4}-\d{2}-\d{2}-(?:am|pm|weekly)")
RELEASE_TAG = "inbox"


def inbox_dir() -> Path:
    return core.AUDIO_DIR / "inbox"


def awaiting_editions() -> list[str]:
    """Edition ids whose podcast is waiting for an upload, newest first."""
    out = []
    for eid in core.list_edition_ids():
        meta = core.read_json(core.EDITIONS / eid / "edition.json", {}) or {}
        if (meta.get("podcast") or {}).get("status") == "awaiting" and meta.get("status") == "published":
            out.append(eid)
    return sorted(out, reverse=True)


def match_edition(name: str, waiting: list[str]) -> str | None:
    m = ID_RE.search(name)
    if m:
        eid = m.group(0)
        return eid if (core.EDITIONS / eid / "edition.json").exists() else None
    return waiting[0] if waiting else None


def release_files(tmp: Path) -> list[Path]:
    """Download whatever is attached to the `inbox` release (none if it does not exist)."""
    repo = core.site_config().get("repo", "")
    if not repo or not shutil.which("gh") or core.is_dry_run():
        return []
    r = subprocess.run(["gh", "release", "view", RELEASE_TAG, "-R", repo, "--json", "assets"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return []
    names = [a["name"] for a in json.loads(r.stdout or "{}").get("assets", [])
             if Path(a["name"]).suffix.lower() in EXTS]
    files = []
    for name in names:
        d = subprocess.run(["gh", "release", "download", RELEASE_TAG, "-R", repo, "-p", name, "-D", str(tmp), "--clobber"],
                           capture_output=True, text=True)
        if d.returncode == 0 and (tmp / name).exists():
            files.append(tmp / name)
        else:
            log(f"could not download {name} from the {RELEASE_TAG} release: {d.stderr.strip()[-200:]}", stage="ingest")
    return files


def drop_release_asset(name: str) -> None:
    repo = core.site_config().get("repo", "")
    if repo and shutil.which("gh"):
        subprocess.run(["gh", "release", "delete-asset", RELEASE_TAG, name, "-R", repo, "-y"], capture_output=True)


def convert(src: Path, dst: Path, pcfg: dict) -> None:
    acfg = (pcfg.get("notebooklm") or {})
    lufs = float(acfg.get("loudness_lufs", -16))
    subprocess.run(FF + ["-i", str(src), "-vn", "-af", f"loudnorm=I={lufs}:TP=-1.5:LRA=11", "-ac", "1", "-ar", "32000",
                         "-c:a", "libmp3lame", "-b:a", str(acfg.get("bitrate", "64k")), str(dst)], check=True)


def publish_file(src: Path, eid: str, pcfg: dict) -> str:
    """Convert one upload and attach it to the edition. Returns the audio url."""
    from mutagen.mp3 import MP3

    edition = core.resolve_edition(eid)
    meta, _ = assemble.load(edition)
    with tempfile.TemporaryDirectory(prefix="tcw-ingest-") as tmp:
        mp3 = Path(tmp) / "episode.mp3"
        convert(src, mp3, pcfg)
        duration = round(MP3(str(mp3)).info.length, 1)
        if duration < 30:
            raise ValueError(f"the audio is only {duration:.0f} seconds long")
        show = (pcfg.get("show") or {}).get("title", "The Context Window")
        title = f"{edition.label}, {edition.title()}: {meta.get('headline', '')}".strip(": ")
        description = f"{meta.get('headline', '')} {notebooklm.DISCLOSURE}".strip()
        page = f"{core.site_config()['root']}/editions/{edition.id}/"
        tag_mp3(mp3, title=title, show=show, date=edition.date, description=description, chapters=[],
                duration=duration, url=page)
        size = mp3.stat().st_size
        audio_url = store(edition, mp3, pcfg)
    set_podcast(edition, status="ready", reason="", audio_url=audio_url, duration_seconds=duration, bytes=size,
                title=title, description=description, chapters=[], generated_at=core.to_iso(core.now_utc()),
                placeholder=False, provider="notebooklm", model="Google NotebookLM", voices={})
    log(f"{eid}: published {duration / 60:.1f} min, {size / 1e6:.1f} MB -> {audio_url}", stage="ingest")
    return audio_url


def main(argv: list[str] | None = None) -> int:
    core.load_env()
    pcfg = load_config()
    waiting = awaiting_editions()
    done, problems = [], []
    with tempfile.TemporaryDirectory(prefix="tcw-inbox-") as tmp:
        files = []
        if inbox_dir().exists():
            files += [(p, False) for p in sorted(inbox_dir().iterdir()) if p.is_file() and p.suffix.lower() in EXTS]
        files += [(p, True) for p in release_files(Path(tmp))]
        if not files:
            log("no uploaded episodes", stage="ingest")
            return 0
        for path, from_release in files:
            eid = match_edition(path.name, waiting)
            if not eid:
                msg = f"`{path.name}`: no edition is waiting for audio. Name the file like `2026-12-21-pm.mp3`."
                problems.append(msg)
                log(msg, stage="ingest")
                continue
            try:
                publish_file(path, eid, pcfg)
            except (subprocess.CalledProcessError, ValueError, OSError) as e:
                msg = f"`{path.name}`: could not be published ({e})"
                problems.append(msg)
                log(msg, stage="ingest")
                continue
            done.append(f"`{path.name}` -> `{eid}`")
            if eid in waiting:
                waiting.remove(eid)
            if from_release:
                drop_release_asset(path.name)
            else:
                path.unlink(missing_ok=True)
    lines = [f"- Published {d}" for d in done] + [f"- {p}" for p in problems]
    core.job_summary("### Uploaded episodes\n\n" + "\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
