"""Screener filters over downloaded data."""
from . import metrics

# Screener columns: key, label, unit, group. Estimate-based metrics are left out, because
# loading them for hundreds of stocks is not possible within Yahoo's token limits.
TECHNICAL = [("close", "Price", "price", "Technical"), ("change_1d", "Change, 1 day", "%", "Technical"),
             ("change_20d", "Change, 20 sessions", "%", "Technical"), ("rsi", "RSI 14", "n", "Technical"),
             ("atr_pct", "ATR, % of price", "%", "Technical"), ("from_high", "From 52-week high", "%", "Technical"),
             ("rel_volume", "Volume ÷ 20-day average", "x", "Technical"),
             ("dollar_volume", "Average daily value traded", "money", "Technical")]
_NOT_SCREENED = {"forward_pe", "peg", "eps_revision_30d", "eps_revision_90d", "short_pct_float", "days_to_cover",
                 "beta", "fcf"}
FIELDS = TECHNICAL + [m for m in metrics.METRICS if m[0] not in _NOT_SCREENED]


def screen(research, q):
    wanted = research.symbols_for(q.lists)
    rows = research.cached_rows(set(wanted))
    fresh = [r for r in rows if r["status"] != "stale"]
    used = [(k, r.min, r.max) for k, r in q.ranges.items() if r.min is not None or r.max is not None]
    fundamental = {m[0] for m in metrics.METRICS}
    unknown, hits = 0, []
    for r in fresh:
        if q.sectors and r["sector"] not in q.sectors or q.uptrend and not r["uptrend"]:
            continue
        if q.setups and not set(q.setups) & set(r["setups"]):
            continue
        if any(r[k] is not None and (lo is not None and r[k] < lo or hi is not None and r[k] > hi)
               for k, lo, hi in used):
            continue
        if any(r[k] is None for k, *_ in used):
            unknown += 1  # passed everything we know, but a filtered value is N/A
            continue
        hits.append(r)
    hits.sort(key=lambda r: (-len(r["setups"]), r["symbol"]))
    return {"rows": hits, "universe": len(wanted), "downloaded": len(rows), "stale": len(rows) - len(fresh),
            "excluded_na": unknown,
            "missing_fundamentals": sum(not r["has_fundamentals"] for r in fresh)
            if any(k in fundamental for k, *_ in used) else 0,
            "as_of": sorted({r["as_of"] for r in fresh})}
