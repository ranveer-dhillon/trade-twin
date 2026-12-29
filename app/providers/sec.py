"""SEC EDGAR: who a ticker is, its filings, and its annual figures. Free and official.

SEC_USER_AGENT, when set, identifies the user as SEC asks and unlocks its ticker file. Without it the
CIK number comes from a small table of Canadian cross-listings or from company names in SEC's XBRL
frames, and is only used once the company's own filing index confirms it."""
import os
import re
import threading
import time
from datetime import date, timedelta

import httpx

from .base import NotFound, ProviderError, RateLimited, plain

DATA = "https://data.sec.gov"
ANONYMOUS = "swingdesk personal research tool"
GAP = 0.15  # SEC allows 10 requests a second

# TSX tickers of companies that also file with the SEC, so that a different name or ticker there
# does not hide them. Checked against SEC's filing index, and checked again each time it is used.
CROSS_LISTED = {
    "NTR.TO": 1725964, "MFC.TO": 1086888, "SLF.TO": 1097362, "BCE.TO": 718940, "TRI.TO": 1075124,
    "GIB-A.TO": 1061574, "TECK-B.TO": 886986, "BN.TO": 1001085, "BB.TO": 1070235, "CNQ.TO": 1017413,
    "WPM.TO": 1323404, "T.TO": 868675, "RCI-B.TO": 733099, "BEP-UN.TO": 1533232, "PAAS.TO": 771992,
    "AGI.TO": 1178819, "HBM.TO": 1322422, "IMG.TO": 1203464, "DSG.TO": 1050140, "BHC.TO": 885590,
    "STN.TO": 1131383, "CIGI.TO": 913353, "FSV.TO": 1637810, "GFL.TO": 1780232, "AQN.TO": 1174169,
    "EMA.TO": 1127248, "CAE.TO": 1173382, "TFII.TO": 1588823, "BAM.TO": 1937926,
}

_lock = threading.Lock()
_next = 0.0


def get(path, host=DATA):
    global _next
    with _lock:
        wait = _next - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _next = time.monotonic() + GAP
    ua = plain(os.environ.get("SEC_USER_AGENT")) or ANONYMOUS
    try:
        r = httpx.get(host + path, timeout=30, headers={"User-Agent": ua})
        if r.status_code == 404:
            raise NotFound("SEC has no such document")
        if r.status_code == 429:
            raise RateLimited("SEC asked us to slow down")
        r.raise_for_status()
        return r.json()
    except ProviderError:
        raise
    except Exception as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from e


# -- finding the company ------------------------------------------------------
_SUFFIX = {"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "lp", "llc"}


def plain_name(name):
    """A company name without legal endings and punctuation, for exact matching."""
    name = re.sub(r"\([^)]*\)", " ", (name or "").replace("\xa0", " "))  # "(Class A)", "(The)"
    name = re.sub(r"\s*/\s*[A-Z]{2,3}/?\s*$", "", name.strip())  # SEC adds the state: "/DE"
    words = re.sub(r"[^a-z0-9 ]", " ", name.lower().replace("&", " and ").replace("'", "").replace(".", "")).split()
    while words and words[-1] in _SUFFIX:
        words.pop()
    if words[:1] == ["the"]:
        words = words[1:]
    return " ".join(words)


def frame_periods(today):
    """XBRL frames that between them name almost every company that reports."""
    out, year, quarter = [], today.year, (today.month - 1) // 3 + 1
    for _ in range(5):
        quarter -= 1
        if not quarter:
            year, quarter = year - 1, 4
        out.append(f"dei/EntityCommonStockSharesOutstanding/shares/CY{year}Q{quarter}I")
    return out + [f"us-gaap/Assets/USD/CY{today.year - 1}Q4I"]


def names_from_frames(today):
    """{plain name: cik}; names shared by two companies are left out."""
    found, failed = {}, []
    for path in frame_periods(today):
        try:
            rows = get(f"/api/xbrl/frames/{path}.json")["data"]
        except ProviderError as e:
            failed.append(e)
            continue
        for r in rows:
            found.setdefault(plain_name(r["entityName"]), set()).add(r["cik"])
    if not found:
        raise failed[0] if failed else ProviderError("SEC returned no company names")
    return {n: next(iter(c)) for n, c in found.items() if len(c) == 1 and n}


def ticker_file():
    """[[ticker, name, cik]] from SEC's own list; it refuses clients that do not identify themselves."""
    data = get("/files/company_tickers.json", host="https://www.sec.gov")
    try:
        return [[r["ticker"], r["title"], r["cik_str"]] for r in data.values()]
    except (KeyError, AttributeError) as e:
        raise ProviderError("Unexpected SEC response") from e


def confirms(symbol, name, cik, index):
    """Whether a filing index really belongs to the ticker."""
    base = symbol.split(".")[0]
    if "." not in symbol:  # a US ticker must be listed by SEC itself
        return base in index["tickers"]
    ours, theirs = plain_name(name), plain_name(index["name"])
    # A TSX ticker alone proves nothing (L.TO is Loblaw, L is Loews): the names must agree.
    if ours and ours == theirs:
        return True
    return CROSS_LISTED.get(symbol) == cik and bool(ours) and ours.split()[0] == theirs.split()[0]


# -- filing index ---------------------------------------------------------------
FORMS = ("8-K", "8-K/A", "10-K", "10-K/A", "10-Q", "10-Q/A", "20-F", "40-F", "6-K", "DEF 14A", "S-1", "S-3", "F-10")
ITEMS = {
    "1.01": "Signed a major agreement", "1.02": "A major agreement ended", "1.03": "Bankruptcy or receivership",
    "1.05": "Cybersecurity incident", "2.01": "Completed buying or selling assets",
    "2.02": "Reported financial results", "2.03": "Took on a significant debt obligation",
    "2.04": "An event that can speed up repayment of debt", "2.05": "Restructuring or exit costs",
    "2.06": "Wrote down the value of assets", "3.01": "Notice about losing its exchange listing",
    "3.02": "Sold unregistered shares", "3.03": "Changed shareholder rights", "4.01": "Changed auditor",
    "4.02": "Earlier financial statements should not be relied on", "5.01": "Change in control of the company",
    "5.02": "Directors or officers leaving, joining or pay changes", "5.03": "Changed bylaws or fiscal year",
    "5.07": "Shareholder vote results", "7.01": "Information released to all investors",
    "8.01": "Other events", "9.01": "Exhibits and financial statements attached",
}
FORM_NAMES = {
    "8-K": "Current report", "10-K": "Annual report", "10-Q": "Quarterly report", "20-F": "Annual report (foreign company)",
    "40-F": "Annual report (Canadian company)", "6-K": "Report from a foreign company", "DEF 14A": "Proxy statement",
    "S-1": "Share registration", "S-3": "Share registration", "F-10": "Share registration (Canadian company)",
}


def filing_index(doc, cik, limit=40):
    """The small part of a submissions document that is used."""
    recent = doc.get("filings", {}).get("recent", {})
    rows = [dict(zip(recent, values)) for values in zip(*recent.values())]
    filings = []
    for r in rows:
        form = r.get("form", "")
        if form not in FORMS or len(filings) >= limit:
            continue
        items = [i for i in (r.get("items") or "").split(",") if i]
        meanings = [ITEMS.get(i, f"Item {i}") for i in items if i != "9.01"]
        accession = r.get("accessionNumber", "").replace("-", "")
        document = r.get("primaryDocument") or ""
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}" \
            if re.fullmatch(r"\d+", accession) and re.fullmatch(r"[\w.\-]*", document) else None
        base = FORM_NAMES.get(form.removesuffix("/A"), form) + (" (amended)" if form.endswith("/A") else "")
        filings.append({"form": form, "title": "; ".join(meanings) or base, "items": meanings, "url": url,
                        "published_at": r.get("acceptanceDateTime") or r.get("filingDate"),
                        "filed": r.get("filingDate")})
    releases, basis = release_dates(rows)
    return {"cik": cik, "name": doc.get("name"), "tickers": doc.get("tickers") or [], "filings": filings,
            "releases": releases, "release_basis": basis}


def release_dates(rows):
    """Days results came out, oldest first, and how they were recognised."""
    dates = sorted({r["filingDate"] for r in rows if r.get("form") == "8-K" and "2.02" in (r.get("items") or "")})
    if dates:
        return dates[-16:], "8-K results announcements (item 2.02)"
    # Foreign filers use 6-K with no item codes: take the first report filed for each quarter end.
    year_ends = {r["reportDate"][5:7] for r in rows if r.get("form") in ("40-F", "20-F") and r.get("reportDate")}
    if year_ends:
        months = {(int(m) - 3 * k - 1) % 12 + 1 for m in year_ends for k in range(4)}
        first = {}
        for r in rows:
            end, filed = r.get("reportDate"), r.get("filingDate")
            if r.get("form") not in ("6-K", "40-F", "20-F") or not end or not filed or int(end[5:7]) not in months:
                continue
            lag = (date.fromisoformat(filed) - date.fromisoformat(end)).days
            if (date.fromisoformat(end) + timedelta(days=1)).day == 1 and 15 <= lag <= 80:
                first[end] = min(filed, first.get(end, filed))
        return sorted(first.values())[-16:], "first report filed for each past quarter (6-K, 40-F)"
    dates = sorted({r["filingDate"] for r in rows if r.get("form") in ("10-Q", "10-K")})
    return dates[-16:], "past 10-Q and 10-K filing dates"


# -- annual figures -------------------------------------------------------------
CONCEPTS = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "SalesRevenueGoodsNet",
                "RevenuesNetOfInterestExpense", "Revenue", "RevenueFromContractsWithCustomers"],
    "net_income": ["NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent", "ProfitLoss"],
    "eps": ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted", "DilutedEarningsLossPerShare",
            "BasicAndDilutedEarningsLossPerShare"],
    "shares": ["WeightedAverageNumberOfDilutedSharesOutstanding", "AdjustedWeightedAverageShares",
               "WeightedAverageShares"],
    "gross_profit": ["GrossProfit"],
    "cost": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfSales", "CostOfGoodsSold"],
    "operating_income": ["OperatingIncomeLoss", "ProfitLossFromOperatingActivities"],
    "equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
               "EquityAttributableToOwnersOfParent", "Equity"],
    "cfo": ["NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations", "CashFlowsFromUsedInOperatingActivities"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets",
              "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"],
    "debt_all": ["DebtLongtermAndShorttermCombinedAmount", "Borrowings"],
    "debt_long": ["LongTermDebt", "LongTermDebtAndCapitalLeaseObligations"],
    "debt_noncurrent": ["LongTermDebtNoncurrent", "LongtermBorrowings"],
    "debt_current": ["LongTermDebtCurrent", "CurrentPortionOfLongtermBorrowings"],
    "debt_short": ["ShortTermBorrowings", "CommercialPaper", "ShorttermBorrowings"],
}
INSTANT = {"equity", "debt_all", "debt_long", "debt_noncurrent", "debt_current", "debt_short"}
ANNUAL_FORMS = ("10-K", "10-K/A", "20-F", "20-F/A", "40-F", "40-F/A")
SPLIT_RATIOS = [1.5, 2, 2.5, 3, 4, 5, 6, 7, 8, 10, 15, 20, 25, 30, 40, 50]


def _facts(companyfacts, concept):
    for taxonomy in ("us-gaap", "ifrs-full"):
        yield from companyfacts.get("facts", {}).get(taxonomy, {}).get(concept, {}).get("units", {}).items()


def _annual(fact, instant):
    if fact.get("form") not in ANNUAL_FORMS or fact.get("val") is None or not fact.get("end"):
        return False
    if instant:
        return "start" not in fact
    return "start" in fact and 350 <= (date.fromisoformat(fact["end"]) - date.fromisoformat(fact["start"])).days <= 380


def _currency(companyfacts):
    """The currency of the newest annual revenue or profit; some companies change theirs."""
    best = {}
    for field in ("revenue", "net_income"):
        for concept in CONCEPTS[field]:
            for unit, facts in _facts(companyfacts, concept):
                ends = [f["end"] for f in facts if _annual(f, False)]
                if ends and re.fullmatch(r"[A-Z]{3}", unit):
                    best[unit] = max(best.get(unit, ("", 0)), (max(ends), len(ends)))
    return max(best, key=best.get) if best else None


def _series(companyfacts, field, unit):
    """{period end: fact}: the first concept that has the period wins; within it the latest filing."""
    out = {}
    for concept in CONCEPTS[field]:
        found = {}
        for u, facts in _facts(companyfacts, concept):
            if u != unit:
                continue
            for f in facts:
                if _annual(f, field in INSTANT) and f.get("filed", "") >= found.get(f["end"], {}).get("filed", ""):
                    found[f["end"]] = f
        for end, f in found.items():
            out.setdefault(end, f)
    return out


def split_events(companyfacts):
    """[(filing date, ratio)] where a later filing restated a past year's share count by a split ratio."""
    events = []
    for concept in CONCEPTS["shares"]:
        for unit, facts in _facts(companyfacts, concept):
            if unit != "shares":
                continue
            by_end = {}
            for f in facts:
                if _annual(f, False):
                    by_end.setdefault(f["end"], []).append(f)
            for same in by_end.values():
                same.sort(key=lambda f: f.get("filed", ""))
                for old, new in zip(same, same[1:]):
                    if not old["val"] or not new["val"]:
                        continue
                    ratio = new["val"] / old["val"]
                    size = max(ratio, 1 / ratio)
                    match = next((r for r in SPLIT_RATIOS if abs(size / r - 1) < 0.02), None)
                    if match:
                        events.append((new["filed"], match if ratio > 1 else 1 / match))
    kept = []
    for filed, ratio in sorted(events):
        if not any(r == ratio and (date.fromisoformat(filed) - date.fromisoformat(d)).days < 400 for d, r in kept):
            kept.append((filed, ratio))
    return kept


def annual(companyfacts, years=5):
    """{currency, splits, years: [{end, revenue?, ...}]} oldest first. Only reported figures; no ratios."""
    currency = _currency(companyfacts)
    if not currency:
        return {"currency": None, "splits": [], "years": []}
    units = {"eps": f"{currency}/shares", "shares": "shares"}
    s = {f: _series(companyfacts, f, units.get(f, currency)) for f in CONCEPTS}
    ends = []
    for end in sorted(set(s["revenue"]) | set(s["net_income"]), reverse=True):
        if not ends or (date.fromisoformat(ends[-1]) - date.fromisoformat(end)).days > 300:
            ends.append(end)
    splits = split_events(companyfacts)
    out = []
    for end in sorted(ends[:years]):
        val = {f: s[f][end]["val"] for f in s if end in s[f]}
        if "eps" in val:
            filed = s["eps"][end].get("filed", "")
            for when, ratio in splits:
                if when > filed:
                    val["eps"] = round(val["eps"] / ratio, 4)
        if "gross_profit" not in val and "revenue" in val and "cost" in val:
            val["gross_profit"] = val["revenue"] - val["cost"]
        if "debt_all" in val:
            debt = val["debt_all"]
        else:
            long = val.get("debt_long")
            if long is None and "debt_noncurrent" in val:
                long = val["debt_noncurrent"] + val.get("debt_current", 0)
            # Short-term borrowing alone would look like the whole debt, so it is not used by itself.
            debt = long + val.get("debt_short", 0) if long is not None else None
        fcf = val["cfo"] - val["capex"] if "cfo" in val and "capex" in val else None
        row = {"end": end, "debt": debt, "fcf": fcf}
        for key in ("revenue", "net_income", "eps", "gross_profit", "operating_income", "equity"):
            row[key] = val.get(key)
        out.append(row)
    return {"currency": currency, "years": out,
            "splits": [{"filed": d, "ratio": r} for d, r in splits]}
