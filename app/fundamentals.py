"""The fundamentals panel, the multi-year trend and peer comparison."""
from datetime import date
from statistics import median

from . import metrics
from .listings import BENCHMARK, UNIVERSE
from .providers.base import NotFound, ProviderError
from .symbols import calendar_code

TREND_FIELDS = ("revenue", "net_income", "eps", "gross_margin", "operating_margin", "net_margin", "roe", "fcf", "debt")
# Differences in what is counted (leases in debt, capital spending) would make these look like errors.
COMPARED = ("revenue", "net_income", "eps")
TOLERANCE = 0.02
# Cash flow, debt and margins do not mean the same for lenders and insurers.
LENDERS = ("Bank", "Insurance")
PEER_KEYS = ("market_cap", "pe", "ps", "pb", "ev_ebitda", "net_margin", "roe", "roic", "revenue_growth",
             "debt_equity", "change_20d")
SIMILAR = 5  # a peer is of similar size when neither market cap is more than this many times the other


def _beta(research, symbol):
    index, name = BENCHMARK[calendar_code(symbol)]
    try:
        stock, base = research.data.daily(symbol)[0], research.data.daily(index)[0]
    except ProviderError as e:
        return metrics.na(f"Benchmark unavailable: {e}")
    return metrics.beta(stock.adj_close, base.adj_close, name)


def fundamentals(research, symbol):
    snap, meta = research.snapshot(symbol)
    try:
        st = research.data.statements(symbol)
    except NotFound:
        st = {"value": {}, "source": "yahoo_fundamentals", "fetched_at": None, "stale": False, "warning": None}
    est, est_error = None, "No analyst data for funds and indexes"
    if st["value"]:
        try:
            est = research.data.estimates(symbol)
            est_error = None
        except ProviderError as e:
            est_error = str(e)
    fx = research._fx()
    values = research._metrics(st["value"], snap, meta, fx, est=est and est["value"], est_error=est_error,
                               beta=_beta(research, symbol))
    known, info = UNIVERSE.get(symbol, {}), (est or {}).get("value", {})
    period = max((p[-1]["date"] for p in st["value"].values()), default=None)
    old = bool(period) and (research.data.now().date() - date.fromisoformat(period)).days > metrics.STATEMENT_MAX_AGE
    return {
        "symbol": symbol, "currency": meta["currency"], "sector": known.get("sector") or info.get("sector"),
        "industry": known.get("industry") or info.get("industry"), "inactive": meta["inactive"],
        "statement_currency": next((p[-1]["currency"] for p in st["value"].values() if p[-1]["currency"]), None),
        "metrics": [{"key": k, "label": l, "unit": u, "group": g, **values[k]} for k, l, u, g in metrics.METRICS],
        "revisions_30d": info.get("revisions_30d"),
        "statements": {"period": period, "old": old, **{k: st[k] for k in ("source", "fetched_at", "stale", "warning")}},
        "estimates": {"available": est is not None, "error": est_error,
                      **({k: est[k] for k in ("source", "fetched_at", "stale", "warning")} if est else {})},
    }


# -- multi-year trend ------------------------------------------------------------
def _ratios(row, lender):
    """Adds margins and ROE to one year of reported figures. Both sides are of the same fiscal year."""
    revenue, income, equity = row.get("revenue"), row.get("net_income"), row.get("equity")

    def share(part, whole):
        return round(100 * part / whole, 2) if part is not None and whole is not None and whole > 0 else None

    out = {"end": row["end"], "revenue": revenue, "net_income": income, "eps": row.get("eps"),
           "gross_margin": share(row.get("gross_profit"), revenue),
           "operating_margin": share(row.get("operating_income"), revenue),
           "net_margin": share(income, revenue), "roe": share(income, equity),
           "fcf": row.get("fcf"), "debt": row.get("debt")}
    if lender:
        out.update(gross_margin=None, operating_margin=None, fcf=None, debt=None)
    return out


def _same_year(a, b):
    return abs((date.fromisoformat(a["end"]) - date.fromisoformat(b["end"])).days) <= 10


def _agrees(a, b):
    return a is not None and b is not None and abs(a - b) <= TOLERANCE * max(abs(a), abs(b))


def trend(sec, yahoo, listing_currency, lender=False):
    """sec, yahoo: {currency, years: [{end, revenue?, ...}]} or None. SEC is preferred for its longer
    history; a newer year only Yahoo has is added where the two agreed the year before."""
    sec_years = [_ratios(r, lender) | {"source": "SEC"} for r in (sec or {}).get("years", [])]
    other = [_ratios(r, lender) | {"source": "Yahoo"} for r in (yahoo or {}).get("years", [])]
    notes, differences, compared = [], [], 0
    use_sec = bool(sec_years) and len(sec_years) >= min(3, len(other))
    comparable = bool(sec_years and other) and sec["currency"] == yahoo["currency"]
    if comparable:
        for mine in sec_years:
            theirs = next((y for y in other if _same_year(mine, y)), None)
            for field in COMPARED if theirs else ():
                if mine[field] is None or theirs[field] is None:
                    continue
                compared += 1
                if not _agrees(mine[field], theirs[field]):
                    differences.append({"end": mine["end"], "field": field, "sec": mine[field], "yahoo": theirs[field]})
    if use_sec:
        years, currency, source = sec_years, sec["currency"], "SEC filings (XBRL)"
        newer = [y for y in other if (date.fromisoformat(y["end"]) - date.fromisoformat(years[-1]["end"])).days > 20]
        if newer and comparable:
            last = next((y for y in other if _same_year(years[-1], y)), None)
            for y in newer:
                kept = {f: y[f] if last and _agrees(years[-1][f], last[f]) else None for f in TREND_FIELDS}
                if any(v is not None for v in kept.values()):
                    years = years + [{"end": y["end"], "source": "Yahoo", **kept}]
                    source = "SEC filings (XBRL), newest year from Yahoo"
                    notes.append(f"The year to {y['end']} is from Yahoo, which has it before the SEC data. Only figures "
                                 "that matched the SEC the year before are shown.")
        if sec.get("splits"):
            notes.append("Older earnings per share are restated for later share splits.")
    else:
        years, currency = other, (yahoo or {}).get("currency")
        source = "Yahoo (unofficial)" if other else None
        if other:
            notes.append("Yahoo keeps four fiscal years and counts leases in debt.")
    years = years[-5:]
    if lender and years:
        notes.append("Margins, free cash flow and debt are left out for banks and insurers, where they mean "
                     "something different.")
    if years and listing_currency and currency and listing_currency != currency:
        notes.append(f"Statements are in {currency}; the listing trades in {listing_currency}. Nothing is converted.")
    if any(y["roe"] is not None and abs(y["roe"]) > 100 for y in years):
        notes.append("A return on equity above 100% means equity is very small, often after share buybacks.")
    if years and use_sec and not lender and any(y["debt"] is None for y in years):
        notes.append("Debt is N/A where the filings use no standard total.")
    if any(d["field"] == "net_income" for d in differences):
        notes.append("Net income can differ from Yahoo, which takes preferred dividends off first.")
    if years and len(years) < 5:
        notes.append(f"{len(years)} fiscal years available.")
    return {"currency": currency, "source": source, "years": years, "note": " ".join(notes) or None,
            "cross_check": {"compared": compared, "differences": differences}}


# -- peers ----------------------------------------------------------------------
def similar(mine, other):
    return bool(mine and other) and max(mine / other, other / mine) <= SIMILAR


def compare(symbol, rows):
    """Median of the peers and the company's place (1 = highest) for each figure it has."""
    own = next((r for r in rows if r["symbol"] == symbol), None)
    medians, ranks = {}, {}
    for key in PEER_KEYS:
        values = [r[key] for r in rows if r["symbol"] != symbol and r.get(key) is not None]
        medians[key] = round(median(values), 4) if values else None
        if own and own.get(key) is not None and values:
            ranks[key] = {"rank": 1 + sum(v > own[key] for v in values), "of": len(values) + 1}
    return medians, ranks


def peers(research, symbol, count=5):
    me = UNIVERSE.get(symbol)
    if not me:
        return {"reason": "Peers are only known for S&P 500 and the built-in TSX list.", "rows": []}
    same = [u for u in UNIVERSE.values() if u["list"] == me["list"] and u["symbol"] != symbol]
    group, basis = [u for u in same if u["industry"] == me["industry"]], me["industry"]
    if len(group) < 2:
        group, basis = [u for u in same if u["sector"] == me["sector"]], me["sector"]
    cached = {r["symbol"]: r for r in research.cached_rows({u["symbol"] for u in group} | {symbol})}
    size = (cached.get(symbol) or {}).get("market_cap")

    def distance(u):
        cap = (cached.get(u["symbol"]) or {}).get("market_cap")
        return (0, max(cap / size, size / cap)) if cap and size else (1, 0)

    rows, failed = [], []
    for s in [symbol] + [u["symbol"] for u in sorted(group, key=distance)[:count]]:
        try:
            rows.append(research.row(s, intraday=False))
        except ProviderError:
            failed.append(s)
    # The median uses every downloaded company of the group that is of similar size.
    pool = [r for s, r in cached.items() if s != symbol and r["has_fundamentals"]]
    near = [r for r in pool if similar(size, r["market_cap"])]
    used, sized = (near, True) if len(near) >= 3 else (pool, False)
    own = next((r for r in rows if r["symbol"] == symbol), None)
    medians, ranks = compare(symbol, used + ([own] if own else []))
    return {"reason": None, "basis": basis, "rows": rows, "failed": failed, "median": medians, "ranks": ranks,
            "median_of": len(used), "similar_size": sized}
