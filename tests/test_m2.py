"""Milestone 2. Synthetic fixtures only; no test touches the network."""
import sqlite3
import time
from datetime import date, timedelta

import httpx
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import metrics, technicals
from app.db import DB
from app.main import create_app
from app.providers import reference
from app.providers.base import DailySeries, NotFound, ProviderError, RateLimited, sum_ttm
from app.providers.yahoo_fundamentals import TYPES, YahooStatements
from app.research import UNIVERSE
from app.settings import Settings
from tests.test_m1 import make_bars, no_wait, utc  # noqa: F401 (no_wait is an autouse fixture)

TODAY, FX = date(2026, 12, 29), {"CAD": 1.0, "USD": 1.4}


def st(ccy="USD", **values):
    base = dict(revenue_ttm=1000, gross_profit_ttm=600, operating_income_ttm=250, net_income_ttm=200, eps_ttm=2.0,
                ebit_ttm=250, depreciation_ttm=50, tax_rate_ttm=0.2, fcf_ttm=150, common_equity=800, total_equity=800,
                debt=200, cash=100, current_assets=300, current_liabilities=150, shares=100, shares_diluted=101) | values
    return {k: [{"date": "2026-09-30", "value": v, "currency": ccy}] for k, v in base.items() if v is not None}


def calc(s, price=40, ccy="USD", **kw):
    return metrics.compute(s, price, ccy, "2026-12-28", FX, TODAY, **kw)


# -- ratios, by hand
def test_ratios():
    m = calc(st(), dividends_ttm=1.0)
    want = dict(market_cap=4000, pe=20, ps=4, pb=5, ev_ebitda=(4000 + 200 - 100) / 300, gross_margin=60, operating_margin=25,
                net_margin=20, roe=25, roic=100 * 250 * 0.8 / 1000, fcf=150, debt_equity=0.25, current_ratio=2, dividend_yield=2.5)
    assert {k: m[k]["value"] for k in want} == pytest.approx(want, abs=1e-3)
    assert list(m) == [x[0] for x in metrics.METRICS] + ["market_cap_cad"]


def test_listing_in_another_currency():
    m = calc(st("USD"), price=56, ccy="CAD")  # 56 CAD = 40 USD
    assert m["pe"]["value"] == 20 and m["ps"]["value"] == 4
    assert m["market_cap"]["value"] == 5600  # stays in the listing's currency
    assert "exchange rate" in calc(st("TWD"))["pe"]["reason"] and calc(st("TWD"))["roe"]["value"] == 25


def test_adr_share_count_is_corrected():
    # 600 ordinary shares, 6 per ADR, EPS quoted per ADR
    m = calc(st(shares=600))
    assert m["market_cap"]["value"] == 4040 and "diluted" in m["market_cap"]["note"]
    assert calc(st())["market_cap"]["note"] is None
    assert "cross-checked" in calc(st(shares_diluted=None))["market_cap"]["note"]


def test_second_share_class_keeps_reported_count():
    assert calc(st(shares=150))["market_cap"]["value"] == 6000


def test_negative_enterprise_value_is_not_cheap():
    assert calc(st(cash=99999))["ev_ebitda"]["value"] is None


def test_wrong_trailing_net_income():
    """Seen live on MFC.TO: trailing net income under half of what EPS and four quarters imply."""
    s = st(net_income_ttm=80)
    assert calc(s)["roe"]["value"] is None and "contradict" in calc(s)["roe"]["reason"]
    assert calc(s)["market_cap"]["value"] == 4000  # a bad income figure must not disturb the share count
    s["net_income_q"] = [{"date": d, "value": 50, "currency": "USD"} for d in ("2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")]
    assert calc(s)["roe"]["value"] == 25


def test_na_with_reasons_never_guesses():
    loss = calc(st(eps_ttm=-1, net_income_ttm=-100, common_equity=-5))
    assert loss["pe"]["value"] is None and "Loss" in loss["pe"]["reason"]
    assert loss["pb"]["value"] is None and loss["roe"]["value"] is None
    etf = calc({}, est_error="none")
    assert all(m["value"] is None and m["reason"] for m in etf.values())
    s = st()
    s["ebit_ttm"][0]["date"] = "2025-09-30"  # a figure from an old period must not be mixed in
    assert calc(s)["ev_ebitda"]["value"] is None
    for p in s.values():
        p[0]["date"] = "2025-12-31"
    assert "Old statements" in calc(s)["pe"]["note"]


def test_as_of_uses_oldest_input():
    s = st()
    s["net_income_ttm"][0]["date"] = s["eps_ttm"][0]["date"] = "2026-10-31"
    m = calc(s)
    assert (m["pe"]["as_of"], m["roe"]["as_of"]) == ("2026-10-31", "2026-09-30")


def test_growth_needs_matching_quarter():
    q = lambda *ps: [{"date": d, "value": v, "currency": "USD"} for d, v in ps]
    s = st() | {"revenue_q": q(("2025-09-30", 100), ("2026-06-30", 90), ("2026-09-30", 120)),
                "eps_q": q(("2025-09-30", -1), ("2026-09-30", 2))}
    m = calc(s)
    assert m["revenue_growth"]["value"] == 20 and m["eps_growth"]["value"] is None
    s["revenue_q"] = q(("2026-06-30", 90), ("2026-09-30", 120))
    assert calc(s)["revenue_growth"]["value"] is None


def test_estimates():
    est = {"eps_next_year": 4.0, "eps_currency": "USD", "peg": 1.5, "short_pct_float": 0.02, "days_to_cover": 3.0,
           "short_date": 1765756800, "eps_this_year": {"now": 3.3, "30d": 3.0, "90d": -1.0}}
    m = calc(st(), price=56, ccy="CAD", est=est)
    assert m["forward_pe"]["value"] == 10 and m["short_pct_float"]["value"] == 2
    assert m["eps_revision_30d"]["value"] == pytest.approx(10) and m["eps_revision_90d"]["value"] == pytest.approx(430)
    assert calc(st(), est=est | {"eps_currency": None})["forward_pe"]["value"] is None
    assert calc(st(), est_error="refused")["peg"]["reason"] == "refused"


def test_beta():
    days = pd.bdate_range("2021-12-01", "2026-12-15").strftime("%Y-%m-%d")
    r = np.random.default_rng(0).normal(0, 0.01, len(days))
    index = pd.Series(100 * np.cumprod(1 + r), days)
    monthly = index.groupby(pd.to_datetime(days).to_period("M")).transform("last")
    assert metrics.beta(index, index, "X")["value"] == pytest.approx(1)
    assert metrics.beta(monthly ** 2, index, "X")["value"] == pytest.approx(2, abs=0.15)
    assert metrics.beta(index[-300:], index, "X")["value"] is None


# -- setups
def uptrend(n=300):
    days = pd.bdate_range(end="2026-12-28", periods=n).strftime("%Y-%m-%d")
    c = pd.Series(100 + 0.3 * np.arange(n) + 1.5 * np.sin(np.arange(n)), days)
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c, "adj_close": c, "volume": 1e6})


def set_bar(df, i, close, volume=1e6):
    df.iloc[i] = [close, close + 1, close - 1, close, close, volume]


def test_breakout_needs_volume():
    df = uptrend()
    set_bar(df, -1, df.high.iloc[-51:-1].max() + 2, 2e6)
    s = technicals.summarize(df)
    assert s["breakout_price"] and s["rel_volume"] == 2  # average excludes the breakout day itself
    assert "breakout" in technicals.setups(s, Settings())
    assert technicals.setups(s, Settings(breakout_volume_multiple=2.5)) == []
    assert technicals.setups(s, Settings(setups=["pullback"])) == []


def test_pullback():
    df = uptrend()
    top = df.close.iloc[-6]
    for i, drop in zip(range(-5, 0), (0.8, 1.6, 2.4, 3.2, 4)):
        set_bar(df, i, top - drop)
    s = technicals.summarize(df)
    assert s["uptrend"] and s["pullback"] and s["close"] >= s["sma50"]
    set_bar(df, -1, s["sma50"] - 1)
    assert not technicals.summarize(df)["pullback"]  # lost the 50-day average
    down = df.iloc[::-1].set_axis(df.index)
    assert not technicals.summarize(down)["uptrend"]
    short = technicals.summarize(df.iloc[-100:])
    assert short["uptrend"] is None and short["from_high"] is None


# -- parsing and storage
def test_statement_parser_and_errors():
    payload = {"timeseries": {"result": [
        {"meta": {"type": [TYPES["revenue_ttm"]]}, TYPES["revenue_ttm"]:
            [None, {"asOfDate": "2026-09-30", "currencyCode": "USD", "restatedValue": {"raw": 5}}]},
        {"meta": {"type": [TYPES["debt"]]}}]}}
    client = lambda code, body: httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(code, json=body)))
    assert YahooStatements(client(200, payload))("X") == {"revenue_ttm": [{"date": "2026-09-30", "value": 5, "currency": "USD"}]}
    for code, err in ((429, RateLimited), (500, ProviderError)):
        with pytest.raises(err):
            YahooStatements(client(code, {}))("X")


def test_dividend_window():
    assert sum_ttm([("2025-12-20", 1), ("2026-03-01", 1), ("2026-12-01", 1)], "2026-12-28") == 2


def test_old_database_is_upgraded(tmp_path):
    con = sqlite3.connect(tmp_path / "x.db")
    con.execute("CREATE TABLE series_meta (symbol TEXT PRIMARY KEY, provider TEXT NOT NULL, fetched_at TEXT NOT NULL,"
                " name TEXT, currency TEXT, exchange TEXT, kind TEXT)")
    con.execute("INSERT INTO series_meta VALUES ('A','p','t','n','c','e','k')")
    con.commit(), con.close()
    for _ in range(2):
        with DB(tmp_path / "x.db").connect() as c:
            assert c.execute("SELECT dividends_ttm FROM series_meta").fetchone()[0] is None


def test_universe_files():
    from app.symbols import normalize
    assert len(UNIVERSE) > 550 and all(normalize(s) == s and u["sector"] and u["industry"] for s, u in UNIVERSE.items())


# -- API, screener, scan
class Market:
    """Fake upstream: every ticker gets the same bars unless told to fail."""
    name = "yfinance"

    def __init__(self, bars):
        self.bars, self.fail, self.calls = bars, {}, []

    def daily(self, symbol, years):
        self.calls.append(symbol)
        if symbol in self.fail:
            raise self.fail[symbol]
        return DailySeries(self.bars, self.name, symbol + " Inc", "CAD" if symbol.endswith(".TO") else "USD", "NMS", "EQUITY", 1.0)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(reference, "_get", lambda url, headers=None:
                        {"observations": [{"d": "2026-12-24", "FXUSDCAD": {"v": "1.4"}}, {"d": "2026-04-30", "FXRUBCAD": {"v": "0.02"}}]})
    class Env:
        now, market, refused = utc("2026-12-28T22:00"), Market(make_bars("2026-12-28", 300)), True
        statement_calls = 0
        def statements(self, symbol):
            self.statement_calls += 1
            return {} if symbol == "SPY" else st()
        def estimates(self, symbol):
            raise RateLimited("no token")
    e = Env()
    app = create_app(tmp_path, {"yfinance": e.market}, lambda: e.now, e.statements, e.estimates)
    e.data, e.research, e.http = app.state.data, app.state.research, TestClient(app, base_url="http://127.0.0.1")
    return e


def run_scan(e, *lists):
    assert e.http.post("/api/scan", json={"lists": lists}).status_code == 202
    for _ in range(500):
        s = e.http.get("/api/scan").json()
        if not s["running"]:
            return s
        time.sleep(0.02)
    raise AssertionError("scan did not finish")


def test_old_fx_rates_are_dropped(env):
    assert env.data.fx()[0] == {"CAD": 1.0, "USD": 1.4}
    env.now += timedelta(days=20)
    assert "USD" not in env.data.fx()[0] and env.http.get("/api/fx/usdcad").json()["stale"]


def test_estimate_refusal_does_not_pause_prices(env):
    f = env.http.get("/api/fundamentals/AAPL").json()
    by = {m["key"]: m for m in f["metrics"]}
    assert by["pe"]["value"] is not None and by["forward_pe"]["value"] is None and "no token" in by["forward_pe"]["reason"]
    assert env.http.get("/api/chart/MSFT").status_code == 200
    spy = env.http.get("/api/fundamentals/SPY").json()
    assert spy["statements"]["period"] is None


def test_watchlist(env):
    env.market.fail["NOPE"] = NotFound("no such ticker")
    assert env.http.post("/api/watchlist", json={"symbol": "NOPE"}).status_code == 404
    for _ in range(2):
        assert env.http.post("/api/watchlist", json={"symbol": "tsx:shop"}).json() == {"symbol": "SHOP.TO"}
    assert [w["symbol"] for w in env.http.get("/api/watchlist").json()] == ["SHOP.TO"]
    r = env.http.get("/api/row/SHOP.TO").json()
    assert r["currency"] == "CAD" and r["pe"] is not None and r["as_of"] == "2026-12-28"
    assert env.http.delete("/api/watchlist/SHOP.TO").status_code == 204
    assert env.http.delete("/api/watchlist/SHOP.TO").status_code == 404


def test_scan_then_screen(env):
    env.market.fail["RY.TO"] = NotFound("gone")
    s = run_scan(env, "tsx")
    n = s["total"]
    assert s["done"] == n and s["message"] == "Finished." and [f["symbol"] for f in s["failed"]] == ["RY.TO"]
    calls = len(env.market.calls)
    run_scan(env, "tsx")
    assert len(env.market.calls) == calls  # everything cached; the failed one is cooling down

    ask = lambda **q: env.http.post("/api/screener", json={"lists": ["tsx"], **q}).json()
    everything = ask()
    assert (len(everything["rows"]), everything["universe"]) == (n - 1, n)
    price = everything["rows"][0]["close"]
    assert len(ask(ranges={"close": {"min": price - 1, "max": price + 1}})["rows"]) == n - 1
    assert ask(ranges={"close": {"min": price + 1}})["rows"] == []
    assert all(r["sector"] == "Energy" for r in ask(sectors=["Energy"])["rows"])
    na = ask(ranges={"revenue_growth": {"min": -1000}})  # not in the fixture
    assert na["rows"] == [] and na["excluded_na"] == n - 1
    assert env.http.post("/api/screener", json={"lists": ["tsx"], "ranges": {"hack": {"min": 1}}}).status_code == 422

    env.now = utc("2026-12-30T22:00")  # stale prices must not produce matches
    assert ask()["rows"] == [] and ask()["stale"] == n - 1


def test_scan_stops_on_rate_limit_and_outage(env):
    first, *_ = env.research.symbols_for(["tsx"])
    env.market.fail[first] = RateLimited("limit")
    s = run_scan(env, "tsx")
    assert s["done"] == 1 and "stopped answering" in s["message"] and len(env.market.calls) == 1
    env.now += timedelta(hours=1)
    env.market.fail = {x: ProviderError("down") for x in env.research.symbols_for(["tsx"])}
    assert run_scan(env, "tsx")["done"] == 5


def test_setups_ignore_unfinished_session(env):
    env.now, env.market.bars = utc("2026-12-29T16:00"), make_bars("2026-12-29", 300)
    r = env.http.get("/api/row/AAPL").json()
    assert r["status"] == "delayed" and r["as_of"] == "2026-12-28"


def test_peers(env):
    p = env.http.get("/api/peers/RY.TO").json()
    assert p["rows"][0]["symbol"] == "RY.TO" and p["basis"] == "Diversified Banks" and len(p["rows"]) == 6
    assert all(r["symbol"].endswith(".TO") for r in p["rows"])
    assert env.http.get("/api/peers/ZZZZ").json()["rows"] == []
