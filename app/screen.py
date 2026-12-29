"""Screener filters over downloaded data, shared by the screener and the scanner."""
from . import metrics, money

# Screener columns: key, label, unit, group. Estimate-based metrics are left out, because
# loading them for hundreds of stocks is not possible within Yahoo's token limits.
TECHNICAL = [("close", "Price", "price", "Technical"), ("change_1d", "Change, 1 day", "%", "Technical"),
             ("change_20d", "Change, 20 sessions", "%", "Technical"), ("rsi", "RSI 14", "n", "Technical"),
             ("atr_pct", "ATR, % of price", "%", "Technical"), ("from_high", "From 52-week high", "%", "Technical"),
             ("rel_volume", "Volume ÷ 20-day average", "x", "Technical"),
             ("dollar_volume", "Average daily value traded, CAD", "money", "Technical")]
_NOT_SCREENED = {"forward_pe", "peg", "eps_revision_30d", "eps_revision_90d", "short_pct_float", "days_to_cover",
                 "beta", "fcf"}
FIELDS = TECHNICAL + [m for m in metrics.METRICS if m[0] not in _NOT_SCREENED]
_FUNDAMENTAL = {m[0] for m in metrics.METRICS}


def is_equity(row):
    """Setups are for stocks: indexes and ETFs from a watchlist are not judged."""
    return row["kind"] in (None, "EQUITY") and not row["symbol"].startswith("^")


def load(research, lists):
    """Downloaded stock rows, plus counts of what was left out and why."""
    wanted = research.symbols_for(lists)
    rows = research.cached_rows(set(wanted))
    non_equity = {r["symbol"] for r in rows if not is_equity(r)} | {s for s in wanted if s.startswith("^")}
    inactive = {r["symbol"] for r in rows if r["inactive"]} - non_equity
    stocks = [r for r in rows if r["symbol"] not in non_equity | inactive]
    usd = money.latest(research.data, "USD") if any(r["currency"] != "CAD" for r in stocks) else None
    for r in stocks:
        rate = usd if r["currency"] == "USD" else None
        r["dollar_volume_cad"] = money.to_cad(r["dollar_volume"], r["currency"], rate)["value"]
    return stocks, {"universe": len(wanted) - len(non_equity) - len(inactive), "downloaded": len(stocks),
                    "excluded_non_equity": len(non_equity), "excluded_inactive": len(inactive)}


def filtered(rows, q):
    """(rows passing sector, trend and range filters, how many were left out for an N/A value)."""
    used = [(k, r.min, r.max) for k, r in q.ranges.items() if r.min is not None or r.max is not None]
    unknown, hits = 0, []
    for r in rows:
        if q.sectors and r["sector"] not in q.sectors or q.uptrend and not r["uptrend"]:
            continue
        values = {k: r["dollar_volume_cad" if k == "dollar_volume" else k] for k, *_ in used}
        if any(values[k] is not None and (lo is not None and values[k] < lo or hi is not None and values[k] > hi)
               for k, lo, hi in used):
            continue
        if any(values[k] is None for k, *_ in used):
            unknown += 1  # passed everything we know, but a filtered value is N/A
            continue
        hits.append(r)
    return hits, unknown


def missing_fundamentals(rows, q):
    used = {k for k, r in q.ranges.items() if r.min is not None or r.max is not None}
    return sum(not r["has_fundamentals"] for r in rows) if used & _FUNDAMENTAL else 0


def statement_periods(rows):
    """How recent the fundamentals behind a set of results are."""
    dated = [r for r in rows if r["statement_period"]]
    periods = [r["statement_period"] for r in dated]
    return {"with": len(dated), "old": sum(r["statement_old"] for r in dated),
            "oldest": min(periods, default=None), "latest": max(periods, default=None)}


def screen(research, q):
    rows, counts = load(research, q.lists)
    fresh = [r for r in rows if r["status"] != "stale"]
    hits, unknown = filtered(fresh, q)
    if q.setups:
        hits = [r for r in hits if set(q.setups) & set(r["setups"])]
    hits.sort(key=lambda r: (-len(r["setups"]), r["symbol"]))
    return {"rows": hits, **counts, "stale": len(rows) - len(fresh), "excluded_na": unknown,
            "missing_fundamentals": missing_fundamentals(fresh, q),
            "statements": statement_periods(fresh), "as_of": sorted({r["as_of"] for r in fresh})}
