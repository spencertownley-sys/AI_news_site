"""SEC EDGAR: material-event filings (8-K and amendments) for watched tickers."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collectors.common import Ctx, FetchError, parse_date, run_collector, user_agent
from pipeline import core

NAME = "sec_filings"
FORMS = {"8-K", "8-K/A", "6-K"}
# 8-K item numbers, see https://www.sec.gov/files/form8-k.pdf
ITEM_NAMES = {
    "1.01": "entry into a material agreement", "1.02": "termination of a material agreement",
    "1.05": "material cybersecurity incident", "2.01": "completed acquisition or disposition",
    "2.02": "results of operations (earnings)", "2.03": "new direct financial obligation",
    "2.05": "exit or disposal costs", "2.06": "material impairment", "3.02": "unregistered sale of equity",
    "4.02": "non-reliance on prior financial statements", "5.02": "director or officer change",
    "5.03": "bylaw amendment", "5.07": "shareholder vote results", "7.01": "Regulation FD disclosure",
    "8.01": "other material event", "9.01": "financial statements and exhibits",
}


def collect(ctx: Ctx) -> list[dict]:
    # SEC asks automated clients to identify themselves; SEC_USER_AGENT can override.
    headers = {"User-Agent": core.env("SEC_USER_AGENT") or user_agent()}
    items = []
    for co in ctx.watch.orgs_file.get("sec_companies", []) or []:
        cik = int(co["cik"])
        try:
            data = ctx.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", headers=headers,
                           api=True, min_interval=0.3).json()
        except FetchError as e:
            if e.status == 403:
                # EDGAR refuses clients that do not name a contact; do not keep knocking.
                ctx.note("SEC EDGAR refused the request (HTTP 403). It asks for a User-Agent with a contact address: "
                         "set SEC_USER_AGENT, for example 'The Context Window you@example.com' (see .env.example).")
                break
            ctx.note(f"{co['ticker']}: {e}")
            continue
        recent = (data.get("filings") or {}).get("recent") or {}
        n = len(recent.get("form", []))
        for i in range(n):
            form = recent["form"][i]
            if form not in FORMS:
                continue
            dt = parse_date(recent.get("acceptanceDateTime", [""] * n)[i]) or parse_date(recent["filingDate"][i])
            if not ctx.in_window(dt):
                continue
            acc = recent["accessionNumber"][i]
            doc = recent.get("primaryDocument", [""] * n)[i]
            url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}" if doc else                 f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=8-K"
            codes = [c.strip() for c in (recent.get("items", [""] * n)[i] or "").split(",") if c.strip()]
            what = "; ".join(ITEM_NAMES.get(c, f"item {c}") for c in codes if c != "9.01") or "material event"
            items.append(ctx.item(
                id=f"sec:{acc}", url=url, title=f"{data.get('name', co['org'])} files {form}: {what}",
                summary=f"{co['org']} ({co['ticker']}) filed a Form {form} with the SEC covering: {what}. "
                        f"{recent.get('primaryDocDescription', [''] * n)[i] or ''}".strip(),
                author=co["org"], published_at=dt, entities=[co["org"]], topics=["business"],
                tier="primary", publisher="SEC EDGAR",
                raw={"ticker": co["ticker"], "form": form, "items": codes, "accession": acc},
            ))
    return items


if __name__ == "__main__":
    run_collector(NAME, collect, default_tier="primary")
