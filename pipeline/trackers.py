"""Tracker data: model releases, money and compute, from Epoch AI's public datasets (CC BY 4.0).

Writes data/trackers/{models,funding,datacenters}.json for the /trackers/ page. Model releases are cross-linked to
this site's own items that name the model. Run before each edition commit; never fails a run: on any error the
previous files stay as they are.
"""
from __future__ import annotations

import csv
import io
import re
import sys
import zipfile
from datetime import date, timedelta

from . import core
from .core import log

from collectors.common import FetchError, fetch  # noqa: E402

OUT = core.DATA / "trackers"
EPOCH = "https://epoch.ai/data"
MODELS_CSV = f"{EPOCH}/notable_ai_models.csv"
COMPANIES_ZIP = f"{EPOCH}/ai_companies.zip"
DATACENTERS_ZIP = f"{EPOCH}/data_centers/data_centers.zip"
CREDIT = "Epoch AI (CC BY 4.0)"
MODEL_MONTHS = 12
FUNDING_MONTHS = 24


def stage(msg: str) -> None:
    log(msg, stage="trackers")


def num(v: str | None) -> float | None:
    try:
        return float(str(v).replace(",", "")) if v not in (None, "") else None
    except ValueError:
        return None


def get_csv(url: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(fetch(url, use_cache=False, cache_ns="trackers", max_bytes=20_000_000).text)))


def get_zip(url: str) -> dict[str, list[dict]]:
    raw = fetch(url, use_cache=False, cache_ns="trackers", max_bytes=20_000_000).content
    out = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for name in z.namelist():
            if name.endswith(".csv"):
                out[name.rsplit("/", 1)[-1]] = list(csv.DictReader(io.StringIO(z.read(name).decode("utf-8", "replace"))))
    return out


def untag(v: str) -> str:
    """Epoch marks owners and users with confidence tags ("Meta #confident"): keep the names."""
    return ", ".join(p.split("#")[0].strip() for p in (v or "").split(",") if p.split("#")[0].strip())


def site_items() -> list[dict]:
    out = []
    for eid in core.list_edition_ids():
        if eid.endswith("-weekly"):
            continue
        for it in core.read_jsonl(core.EDITIONS / eid / "items.jsonl"):
            if it.get("type") not in ("project", "paper"):
                out.append({"id": it.get("id"), "edition": eid, "title": it.get("title") or ""})
    return out


def coverage(name: str, items: list[dict]) -> list[dict]:
    """Our items whose headline names the model (whole words, case-insensitive). Short names are too ambiguous."""
    if len(name) < 5:
        return []
    pat = re.compile(r"(?<![\w.-])" + re.escape(name) + r"(?![\w.-])", re.I)
    return [i for i in items if pat.search(i["title"])][:5]


def models(today: date) -> dict:
    since = (today - timedelta(days=MODEL_MONTHS * 31)).isoformat()
    items = site_items()
    rows = []
    for r in get_csv(MODELS_CSV):
        d = (r.get("Publication date") or "")[:10]
        if not d or d < since or d > today.isoformat():
            continue
        name = (r.get("Model") or "").strip()
        rows.append({
            "date": d, "model": name, "org": (r.get("Organization") or "").replace(",", ", "),
            "access": r.get("Model accessibility") or "", "compute_flop": num(r.get("Training compute (FLOP)")),
            "frontier": bool((r.get("Frontier model") or "").strip()), "link": (r.get("Link") or "").split(",")[0].strip(),
            "coverage": coverage(name, items),
        })
    rows.sort(key=lambda x: (x["date"], x["model"]), reverse=True)
    return {"source": CREDIT, "url": "https://epoch.ai/data/ai-models", "models": rows}


def funding(today: date) -> dict:
    tables = get_zip(COMPANIES_ZIP)
    since = (today - timedelta(days=FUNDING_MONTHS * 31)).isoformat()
    rounds = []
    for r in tables.get("ai_companies_funding_rounds.csv", []):
        d = (r.get("Close date") or r.get("Report date") or "")[:10]
        if not d or d < since or r.get("Status") == "Cancelled" or (r.get("Exclude from graph view") or "").strip():
            continue
        rounds.append({"date": d, "company": r.get("Company") or "", "status": r.get("Status") or "",
                       "equity": num(r.get("Funding (equity)")), "debt": num(r.get("Funding (debt)")),
                       "valuation": num(r.get("Valuation (post-money)")), "type": r.get("Type") or "",
                       "confidence": r.get("Confidence") or "", "source": r.get("Source 1") or ""})
    rounds.sort(key=lambda x: x["date"], reverse=True)
    # latest annualised revenue per company
    revenue: dict[str, dict] = {}
    for r in tables.get("ai_companies_revenue_reports.csv", []):
        v, d = num(r.get("Annualized revenue (USD)")), (r.get("Date") or "")[:10]
        if v is None or not d or (r.get("Scope") or "Full company") != "Full company":
            continue
        c = r.get("Company") or ""
        if c not in revenue or d > revenue[c]["date"]:
            revenue[c] = {"company": c, "date": d, "revenue": v, "source": r.get("Source 1") or ""}
    rev = sorted(revenue.values(), key=lambda x: -x["revenue"])[:12]
    return {"source": CREDIT, "url": "https://epoch.ai/data/ai-companies", "rounds": rounds, "revenue": rev}


def datacenters() -> dict:
    rows = []
    for r in get_zip(DATACENTERS_ZIP).get("data_centers.csv", []):
        h = num(r.get("Current H100 equivalents"))
        if not h:
            continue
        rows.append({"name": r.get("Name") or "", "owner": untag(r.get("Owner") or ""), "users": untag(r.get("Users") or ""),
                     "country": r.get("Country") or "", "h100e": round(h), "power_mw": num(r.get("Current power (MW)")),
                     "capex_busd": num(r.get("Current total capital cost (2025 USD billions)"))})
    rows.sort(key=lambda x: -x["h100e"])
    return {"source": CREDIT, "url": "https://epoch.ai/data/ai-data-centers", "count": len(rows), "datacenters": rows[:15]}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    today = core.now_utc().date()
    for name, build in (("models", lambda: models(today)), ("funding", lambda: funding(today)),
                        ("datacenters", datacenters)):
        try:
            data = build()
        except (FetchError, zipfile.BadZipFile, csv.Error, KeyError, ValueError) as e:
            stage(f"{name}: kept the previous file ({e})")
            continue
        data["updated"] = today.isoformat()
        core.write_json(OUT / f"{name}.json", data)
        n = len(data.get("models") or data.get("rounds") or data.get("datacenters") or [])
        stage(f"{name}: {n} rows")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # never fail an edition over tracker data
        stage(f"skipped: {exc}")
    sys.exit(0)
