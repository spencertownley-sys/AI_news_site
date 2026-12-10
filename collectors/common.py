"""Shared helpers for collectors: polite HTTP, caching, watchlists, item shape.

Every collector is a standalone script (`python collectors/<name>.py`) that
calls `run_collector(NAME, collect)` at the bottom. `collect(ctx)` returns a
list of items built with `ctx.item(...)`. A collector that raises is logged
and exits 0, so one dead source never blocks an edition.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable
from urllib import robotparser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import core  # noqa: E402
from pipeline.core import Edition, clip, log, parse_iso, to_iso  # noqa: E402

BOT_NAME = "the-context-window"
SUMMARY_LIMIT = 600
TITLE_LIMIT = 300
MAX_ITEMS_PER_COLLECTOR = 250


def user_agent() -> str:
    site = core.site_config()
    return f"{BOT_NAME}/1.0 (+{site['root'] or 'https://github.com/' + site.get('repo', '')})"


# ------------------------------------------------------------------- text utils

class _Stripper(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "iframe"}
    BLOCK = {"p", "br", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def strip_html(text: str | None, keep_newlines: bool = False) -> str:
    """HTML (or plain text) to clean plain text."""
    if not text:
        return ""
    if "<" in text and ">" in text:
        parser = _Stripper()
        try:
            parser.feed(text)
            parser.close()
            text = "".join(parser.parts)
        except Exception:
            text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text).replace("\xa0", " ")
    if keep_newlines:
        text = re.sub(r"[ \t\r\f\v]+", " ", text)
        text = re.sub(r"\n\s*\n+", "\n", text)
    else:
        text = re.sub(r"\s+", " ", text)
    return text.strip()


_TRACKING = re.compile(r"^(utm_|fbclid$|gclid$|mc_cid$|mc_eid$|ref$|ref_src$|source$|cmpid$|ftag$|guccounter$|share$|smid$|s$|"
                       r"unlocked_article_code$|giftcopy$|gift$|accesstoken$|sharetoken$)", re.I)


def canonical_url(url: str | None) -> str:
    """Normalise a URL so the same page from two feeds compares equal."""
    if not url:
        return ""
    url = html.unescape(url.strip())
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if parts.scheme not in ("http", "https"):
        return url
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    host = {"old.reddit.com": "reddit.com", "m.youtube.com": "youtube.com", "export.arxiv.org": "arxiv.org"}.get(host, host)
    path = parts.path
    # "amp;" prefixes come from feeds that escaped & twice; drop them before matching.
    query = [(re.sub(r"^(amp)?;", "", k), v) for k, v in parse_qsl(parts.query, keep_blank_values=True)]
    query = [(k, v) for k, v in query if not _TRACKING.match(k)]
    # arXiv: abs/pdf/html and version suffixes all point at one paper.
    m = re.match(r"^/(abs|pdf|html)/(\d{4}\.\d{4,5})(v\d+)?(\.pdf)?/?$", path)
    if host == "arxiv.org" and m:
        return f"https://arxiv.org/abs/{m.group(2)}"
    m = re.match(r"^/papers/(\d{4}\.\d{4,5})/?$", path)
    if host == "huggingface.co" and m:
        return f"https://arxiv.org/abs/{m.group(1)}"
    if host == "youtu.be":
        return f"https://youtube.com/watch?v={path.strip('/')}"
    if host == "youtube.com" and path == "/watch":
        query = [(k, v) for k, v in query if k == "v"]
    if host == "github.com":
        segs = [s for s in path.split("/") if s]
        if len(segs) >= 2:
            path = "/" + "/".join(segs[:2]).lower() if len(segs) == 2 else "/" + "/".join(segs)
        query = []
    if len(path) > 1:
        path = path.rstrip("/")
    return urlunsplit(("https", host, path, urlencode(query), ""))


_JUNK = re.compile(
    r"(nsfw|not[- ]for[- ]all[- ]audiences|porn|hentai|undress|nudify|face[- ]?swap|deepnude|uncensored|eros\b|"
    r"free ?(ai |llm ?)?api|crack(ed)?\b|keygen|airdrop|casino|betting|\$\d+k\b|unlimited (free|credits)|onlyfans|"
    r"(community|extended community) fork|billion tokens per month)", re.I)


def looks_junk(text: str) -> bool:
    """Cheap screen for adult content and star-farmed spam in project listings."""
    return bool(_JUNK.search(text or ""))


def domain_of(url: str) -> str:
    try:
        host = urlsplit(url).netloc.lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def parse_date(value: Any) -> datetime | None:
    """Best-effort parse of feed dates, ISO strings, epoch seconds or struct_time."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=core.UTC)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, core.UTC)
    if isinstance(value, time.struct_time):
        return datetime(*value[:6], tzinfo=core.UTC)
    text = str(value).strip()
    dt = parse_iso(text)
    if dt:
        return dt
    try:
        dt = parsedate_to_datetime(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=core.UTC)
    except (TypeError, ValueError):
        pass
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, tzinfo=core.UTC)
    return None


# ------------------------------------------------------------------- watchlists

class Watchlists:
    """orgs.yaml, people.yaml, keywords.yaml and feeds.yaml, reloaded on every run."""

    def __init__(self) -> None:
        w = core.WATCHLISTS
        self.orgs: list[dict] = (core.load_yaml(w / "orgs.yaml", {}) or {}).get("orgs", [])
        self.orgs_file: dict = core.load_yaml(w / "orgs.yaml", {}) or {}
        self.people: list[dict] = (core.load_yaml(w / "people.yaml", {}) or {}).get("people", [])
        kw = core.load_yaml(w / "keywords.yaml", {}) or {}
        self.topics: dict[str, list[str]] = kw.get("topics", {}) or {}
        self.search_terms: list[str] = kw.get("search", []) or []
        self.weak: set[str] = {t.lower() for t in (kw.get("weak", []) or [])}
        self.feeds: dict = core.load_yaml(w / "feeds.yaml", {}) or {}

        self._org_terms: dict[str, str] = {}
        self._strong_org_terms: set[str] = set()
        for org in self.orgs:
            self._org_terms[org["name"].lower()] = org["name"]
            self._strong_org_terms.add(org["name"].lower())
            for alias in org.get("aliases", []) or []:
                self._org_terms.setdefault(alias.lower(), org["name"])
        self._people_terms = {p["name"].lower(): p["name"] for p in self.people}
        self._topic_terms: dict[str, str] = {}
        for topic, terms in self.topics.items():
            for term in terms or []:
                self._topic_terms.setdefault(str(term).lower(), topic)
        self._org_re = self._compile(self._org_terms)
        self._people_re = self._compile(self._people_terms)
        self._topic_re = self._compile(self._topic_terms)
        self.primary_domains: dict[str, str] = {}
        for org in self.orgs:
            for d in org.get("domains", []) or []:
                self.primary_domains[d.lower()] = org["name"]

    @staticmethod
    def _compile(terms: dict[str, str]):
        if not terms:
            return None
        alts = sorted((re.escape(t) for t in terms), key=len, reverse=True)
        return re.compile(r"(?<![A-Za-z0-9])(" + "|".join(alts) + r")(?![A-Za-z0-9])", re.I)

    def match(self, text: str) -> dict:
        """Return {'entities': [...], 'topics': [...], 'strength': int} for a text."""
        text = text or ""
        entities: list[str] = []
        topics: list[str] = []
        strong = 0
        weak = 0
        seen_terms: set[str] = set()
        if self._org_re:
            for m in self._org_re.finditer(text):
                term = m.group(1).lower()
                name = self._org_terms[term]
                if name not in entities:
                    entities.append(name)
                if term not in seen_terms:
                    seen_terms.add(term)
                    if term in self.weak or (term not in self._strong_org_terms and len(term) < 5):
                        weak += 1
                    else:
                        strong += 1
        if self._people_re:
            for m in self._people_re.finditer(text):
                name = self._people_terms[m.group(1).lower()]
                if name not in entities:
                    entities.append(name)
                    strong += 1
        if self._topic_re:
            for m in self._topic_re.finditer(text):
                term = m.group(1).lower()
                topic = self._topic_terms[term]
                if term in seen_terms:
                    continue
                seen_terms.add(term)
                if term in self.weak:
                    weak += 1
                else:
                    strong += 1
                if topic not in topics:
                    topics.append(topic)
        # Weak (ambiguous) terms only count once something unambiguous is present
        # or at least two of them agree.
        strength = strong * 2 + (weak if (strong or weak >= 2) else 0)
        if strength == 0:
            topics, entities = [], [e for e in entities if e.lower() in self._people_terms]
        return {"entities": entities[:8], "topics": topics[:5], "strength": strength}

    def is_relevant(self, text: str, min_strength: int = 2) -> bool:
        return self.match(text)["strength"] >= min_strength

    def tier_for(self, url: str, default: str) -> str:
        host = domain_of(url)
        for d in self.primary_domains:
            if host == d or host.endswith("." + d):
                return "primary"
        return default

    def org_for_domain(self, url: str) -> str | None:
        host = domain_of(url)
        for d, name in self.primary_domains.items():
            if host == d or host.endswith("." + d):
                return name
        return None


# ------------------------------------------------------------------------- HTTP

class FetchError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class RobotsDisallowed(FetchError):
    pass


_robots_cache: dict[str, robotparser.RobotFileParser | None] = {}
_host_last: dict[str, float] = {}
_host_lock = threading.Lock()
_session: requests.Session | None = None


def session() -> requests.Session:
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update({"User-Agent": user_agent(), "Accept-Language": "en"})
    return _session


def _throttle(host: str, min_interval: float) -> None:
    with _host_lock:
        wait = _host_last.get(host, 0) + min_interval - time.monotonic()
        _host_last[host] = max(time.monotonic(), _host_last.get(host, 0) + min_interval) if wait > 0 else time.monotonic()
    if wait > 0:
        time.sleep(wait)


def robots_allows(url: str, timeout: float = 10) -> bool:
    """Check robots.txt for our bot name. Unreachable robots.txt counts as allowed."""
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    if origin not in _robots_cache:
        rp: robotparser.RobotFileParser | None = robotparser.RobotFileParser()
        try:
            _throttle(parts.netloc, 0.5)
            r = session().get(origin + "/robots.txt", timeout=timeout)
            if r.status_code == 200 and "html" not in r.headers.get("content-type", "").lower():
                rp.parse(r.text.splitlines())
            elif r.status_code in (401, 403):
                # Per RFC 9309 an inaccessible robots.txt means "do not crawl"; many
                # CDNs return 403 to every bot though, so we only treat it as a block
                # for pages, which will then fail on their own request anyway.
                rp = None
            else:
                rp = None
        except requests.RequestException:
            rp = None
        _robots_cache[origin] = rp
    rp = _robots_cache[origin]
    if rp is None:
        return True
    try:
        return rp.can_fetch(BOT_NAME, url)
    except Exception:
        return True


@dataclass
class Fetched:
    url: str
    status: int
    content: bytes
    headers: dict
    from_cache: bool = False

    @property
    def text(self) -> str:
        enc = "utf-8"
        m = re.search(r"charset=([\w-]+)", self.headers.get("content-type", ""), re.I)
        if m:
            enc = m.group(1)
        try:
            return self.content.decode(enc, errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.content.decode("utf-8", errors="replace"))


def fetch(
    url: str,
    *,
    params: dict | None = None,
    headers: dict | None = None,
    cache_ns: str = "misc",
    window_id: str = "adhoc",
    api: bool = False,
    min_interval: float = 1.0,
    timeout: float = 25,
    retries: int = 2,
    max_bytes: int = 8_000_000,
    use_cache: bool = True,
    ok_statuses: tuple[int, ...] = (200,),
) -> Fetched:
    """Polite GET with robots.txt, per-host rate limiting, retries and a window cache.

    `api=True` marks a documented programmatic endpoint (JSON/Atom APIs); those
    skip the robots.txt check, which governs page crawling. Everything else
    (feeds, sitemaps, articles) is checked.
    Cache key includes the window id, so a response is reused only inside one
    edition window.
    """
    full = requests.Request("GET", url, params=params).prepare().url or url
    key = hashlib.sha1(full.encode()).hexdigest()
    cdir = core.CACHE / window_id / cache_ns
    cfile, mfile = cdir / f"{key}.bin", cdir / f"{key}.json"
    if use_cache and cfile.exists() and mfile.exists():
        meta = core.read_json(mfile, {})
        return Fetched(full, meta.get("status", 200), cfile.read_bytes(), meta.get("headers", {}), True)

    if not api and not robots_allows(full):
        raise RobotsDisallowed(f"robots.txt disallows {full}")

    host = urlsplit(full).netloc
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        _throttle(host, min_interval)
        try:
            r = session().get(full, headers=headers or {}, timeout=timeout, stream=True)
            body = b""
            for chunk in r.iter_content(65536):
                body += chunk
                if len(body) > max_bytes:
                    break
            r.close()
        except requests.RequestException as e:
            last_err = FetchError(f"{type(e).__name__}: {e}")
            time.sleep(1.5 * (attempt + 1))
            continue
        if r.status_code in ok_statuses:
            hdrs = {"content-type": r.headers.get("content-type", "")}
            if use_cache:
                cdir.mkdir(parents=True, exist_ok=True)
                cfile.write_bytes(body)
                core.write_json(mfile, {"url": full, "status": r.status_code, "headers": hdrs, "fetched_at": to_iso(core.now_utc())})
            return Fetched(full, r.status_code, body, hdrs)
        last_err = FetchError(f"HTTP {r.status_code} for {full}", r.status_code)
        if r.status_code in (429, 500, 502, 503, 504) and attempt < retries:
            delay = 2.0 * (attempt + 1)
            ra = r.headers.get("retry-after", "")
            if ra.isdigit():
                delay = min(float(ra), 30.0)
            time.sleep(delay)
            continue
        break
    raise last_err or FetchError(f"failed to fetch {full}")


# ---------------------------------------------------------------- collector ctx

@dataclass
class Ctx:
    name: str
    edition: Edition
    window_start: datetime
    window_end: datetime
    watch: Watchlists
    limit: int = MAX_ITEMS_PER_COLLECTOR
    notes: list[str] = field(default_factory=list)

    def in_window(self, dt: datetime | None, slack_hours: float = 0) -> bool:
        if dt is None:
            return False
        return self.window_start - timedelta(hours=slack_hours) <= dt <= self.window_end + timedelta(minutes=30)

    def get(self, url: str, **kw) -> Fetched:
        kw.setdefault("cache_ns", self.name)
        kw.setdefault("window_id", self.edition.id)
        return fetch(url, **kw)

    def note(self, msg: str) -> None:
        log(msg, stage=self.name)
        self.notes.append(msg)

    def item(
        self,
        *,
        id: str,
        url: str,
        title: str,
        summary: str = "",
        author: str = "",
        published_at: Any = None,
        entities: list[str] | None = None,
        topics: list[str] | None = None,
        raw: dict | None = None,
        tier: str | None = None,
        publisher: str | None = None,
    ) -> dict:
        """Build one normalised item (the shape every collector writes)."""
        title = clip(strip_html(title), TITLE_LIMIT)
        summary = clip(strip_html(summary), SUMMARY_LIMIT)
        dt = parse_date(published_at)
        match = self.watch.match(f"{title}. {summary}")
        ents = list(dict.fromkeys((entities or []) + match["entities"]))[:10]
        tops = list(dict.fromkeys((topics or []) + match["topics"]))[:6]
        raw = dict(raw or {})
        raw.setdefault("relevance", match["strength"])
        if tier:
            raw["tier"] = tier
        if publisher:
            raw["publisher"] = publisher
        return {
            "source": self.name,
            "id": str(id),
            "url": canonical_url(url),
            "author": clip(strip_html(author), 120),
            "published_at": to_iso(dt) if dt else "",
            "title": title,
            "summary": summary,
            "entities": ents,
            "topics": tops,
            "raw": raw,
        }


def run_collector(name: str, collect: Callable[[Ctx], list[dict]], *, default_tier: str = "press") -> None:
    """CLI entry point shared by every collector. Never exits non-zero."""
    parser = argparse.ArgumentParser(description=f"Collector: {name}")
    parser.add_argument("--edition", default=os.environ.get("TCW_EDITION", "auto"))
    parser.add_argument("--window-hours", type=float, default=None, help="override the look-back window")
    parser.add_argument("--limit", type=int, default=MAX_ITEMS_PER_COLLECTOR)
    parser.add_argument("--print", action="store_true", dest="show", help="print a sample of collected items")
    args = parser.parse_args()
    core.load_env()

    started = time.monotonic()
    status: dict[str, Any] = {"collector": name, "ok": False, "count": 0, "error": "", "notes": []}
    try:
        edition = core.resolve_edition(args.edition)
        start, end = edition.start(), edition.end()
        if args.window_hours:
            start = end - timedelta(hours=args.window_hours)
        ctx = Ctx(name=name, edition=edition, window_start=start, window_end=end, watch=Watchlists(), limit=args.limit)
        items = collect(ctx) or []
        seen: set[str] = set()
        unique = []
        for it in items:
            if not it.get("url") or not it.get("title"):
                continue
            it["raw"].setdefault("tier", ctx.watch.tier_for(it["url"], default_tier))
            key = it["id"]
            if key in seen:
                continue
            seen.add(key)
            unique.append(it)
        unique = unique[: args.limit]
        out = edition.raw_dir / f"{name}.jsonl"
        core.write_jsonl(out, unique)
        status.update(ok=True, count=len(unique), notes=ctx.notes)
        log(f"wrote {len(unique)} items to {out.relative_to(core.ROOT) if out.is_relative_to(core.ROOT) else out}", stage=name)
        if args.show:
            for it in unique[:8]:
                print(f"  - [{it['published_at'][:16]}] {it['title'][:90]}  <{it['url'][:80]}>")
    except Exception as e:  # a dead collector must not block the edition
        status["error"] = f"{type(e).__name__}: {e}"[:400]
        log(f"FAILED: {status['error']}", stage=name)
        if os.environ.get("TCW_DEBUG"):
            traceback.print_exc()
    status["seconds"] = round(time.monotonic() - started, 1)
    try:
        edition = core.resolve_edition(args.edition)
        core.write_json(edition.raw_dir / "_status" / f"{name}.json", status)
    except Exception:
        pass
    sys.exit(0)


# ------------------------------------------------------------------ feed helper

def read_feed(ctx: Ctx, url: str, **kw):
    """Fetch and parse an RSS/Atom feed; returns feedparser entries."""
    import feedparser

    res = ctx.get(url, **kw)
    parsed = feedparser.parse(res.content)
    return parsed.entries


def entry_date(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        val = entry.get(key)
        if val:
            return parse_date(val)
    for key in ("published", "updated", "created", "date"):
        val = entry.get(key)
        if val:
            dt = parse_date(val)
            if dt:
                return dt
    return None


def entry_summary(entry) -> str:
    text = entry.get("summary") or entry.get("description") or ""
    if not text and entry.get("content"):
        try:
            text = entry["content"][0].get("value", "")
        except (IndexError, AttributeError, KeyError):
            text = ""
    return strip_html(text)
