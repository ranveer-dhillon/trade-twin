"""Price downloads: incremental updates, rejected replies, concurrency, the refresh job and health.
Synthetic data only; no test touches the network."""
import threading
import time
from datetime import timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import data as data_mod, market_clock as clock
from app.main import create_app
from app.providers.base import DailySeries, NotFound, ProviderError, RateLimited, Transient
from tests.test_m1 import Env, make_bars, no_wait, utc  # noqa: F401

NOW = "2026-12-24T22:00"  # after the close of 12-24; the next session is 12-28


class Source:
    """Fake upstream with full and recent downloads. `bars` is what it holds for every ticker."""

    def __init__(self, bars=None, name="yfinance", paid=()):
        self.name, self.bars, self.paid = name, bars, list(paid)
        self.fail, self.full, self.since, self.block = {}, [], [], {}
        self.active = self.peak = 0
        self.lock = threading.Lock()

    def _reply(self, symbol, bars):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            if symbol in self.block:
                self.block[symbol].wait(5)
            error = self.fail.get(symbol) or self.fail.get("*")
            if error:
                raise error
            if not len(bars):
                raise NotFound("nothing in range")
            paid = [(d, a) for d, a in self.paid if d >= bars.index[0]]
            return DailySeries(bars, self.name, symbol + " Inc", "USD", "NMS", "EQUITY",
                               data_mod.sum_ttm(paid, bars.index[-1]), paid)
        finally:
            with self.lock:
                self.active -= 1

    def daily(self, symbol, years):
        self.full.append(symbol)
        return self._reply(symbol, self.bars)

    def recent(self, symbol, start):
        self.since.append((symbol, start))
        return self._reply(symbol, self.bars[self.bars.index >= start])


class Full:
    """A provider without recent downloads."""

    def __init__(self, source):
        self.name, self.daily = source.name, source.daily


def history(end="2026-12-28", n=400):
    """One series; cut at earlier dates it gives what the source held then."""
    return make_bars(end, n)


def setup(tmp_path, paid=(), bars=None, now=NOW):
    all_bars = history() if bars is None else bars
    src = Source(all_bars[all_bars.index <= now[:10]], paid=paid)
    e = Env(tmp_path, src, now=now)
    e.data.sleep = lambda s: None
    e.data.daily("AAPL")
    return e, src, all_bars


def next_session(e, src, all_bars, change=None):
    e.t = utc("2026-12-28T22:00")
    src.bars = all_bars.copy() if change is None else change(all_bars.copy())
    return e.data.daily("AAPL")


# -- incremental updates
def test_update_fetches_recent_bars_and_appends(tmp_path):
    e, src, all_bars = setup(tmp_path)
    bars, meta = next_session(e, src, all_bars)
    assert src.full == ["AAPL"] and src.since == [("AAPL", "2026-12-10")]  # 14 days before the anchor
    assert meta["status"] == "current" and len(bars) == 400 and bars.index[-1] == "2026-12-28"
    assert bars.close.tolist() == pytest.approx(all_bars.close.tolist())


def test_split_during_update_reloads_everything(tmp_path):
    e, src, all_bars = setup(tmp_path)

    def split(b):
        b[["open", "high", "low", "close", "adj_close"]] /= 4
        return b
    bars, meta = next_session(e, src, all_bars, split)
    assert len(src.full) == 2 and meta["status"] == "current"
    assert bars.close.iloc[0] == pytest.approx(all_bars.close.iloc[0] / 4)


def test_new_dividend_rescaling_reloads(tmp_path):
    e, src, all_bars = setup(tmp_path)

    def paid(b):
        b.loc[b.index < "2026-12-28", "adj_close"] *= 0.995
        return b
    bars, _ = next_session(e, src, all_bars, paid)
    assert len(src.full) == 2 and bars.adj_close.iloc[0] == pytest.approx(all_bars.adj_close.iloc[0] * 0.995)


@pytest.mark.parametrize("factor,reloads", [(1.002, 1), (1.006, 2)])
def test_price_tolerance(tmp_path, factor, reloads):
    e, src, all_bars = setup(tmp_path)

    def revise(b):
        b.loc["2026-12-23", ["open", "high", "low", "close", "adj_close"]] *= factor
        b.loc["2026-12-24", "volume"] = 9e9
        return b
    bars, _ = next_session(e, src, all_bars, revise)
    assert len(src.full) == reloads
    assert bars.volume["2026-12-24"] == 9e9  # volume revisions are taken either way
    assert bars.close["2026-12-23"] == pytest.approx(all_bars.close["2026-12-23"] * factor)


def test_dividends_ttm_stays_right(tmp_path):
    paid = [("2025-12-26", 1.0), ("2026-03-30", 0.5), ("2026-12-28", 0.25)]
    e, src, all_bars = setup(tmp_path, paid=paid[:2])
    assert e.data.cached("AAPL")[1]["dividends_ttm"] == 1.5
    src.paid = paid
    assert next_session(e, src, all_bars)[1]["dividends_ttm"] == 0.75  # the oldest is now over a year old
    assert len(src.full) == 1


def test_first_update_of_an_older_download_asks_for_a_year_of_dividends(tmp_path):
    e, src, all_bars = setup(tmp_path, paid=[("2026-03-30", 0.5)])
    with e.data.db.connect() as con:
        con.execute("DELETE FROM kv_cache WHERE key='history:AAPL'")
    _, meta = next_session(e, src, all_bars)
    assert src.since == [("AAPL", "2025-11-19")] and meta["dividends_ttm"] == 0.5 and len(src.full) == 1


@pytest.mark.parametrize("why", ["gap", "years"])
def test_large_gap_or_new_history_length_reloads(tmp_path, why):
    e, src, all_bars = setup(tmp_path)
    if why == "years":
        with e.data.db.connect() as con:
            con.execute("INSERT INTO settings VALUES ('settings', '{\"history_years\": 2}')")
    else:
        all_bars = history("2027-04-01")
    e.t, src.bars = utc("2027-04-01T22:00" if why == "gap" else "2026-12-28T22:00"), all_bars
    e.data.daily("AAPL")
    assert len(src.full) == 2 and src.since == []


def test_unfinished_bar_is_replaced_after_the_close(tmp_path):
    all_bars = history()
    e, src, _ = setup(tmp_path, bars=all_bars)
    e.t = utc("2026-12-28T16:00")
    src.bars = all_bars.copy()
    src.bars.loc["2026-12-28", "close"] *= 1.03
    assert e.data.daily("AAPL")[1]["partial_last_bar"]
    bars, meta = next_session(e, src, all_bars)
    assert bars.close.iloc[-1] == pytest.approx(all_bars.close.iloc[-1]) and not meta["partial_last_bar"]
    assert len(src.full) == 1


# -- B1: a bad reply must not destroy history
def test_short_reply_is_rejected_and_old_data_marked_stale(tmp_path):
    src = Source(history(n=400)[:-1])
    e = Env(tmp_path, Full(src), now=NOW)
    e.data.daily("AAPL")
    e.t, src.bars = utc("2026-12-28T22:00"), history()[-1:]
    for _ in range(2):  # the second time comes from the cooldown
        bars, meta = e.data.daily("AAPL")
        assert len(bars) == 399 and meta["status"] == "stale" and "Kept the stored prices" in meta["warning"]
    assert len(src.full) == 2
    with e.data.db.connect() as con:
        assert con.execute("SELECT failure_count FROM ticker_health").fetchone()[0] == 1


def test_reply_ending_before_the_history_is_rejected(tmp_path):
    e, src, all_bars = setup(tmp_path)
    bars, meta = next_session(e, src, all_bars, lambda b: b[b.index < "2026-12-18"])
    assert bars.index[-1] == "2026-12-24" and meta["status"] == "stale" and "ends 2026-12-17" in meta["warning"]


def test_short_primary_reply_falls_back(tmp_path):
    a, b = Source(history()[:-1]), Source(history(), name="yahoo_chart")
    e = Env(tmp_path, a, b, now=NOW)  # default settings: yfinance, then the fallback
    e.data.daily("AAPL")
    a.bars = history()[-30:-20]
    e.t = utc("2026-12-28T22:00")
    bars, meta = e.data.daily("AAPL")
    assert meta["provider"] == "yahoo_chart" and meta["status"] == "current" and len(bars) == 400


# -- B3: concurrency and retries
def start(fn, *args):
    t = threading.Thread(target=fn, args=args, daemon=True)
    t.start()
    return t


def wait_until(test):
    deadline = time.monotonic() + 5
    while not test():
        assert time.monotonic() < deadline
        time.sleep(0.005)


def test_slow_ticker_does_not_delay_another(tmp_path):
    src = Source(history())
    e = Env(tmp_path, src)
    src.block["SLOW"] = threading.Event()
    first, second = start(e.data.daily, "SLOW"), start(e.data.daily, "SLOW")
    wait_until(lambda: src.active)
    e.data.daily("FAST")  # returns while SLOW is still waiting
    assert first.is_alive()
    src.block["SLOW"].set()
    first.join(5), second.join(5)
    assert src.full.count("SLOW") == 1 and src.full.count("FAST") == 1


def test_no_more_than_two_requests_at_once(tmp_path):
    src = Source(history())
    e = Env(tmp_path, src)
    gate = threading.Event()
    src.block = {s: gate for s in "ABCD"}
    threads = [start(e.data.daily, s) for s in "ABCD"]
    wait_until(lambda: src.active == 2)
    time.sleep(0.05)
    gate.set()
    for t in threads:
        t.join(5)
    assert src.peak == 2 and len(src.full) == 4


@pytest.mark.parametrize("error,calls", [(Transient("timeout"), 2), (RateLimited("slow down"), 1),
                                         (NotFound("none"), 1), (ProviderError("odd"), 1)])
def test_only_transient_errors_are_retried(tmp_path, error, calls):
    src = Source(history())
    src.fail["*"] = error
    e = Env(tmp_path, src)
    waits = []
    e.data.sleep = waits.append
    with pytest.raises(type(error)):
        e.data.daily("AAPL")
    assert len(src.full) == calls and len(waits) == calls - 1
    assert all(data_mod.BACKOFF <= w <= 2 * data_mod.BACKOFF for w in waits)


# -- B10
def test_not_found_stays_not_found(tmp_path):
    src = Source(history())
    src.fail["*"] = NotFound("Yahoo has no data for ZZZZ")
    e = Env(tmp_path, src)
    for _ in range(2):
        r = e.http.get("/api/chart/ZZZZ")
        assert r.status_code == 404 and r.json()["detail"] == "Yahoo has no data for ZZZZ"
    assert len(src.full) == 1
    with e.data.db.connect() as con:
        assert con.execute("SELECT count(*) FROM ticker_health").fetchone()[0] == 0


# -- B6, B7
def test_sessions_behind_and_state():
    assert clock.sessions_behind("XNYS", "2026-12-24", utc("2026-12-28T22:00")) == 1
    assert clock.sessions_behind("XNYS", "2026-12-28", utc("2026-12-28T22:00")) == 0
    for at, want in (("2026-12-29T08:40", "pre"), ("2026-12-29T15:00", "open"), ("2026-12-29T23:00", "closed"),
                     ("2026-12-27T15:00", "closed")):
        assert clock.session_state("XNYS", utc(at)) == want


def test_delisted_ticker_says_so_and_is_not_retried(tmp_path):
    src = Source(history("2026-09-04", 60))
    e = Env(tmp_path, src, now="2026-12-28T22:00")
    meta = e.data.daily("ARX.TO")[1]
    assert meta["inactive"] and meta["status"] == "stale"
    assert meta["warning"] == "No new prices since 2026-09-04. It may be delisted or halted."
    e.t += timedelta(days=3)
    assert e.data.daily("ARX.TO")[1]["inactive"] and len(src.full) == 1
    e.t += timedelta(days=5)
    e.data.daily("ARX.TO")
    assert len(src.full) == 2


def test_cached_ticker_that_disappears_becomes_inactive(tmp_path):
    e, src, _ = setup(tmp_path)
    src.fail["*"] = NotFound("gone")
    e.t = utc("2027-02-01T22:00")
    assert e.data.daily("AAPL")[1]["inactive"]
    calls = len(src.full) + len(src.since)
    e.t += timedelta(days=1)
    e.data.daily("AAPL")
    assert len(src.full) + len(src.since) == calls


def test_old_data_that_was_never_refreshed_is_not_called_delisted(tmp_path):
    e, src, _ = setup(tmp_path)
    src.fail["*"] = ProviderError("down")
    e.t = utc("2027-02-01T22:00")
    meta = e.data.daily("AAPL")[1]
    assert not meta["inactive"] and meta["status"] == "stale" and "down" in meta["warning"]


def test_pre_market_bar_is_not_called_open(tmp_path):
    src = Source(history("2026-12-29"))
    e = Env(tmp_path, src, now="2026-12-29T08:53")
    meta = e.data.daily("^VIX")[1]
    assert meta["partial_last_bar"] and meta["session"] == "pre" and meta["status"] == "delayed"


# -- B2: automatic refresh
def market(tmp_path, symbols=("AAA", "BBB", "CCC", "DDD")):
    src = Source(history()[:-1])
    e = Env(tmp_path, src, now=NOW)
    for s in symbols:
        e.data.daily(s)
        e.t += timedelta(seconds=1)
    src.full.clear()
    e.t, src.bars = utc("2026-12-28T22:00"), history()
    app_scan = e.http.app.state.research.scan
    return e, src, app_scan


def test_refresh_puts_held_and_watched_first(tmp_path):
    e, src, scan = market(tmp_path)
    assert scan.due() == ["AAA", "BBB", "CCC", "DDD"]
    with e.data.db.connect() as con:
        con.execute("INSERT INTO watchlist_items VALUES (1, 'DDD', 0, '', 't')")
        con.execute("INSERT INTO executions (symbol,date,side,price,shares) VALUES ('CCC','2026-12-01','entry',1,1)")
        con.execute("INSERT INTO executions (symbol,date,side,price,shares) VALUES ('BBB','2026-12-01','entry',1,1)")
        con.execute("INSERT INTO executions (symbol,date,side,price,shares) VALUES ('BBB','2026-12-02','exit',1,1)")
    assert scan.due() == ["CCC", "DDD", "AAA", "BBB"]
    rows = e.http.app.state.research.cached_rows({"AAA"})
    assert rows[0]["status"] == "stale" and rows[0]["close"]  # usable until refreshed
    scan.refresh_due()
    assert [s for s, _ in src.since] == ["CCC", "DDD", "AAA", "BBB"] and src.full == []
    assert scan.auto["done"] == 4 and scan.auto["message"] == "Finished." and not scan.auto["running"]
    assert scan.due() == []
    assert e.http.get("/api/scan").json()["auto"]["finished_at"]


def test_rate_limit_stops_the_refresh_and_it_resumes(tmp_path):
    e, src, scan = market(tmp_path)
    src.fail["BBB"] = RateLimited("slow down")
    scan.refresh_due()
    assert [s for s, _ in src.since] == ["AAA", "BBB"] and "slow down" in scan.auto["message"]
    scan.refresh_due()
    assert len(src.since) == 2  # still paused
    src.fail.clear()
    e.t += timedelta(minutes=16)
    scan.refresh_due()
    assert scan.due() == [] and [s for s, _ in src.since][2:] == ["BBB", "CCC", "DDD"]


def test_refresh_survives_a_restart(tmp_path):
    e, src, scan = market(tmp_path)

    def stop_after_first(symbol, start, recent=src.recent):
        scan.auto_stop.set()
        return recent(symbol, start)
    src.recent = stop_after_first
    scan.refresh_due()
    assert scan.auto["done"] == 1 and "resumes" in scan.auto["message"]
    again = create_app(tmp_path, {"yfinance": Source(history())}, now=lambda: e.t)
    assert again.state.research.scan.due() == ["BBB", "CCC", "DDD"]


def test_refresh_does_not_overlap_the_manual_download(tmp_path):
    e, src, scan = market(tmp_path)
    scan.state["running"] = True
    scan.refresh_due()
    assert src.since == [] and "manual" in scan.auto["message"]
    scan.state["running"] = False
    with scan.busy:
        scan.refresh_due()
    assert src.since == []


def test_failing_ticker_backs_off(tmp_path):
    e, src, scan = market(tmp_path, ("AAA",))
    src.fail["AAA"] = ProviderError("bad")
    for hours, expect in ((0, ["AAA"]), (0.5, []), (1.1, ["AAA"])):
        e.t = utc("2026-12-28T22:00") + timedelta(hours=hours)
        assert scan.due() == expect
        scan.refresh_due()
    e.t += timedelta(hours=1.5)  # two failures: wait two hours
    assert scan.due() == []


def test_job_is_registered(tmp_path):
    app = create_app(tmp_path, {"yfinance": Source(history())})
    assert "refresh_prices" in [j.name for j in app.state.jobs.jobs]


# -- health
def test_health_and_refresh_endpoints(tmp_path):
    e, src, scan = market(tmp_path, ("AAA", "BBB", "CCC"))
    src.fail["BBB"] = ProviderError("bad reply")
    scan.refresh_due()
    c = e.http
    h = c.get("/api/health/data").json()
    s = h["summary"]
    assert (s["tickers"], s["current"], s["stale"], s["failing"], s["inactive"]) == (3, 2, 1, 1, 0)
    assert s["bars"] == 400 * 2 + 399 and s["db_bytes"] > 0 and h["next"] is None
    assert [i["symbol"] for i in c.get("/api/health/data?status=failing").json()["items"]] == ["BBB"]
    assert c.get("/api/health/data?status=stale").json()["items"][0]["last_error"] == "bad reply"
    page = c.get("/api/health/data?limit=2").json()
    assert [i["symbol"] for i in page["items"]] == ["AAA", "BBB"] and page["next"] == "BBB"
    assert [i["symbol"] for i in c.get("/api/health/data?limit=2&before=BBB").json()["items"]] == ["CCC"]
    assert c.get("/api/health/data?status=nope").status_code == 422
    for bad in ({"symbols": []}, {"symbols": ["<b>"]}, {"symbols": ["A"] * 51}):
        assert c.post("/api/health/refresh", json=bad).status_code == 422
    src.fail.clear()
    r = c.post("/api/health/refresh", json={"symbols": ["bbb"]})
    assert r.status_code == 202 and r.json() == {"queued": 1}
    wait_until(lambda: not scan.queue)
    assert c.get("/api/health/data").json()["summary"]["failing"] == 0


def test_sources_have_no_plans_and_collect_route_modules(tmp_path, monkeypatch):
    from app.routes import system
    monkeypatch.setattr(system, "SOURCES", [("probe", "Use", "Note")], raising=False)
    body = Env(tmp_path, Source(history())).http.get("/api/sources").json()
    assert set(body) == {"sources"} and "probe" in [s["id"] for s in body["sources"]]


def test_source_errors_are_explained_plainly_without_documentation_links():
    from app.routes.data_health import error_parts
    raw = ("HTTPStatusError: Client error '403 Forbidden' for url 'https://example.test/x'\n"
           "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/403")
    got = error_parts(raw)
    assert got["last_error_text"] == "The source refused the request."
    assert "mozilla" not in got["last_error"] and "403" in got["last_error"]
    assert error_parts("ReadTimeout: timed out")["last_error_text"] == "The source did not answer in time."
    assert error_parts("bad reply") == {"last_error_text": "bad reply", "last_error": "bad reply"}
    assert error_parts(None) == {"last_error_text": None, "last_error": None}


def test_inactive_check_is_remembered_without_changing_its_answer():
    from app import data
    args = ("AAPL", "2026-01-02", "2026-12-29T12:00:00+00:00")
    assert data.is_inactive(*args) is True and data.is_inactive.__wrapped__(*args) is True
    assert data.is_inactive("AAPL", "2026-12-28", args[2]) is False
