"""Cached access to every source. Serves old data labelled stale, never invented data."""
import json
import random
import threading
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import pandas as pd

from . import bars as bars_mod, market_clock as clock
from .listings import UNIVERSE
from .providers import reference as ref
from .providers.base import NotFound, ProviderError, RateLimited, Rejected, Transient, sum_ttm
from .symbols import calendar_code

REFRESH = timedelta(minutes=15)
ERROR_COOLDOWN = timedelta(minutes=2)
REJECT_COOLDOWN = timedelta(hours=1)
RATE_COOLDOWN = timedelta(minutes=15)
MIN_GAP = 0.5  # seconds between Yahoo requests
IN_FLIGHT = 2
TRIES = 2
BACKOFF = 1.0  # seconds, doubled per retry, plus up to as much again at random
FUNDAMENTALS_TTL = timedelta(days=7)
ESTIMATES_TTL = timedelta(days=1)
FX_MAX_AGE_DAYS = 5  # covers a long weekend

# Incremental updates
OVERLAP_DAYS = 14
DIVIDEND_DAYS = 400  # enough to add up a year of dividends
MAX_GAP_DAYS = 90
MIN_HISTORY = 30
PRICE_TOLERANCE = 0.005  # closed bars get small corrections; a split moves them far more
ADJUST_TOLERANCE = 0.0005  # a new dividend rescales every earlier adjusted close
SHORT_REPLY = 0.9  # a full reply must hold this share of the stored days

INACTIVE_AFTER = 10  # sessions without a new bar
INACTIVE_RECHECK = timedelta(days=7)


def utcnow():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.isoformat(timespec="seconds")


@lru_cache(maxsize=8192)  # asked for every ticker on each scan, and the answer cannot change
def is_inactive(symbol, last_bar, checked_at):
    """True when the source, asked at checked_at (ISO), had nothing newer than last_bar for many sessions."""
    return clock.sessions_behind(calendar_code(symbol), last_bar, datetime.fromisoformat(checked_at)) > INACTIVE_AFTER


def inactive_note(last_bar):
    return f"No new prices since {last_bar}. It may be delisted or halted."


class DataService:
    def __init__(self, db, providers, settings, now=utcnow, statements=None, estimates=None):
        self.db, self.providers, self.settings, self.now = db, providers, settings, now
        self._statements, self._estimates = statements, estimates
        self.sleep = time.sleep
        self._guard = threading.Lock()  # protects _locks and _next; never held over a request
        self._locks = {}  # symbol -> lock: one download per ticker
        self._slots = threading.BoundedSemaphore(IN_FLIGHT)
        self._next = 0.0
        self._cooldown = {}  # key -> (until, message, error class)

    # -- prices ---------------------------------------------------------------
    def daily(self, symbol, intraday=True, force=False):
        """Returns (bars, meta). Raises ProviderError only when nothing is cached.
        intraday=False refetches only when a completed session is missing.
        force=True refetches now; only the rate-limit pause still applies."""
        warning, rejected, cached = None, False, self._load(symbol)
        if force or self._needs_refresh(symbol, cached, intraday):
            with self._lock(symbol):
                cached = self._load(symbol)  # another request may have just fetched it
                if force or self._needs_refresh(symbol, cached, intraday):
                    try:
                        self._refresh(symbol, cached, force)
                        cached = self._load(symbol)
                    except ProviderError as e:
                        if cached is None:
                            raise
                        warning = f"Refresh failed, showing cached data. {e}"
                        rejected = isinstance(e, Rejected)
        bars, meta = cached
        meta = self._describe(symbol, bars, meta, warning)
        if rejected:
            meta["status"] = "stale"
        return bars, meta

    def _lock(self, symbol):
        with self._guard:
            return self._locks.setdefault(symbol, threading.Lock())

    def _needs_refresh(self, symbol, cached, intraday):
        if cached is None:
            return True
        bars, meta = cached
        if self.now() - datetime.fromisoformat(meta["fetched_at"]) < REFRESH:
            return False
        code = calendar_code(symbol)
        if not ((intraday and clock.is_open(code, self.now())) or self._is_stale(code, bars, meta)):
            return False
        checked = self._history(symbol).get("gone_at") or meta["fetched_at"]
        return not (self.now() - datetime.fromisoformat(checked) < INACTIVE_RECHECK
                    and is_inactive(symbol, bars.index[-1], checked))

    def _is_stale(self, code, bars, meta):
        done = bars.index[-1]
        if not clock.bar_is_complete(code, done, meta["fetched_at"]):
            done = bars.index[-2] if len(bars) > 1 else ""
        return done < clock.last_completed_session(code, self.now())

    def _describe(self, symbol, bars, meta, warning):
        code, last = calendar_code(symbol), bars.index[-1]
        partial = not clock.bar_is_complete(code, last, meta["fetched_at"])
        inactive = is_inactive(symbol, last, self._history(symbol).get("gone_at") or meta["fetched_at"])
        stale = inactive or self._is_stale(code, bars, meta)
        return {**meta, "symbol": symbol, "last_bar": last, "partial_last_bar": partial,
                "status": "stale" if stale else "delayed" if partial else "current",
                "inactive": inactive, "session": clock.session_state(code, self.now()),
                "expected_session": clock.last_completed_session(code, self.now()),
                "warning": inactive_note(last) if inactive else warning}

    def overview(self):
        """State of every downloaded ticker, without loading its history."""
        with self.db.connect() as con:
            metas = {r["symbol"]: r["fetched_at"] for r in con.execute("SELECT symbol, fetched_at FROM series_meta")}
            spans = {r[0]: (r[1], r[2]) for r in con.execute("SELECT symbol, MAX(date), COUNT(*) FROM bars GROUP BY symbol")}
            gone = {r["key"][8:]: json.loads(r["value"]).get("gone_at") for r in
                    con.execute("SELECT key, value FROM kv_cache WHERE key LIKE 'history:%'")}
            out, expected, now = {}, {}, self.now()
            for symbol, fetched_at in metas.items():
                if symbol not in spans:
                    continue
                last, count = spans[symbol]
                code = calendar_code(symbol)
                if code not in expected:
                    expected[code] = clock.last_completed_session(code, now)
                done, partial = last, not clock.bar_is_complete(code, last, fetched_at)
                if partial:
                    row = con.execute("SELECT MAX(date) FROM bars WHERE symbol=? AND date<?", (symbol, last)).fetchone()
                    done = row[0] or ""
                inactive = is_inactive(symbol, last, gone.get(symbol) or fetched_at)
                missing = done < expected[code]
                out[symbol] = {"last_bar": last, "bars": count, "fetched_at": fetched_at, "missing_session": missing,
                               "inactive": inactive, "checked_at": gone.get(symbol) or fetched_at,
                               "status": "stale" if inactive or missing else "delayed" if partial else "current"}
        return out

    def rate_limited(self):
        until = self._cooldown.get("rate", (None,))[0]
        return bool(until and self.now() < until)

    def _check_cooldown(self, key):
        until, msg, error = self._cooldown.get(key, (None, None, None))
        if until and self.now() < until:
            if error is NotFound:  # still unknown, not an outage
                raise NotFound(msg)
            wait = int((until - self.now()).total_seconds() // 60) + 1
            raise error(f"{msg} (next try in about {wait} min)")

    def _pause(self, key, error, how_long):
        self._cooldown[key] = (self.now() + how_long, str(error), type(error))

    def _space(self):
        """Keep a minimum gap between the starts of requests."""
        with self._guard:
            at = max(time.monotonic(), self._next)
            self._next = at + MIN_GAP
        wait = at - time.monotonic()
        if wait > 0:
            time.sleep(wait)

    def _call(self, loader, gate="rate"):
        """One upstream request: limited concurrency, spacing, and a retry for transient errors."""
        for attempt in range(TRIES):
            with self._slots:
                self._space()
                self._check_cooldown(gate)  # another request may have been refused while we waited
                try:
                    return loader()
                except Transient:
                    if attempt == TRIES - 1:
                        raise
            self.sleep(BACKOFF * 2 ** attempt * (1 + random.random()))

    def _refresh(self, symbol, cached, force):
        s = self.settings()
        names = [s.price_provider]
        if s.use_fallback_provider:
            names += [n for n in self.providers if n != s.price_provider]
        self._check_cooldown("rate")
        if not force:
            self._check_cooldown(symbol)
        errors = []
        for name in names:
            try:
                self._store(symbol, *self._download(self.providers[name], symbol, s.history_years, cached))
                self.db.log_source(name, iso(self.now()))
                self._record(symbol)
                self._cooldown.pop(symbol, None)
                return
            except RateLimited as e:
                # Both providers share Yahoo's limit, so trying the next one only makes it worse.
                self.db.log_source(name, iso(self.now()), e)
                self._pause("rate", e, RATE_COOLDOWN)
                raise
            except NotFound as e:
                self.db.log_source(name, iso(self.now()))  # the source itself worked
                errors.append(e)
                break
            except ProviderError as e:
                self.db.log_source(name, iso(self.now()), e)
                errors.append(e)
        error = errors[-1]
        self._pause(symbol, error, REJECT_COOLDOWN if isinstance(error, Rejected) else ERROR_COOLDOWN)
        if cached or symbol in UNIVERSE:  # not for a mistyped ticker
            self._record(symbol, error)
        if cached and isinstance(error, NotFound):
            self._save_history(symbol, self._history(symbol) | {"gone_at": iso(self.now())})
        raise error

    def _download(self, provider, symbol, years, cached):
        """(series, history document, keep_through). keep_through None means replace everything."""
        if cached and hasattr(provider, "recent"):
            update = self._incremental(provider, symbol, years, cached)
            if update:
                return update
        series = self._call(lambda: provider.daily(symbol, years))
        if cached:
            self._check_replacement(symbol, series, years, cached)
        paid = None if series.dividends is None else _recent_dividends(series.dividends, series.bars.index[-1])
        return series, {"years": years, "dividends": paid}, None

    def _incremental(self, provider, symbol, years, cached):
        """Fetch recent bars only. None when the whole history has to be downloaded again."""
        bars, meta = cached
        done = bars_mod.completed(bars, symbol, meta["fetched_at"])
        history = self._history(symbol)
        oldest = (self.now() - timedelta(days=MAX_GAP_DAYS)).date().isoformat()
        if len(done) < MIN_HISTORY or done.index[-1] < oldest or history.get("years", years) != years:
            return None
        anchor, known = done.index[-1], history.get("dividends")
        back = OVERLAP_DAYS if known is not None else DIVIDEND_DAYS
        start = (pd.Timestamp(anchor) - pd.Timedelta(days=back)).strftime("%Y-%m-%d")
        try:
            series = self._call(lambda: provider.recent(symbol, start))
        except NotFound:
            return None
        new = series.bars
        if new.index[-1] < anchor:
            raise Rejected(f"The reply ends {new.index[-1]}, before the stored history. Kept the stored prices.")
        common = done.index.intersection(new.index)
        expected = int((done.index >= start).sum())
        if len(common) < max(min(3, expected), SHORT_REPLY * expected - 2):
            return None
        old, fresh = done.loc[common], new.loc[common]
        prices = ["open", "high", "low", "close"]
        if ((fresh[prices] / old[prices] - 1).abs() > PRICE_TOLERANCE).any().any():
            return None  # split or restatement
        factor = (fresh.adj_close / fresh.close) / (old.adj_close / old.close) - 1
        if (factor.abs() > ADJUST_TOLERANCE).any():
            return None
        series.name, series.currency = series.name or meta["name"], series.currency or meta["currency"]
        series.exchange, series.kind = series.exchange or meta["exchange"], series.kind or meta["kind"]
        if series.dividends is None:
            paid = known
            if series.dividends_ttm is None:
                series.dividends_ttm = meta["dividends_ttm"]
        else:
            paid = _recent_dividends([d for d in known or [] if d[0] < start] + list(series.dividends), new.index[-1])
            series.dividends_ttm = sum_ttm(paid, new.index[-1])
        return series, {"years": years, "dividends": paid}, anchor

    def _check_replacement(self, symbol, series, years, cached):
        """A full download must not throw away history that was already there."""
        bars, meta = cached
        done = bars_mod.completed(bars, symbol, meta["fetched_at"])
        if not len(done):
            return
        new = series.bars
        if new.index[-1] < done.index[-1]:
            raise Rejected(f"The reply ends {new.index[-1]}, before the stored history. Kept the stored prices.")
        expected = int((done.index >= self._cutoff(years)).sum())
        if len(new) < SHORT_REPLY * expected - 2:
            raise Rejected(f"The reply has {len(new)} days, against {expected} stored. Kept the stored prices.")

    def _cutoff(self, years):
        return (pd.Timestamp(self.now()) - pd.DateOffset(years=years)).strftime("%Y-%m-%d")

    def _store(self, symbol, series, history, keep_through):
        """Full download: replace everything, since a split rewrites every past price.
        Update: replace from the first new bar, and drop any unfinished bar after keep_through."""
        df = series.bars.astype(object).where(series.bars.notna(), None)
        rows = [(symbol, d, *vals) for d, vals in zip(df.index, df.itertuples(index=False, name=None))]
        with self.db.connect() as con:
            if keep_through is None:
                con.execute("DELETE FROM bars WHERE symbol=?", (symbol,))
            else:
                con.execute("DELETE FROM bars WHERE symbol=? AND (date>? OR date<?)",
                            (symbol, keep_through, self._cutoff(history["years"])))
            con.executemany("INSERT OR REPLACE INTO bars (symbol,date,open,high,low,close,adj_close,volume)"
                            " VALUES (?,?,?,?,?,?,?,?)", rows)
            con.execute("INSERT OR REPLACE INTO series_meta (symbol,provider,fetched_at,name,currency,"
                        "exchange,kind,dividends_ttm) VALUES (?,?,?,?,?,?,?,?)",
                        (symbol, series.provider, iso(self.now()), series.name, series.currency,
                         series.exchange, series.kind, series.dividends_ttm))
        self._save_history(symbol, history)

    def _history(self, symbol):
        """How a ticker's history was downloaded: {years, dividends, gone_at}."""
        with self.db.connect() as con:
            row = con.execute("SELECT value FROM kv_cache WHERE key=?", (f"history:{symbol}",)).fetchone()
        return json.loads(row["value"]) if row else {}

    def _save_history(self, symbol, value):
        with self.db.connect() as con:
            con.execute("INSERT OR REPLACE INTO kv_cache VALUES (?,?,?,?)",
                        (f"history:{symbol}", json.dumps(value), "download", iso(self.now())))

    def _record(self, symbol, error=None):
        at = iso(self.now())
        with self.db.connect() as con:
            con.execute("INSERT OR IGNORE INTO ticker_health (symbol) VALUES (?)", (symbol,))
            if error is None:
                con.execute("UPDATE ticker_health SET last_success_at=?, failure_count=0 WHERE symbol=?", (at, symbol))
            else:
                con.execute("UPDATE ticker_health SET last_error_at=?, last_error=?, failure_count=failure_count+1"
                            " WHERE symbol=?", (at, str(error)[:300], symbol))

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
        self._check_cooldown("rate")
        try:
            return self._call(loader)
        except RateLimited as e:
            self._pause("rate", e, RATE_COOLDOWN)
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
            self._check_cooldown("estimates")
            try:
                return self._call(lambda: self._estimates(symbol), gate="estimates")
            except NotFound:
                raise
            except ProviderError as e:
                self._pause("estimates", e, RATE_COOLDOWN)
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
                self._pause(key, e, ERROR_COOLDOWN)
            if old:
                return {**old, "stale": True, "warning": f"Refresh failed. {e}"}
            raise
        at = iso(self.now())
        self.db.log_source(source, at)
        with self.db.connect() as con:
            con.execute("INSERT OR REPLACE INTO kv_cache VALUES (?,?,?,?)",
                        (key, json.dumps(value), source, at))
        return {"value": value, "source": source, "fetched_at": at, "stale": False, "warning": None}


def _recent_dividends(paid, last_bar):
    start = (pd.Timestamp(last_bar) - pd.Timedelta(days=DIVIDEND_DAYS)).strftime("%Y-%m-%d")
    return [[d, a] for d, a in paid if d > start]
