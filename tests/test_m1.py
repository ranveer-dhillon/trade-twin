"""Milestone 1. All prices here are synthetic fixtures; no test touches the network."""
from datetime import datetime, timedelta, timezone

import httpx
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import data as data_mod, indicators, market_clock as clock
from app.main import create_app
from app.providers import reference
from app.providers.base import DailySeries, NotFound, ProviderError, RateLimited, clean
from app.providers.yahoo_chart import YahooChartProvider
from app.symbols import normalize, tradingview_url


def utc(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def make_bars(end, n=260):
    days = clock.calendar("XNYS").sessions_window(pd.Timestamp(end), -n).strftime("%Y-%m-%d")
    close = 100 + np.cumsum(np.random.default_rng(1).normal(0, 1, n))
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close,
                         "adj_close": close, "volume": 1e6}, index=days)


class Fake:
    def __init__(self, name="yfinance", bars=None, error=None):
        self.name, self.bars, self.error, self.calls = name, bars, error, 0

    def daily(self, symbol, years):
        self.calls += 1
        if self.error:
            raise self.error
        return DailySeries(self.bars, self.name, "Test Co", "USD", "NMS", "EQUITY")


class Env:
    def __init__(self, tmp_path, *providers, now="2026-12-28T22:00"):
        self.t = utc(now)
        app = create_app(tmp_path, {p.name: p for p in providers}, now=lambda: self.t)
        self.data, self.http = app.state.data, TestClient(app, base_url="http://127.0.0.1")


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(data_mod, "MIN_GAP", 0)


# -- indicators
def test_rsi_matches_published_wilder_example():
    c = pd.Series([44.3389, 44.0902, 44.1497, 43.6124, 44.3278, 44.8264, 45.0955, 45.4245, 45.8433, 46.0826,
                   45.8931, 46.0328, 45.6140, 46.2820, 46.2820, 46.0028, 46.0328, 46.4116, 46.2222, 45.6439])
    r = indicators.rsi(c)
    assert r[:14].isna().all()
    assert r[14:].tolist() == pytest.approx([70.53, 66.32, 66.55, 69.41, 66.36, 57.97], abs=0.08)


def test_rsi_extremes_and_flat():
    assert indicators.rsi(pd.Series(range(1, 30), dtype=float)).iloc[-1] == 100
    assert indicators.rsi(pd.Series(range(30, 1, -1), dtype=float)).iloc[-1] == 0
    assert indicators.rsi(pd.Series([5.0] * 30)).iloc[-1] == 50


def test_atr_includes_gaps_and_seeds_with_mean():
    h, l, c = pd.Series([10., 20, 21]), pd.Series([9., 19, 19]), pd.Series([9.5, 19.5, 20])
    # true ranges: 1, 10.5 (gap from 9.5), 2
    assert indicators.atr(h, l, c, 2).tolist()[1:] == pytest.approx([5.75, 3.875])


def test_no_look_ahead():
    bars = make_bars("2026-12-28")
    pd.testing.assert_frame_equal(indicators.add_all(bars).iloc[:230], indicators.add_all(bars.iloc[:230]))


def test_short_history_gives_nan_not_guess():
    assert indicators.add_all(make_bars("2026-12-28", 60)).sma200.isna().all()


# -- symbols
@pytest.mark.parametrize("raw,want", [(" aapl ", "AAPL"), ("BRK.B", "BRK-B"), ("tsx:shop", "SHOP.TO"),
                                      ("RCI.B.TO", "RCI-B.TO"), ("TSX:RCI.B", "RCI-B.TO"), ("^gspc", "^GSPC"),
                                      ("REI-UN.TO", "REI-UN.TO")])
def test_normalize(raw, want):
    assert normalize(raw) == want


@pytest.mark.parametrize("bad", ["", "../etc", "A B", "<script>", "AAPL?x=1", "^"])
def test_normalize_rejects(bad):
    with pytest.raises(ValueError):
        normalize(bad)


def test_tradingview_links():
    assert tradingview_url("AAPL", "NMS").endswith("NASDAQ%3AAAPL")
    assert tradingview_url("RCI-B.TO").endswith("TSX%3ARCI.B")
    assert tradingview_url("^UNKNOWN") is None


# -- calendar
def test_sessions():
    # TSX shut for Boxing Day (observed) while NYSE trades
    assert clock.last_completed_session("XNYS", utc("2026-12-28T22:00")) == "2026-12-28"
    assert clock.last_completed_session("XTSE", utc("2026-12-28T22:00")) == "2026-12-24"
    # closing price not settled until 20 min after the 21:00 UTC close
    assert clock.last_completed_session("XNYS", utc("2026-12-28T21:10")) == "2026-12-24"
    # weekend, and an early close (18:00 UTC)
    assert clock.last_completed_session("XNYS", utc("2026-12-27T12:00")) == "2026-12-24"
    assert not clock.is_open("XNYS", utc("2026-12-24T19:00"))


# -- caching, staleness, fallback
def test_cached_when_closed_and_refreshed_when_open(tmp_path):
    p = Fake(bars=make_bars("2026-12-28"))
    e = Env(tmp_path, p)
    assert e.data.daily("AAPL")[1]["status"] == "current"
    e.t += timedelta(hours=10)
    assert e.data.daily("AAPL")[1]["status"] == "current" and p.calls == 1
    e.t = utc("2026-12-29T15:00")
    p.bars = make_bars("2026-12-29")
    meta = e.data.daily("AAPL")[1]
    assert p.calls == 2 and meta["status"] == "delayed" and meta["partial_last_bar"]
    # A partial bar kept past the close must not pass as the closing price.
    e.t, p.error = utc("2026-12-29T22:00"), ProviderError("down")
    meta = e.data.daily("AAPL")[1]
    assert meta["status"] == "stale" and "down" in meta["warning"]


def test_fallback_then_cooldown(tmp_path):
    a, b = Fake(error=ProviderError("broken")), Fake("yahoo_chart", make_bars("2026-12-28"))
    assert Env(tmp_path / "1", a, b).data.daily("AAPL")[1]["provider"] == "yahoo_chart"
    b.error = ProviderError("also broken")
    e = Env(tmp_path / "2", a, b)
    for _ in range(3):
        with pytest.raises(ProviderError):
            e.data.daily("AAPL")
    assert b.calls == 2  # one per environment: repeats were held back


def test_rate_limit_stops_everything(tmp_path):
    a, b = Fake(error=RateLimited("limit")), Fake("yahoo_chart", make_bars("2026-12-28"))
    e = Env(tmp_path, a, b)
    for s in ("AAPL", "MSFT"):
        with pytest.raises(ProviderError):
            e.data.daily(s)
    assert (a.calls, b.calls) == (1, 0)


def test_split_rewrites_history(tmp_path):
    p = Fake(bars=make_bars("2026-12-24"))
    e = Env(tmp_path, p, now="2026-12-24T22:00")
    before = e.data.daily("AAPL")[0].close.iloc[0]
    e.t, p.bars = utc("2026-12-28T22:00"), p.bars / 2
    assert e.data.daily("AAPL")[0].close.iloc[0] == pytest.approx(before / 2)


def test_clean_drops_bad_rows_without_filling():
    df = make_bars("2026-12-28", 5)
    df.iloc[1, 3], df.iloc[2, 0] = np.nan, 0
    assert len(clean(df, "X")) == 3


def test_yahoo_chart_parser():
    ts = [1798554600, 1798641000]
    payload = {"chart": {"result": [{"meta": {"exchangeTimezoneName": "America/New_York", "currency": "USD"},
               "timestamp": ts, "indicators": {"quote": [{"open": [1, None], "high": [2, None], "low": [1, None],
               "close": [1.5, None], "volume": [10, None]}], "adjclose": [{"adjclose": [1.4, None]}]}}]}}
    def client(status, body):
        return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status, json=body)))
    s = YahooChartProvider(client(200, payload)).daily("X", 5)
    assert s.bars.index.tolist() == ["2026-12-29"] and s.bars.adj_close.iloc[0] == 1.4
    for status, err in ((429, RateLimited), (404, NotFound), (500, ProviderError)):
        with pytest.raises(err):
            YahooChartProvider(client(status, {})).daily("X", 5)


# -- API
def test_chart_api_and_executions(tmp_path):
    c = Env(tmp_path, Fake(bars=make_bars("2026-12-28"))).http
    entry = {"symbol": "aapl", "date": "2026-12-22", "side": "entry", "price": 100, "shares": 10}
    r = c.post("/api/executions", json=entry)
    assert r.status_code == 201
    body = c.get("/api/chart/AAPL").json()
    assert body["bars"][0]["sma20"] is None and body["bars"][-1]["sma200"] is not None
    assert body["executions"][0]["symbol"] == "AAPL" and body["meta"]["fetched_at"]
    assert c.post("/api/executions", json={**entry, "date": "2030-01-01"}).status_code == 422
    assert c.post("/api/executions", json={**entry, "price": -1}).status_code == 422
    assert c.delete(f"/api/executions/{r.json()['id']}").status_code == 204
    assert c.get("/api/chart/AAPL").json()["executions"] == []


def test_api_errors(tmp_path):
    c = Env(tmp_path, Fake(error=NotFound("nope"))).http
    assert c.get("/api/chart/ZZZZ").status_code == 404
    assert c.get("/api/chart/%3Cb%3E").status_code == 422
    assert Env(tmp_path / "b", Fake(error=ProviderError("x"))).http.get("/api/chart/A").status_code == 503


def test_settings(tmp_path):
    c = Env(tmp_path, Fake()).http
    s = c.get("/api/settings").json()
    assert (s["account_currency"], s["risk_per_trade_pct"], s["account_size"]) == ("CAD", 1.0, None)
    assert c.put("/api/settings", json={**s, "risk_per_trade_pct": 0.5}).status_code == 200
    assert c.get("/api/settings").json()["risk_per_trade_pct"] == 0.5
    assert c.put("/api/settings", json={**s, "risk_per_trade_pct": 50}).status_code == 422


def test_local_only_guards(tmp_path):
    c = Env(tmp_path, Fake()).http
    assert c.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
    s = c.get("/api/settings").json()
    assert c.put("/api/settings", json=s, headers={"Origin": "https://evil.example"}).status_code == 403


def test_reference_data(tmp_path, monkeypatch):
    e = Env(tmp_path, Fake())
    monkeypatch.setattr(reference, "_get", lambda url, headers=None:
                        {"observations": [{"d": "2026-12-24", "FXUSDCAD": {"v": "1.4"}}]} if "canada" in url
                        else {"0": {"ticker": "AAPL", "title": "Apple Inc."}, "1": {"ticker": "APLE", "title": "Apple Hospitality"}})
    fx = e.http.get("/api/fx/usdcad").json()
    assert fx["value"] == {"rate": 1.4, "date": "2026-12-24"} and not fx["stale"]
    assert e.http.get("/api/search?q=apple").json()["results"][0]["symbol"] == "AAPL"

    def down(url, headers=None):
        raise ProviderError("down")
    monkeypatch.setattr(reference, "_get", down)
    e.t += timedelta(hours=2)
    assert e.http.get("/api/fx/usdcad").json()["stale"]
    assert Env(tmp_path / "x", Fake()).http.get("/api/fx/usdcad").status_code == 503


def test_settings_patch_keeps_the_other_fields_and_limits_the_account(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    app = create_app(tmp_path)
    http = TestClient(app, base_url="http://127.0.0.1")
    assert http.patch("/api/settings", json={"account_size": 50000}).status_code == 200
    r = http.patch("/api/settings", json={"risk_per_trade_pct": 2}).json()  # a tab that never saw the size
    assert (r["account_size"], r["risk_per_trade_pct"]) == (50000, 2)
    for send in (http.patch, http.put):
        r = send("/api/settings", json={"account_size": 1e308})
        assert r.status_code == 422 and "10,000,000,000 or less" in r.json()["detail"][0]["msg"]
    assert http.patch("/api/settings", json={"nonsense": 1}).status_code == 422
    with app.state.ctx.db.connect() as con:  # saved before there was a limit
        con.execute("INSERT OR REPLACE INTO settings VALUES ('settings', '{\"account_size\": 1e308}')")
    assert http.get("/api/settings").json()["account_size"] is None
