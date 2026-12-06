"""Policy: Federal Register search plus EU, UK and US state policy feeds."""
from datetime import timedelta
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, FetchError, parse_date, run_collector
from collectors.press_rss import collect_feeds

NAME = "policy"
FR_API = "https://www.federalregister.gov/api/v1/documents.json"


def federal_register(ctx: Ctx) -> list[dict]:
    # The Federal Register publishes once per business day; look back two days
    # so a document published this morning is seen by both editions.
    since = (min(ctx.window_start, ctx.window_end - timedelta(hours=48))).date().isoformat()
    try:
        data = ctx.get(FR_API, params={
            "conditions[term]": '"artificial intelligence"',
            "conditions[publication_date][gte]": since,
            "order": "newest", "per_page": 40,
            "fields[]": ["title", "abstract", "html_url", "publication_date", "type", "agencies", "document_number"],
        }, api=True).json()
    except FetchError as e:
        ctx.note(f"Federal Register: {e}")
        return []
    items = []
    for d in data.get("results", []):
        title, abstract = d.get("title", ""), d.get("abstract") or ""
        # Full-text search matches passing mentions; require AI in the title or abstract.
        if not ctx.watch.is_relevant(f"{title}. {abstract}"):
            continue
        agencies = ", ".join(a.get("name", "") for a in d.get("agencies", []) if a.get("name"))
        items.append(ctx.item(
            id=f"fr:{d.get('document_number')}", url=d.get("html_url", ""), title=title,
            summary=f"{d.get('type', 'Document')} from {agencies}. {abstract}" if agencies else abstract,
            author=agencies or "Federal Register", published_at=parse_date(d.get("publication_date")),
            topics=["AI policy"], tier="primary", publisher="Federal Register",
            raw={"doc_type": d.get("type"), "document_number": d.get("document_number")},
        ))
    return items


def collect(ctx: Ctx) -> list[dict]:
    items = federal_register(ctx)
    feed_items = collect_feeds(ctx, ctx.watch.feeds.get("policy") or [], NAME)
    for it in feed_items:
        if "AI policy" not in it["topics"]:
            it["topics"] = (["AI policy"] + it["topics"])[:6]
    return items + feed_items


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="press")
