"""Data for the Road to AGI page: forecasts, a capability trend, and the site's own coverage.

Three datasets in data/agi/, refreshed by every edition run (never fatal to it):

* manifold.jsonl: one row per day. Manifold's "Will we get AGI before <year>?" markets (one
  creator's series, 2024-2048, all opened Dec 2023 - Feb 2024) form a cumulative forecast:
  P(AGI before Jan 1 of each year). From it: the implied median date and the 25th/75th
  percentile dates. Manifold is a play-money market, labelled as such. `--backfill` rebuilds
  the history from every trade (bets API), once.
* metr.json: METR's Time Horizon 1.1 results (CC BY 4.0): for each model, the length of task,
  in human working time, it completes with 50% reliability, and the trend's doubling time.
* mentions.json: per week, how many items the site published, and how many mention AGI,
  superintelligence, recursive self-improvement or an intelligence explosion.

Metaculus is linked, not collected: its terms forbid automated collection.
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import date, datetime, timedelta, timezone

from . import core
from .core import log

sys.path.insert(0, str(core.ROOT))
from collectors.common import FetchError, fetch  # noqa: E402

OUT = core.DATA / "agi"
MANIFOLD = "https://api.manifold.markets/v0"
METR_YAML = "https://metr.org/assets/benchmark_results_1_1.yaml"
TERMS = re.compile(r"\bAGI\b|artificial general intelligence|superintelligen|\bASI\b|recursive self-improv|"
                   r"intelligence explosion|\bsingularity\b|\bpost-AGI\b", re.I)


def stage(msg: str) -> None:
    log(msg, stage="agi")


# ------------------------------------------------------------------ Manifold

def series() -> dict[int, str]:
    cfg = core.pipeline_config().get("agi") or {}
    return {int(y): mid for y, mid in (cfg.get("manifold_markets") or {}).items()}


def year_start(y: int) -> date:
    return date(y, 1, 1)


def quantile_date(cdf: list[tuple[date, float]], q: float) -> date | None:
    """The date where the cumulative forecast crosses q, linear between Jan 1 boundaries."""
    prev_d, prev_p = None, 0.0
    for d, p in cdf:
        if p >= q:
            if prev_d is None or p == prev_p:
                return d
            frac = (q - prev_p) / (p - prev_p)
            return prev_d + timedelta(days=round((d - prev_d).days * frac))
        prev_d, prev_p = d, p
    return None  # beyond the last market: "after 2048"


def make_cdf(probs: dict[int, float], on: date) -> list[tuple[date, float]]:
    """Make the per-year probabilities a proper cumulative curve: years already past count as 0 before
    `on`, and a later year can't be less likely than an earlier one (markets drift independently)."""
    out, run = [], 0.0
    for y in sorted(probs):
        if year_start(y) <= on:
            continue
        run = max(run, min(1.0, max(0.0, probs[y])))
        out.append((year_start(y), run))
    return out


def row_for(day: date, probs: dict[int, float]) -> dict:
    cdf = make_cdf(probs, day)
    iso = lambda d: d.isoformat() if d else None
    p2030 = next((p for d, p in cdf if d == date(2030, 1, 1)), None)
    return {"date": day.isoformat(), "median": iso(quantile_date(cdf, 0.5)), "p25": iso(quantile_date(cdf, 0.25)),
            "p75": iso(quantile_date(cdf, 0.75)), "p_before_2030": round(p2030, 3) if p2030 is not None else None,
            "probs": {str(y): round(p, 3) for y, p in sorted(probs.items())}}


def snapshot() -> dict | None:
    probs = {}
    for y, mid in series().items():
        try:
            m = fetch(f"{MANIFOLD}/market/{mid}", api=True, use_cache=False, cache_ns="agi").json()
        except FetchError as e:
            stage(f"Manifold {y}: {e}")
            continue
        if m.get("isResolved"):
            probs[y] = 1.0 if m.get("resolution") == "YES" else 0.0
        elif m.get("probability") is not None:
            probs[y] = float(m["probability"])
    if len(probs) < len(series()) * 0.8:
        stage(f"only {len(probs)} of {len(series())} Manifold markets answered; no snapshot today")
        return None
    return row_for(datetime.now(timezone.utc).date(), probs)


def upsert(rows: list[dict], row: dict) -> list[dict]:
    keep = [r for r in rows if r["date"] != row["date"]]
    return sorted(keep + [row], key=lambda r: r["date"])


def bets_history(mid: str) -> list[tuple[int, float]]:
    """(time ms, probability after) for every trade on a market, oldest first."""
    out, before = [], None
    for _ in range(60):
        params = {"contractId": mid, "limit": 1000, **({"before": before} if before else {})}
        page = fetch(f"{MANIFOLD}/bets", params=params, api=True, use_cache=False, cache_ns="agi",
                     min_interval=0.3).json()
        if not page:
            break
        out += [(b["createdTime"], float(b["probAfter"])) for b in page if b.get("probAfter") is not None]
        before = page[-1]["id"]
        if len(page) < 1000:
            break
    return sorted(out)


def backfill() -> list[dict]:
    hist = {}
    for y, mid in series().items():
        hist[y] = bets_history(mid)
        stage(f"Manifold {y}: {len(hist[y])} trades")
    start = max(datetime.fromtimestamp(h[0][0] / 1000, timezone.utc).date() for h in hist.values() if h)
    rows, day, today = [], start, datetime.now(timezone.utc).date()
    idx = {y: 0 for y in hist}
    last = {y: None for y in hist}
    while day < today:
        cutoff = datetime.combine(day + timedelta(days=1), datetime.min.time(), timezone.utc).timestamp() * 1000
        for y, h in hist.items():
            while idx[y] < len(h) and h[idx[y]][0] < cutoff:
                last[y] = h[idx[y]][1]
                idx[y] += 1
        probs = {y: (0.0 if year_start(y) <= day else p) for y, p in last.items() if p is not None}
        if len(probs) == len(hist):
            rows.append(row_for(day, probs))
        day += timedelta(days=1)
    return rows


# ------------------------------------------------------------------ METR

def metr() -> dict | None:
    import yaml
    try:
        doc = yaml.safe_load(fetch(METR_YAML, use_cache=False, cache_ns="agi").text)
    except (FetchError, yaml.YAMLError) as e:
        stage(f"METR: {e}")
        return None
    models = []
    for key, r in (doc.get("results") or {}).items():
        m = (r.get("metrics") or {}).get("p50_horizon_length") or {}
        if not r.get("release_date") or m.get("estimate") is None:
            continue
        models.append({"model": key, "release_date": str(r["release_date"]),
                       "minutes": round(float(m["estimate"]), 2),
                       "low": round(float(m.get("ci_low") or 0), 2), "high": round(float(m.get("ci_high") or 0), 2),
                       "sota": bool((r.get("metrics") or {}).get("is_sota"))})
    dt = (doc.get("doubling_time_in_days") or {}).get("from_2023_on") or {}
    return {"source": "METR, Time Horizon 1.1 (CC BY 4.0)", "url": "https://metr.org/time-horizons/",
            "doubling_days": dt.get("point_estimate"), "doubling_low": dt.get("ci_low"),
            "doubling_high": dt.get("ci_high"), "models": sorted(models, key=lambda m: m["release_date"])}


# ------------------------------------------------------------------ the site's own coverage

def mentions() -> dict:
    weeks: dict[str, list[int]] = {}
    for eid in core.list_edition_ids():
        if eid.endswith("weekly"):
            continue
        d = date.fromisoformat(eid[:10])
        wk = (d - timedelta(days=d.weekday())).isoformat()
        for it in core.read_jsonl(core.EDITIONS / eid / "items.jsonl"):
            n = weeks.setdefault(wk, [0, 0])
            n[0] += 1
            n[1] += bool(TERMS.search(f"{it.get('title', '')} {it.get('summary', '')}"))
    return {"terms": "AGI, artificial general intelligence, superintelligence, ASI, recursive self-improvement, "
                     "intelligence explosion, singularity",
            "updated": datetime.now(timezone.utc).date().isoformat(),
            "weeks": [{"week": w, "items": n[0], "mentions": n[1]} for w, n in sorted(weeks.items())]}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Refresh the Road to AGI data")
    ap.add_argument("--backfill", action="store_true", help="rebuild the Manifold history from every trade")
    args = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "manifold.jsonl"
    rows = core.read_jsonl(path)
    if args.backfill:
        rows = backfill()
        stage(f"backfilled {len(rows)} days")
    row = snapshot()
    if row:
        rows = upsert(rows, row)
        stage(f"Manifold today: median {row['median']}, P(before 2030) {row['p_before_2030']}")
    for r in rows[:-1]:
        r.pop("probs", None)  # only today's full curve is shown; history keeps the summary
    core.write_jsonl(path, rows)
    m = metr()
    if m:
        m["checked"] = datetime.now(timezone.utc).date().isoformat()   # when METR's results were last read
        core.write_json(OUT / "metr.json", m)
        stage(f"METR: {len(m['models'])} models, doubling every {m['doubling_days']} days")
    core.write_json(OUT / "mentions.json", mentions())


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # never fail an edition over this page
        stage(f"failed: {e}")
