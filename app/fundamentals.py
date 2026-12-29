"""The fundamentals panel and peer comparison."""
from . import metrics
from .listings import BENCHMARK, UNIVERSE
from .providers.base import NotFound, ProviderError
from .symbols import calendar_code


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
    periods = [p[-1]["date"] for p in st["value"].values()]
    return {
        "symbol": symbol, "currency": meta["currency"], "sector": known.get("sector") or info.get("sector"),
        "industry": known.get("industry") or info.get("industry"),
        "metrics": [{"key": k, "label": l, "unit": u, "group": g, **values[k]} for k, l, u, g in metrics.METRICS],
        "revisions_30d": info.get("revisions_30d"),
        "statements": {"period": max(periods, default=None), **{k: st[k] for k in ("source", "fetched_at", "stale", "warning")}},
        "estimates": {"available": est is not None, "error": est_error,
                      **({k: est[k] for k in ("source", "fetched_at", "stale", "warning")} if est else {})},
    }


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
    return {"reason": None, "basis": basis, "rows": rows, "failed": failed}
