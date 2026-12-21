"""Stage 8: write the feeds into the site.

    feed.xml     RSS 2.0, one entry per edition
    atom.xml     Atom 1.0
    feed.json    JSON Feed 1.1
    podcast.xml  podcast RSS with iTunes tags (marked itunes:block so directories do not list it)

Files go to site/public and, when the site has already been built, to the build
output as well, so the order of the site and feeds stages does not matter.
"""
from __future__ import annotations

import html
import json
import re
import sys
from email.utils import format_datetime
from urllib.parse import quote_plus
from xml.sax.saxutils import escape, quoteattr

from . import core
from .core import log

ITUNES = "http://www.itunes.com/dtds/podcast-1.0.dtd"
ATOM = "http://www.w3.org/2005/Atom"
CONTENT = "http://purl.org/rss/1.0/modules/content/"


def cdata(text: str) -> str:
    return "<![CDATA[" + text.replace("]]>", "]]]]><![CDATA[>") + "]]>"


def load_editions(limit: int) -> list[dict]:
    out = []
    for eid in reversed(core.list_edition_ids()):
        d = core.EDITIONS / eid
        meta = core.read_json(d / "edition.json", {}) or {}
        when = core.parse_iso(meta.get("published_at"))
        if not when:
            continue
        meta["_when"] = when
        meta["_items"] = {it["id"]: it for it in core.read_jsonl(d / "items.jsonl")}
        out.append(meta)
    out.sort(key=lambda m: m["_when"], reverse=True)
    return out[:limit]


def edition_html(meta: dict) -> str:
    e = html.escape
    parts = []
    if meta.get("mode") == "digest":
        parts.append("<p><em>Automated headline digest. This edition was assembled without AI drafting or "
                     "verification.</em></p>")
    if meta.get("sixty_second_read"):
        parts.append("<h2>The 60-second read</h2><ul>" + "".join(f"<li>{e(b)}</li>" for b in meta["sixty_second_read"])
                     + "</ul>")
    for sec in meta.get("sections", []):
        rows = []
        for iid in sec["item_ids"]:
            it = meta["_items"].get(iid)
            if not it:
                continue
            links = ", ".join(f'<a href="{e(repo_search(s["url"]) if it.get("type") == "project" else s["url"], quote=True)}">{e(s.get("publisher") or "source")}</a>'
                              for s in it.get("sources") or [] if str(s.get("url", "")).startswith("http"))
            why = f" <em>Why it matters:</em> {e(it['why_it_matters'])}" if it.get("why_it_matters") else ""
            rows.append(f"<h3>{e(it['title'])}</h3><p>{e(it.get('summary', ''))}{why}</p>"
                        f"<p>Confidence: {e(it.get('confidence', 'reported'))}. Sources: {links}</p>")
        if rows:
            parts.append(f"<h2>{e(sec['title'])}</h2>" + "".join(rows))
    return "".join(parts)


def summary_text(meta: dict) -> str:
    bullets = meta.get("sixty_second_read") or []
    return " ".join(bullets)[:600] if bullets else (meta.get("headline") or meta.get("title", ""))


def duration_hms(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def repo_search(url: str) -> str:
    """Owner's choice: trending repositories link to a Google search for "owner/repo", not to GitHub itself."""
    m = re.match(r"https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)", url or "", re.I)
    if not m:
        return url
    return "https://www.google.com/search?q=" + quote_plus(f"{m.group(1)}/{m.group(2).removesuffix('.git')} GitHub")


def audio_url(root: str, value: str) -> str:
    return value if value.startswith("http") else f"{root}/{value.lstrip('/')}"


def build(limit: int) -> dict[str, str]:
    site = core.site_config()
    root = site["root"]
    name, desc, lang = site["name"], site.get("description", ""), site.get("language", "en")
    editions = load_editions(limit)
    # With no editions yet, use a fixed date so the files do not change on every build.
    updated = editions[0]["_when"] if editions else core.parse_iso("2026-01-01T00:00:00Z")
    link = lambda m: f"{root}/editions/{m['id']}/"  # noqa: E731
    title = lambda m: f"{m.get('label', 'Edition')}, {m['title'].split(' · ')[-1]}: {m.get('headline', '')}".rstrip(": ")  # noqa: E731

    # --- RSS 2.0
    rss = [f'<?xml version="1.0" encoding="UTF-8"?>',
           f'<rss version="2.0" xmlns:atom="{ATOM}" xmlns:content="{CONTENT}">', "<channel>",
           f"<title>{escape(name)}</title>", f"<link>{root}/</link>", f"<description>{escape(desc)}</description>",
           f"<language>{escape(lang)}</language>", f"<lastBuildDate>{format_datetime(updated)}</lastBuildDate>",
           f'<atom:link href="{root}/feed.xml" rel="self" type="application/rss+xml"/>']
    for m in editions:
        rss += ["<item>", f"<title>{escape(title(m))}</title>", f"<link>{link(m)}</link>",
                f'<guid isPermaLink="true">{link(m)}</guid>', f"<pubDate>{format_datetime(m['_when'])}</pubDate>",
                f"<description>{escape(summary_text(m))}</description>",
                f"<content:encoded>{cdata(edition_html(m))}</content:encoded>", "</item>"]
    rss += ["</channel>", "</rss>"]

    # --- Atom
    atom = ['<?xml version="1.0" encoding="UTF-8"?>', f'<feed xmlns="{ATOM}" xml:lang={quoteattr(lang)}>',
            f"<title>{escape(name)}</title>", f"<subtitle>{escape(site.get('tagline', ''))}</subtitle>",
            f'<link href="{root}/atom.xml" rel="self" type="application/atom+xml"/>',
            f'<link href="{root}/" rel="alternate" type="text/html"/>', f"<id>{root}/</id>",
            f"<updated>{core.to_iso(updated)}</updated>", f"<author><name>{escape(name)}</name></author>"]
    for m in editions:
        atom += ["<entry>", f"<title>{escape(title(m))}</title>", f'<link href="{link(m)}" rel="alternate" type="text/html"/>',
                 f"<id>{link(m)}</id>", f"<published>{core.to_iso(m['_when'])}</published>",
                 f"<updated>{core.to_iso(m['_when'])}</updated>", f"<summary>{escape(summary_text(m))}</summary>",
                 f'<content type="html">{escape(edition_html(m))}</content>', "</entry>"]
    atom.append("</feed>")

    # --- JSON Feed
    jf = {"version": "https://jsonfeed.org/version/1.1", "title": name, "home_page_url": f"{root}/",
          "feed_url": f"{root}/feed.json", "description": desc, "language": lang, "items": []}
    for m in editions:
        entry = {"id": link(m), "url": link(m), "title": title(m), "summary": summary_text(m),
                 "content_html": edition_html(m), "date_published": core.to_iso(m["_when"]),
                 "tags": sorted({t for it in m["_items"].values() for t in it.get("topics") or []})}
        pod = m.get("podcast") or {}
        if pod.get("status") == "ready" and pod.get("audio_url") and not pod.get("placeholder"):
            entry["attachments"] = [{"url": audio_url(root, pod["audio_url"]), "mime_type": "audio/mpeg",
                                     "size_in_bytes": int(pod.get("bytes") or 0),
                                     "duration_in_seconds": int(pod.get("duration_seconds") or 0)}]
        jf["items"].append(entry)

    # --- Podcast RSS
    pcfg = core.load_yaml(core.ROOT / "podcast" / "config.yaml", {}) or {}
    show = pcfg.get("show", {}) or {}
    ptitle, pdesc = show.get("title", name), " ".join(str(show.get("description", desc)).split())
    cover = f"{root}/{show.get('cover', 'podcast-cover.png')}"
    explicit = "true" if show.get("explicit") else "false"
    pod = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<rss version="2.0" xmlns:itunes="{ITUNES}" xmlns:atom="{ATOM}" xmlns:content="{CONTENT}">', "<channel>",
           f"<title>{escape(ptitle)}</title>", f"<link>{root}/podcast/</link>",
           f"<description>{escape(pdesc)}</description>", f"<language>{escape(lang)}</language>",
           f"<lastBuildDate>{format_datetime(updated)}</lastBuildDate>",
           f'<atom:link href="{root}/podcast.xml" rel="self" type="application/rss+xml"/>',
           f"<itunes:author>{escape(show.get('author', name))}</itunes:author>",
           f"<itunes:summary>{escape(pdesc)}</itunes:summary>", "<itunes:type>episodic</itunes:type>",
           f"<itunes:explicit>{explicit}</itunes:explicit>", "<itunes:block>yes</itunes:block>",
           f"<itunes:image href={quoteattr(cover)}/>",
           f"<image><url>{escape(cover)}</url><title>{escape(ptitle)}</title><link>{root}/podcast/</link></image>",
           f"<itunes:category text={quoteattr(show.get('category', 'Technology'))}/>"]
    episodes = 0
    for m in editions:
        p = m.get("podcast") or {}
        if p.get("status") != "ready" or not p.get("audio_url") or p.get("placeholder"):
            continue
        episodes += 1
        url = audio_url(root, p["audio_url"])
        notes = f'<p>{html.escape(p.get("description") or summary_text(m))}</p>' \
                f'<p>Sources and the full edition: <a href="{link(m)}">{link(m)}</a></p>' \
                "<p>This episode was scripted and voiced by AI.</p>"
        pod += ["<item>", f"<title>{escape(p.get('title') or title(m))}</title>", f"<link>{link(m)}</link>",
                f'<guid isPermaLink="false">{escape(m["id"])}-audio</guid>',
                f"<pubDate>{format_datetime(m['_when'])}</pubDate>",
                f"<description>{cdata(notes)}</description>",
                f'<enclosure url={quoteattr(url)} length="{int(p.get("bytes") or 0)}" type="audio/mpeg"/>',
                f"<itunes:duration>{duration_hms(float(p.get('duration_seconds') or 0))}</itunes:duration>",
                f"<itunes:explicit>{explicit}</itunes:explicit>", "<itunes:episodeType>full</itunes:episodeType>",
                "</item>"]
    pod += ["</channel>", "</rss>"]

    return {"feed.xml": "\n".join(rss) + "\n", "atom.xml": "\n".join(atom) + "\n",
            "feed.json": json.dumps(jf, ensure_ascii=False, indent=1) + "\n", "podcast.xml": "\n".join(pod) + "\n",
            "_counts": json.dumps({"editions": len(editions), "episodes": episodes})}


def main(argv: list[str] | None = None) -> int:
    core.load_env()
    limit = int(((core.pipeline_config().get("retention") or {}).get("feed_items")) or 40)
    files = build(limit)
    counts = json.loads(files.pop("_counts"))
    targets = [core.SITE_PUBLIC] + ([core.SITE_DIST] if core.SITE_DIST.exists() else [])
    for target in targets:
        target.mkdir(parents=True, exist_ok=True)
        for fname, body in files.items():
            (target / fname).write_text(body, encoding="utf-8")
    log(f"wrote {', '.join(files)} ({counts['editions']} editions, {counts['episodes']} episodes) to "
        f"{len(targets)} location(s)", stage="feeds")
    core.job_summary(f"### Feeds\n\n{counts['editions']} editions, {counts['episodes']} podcast episodes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
