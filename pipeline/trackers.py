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


# ------------------------------------------------------------------ map: locations and nearby infrastructure

NOMINATIM = "https://nominatim.openstreetmap.org/search"
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"]
INFRA_RADIUS_M = 30_000
INFRA_MAX_AGE_DAYS = 30
TOP = 15
UA = {"User-Agent": "TheContextWindow/1.0 (static AI news site; data centre map)"}


COUNTRY_CODES = {"united states": "us", "usa": "us", "malaysia": "my", "united arab emirates": "ae", "china": "cn",
                 "united kingdom": "gb", "portugal": "pt", "india": "in", "saudi arabia": "sa", "norway": "no",
                 "japan": "jp", "south korea": "kr", "canada": "ca", "france": "fr", "germany": "de", "spain": "es",
                 "finland": "fi", "sweden": "se", "singapore": "sg", "australia": "au", "brazil": "br", "taiwan": "tw"}


US_STATES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
             "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
             "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
             "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
             "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
             "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
             "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
             "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
             "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
             "WI": "Wisconsin", "WY": "Wyoming"}


def expected_state(address: str) -> str:
    """The US state an address names ("... TN 38109" or "... Arizona 85212"), or ''."""
    import re as _re
    for m in _re.finditer(r"\b([A-Z]{2})\b\s*\d{5}|,\s*([A-Z]{2})\b\s*(?:,|$)", address):
        code = m.group(1) or m.group(2)
        if code in US_STATES:
            return US_STATES[code]
    for name in US_STATES.values():
        if name.lower() in address.lower():
            return name
    return ""


def geocode(address: str, country: str) -> dict | None:
    """Nominatim (OpenStreetMap), one request a second, limited to the site's country. Tries the full address,
    then without its first part (usually the street), then the town/state part, then the postal code. A US result
    in a different state from the one the address names is rejected."""
    import re as _re
    cc = COUNTRY_CODES.get((country or "").strip().lower(), "")
    parts = [p.strip() for p in address.split(",") if p.strip()]
    tries: list[dict] = [{"q": address}]
    if len(parts) > 1:
        tries.append({"q": ", ".join(parts[1:])})
    if len(parts) > 3:
        tries.append({"q": ", ".join(parts[-2:])})
    zips = _re.findall(r"\b\d{5}\b", address) if cc == "us" else _re.findall(r"\b\d{5,6}\b", address)
    if zips:
        tries.append({"postalcode": zips[-1]})
    want = expected_state(address) if cc == "us" else ""
    for i, t in enumerate(tries):
        params = {**t, "format": "json", "limit": 1, "addressdetails": 1}
        if cc:
            params["countrycodes"] = cc
        try:
            hits = fetch(NOMINATIM, params=params, headers=UA, api=True, use_cache=False, cache_ns="geocode",
                         min_interval=1.2).json()
        except (FetchError, ValueError):
            continue
        if not hits:
            continue
        a = hits[0].get("address") or {}
        state = a.get("state") or a.get("province") or a.get("region") or ""
        if want and state != want:
            continue
        return {"lat": round(float(hits[0]["lat"]), 5), "lon": round(float(hits[0]["lon"]), 5),
                "state": state, "precise": i == 0}
    return None


def overpass(query: str) -> list[dict]:
    for url in OVERPASS:
        try:
            r = fetch(url, params={"data": query}, headers=UA, api=True, use_cache=False, cache_ns="overpass",
                      min_interval=2.0, timeout=90, retries=0)
            return r.json().get("elements") or []
        except (FetchError, ValueError):
            continue
    raise FetchError("no Overpass server answered")


def mw(v: str | None) -> float | None:
    """'1,200 MW' or '35 MW' or '0.5 GW' -> megawatts."""
    import re as _re
    m = _re.match(r"\s*([\d.,]+)\s*(k|M|G)?W", v or "", _re.I)
    if not m:
        return None
    x = float(m.group(1).replace(",", ""))
    return round(x * {"k": 0.001, "m": 1, "g": 1000}.get((m.group(2) or "M").lower(), 1), 1)


def infrastructure(lat: float, lon: float) -> dict:
    """Power plants and water works within INFRA_RADIUS_M (OpenStreetMap). Nearby, not confirmed suppliers."""
    q = (f'[out:json][timeout:60];(nwr(around:{INFRA_RADIUS_M},{lat},{lon})["power"="plant"];'
         f'nwr(around:{INFRA_RADIUS_M},{lat},{lon})["man_made"~"^(water_works|wastewater_plant)$"];);out center tags;')
    power, water = [], []
    for e in overpass(q):
        t = e.get("tags") or {}
        la, lo = e.get("lat") or (e.get("center") or {}).get("lat"), e.get("lon") or (e.get("center") or {}).get("lon")
        if la is None or lo is None:
            continue
        base = {"lat": round(la, 5), "lon": round(lo, 5), "name": t.get("name") or t.get("operator") or ""}
        if t.get("power") == "plant":
            cap = mw(t.get("plant:output:electricity"))
            src = t.get("plant:source") or t.get("plant:method") or ""
            if (cap is not None and cap < 1) or (cap is None and not base["name"]):
                continue  # rooftop solar and unnamed small plants clutter the map
            power.append({**base, "source": src, "mw": cap, "operator": t.get("operator") or ""})
        else:
            water.append({**base, "kind": "wastewater" if t.get("man_made") == "wastewater_plant" else "water"})
    power.sort(key=lambda p: -(p["mw"] or 0))
    return {"power": power[:25], "water": water[:15]}


def datacenters(today: date) -> dict:
    tables = get_zip(DATACENTERS_ZIP)
    water_use: dict[str, float] = {}
    for r in sorted(tables.get("data_center_timelines.csv", []), key=lambda r: r.get("Date") or ""):
        if num(r.get("Water use (MGD)")) is not None:
            water_use[r.get("Data center") or ""] = num(r.get("Water use (MGD)"))
    rows = []
    for r in tables.get("data_centers.csv", []):
        h = num(r.get("Current H100 equivalents"))
        if not h:
            continue
        name = r.get("Name") or ""
        rows.append({"name": name, "owner": untag(r.get("Owner") or ""), "users": untag(r.get("Users") or ""),
                     "country": r.get("Country") or "", "address": (r.get("Address") or "").strip(),
                     "h100e": round(h), "power_mw": num(r.get("Current power (MW)")),
                     "capex_busd": num(r.get("Current total capital cost (2025 USD billions)")),
                     "chips": untag(r.get("Current chip types") or ""),
                     "energy": (r.get("Energy companies") or "").replace(",", ", "),
                     "water_mgd": water_use.get(name)})
    rows.sort(key=lambda x: -x["h100e"])

    # Locations: geocode each address once and keep it.
    gpath = OUT / "geocache.json"
    cache = core.read_json(gpath, {}) or {}
    overrides = core.load_yaml(core.ROOT / "data" / "watchlists" / "datacenter_locations.yaml", {}) or {}
    for r in rows:
        if r["name"] in overrides:
            r["address"] = overrides[r["name"]]
        key = f'{r["name"]}|{r["address"]}'
        if key not in cache and r["address"]:
            cache[key] = geocode(r["address"], r["country"]) or {}
        g = cache.get(key) or {}
        if g.get("lat") is not None:
            r.update(lat=g["lat"], lon=g["lon"], state=g.get("state", ""),
                     precise=g.get("precise", False) and r["name"] not in overrides)
    core.write_json(gpath, cache)

    # Nearby power plants and water works for the top sites, refreshed monthly.
    ipath = OUT / "infrastructure.json"
    infra = core.read_json(ipath, {}) or {}
    for r in rows[:TOP]:
        if r.get("lat") is None:
            continue
        old = infra.get(r["name"]) or {}
        fresh = (old.get("fetched") and (old.get("power") or old.get("water"))
                 and (today - date.fromisoformat(old["fetched"])).days < INFRA_MAX_AGE_DAYS)
        if not fresh:
            try:
                infra[r["name"]] = {**infrastructure(r["lat"], r["lon"]), "fetched": today.isoformat()}
            except FetchError as e:
                stage(f"infrastructure near {r['name']}: {e}")
    core.write_json(ipath, infra)

    top = []
    for r in rows[:TOP]:
        i = infra.get(r["name"]) or {}
        top.append({**r, "nearby_power": i.get("power", []), "nearby_water": i.get("water", [])})
    others = [{k: r.get(k) for k in ("name", "owner", "country", "state", "h100e", "power_mw", "lat", "lon")}
              for r in rows[TOP:] if r.get("lat") is not None]
    return {"source": CREDIT, "url": "https://epoch.ai/data/ai-data-centers", "count": len(rows),
            "datacenters": top, "others": others, "infra_radius_km": INFRA_RADIUS_M // 1000}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    today = core.now_utc().date()
    for name, build in (("models", lambda: models(today)), ("funding", lambda: funding(today)),
                        ("datacenters", lambda: datacenters(today))):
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
