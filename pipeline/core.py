"""Shared plumbing for The Context Window: paths, config, edition ids, logging.

Everything here is dependency-light (stdlib + PyYAML + python-dotenv) so that
collectors, pipeline stages and scripts can all import it.
"""
from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from dataclasses import dataclass, asdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parents[1]
REPO_DATA = ROOT / "data"
# TCW_DATA_DIR / TCW_PUBLIC_DIR / TCW_OUT_DIR let a dry run write somewhere
# that is not tracked by git. Watchlists and the HTTP cache always live in the repo.
DATA = Path(os.environ.get("TCW_DATA_DIR") or REPO_DATA)
RAW = DATA / "raw"
EDITIONS = DATA / "editions"
STATE = DATA / "state"
AUDIO_DIR = DATA / "audio"
HEALTH_FILE = DATA / "health.json"
PAUSE_FILE = DATA / "PAUSE"
CACHE = REPO_DATA / "cache"
WATCHLISTS = REPO_DATA / "watchlists"
SITE = ROOT / "site"
SITE_PUBLIC = Path(os.environ.get("TCW_PUBLIC_DIR") or SITE / "public")
SITE_DIST = Path(os.environ.get("TCW_OUT_DIR") or SITE / "dist")

TZ = ZoneInfo("America/Los_Angeles")
UTC = timezone.utc

KINDS = ("am", "pm", "weekly")
LABELS = {"am": "Morning Brief", "pm": "Evening Edition", "weekly": "Weekly Roll-up"}
# Local (America/Los_Angeles) publication slot for each edition kind.
SLOT_HOUR = {"am": 6, "pm": 17, "weekly": 8}
# Default look-back in hours when there is no earlier edition to anchor on.
WINDOW_HOURS = {"am": 14, "pm": 12, "weekly": 7 * 24}
MAX_WINDOW_HOURS = 36

SECTIONS = [
    ("top", "The News"),                  # reported by news organisations; the lead is always one of these
    ("company", "From the Companies"),    # announcements companies published themselves
    ("releases", "Releases & Models"),    # older editions only; new editions file releases under the two above
    ("research", "Research"),
    ("projects", "Projects & Open Source"),
    ("policy", "Policy & Regulation"),    # government and regulator documents
    ("money", "Money & Markets"),         # filings
    ("pulse", "Social Pulse"),            # older editions only; The Hype replaced it
    ("quick", "Quick Hits"),
]
SECTION_TITLES = dict(SECTIONS)
# Default item type per section (an item's type can differ, e.g. a paper that leads).
SECTION_TYPE = {
    "top": "story", "company": "story", "releases": "release", "research": "paper", "projects": "project",
    "policy": "policy", "money": "money", "pulse": "pulse", "quick": "quick",
}
ITEM_TYPES = ("story", "release", "project", "pulse", "paper", "policy", "money", "quick")


# --------------------------------------------------------------------------- env

_env_loaded = False


def load_env() -> None:
    """Load .env from the repo root (if present) without overriding real env vars."""
    global _env_loaded
    if _env_loaded:
        return
    _env_loaded = True
    try:
        from dotenv import load_dotenv
    except ImportError:  # collectors still work with plain environment variables
        return
    load_dotenv(ROOT / ".env", override=False)


def env(name: str, default: str = "") -> str:
    load_env()
    return (os.environ.get(name) or default).strip()


# ----------------------------------------------------------------------- logging

def log(msg: str, *, stage: str = "") -> None:
    stamp = datetime.now(UTC).strftime("%H:%M:%S")
    prefix = f"[{stamp}]" + (f" [{stage}]" if stage else "")
    print(f"{prefix} {msg}", flush=True)


def job_summary(markdown: str) -> None:
    """Append to the GitHub Actions job summary when running in Actions."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(markdown.rstrip() + "\n")


def gh_output(**pairs: Any) -> None:
    """Expose step outputs to the workflow when running in Actions."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            for k, v in pairs.items():
                if isinstance(v, bool):
                    v = "true" if v else "false"
                f.write(f"{k}={v}\n")


# ------------------------------------------------------------------------- files

def load_yaml(path: Path | str, default: Any = None) -> Any:
    path = Path(path)
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return default if data is None else data


def read_json(path: Path | str, default: Any = None) -> Any:
    path = Path(path)
    if not path.exists():
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return default


def write_json(path: Path | str, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=False)
        f.write("\n")
    tmp.replace(path)


def read_jsonl(path: Path | str) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def write_jsonl(path: Path | str, rows: Iterable[dict]) -> int:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    n = 0
    with open(tmp, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            n += 1
    tmp.replace(path)
    return n


def site_config() -> dict:
    cfg = load_yaml(ROOT / "config.yaml", {}) or {}
    site = cfg.get("site", {})
    site.setdefault("name", "The Context Window")
    site.setdefault("url", "")
    site.setdefault("base", "")
    site["base"] = "/" + site["base"].strip("/") if site["base"].strip("/") else ""
    site["root"] = site["url"].rstrip("/") + site["base"]  # absolute site root, no trailing slash
    return site


def pipeline_config() -> dict:
    return load_yaml(ROOT / "pipeline" / "config.yaml", {}) or {}


# -------------------------------------------------------------------------- text

def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return text or "x"


def clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return cut + "…"


def to_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def now_utc() -> datetime:
    """Current time; TCW_NOW (ISO 8601) overrides it for tests and reruns."""
    override = os.environ.get("TCW_NOW")
    if override:
        dt = parse_iso(override)
        if dt:
            return dt
    return datetime.now(UTC)


# ---------------------------------------------------------------------- editions

_ID_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})-(am|pm|weekly)$")


@dataclass(frozen=True)
class Edition:
    id: str            # e.g. 2026-12-05-pm
    kind: str          # am | pm | weekly
    date: str          # local (Pacific) date, YYYY-MM-DD
    label: str         # Morning Brief | Evening Edition | Weekly Roll-up
    slot: str          # ISO UTC time of the scheduled local slot
    window_start: str  # ISO UTC
    window_end: str    # ISO UTC

    @property
    def raw_dir(self) -> Path:
        return RAW / self.id

    @property
    def dir(self) -> Path:
        return EDITIONS / self.id

    @property
    def local_date(self) -> date:
        return date.fromisoformat(self.date)

    def start(self) -> datetime:
        return parse_iso(self.window_start)  # type: ignore[return-value]

    def end(self) -> datetime:
        return parse_iso(self.window_end)  # type: ignore[return-value]

    def title(self) -> str:
        d = self.local_date
        if self.kind == "weekly":
            start = d - timedelta(days=7)
            return f"Week of {start.strftime('%B')} {start.day}, {start.year}"
        return f"{d.strftime('%A')}, {d.strftime('%B')} {d.day}, {d.year}"

    def to_dict(self) -> dict:
        return asdict(self)


def slot_utc(kind: str, local_day: date) -> datetime:
    return datetime.combine(local_day, time(SLOT_HOUR[kind], 0), tzinfo=TZ).astimezone(UTC)


def auto_kind(now: datetime | None = None) -> str:
    """Pick the edition whose slot most recently passed (used for manual runs)."""
    local = (now or now_utc()).astimezone(TZ)
    if local.weekday() == 6 and 8 <= local.hour < 12:
        return "weekly"
    return "am" if 3 <= local.hour < 12 else "pm"


def list_edition_ids(include_unpublished: bool = False) -> list[str]:
    """Edition ids on disk, oldest first."""
    if not EDITIONS.exists():
        return []
    ids = []
    for p in EDITIONS.iterdir():
        if not (p.is_dir() and _ID_RE.match(p.name)):
            continue
        if not include_unpublished:
            ed = read_json(p / "edition.json", {})
            if ed.get("status") != "published":
                continue
        ids.append(p.name)
    return sorted(ids, key=edition_sort_key)


def edition_sort_key(eid: str) -> tuple:
    m = _ID_RE.match(eid)
    if not m:
        return (eid, 9)
    order = {"am": 0, "weekly": 1, "pm": 2}[m.group(4)]
    return (f"{m.group(1)}-{m.group(2)}-{m.group(3)}", order)


def resolve_edition(arg: str = "auto", now: datetime | None = None, fresh: bool = False) -> Edition:
    """Turn `am|pm|weekly|auto|<full id>` into an Edition with its collection window.

    If raw/<id>/edition_meta.json exists (written by the collect stage) the
    stored window is reused so every stage of one run agrees on it.
    """
    now = now or now_utc()
    m = _ID_RE.match(arg or "")
    if m:
        kind = m.group(4)
        local_day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    else:
        kind = auto_kind(now) if arg in ("", "auto", None) else arg
        if kind not in KINDS:
            raise SystemExit(f"Unknown edition {arg!r}; expected am, pm, weekly, auto or YYYY-MM-DD-(am|pm|weekly)")
        local_day = now.astimezone(TZ).date()
    eid = f"{local_day.isoformat()}-{kind}"

    stored = None if fresh else read_json(RAW / eid / "edition_meta.json")
    if stored and stored.get("id") == eid:
        return Edition(**{k: stored[k] for k in Edition.__dataclass_fields__})

    slot = slot_utc(kind, local_day)
    end = now if m is None or abs((now - slot).total_seconds()) < 12 * 3600 else slot
    start = end - timedelta(hours=WINDOW_HOURS[kind])
    if kind != "weekly":
        # Stretch back to the end of the previous edition's window (capped) so
        # nothing falls into a gap when a run was late or skipped.
        prev_end = None
        for other in reversed(list_edition_ids()):
            if other == eid or other.endswith("weekly"):
                continue
            prev = read_json(EDITIONS / other / "edition.json", {})
            prev_end = parse_iso((prev.get("window") or {}).get("end"))
            break
        if prev_end and prev_end < start:
            start = max(prev_end, end - timedelta(hours=MAX_WINDOW_HOURS))
    return Edition(
        id=eid, kind=kind, date=local_day.isoformat(), label=LABELS[kind],
        slot=to_iso(slot), window_start=to_iso(start), window_end=to_iso(end),
    )


def save_edition_meta(edition: Edition) -> None:
    write_json(edition.raw_dir / "edition_meta.json", edition.to_dict())


def edition_from_args(argv: list[str] | None = None, description: str = ""):
    """Common CLI for pipeline stages: --edition and --dry-run."""
    import argparse

    p = argparse.ArgumentParser(description=description)
    p.add_argument("--edition", default=os.environ.get("TCW_EDITION", "auto"),
                   help="am | pm | weekly | auto | full id like 2026-12-05-pm")
    p.add_argument("--dry-run", action="store_true", default=os.environ.get("TCW_DRY_RUN") == "1")
    args, _ = p.parse_known_args(argv)
    if args.dry_run:
        os.environ["TCW_DRY_RUN"] = "1"
    load_env()
    return resolve_edition(args.edition), args


def is_dry_run() -> bool:
    return os.environ.get("TCW_DRY_RUN") == "1"


def fail(msg: str, code: int = 1) -> None:
    log(f"ERROR: {msg}")
    job_summary(f"**Error:** {msg}")
    sys.exit(code)
