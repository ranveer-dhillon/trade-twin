"""Cached access to every source. Serves old data labelled stale, never invented data."""
import json
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pandas as pd

from . import market_clock as clock
from .providers import reference as ref
from .providers.base import DailySeries, NotFound, ProviderError, RateLimited
from .symbols import calendar_code

REFRESH = timedelta(minutes=15)
ERROR_COOLDOWN = timedelta(minutes=2)
RATE_COOLDOWN = timedelta(minutes=15)
MIN_GAP = 0.5  # seconds between Yahoo requests
FUNDAMENTALS_TTL = timedelta(days=7)
ESTIMATES_TTL = timedelta(days=1)
FX_MAX_AGE_DAYS = 5  # covers a long weekend


def utcnow():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.isoformat(timespec="seconds")


class DataService:
    def __init__(self, db, providers, settings, now=utcnow, statements=None, estimates=None):
        self.db, self.providers, self.settings, self.now = db, providers, settings, now
        self._statements, self._estimates = statements, estimates
        self._fetch_lock = threading.Lock()  # serialises upstream calls: polite to Yahoo
        self._last_call = 0.0
        self._cooldown = {}  # key -> (until, message)

    # -- prices ---------------------------------------------------------------
    def daily(self, symbol, intraday=True):
        """Returns (bars, meta). Raises ProviderError only when nothing is cached.
        intraday=False refetches only when a completed session is missing."""
        warning, cached = None, self._load(symbol)
        if self._needs_refresh(symbol, cached, intraday):
            with self._fetch_lock:
                cached = self._load(symbol)  # another request may have just fetched it
                if self._needs_refresh(symbol, cached, intraday):
                    try:
                        self._store(symbol, self._fetch(symbol))
                        cached = self._load(symbol)
                    except ProviderError as e:
                        if cached is None:
                            raise
                        warning = f"Refresh failed, showing cached data. {e}"
        bars, meta = cached
        return bars, self._describe(symbol, bars, meta, warning)

    def _needs_refresh(self, symbol, cached, intraday):
        if cached is None:
            return True
        bars, meta = cached
        if self.now() - datetime.fromisoformat(meta["fetched_at"]) < REFRESH:
            return False
        code = calendar_code(symbol)
        return (intraday and clock.is_open(code, self.now())) or self._is_stale(code, bars, meta)

    def _is_stale(self, code, bars, meta):
        done = bars.index[-1]
        if not clock.bar_is_complete(code, done, meta["fetched_at"]):
            done = bars.index[-2] if len(bars) > 1 else ""
        return done < clock.last_completed_session(code, self.now())

    def _describe(self, symbol, bars, meta, warning):
        code = calendar_code(symbol)
        partial = not clock.bar_is_complete(code, bars.index[-1], meta["fetched_at"])
        stale = self._is_stale(code, bars, meta)
        return {**meta, "symbol": symbol, "last_bar": bars.index[-1], "partial_last_bar": partial,
                "status": "stale" if stale else "delayed" if partial else "current",
                "expected_session": clock.last_completed_session(code, self.now()), "warning": warning}

    def rate_limited(self):
        until = self._cooldown.get("rate", (None,))[0]
        return bool(until and self.now() < until)

    def _check_cooldown(self, key):
        until, msg = self._cooldown.get(key, (None, None))
        if until and self.now() < until:
            wait = int((until - self.now()).total_seconds() // 60) + 1
            raise ProviderError(f"{msg} (next try in about {wait} min)")

    @contextmanager
    def _spaced(self):
        """Keep a minimum gap between Yahoo requests. Hold _fetch_lock first."""
        time.sleep(max(0, MIN_GAP - (time.monotonic() - self._last_call)))
        try:
            yield
        finally:
            self._last_call = time.monotonic()

    def _fetch(self, symbol) -> DailySeries:
        s = self.settings()
        names = [s.price_provider]
        if s.use_fallback_provider:
            names += [n for n in self.providers if n != s.price_provider]
        self._check_cooldown("rate")
        self._check_cooldown(symbol)
        errors = []
        for name in names:
            try:
                with self._spaced():
                    series = self.providers[name].daily(symbol, s.history_years)
                self.db.log_source(name, iso(self.now()))
                return series
            except RateLimited as e:
                # Both providers share Yahoo's limit, so trying the next one only makes it worse.
                self.db.log_source(name, iso(self.now()), e)
                self._cooldown["rate"] = (self.now() + RATE_COOLDOWN, str(e))
                raise
            except NotFound as e:
                self.db.log_source(name, iso(self.now()))  # the source itself worked
                errors.append(e)
                break
            except ProviderError as e:
                self.db.log_source(name, iso(self.now()), e)
                errors.append(e)
        self._cooldown[symbol] = (self.now() + ERROR_COOLDOWN, str(errors[-1]))
        raise errors[-1]

    def _store(self, symbol, series):
        """Replace the whole history: a split rewrites every past price."""
        df = series.bars.astype(object).where(series.bars.notna(), None)
        rows = [(symbol, d, *vals) for d, vals in zip(df.index, df.itertuples(index=False, name=None))]
        with self.db.connect() as con:
            con.execute("DELETE FROM bars WHERE symbol=?", (symbol,))
            con.executemany("INSERT INTO bars (symbol,date,open,high,low,close,adj_close,volume)"
                            " VALUES (?,?,?,?,?,?,?,?)", rows)
            con.execute("INSERT OR REPLACE INTO series_meta (symbol,provider,fetched_at,name,currency,"
                        "exchange,kind,dividends_ttm) VALUES (?,?,?,?,?,?,?,?)",
                        (symbol, series.provider, iso(self.now()), series.name, series.currency,
                         series.exchange, series.kind, series.dividends_ttm))

    def _load(self, symbol):
        with self.db.connect() as con:
            meta = con.execute("SELECT * FROM series_meta WHERE symbol=?", (symbol,)).fetchone()
            if not meta:
                return None
            rows = con.execute("SELECT date,open,high,low,close,adj_close,volume FROM bars"
                               " WHERE symbol=? ORDER BY date", (symbol,)).fetchall()
        bars = pd.DataFrame([tuple(r) for r in rows],
                            columns=["date", "open", "high", "low", "close", "adj_close", "volume"])
        return bars.set_index("date").astype(float), dict(meta)

    def cached(self, symbol):
        """(bars, meta) already downloaded, or None. Never touches the network."""
        return self._load(symbol)

    def yahoo(self, loader):
        """Run any other request to Yahoo's data endpoints: spaced, and paused after a rate limit."""
        with self._fetch_lock:
            self._check_cooldown("rate")
            try:
                with self._spaced():
                    return loader()
            except RateLimited as e:
                self._cooldown["rate"] = (self.now() + RATE_COOLDOWN, str(e))
                raise

    # -- fundamentals ----------------------------------------------------------
    def statements(self, symbol):
        """Reported figures. An empty value means the source has none (an ETF, for example)."""
        def load():
            return self.yahoo(lambda: self._statements(symbol))
        return self.reference(f"statements:{symbol}", "yahoo_fundamentals", load, FUNDAMENTALS_TTL)

    def estimates(self, symbol):
        """Analyst and short-interest data. Its login token is limited separately from prices,
        so a refusal here must not pause price requests."""
        def load():
            with self._fetch_lock:
                self._check_cooldown("estimates")
                try:
                    with self._spaced():
                        return self._estimates(symbol)
                except NotFound:
                    raise
                except ProviderError as e:
                    self._cooldown["estimates"] = (self.now() + RATE_COOLDOWN, str(e))
                    raise
        return self.reference(f"estimates:{symbol}", "yahoo_estimates", load, ESTIMATES_TTL)

    def fx(self):
        """{currency: CAD per unit}, leaving out anything too old to use, plus its document."""
        doc = self.reference("boc_rates", "bank_of_canada", ref.boc_rates, timedelta(hours=1))
        oldest = (self.now().date() - timedelta(days=FX_MAX_AGE_DAYS)).isoformat()
        return {"CAD": 1.0} | {c: r["cad"] for c, r in doc["value"].items() if r["date"] >= oldest}, doc

    # -- small reference documents --------------------------------------------
    def reference(self, key, source, loader, ttl):
        with self.db.connect() as con:
            row = con.execute("SELECT * FROM kv_cache WHERE key=?", (key,)).fetchone()
        old = row and {"value": json.loads(row["value"]), "source": row["source"],
                       "fetched_at": row["fetched_at"], "stale": False, "warning": None}
        if old and self.now() - datetime.fromisoformat(old["fetched_at"]) < ttl:
            return old
        try:
            self._check_cooldown(key)
            value = loader()
        except ProviderError as e:
            if key not in self._cooldown or self._cooldown[key][0] <= self.now():
                self.db.log_source(source, iso(self.now()), e)
                self._cooldown[key] = (self.now() + ERROR_COOLDOWN, str(e))
            if old:
                return {**old, "stale": True, "warning": f"Refresh failed. {e}"}
            raise
        at = iso(self.now())
        self.db.log_source(source, at)
        with self.db.connect() as con:
            con.execute("INSERT OR REPLACE INTO kv_cache VALUES (?,?,?,?)",
                        (key, json.dumps(value), source, at))
        return {"value": value, "source": source, "fetched_at": at, "stale": False, "warning": None}
