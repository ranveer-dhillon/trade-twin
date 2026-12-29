"""Joins prices, technicals and fundamentals into rows. Shared by every feature that shows a ticker."""
import json
from datetime import date
from functools import lru_cache

from . import bars as bars_mod, market_clock as clock, metrics, settings as settings_mod, technicals
from .data import inactive_note, is_inactive
from .listings import LISTS, UNIVERSE, market_of
from .providers.base import NotFound, ProviderError
from .scan import Scan
from .symbols import calendar_code, tradingview_url


# Stored documents parsed once per content, so a new download is read afresh. Callers must not change them.
parsed = lru_cache(maxsize=4096)(json.loads)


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
        done = bars_mod.completed(bars, symbol, meta["fetched_at"])
        snap = technicals.summarize(done if len(done) else bars)
        with self.db.connect() as con:
            con.execute("INSERT OR REPLACE INTO snapshots VALUES (?,?,?)", (symbol, version, json.dumps(snap)))
        return snap

    # -- ratios -----------------------------------------------------------------
    def _fx(self):
        try:
            return self.data.fx()[0]
        except ProviderError:
            return {"CAD": 1.0}  # same-currency ratios still work; the rest say why not

    def _metrics(self, statements, snap, meta, fx, **extra):
        return metrics.compute(statements, snap["close"], meta["currency"], snap["as_of"], fx,
                               self.data.now().date(), meta["dividends_ttm"], inactive=meta.get("inactive", False),
                               **extra)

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
        period = max((p[-1]["date"] for p in st.values()), default=None)
        old = bool(period) and (self.data.now().date() - date.fromisoformat(period)).days > metrics.STATEMENT_MAX_AGE
        return {"symbol": symbol, "name": meta["name"] or known.get("name"), "sector": known.get("sector"),
                "market": market_of(symbol), "kind": meta["kind"], "currency": meta["currency"], "status": meta["status"],
                "inactive": meta["inactive"],
                "fetched_at": meta["fetched_at"], "warning": meta["warning"] or warning,
                "tradingview_url": tradingview_url(symbol, meta["exchange"]),
                "statement_period": period, "statement_old": old,
                "setups": technicals.setups(snap, settings), **snap, **{k: v["value"] for k, v in values.items()}}

    # -- downloaded data ---------------------------------------------------------
    def cached_rows(self, symbols):
        """Rows from downloaded data only; never touches the network for prices or statements."""
        with self.db.connect() as con:
            metas = {r["symbol"]: dict(r) for r in con.execute("SELECT * FROM series_meta") if r["symbol"] in symbols}
            snaps = {r["symbol"]: parsed(r["value"]) for r in con.execute("SELECT * FROM snapshots")
                     if r["symbol"] in metas
                     and r["version"] == f"{technicals.VERSION}|{metas[r['symbol']]['fetched_at']}"}
            docs = {r["key"][11:]: parsed(r["value"]) for r in
                    con.execute("SELECT key, value FROM kv_cache WHERE key LIKE 'statements:%'")}
            gone = {r["key"][8:]: parsed(r["value"]).get("gone_at") for r in
                    con.execute("SELECT key, value FROM kv_cache WHERE key LIKE 'history:%'")}
        fx, settings, expected = self._fx(), settings_mod.load(self.db), {}
        rows = []
        for symbol, meta in metas.items():
            snap = snaps.get(symbol)
            if snap is None:  # prices were loaded on the chart page only
                snap = self._snapshot(symbol, self.data.cached(symbol)[0], meta)
            code = calendar_code(symbol)
            if code not in expected:
                expected[code] = clock.last_completed_session(code, self.data.now())
            inactive = is_inactive(symbol, snap["as_of"], gone.get(symbol) or meta["fetched_at"])
            meta |= {"status": "stale" if inactive or snap["as_of"] < expected[code] else "current",
                     "inactive": inactive, "warning": inactive_note(snap["as_of"]) if inactive else None}
            rows.append(self._row(symbol, snap, meta, docs.get(symbol, {}), fx, settings)
                        | {"has_fundamentals": symbol in docs})
        return rows

    def symbols_for(self, lists):
        """"watchlist" means every ticker on any of the user's watchlists."""
        out = [s for s, u in UNIVERSE.items() if u["list"] in lists]
        if "watchlist" in lists:
            with self.db.connect() as con:
                out += [r["symbol"] for r in con.execute("SELECT DISTINCT symbol FROM watchlist_items ORDER BY symbol")]
        return list(dict.fromkeys(out))
