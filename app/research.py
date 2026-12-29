"""Joins prices, technicals and fundamentals into rows; runs the screener and its data download."""
import csv
import json
import threading
from pathlib import Path

from . import market_clock as clock, metrics, settings as settings_mod, technicals
from .providers.base import NotFound, ProviderError
from .symbols import calendar_code, tradingview_url

LISTS = {"sp500": ("US", "S&P 500"), "tsx": ("TSX", "TSX large caps")}
BENCHMARK = {"XNYS": ("^GSPC", "S&P 500"), "XTSE": ("^GSPTSE", "S&P/TSX Composite")}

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


def _load_universe():
    out = {}
    for key, (market, _) in LISTS.items():
        with open(Path(__file__).parent / "universe" / f"{key}.csv", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                out[r["symbol"]] = {**r, "list": key, "market": market}
    return out


UNIVERSE = _load_universe()


def market_of(symbol):
    return "TSX" if symbol.endswith((".TO", ".V")) else "US"


class Research:
    def __init__(self, db, data):
        self.db, self.data = db, data
        self.scan = Scan(self)

    # -- technical summary, cached per price download ---------------------------
    def snapshot(self, symbol, intraday=True):
        bars, meta = self.data.daily(symbol, intraday)
        return self._snapshot(symbol, bars, meta), meta

    def _snapshot(self, symbol, bars, meta):
        version = f"{technicals.VERSION}|{meta['fetched_at']}"
        with self.db.connect() as con:
            row = con.execute("SELECT value FROM snapshots WHERE symbol=? AND version=?", (symbol, version)).fetchone()
        if row:
            return json.loads(row["value"])
        # An unfinished session has partial volume and no real close: judge setups without it.
        if not clock.bar_is_complete(calendar_code(symbol), bars.index[-1], meta["fetched_at"]) and len(bars) > 1:
            bars = bars.iloc[:-1]
        snap = technicals.summarize(bars)
        with self.db.connect() as con:
            con.execute("INSERT OR REPLACE INTO snapshots VALUES (?,?,?)", (symbol, version, json.dumps(snap)))
        return snap

    # -- fundamentals -----------------------------------------------------------
    def _fx(self):
        try:
            return self.data.fx()[0]
        except ProviderError:
            return {"CAD": 1.0}  # same-currency ratios still work; the rest say why not

    def _metrics(self, statements, snap, meta, fx, **extra):
        return metrics.compute(statements, snap["close"], meta["currency"], snap["as_of"], fx,
                               self.data.now().date(), meta["dividends_ttm"], **extra)

    def _beta(self, symbol):
        index, name = BENCHMARK[calendar_code(symbol)]
        try:
            stock, base = self.data.daily(symbol)[0], self.data.daily(index)[0]
        except ProviderError as e:
            return metrics.na(f"Benchmark unavailable: {e}")
        return metrics.beta(stock.adj_close, base.adj_close, name)

    def fundamentals(self, symbol):
        snap, meta = self.snapshot(symbol)
        try:
            st = self.data.statements(symbol)
        except NotFound:
            st = {"value": {}, "source": "yahoo_fundamentals", "fetched_at": None, "stale": False, "warning": None}
        est, est_error = None, "No analyst data for funds and indexes"
        if st["value"]:
            try:
                est = self.data.estimates(symbol)
                est_error = None
            except ProviderError as e:
                est_error = str(e)
        fx = self._fx()
        values = self._metrics(st["value"], snap, meta, fx, est=est and est["value"], est_error=est_error,
                               beta=self._beta(symbol))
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

    def row(self, symbol, intraday=True):
        """Watchlist and peer row. Fundamentals failing must not hide the price."""
        snap, meta = self.snapshot(symbol, intraday)
        try:
            st, warning = self.data.statements(symbol)["value"], None
        except ProviderError as e:
            st, warning = {}, None if isinstance(e, NotFound) else f"Fundamentals unavailable: {e}"
        return self._row(symbol, snap, meta, st, self._fx(), settings_mod.load(self.db), warning)

    def _row(self, symbol, snap, meta, st, fx, settings, warning=None):
        known = UNIVERSE.get(symbol, {})
        values = self._metrics(st, snap, meta, fx)
        return {"symbol": symbol, "name": meta["name"] or known.get("name"), "sector": known.get("sector"),
                "market": market_of(symbol), "currency": meta["currency"], "status": meta["status"],
                "fetched_at": meta["fetched_at"], "warning": meta["warning"] or warning,
                "tradingview_url": tradingview_url(symbol, meta["exchange"]),
                "setups": technicals.setups(snap, settings), **snap, **{k: v["value"] for k, v in values.items()}}

    def peers(self, symbol, count=5):
        me = UNIVERSE.get(symbol)
        if not me:
            return {"reason": "Peers are only known for S&P 500 and the built-in TSX list.", "rows": []}
        same = [u for u in UNIVERSE.values() if u["list"] == me["list"] and u["symbol"] != symbol]
        group, basis = [u for u in same if u["industry"] == me["industry"]], me["industry"]
        if len(group) < 2:
            group, basis = [u for u in same if u["sector"] == me["sector"]], me["sector"]
        cached = {r["symbol"]: r for r in self.cached_rows({u["symbol"] for u in group} | {symbol})}
        size = (cached.get(symbol) or {}).get("market_cap")
        def distance(u):
            cap = (cached.get(u["symbol"]) or {}).get("market_cap")
            return (0, max(cap / size, size / cap)) if cap and size else (1, 0)
        rows, failed = [], []
        for s in [symbol] + [u["symbol"] for u in sorted(group, key=distance)[:count]]:
            try:
                rows.append(self.row(s, intraday=False))
            except ProviderError:
                failed.append(s)
        return {"reason": None, "basis": basis, "rows": rows, "failed": failed}

    # -- screener ---------------------------------------------------------------
    def cached_rows(self, symbols):
        """Rows from downloaded data only; never touches the network for prices or statements."""
        with self.db.connect() as con:
            metas = {r["symbol"]: dict(r) for r in con.execute("SELECT * FROM series_meta") if r["symbol"] in symbols}
            snaps = {r["symbol"]: json.loads(r["value"]) for r in con.execute("SELECT * FROM snapshots")
                     if r["symbol"] in metas
                     and r["version"] == f"{technicals.VERSION}|{metas[r['symbol']]['fetched_at']}"}
            docs = {r["key"][11:]: json.loads(r["value"]) for r in
                    con.execute("SELECT key, value FROM kv_cache WHERE key LIKE 'statements:%'")}
        fx, settings, expected = self._fx(), settings_mod.load(self.db), {}
        rows = []
        for symbol, meta in metas.items():
            snap = snaps.get(symbol)
            if snap is None:  # prices were loaded on the chart page only
                snap = self._snapshot(symbol, self.data._load(symbol)[0], meta)
            code = calendar_code(symbol)
            if code not in expected:
                expected[code] = clock.last_completed_session(code, self.data.now())
            meta |= {"status": "stale" if snap["as_of"] < expected[code] else "current", "warning": None}
            rows.append(self._row(symbol, snap, meta, docs.get(symbol, {}), fx, settings)
                        | {"has_fundamentals": symbol in docs})
        return rows

    def home(self):
        """Home page summary, from data already downloaded."""
        wanted = self.symbols_for([*LISTS, "watchlist"])
        rows = self.cached_rows(set(wanted))
        fresh = [r for r in rows if r["status"] != "stale"]
        # Most heavily traded first: the easiest ones to act on. Not a ranking of quality.
        found = sorted((r for r in fresh if r["setups"]), key=lambda r: -(r["dollar_volume"] or 0))
        with self.db.connect() as con:
            trades = [dict(r) for r in con.execute("SELECT * FROM executions ORDER BY date DESC, id DESC LIMIT 5")]
        now = self.data.now()
        return {"markets": [{"name": n, **clock.session_status(c, now)} for n, c in (("US", "XNYS"), ("TSX", "XTSE"))],
                "data": {"universe": len(wanted), "downloaded": len(rows), "stale": len(rows) - len(fresh)},
                "setups": {s: [r for r in found if s in r["setups"]] for s in ("breakout", "pullback")},
                "trades": trades}

    def symbols_for(self, lists):
        out = [s for s, u in UNIVERSE.items() if u["list"] in lists]
        if "watchlist" in lists:
            with self.db.connect() as con:
                out += [r["symbol"] for r in con.execute("SELECT symbol FROM watchlist ORDER BY symbol")]
        return list(dict.fromkeys(out))

    def screen(self, q):
        wanted = self.symbols_for(q.lists)
        rows = self.cached_rows(set(wanted))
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


class Scan:
    """Background download of a stock list. Safe to stop and restart: finished tickers stay cached."""

    def __init__(self, research):
        self.research, self.lock, self.stop = research, threading.Lock(), threading.Event()
        self.state = {"running": False, "done": 0, "total": 0, "current": None, "failed": [], "message": None}

    def start(self, lists):
        with self.lock:
            if self.state["running"]:
                return False
            symbols = self.research.symbols_for(lists)
            self.stop.clear()
            self.state = {"running": True, "done": 0, "total": len(symbols), "current": None, "failed": [], "message": None}
            threading.Thread(target=self._run, args=(symbols,), daemon=True).start()
            return True

    def _run(self, symbols):
        st, data, in_a_row = self.state, self.research.data, 0
        try:
            for s in symbols:
                if self.stop.is_set():
                    st["message"] = "Stopped. Downloaded data is kept."
                    break
                st["current"] = s
                try:
                    _, meta = self.research.snapshot(s, intraday=False)
                    statements = data.statements(s)
                    warning = meta["warning"] or statements["warning"]
                except NotFound as e:
                    warning, in_a_row = str(e), 0  # the source is fine; this ticker is not
                    st["failed"].append({"symbol": s, "error": warning})
                    st["done"] += 1
                    continue
                except ProviderError as e:
                    warning = str(e)
                if warning:
                    st["failed"].append({"symbol": s, "error": warning})
                    in_a_row += 1
                else:
                    in_a_row = 0
                st["done"] += 1
                if data.rate_limited() or in_a_row >= 5:
                    st["message"] = f"Paused early because the source stopped answering: {warning}. Try again later; progress is kept."
                    break
            else:
                st["message"] = "Finished."
        except Exception as e:  # never leave the screen saying "running" after a crash
            st["message"] = f"Stopped by an error: {type(e).__name__}: {e}"
            raise
        finally:
            st["running"], st["current"] = False, None
