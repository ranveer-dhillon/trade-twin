"""Scanner, relative strength, sectors and saved filters. Synthetic data only."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import data as data_mod, market_clock as clock, scanner, screen, signals
from app.main import create_app
from app.providers import reference
from app.providers.base import DailySeries
from app.research import parsed
from tests.test_m2 import set_bar, uptrend


def breakout_bars(volume=2e6):
    df = uptrend()
    set_bar(df, -1, df.high.iloc[-51:-1].max() + 2, volume)
    return df


def pullback_bars():
    df = uptrend()
    top = df.close.iloc[-6]
    for i, drop in zip(range(-5, 0), (0.8, 1.6, 2.4, 3.2, 4)):
        set_bar(df, i, top - drop)
    return df


def walk(seed, n=330):
    days = pd.bdate_range(end="2026-12-28", periods=n).strftime("%Y-%m-%d")
    c = pd.Series(100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0.001, 0.015, n))), days)
    return pd.DataFrame({"open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "adj_close": c,
                         "volume": np.random.default_rng(seed + 1).integers(5e5, 3e6, n).astype(float)})


@pytest.mark.parametrize("bars", [uptrend(), pullback_bars(), breakout_bars(), breakout_bars(1e6),
                                  walk(1), walk(2), walk(3), uptrend(150)])
def test_matches_are_exactly_what_signals_says(bars):
    hits = 0
    for end in range(len(bars) - 25, len(bars) + 1):
        cut = bars.iloc[:end]
        f, row = scanner.compute(cut), signals.evaluate(cut, 1.5).iloc[-1]
        for setup, flag in (("pullback", row.pullback), ("breakout", row.breakout)):
            expected = bool(flag) if pd.notna(flag) else False
            assert scanner.matches(f, setup, 1.5) is expected
            assert scanner.rules_for(f, setup, 1.5) == signals.explain(row, setup)
            hits += expected
    if len(bars) < 200:
        assert hits == 0 and scanner.failing(scanner.compute(bars), "pullback", 1.5) is None


def test_nearly_is_exactly_one_rule_short():
    f = scanner.compute(breakout_bars(1.2e6))  # volume 1.2x against a 1.5x rule
    assert [r["id"] for r in scanner.failing(f, "breakout", 1.5)] == ["volume"]
    j = scanner.judge(f, ["breakout"], 1.5, 80)
    assert j["matches"] == [] and [n["setup"] for n in j["near"]] == ["breakout"]
    assert j["near"][0]["rule"]["value"] == 1.2 and j["near"][0]["rule"]["threshold"] == 1.5
    j = scanner.judge(f, ["breakout"], 1.2, 80)  # the user's multiple decides
    assert [m["setup"] for m in j["matches"]] == ["breakout"] and j["near"] == []
    two = dict(f, rel_volume=1.0)
    two["rules"] = {**f["rules"], "breakout": [dict(r, ok=r["id"] != "upper_half") for r in f["rules"]["breakout"]]}
    two["rules"]["breakout"][-1]["value"] = 1.0
    assert len(scanner.failing(two, "breakout", 1.5)) == 2
    assert scanner.judge(two, ["breakout"], 1.5, 80)["near"] == []


def test_score_by_hand():
    rule = lambda i, ok, value=None, threshold=None: {"id": i, "ok": ok, "value": value, "threshold": threshold}
    f = {"close": 103.0, "atr": 2.0, "rel_volume": 1.5, "rules": {
        "pullback": [rule("above_sma200", True), rule("sma50_over_sma200", True, 105.0, 100.0),
                     rule("sma50_rising", False), rule("holds_sma50", True, 103.0, 100.0)],
        "breakout": [rule("above_high50", True, 103.0, 102.0)]}}
    parts, distance = scanner.components(f, "pullback", 90.0)
    # 1.5 ATR above the 50-day: half marks. Two of three trend rules (33.3) and a 5% spread (25).
    # A pullback on 1.5x volume gets half.
    assert distance == 1.5 and parts == {"rs": 90.0, "distance": 50.0, "trend": 58.3, "volume": 50.0}
    assert scanner.score(parts) == round(0.4 * 90 + 0.25 * 50 + 0.2 * 58.3 + 0.15 * 50, 1) == 67.7
    parts, distance = scanner.components(f, "breakout", None)
    assert distance == 0.5 and parts["distance"] == 83.3 and parts["volume"] == 75.0 and parts["rs"] is None
    assert scanner.score(parts) == round(0.25 * 83.3 + 0.2 * 58.3 + 0.15 * 75, 1)  # missing counts 0


def test_percentiles_with_ties_and_too_few():
    assert scanner.percentiles({"a": 1, "b": 2, "c": 2, "d": 5}) == {"a": 0, "b": 50, "c": 50, "d": 100}
    assert scanner.percentiles({"a": 3, "b": 3}) == {"a": 50, "b": 50}
    assert scanner.percentiles({"a": 1}) == {} and scanner.percentiles({}) == {}


def facts_of(end, closes, code="XNYS"):
    days = clock.calendar(code).sessions_window(pd.Timestamp(end), -len(closes)).strftime("%Y-%m-%d")
    return {"as_of": days[-1], "dates": list(days), "closes": [float(c) for c in closes]}


def test_returns_are_aligned_to_one_date_per_market():
    a = facts_of("2026-12-28", [100] * 20 + [110])
    b = facts_of("2026-12-28", [100] * 20 + [90])
    late = facts_of("2026-12-29", [50] * 20 + [55, 99])  # already has the next session
    old = facts_of("2026-12-23", [100] * 21)             # no close on the 28th
    all_facts = {"A": a, "B": b, "L": late, "O": old}
    dates = scanner.market_dates(all_facts, list(all_facts))
    assert dates == {"US": "2026-12-28"}
    returns, ranks = scanner.strength(all_facts, list(all_facts), dates, 20)
    assert returns == pytest.approx({"A": 10, "B": -10, "L": 10})  # L ignores its later bar
    assert ranks == {"A": 75, "L": 75, "B": 0}
    assert scanner.change_over(a, "XNYS", "2026-12-28", 63) is None
    assert scanner.market_dates({"A": a, "L": late}, ["A", "L"]) == {"US": "2026-12-29"}  # tie: the later


def test_rankings_and_sector_averages(monkeypatch):
    universe = {s: {"market": "US", "sector": sec} for s, sec in
                [("A", "Energy"), ("B", "Energy"), ("C", "Energy"), ("D", "Materials")]}
    facts = {"A": facts_of("2026-12-28", [100] * 62 + [100, 110]),   # +10, above its average
             "B": facts_of("2026-12-28", [100] * 62 + [100, 96]),    # -4, below
             "D": facts_of("2026-12-28", [200] * 30),                # short history
             "^GSPC": facts_of("2026-12-28", [1000] * 63 + [1020])}
    rows = [{"symbol": s, "name": s, "sector": universe[s]["sector"], "currency": "USD", "status": "current"}
            for s in ("A", "B", "D")]
    monkeypatch.setattr(scanner, "UNIVERSE", universe)
    monkeypatch.setattr(scanner, "eligible", lambda research: rows)
    monkeypatch.setattr(scanner, "facts", lambda data, db, symbols: {s: facts[s] for s in symbols if s in facts})

    class Research:
        class data:
            now = staticmethod(lambda: datetime(2026, 12, 28, 22, tzinfo=timezone.utc))
        db = None

    energy, materials = scanner.sectors(Research, "US")["sectors"]
    assert (energy["count"], energy["data"]) == (3, 2)  # C has no data
    assert energy["change_1d"] == 3 and energy["change_63d"] == 3 and energy["pct_above_sma50"] == 50
    assert materials["change_20d"] == 0 and materials["change_63d"] is None and materials["pct_above_sma50"] is None

    r = scanner.relative_strength(Research, "US", 63, 1)
    assert r["benchmark"]["return_pct"] == 2 and r["ranked"] == 2 and r["missing"] == 1 and r["total"] == 2
    assert [(i["symbol"], i["return_pct"], i["excess_pct"], i["rank"]) for i in r["items"]] == [("A", 10, 8, 100)]
    del facts["^GSPC"]
    r = scanner.relative_strength(Research, "US", 63, 10)
    assert r["benchmark"]["reason"] == "not downloaded" and r["items"][0]["excess_pct"] is None


class Market:
    name = "yfinance"

    def __init__(self):
        self.bars = {}

    def daily(self, symbol, years):
        kind = "ETF" if symbol == "SPY" else "INDEX" if symbol.startswith("^") else "EQUITY"
        currency = "CAD" if symbol.endswith(".TO") else "USD"
        return DailySeries(self.bars.get(symbol, uptrend()), self.name, symbol, currency, "NMS", kind)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(data_mod, "MIN_GAP", 0)
    monkeypatch.setattr(reference, "_get", lambda url, headers=None:
                        {"observations": [{"d": "2026-12-28", "FXUSDCAD": {"v": "1.5"}}]})

    class Env:
        now = datetime(2026, 12, 28, 22, tzinfo=timezone.utc)
    e = Env()
    e.market = Market()
    app = create_app(tmp_path, {"yfinance": e.market}, lambda: e.now, lambda s: {}, lambda s: {})
    e.data, e.http = app.state.data, TestClient(app, base_url="http://127.0.0.1")
    e.data.statements = lambda s: {"value": {}}
    return e


def scan(env, **q):
    r = env.http.post("/api/scanner", json={"lists": ["watchlist"], **q})
    assert r.status_code == 200, r.text
    return r.json()


def load(env, **bars):
    for symbol, df in bars.items():
        symbol = symbol.replace("_", ".")
        env.market.bars[symbol] = df
        env.data.daily(symbol, force=True)
        assert env.http.post("/api/watchlist", json={"symbol": symbol}).status_code == 201


def test_scanner_endpoint(env):
    load(env, BRK=breakout_bars(), NEAR=breakout_bars(1.2e6), SHOP_TO=pullback_bars(), PLAIN=uptrend(), SPY=breakout_bars())
    r = scan(env, setups=["pullback", "breakout"])
    assert [x["symbol"] for x in r["rows"]] and {x["symbol"] for x in r["rows"]} == {"BRK", "SHOP.TO"}
    assert r["excluded_non_equity"] == 1 and r["universe"] == 4 and r["matched"] == 2 and r["nearly"] == 0
    by = {x["symbol"]: x for x in r["rows"]}
    assert all(rule["ok"] for m in by["BRK"]["matches"] for rule in m["rules"])
    assert by["BRK"]["dollar_volume_cad"] == pytest.approx(by["BRK"]["dollar_volume"] * 1.5)
    assert by["SHOP.TO"]["dollar_volume_cad"] == by["SHOP.TO"]["dollar_volume"]
    assert "not been tested" in r["score_note"]
    assert [x["score"] for x in r["rows"]] == sorted((x["score"] for x in r["rows"]), reverse=True)

    r = scan(env, setups=["breakout"], nearly=True)
    assert [(x["symbol"], bool(x["matches"])) for x in r["rows"]] == [("BRK", True), ("NEAR", False)]
    assert r["rows"][1]["near"][0]["rule"]["id"] == "volume"
    assert len(scan(env)["rows"]) == 4  # no setup ticked: every stock
    assert [x["symbol"] for x in scan(env, sort="symbol")["rows"]] == ["BRK", "NEAR", "PLAIN", "SHOP.TO"]
    assert env.http.post("/api/scanner", json={"lists": []}).status_code == 422

    # value traded is filtered in CAD, so the US stocks count for 1.5 times as much
    limit = by["BRK"]["dollar_volume"] * 1.25
    found = {x["symbol"] for x in scan(env, ranges={"dollar_volume": {"min": limit}})["rows"]}
    assert "BRK" in found and "SHOP.TO" not in found

    # the summary is rebuilt after a new download, not before
    env.market.bars["BRK"] = uptrend()
    assert scan(env, setups=["breakout"])["matched"] == 1
    env.now = env.now.replace(minute=30)
    env.data.daily("BRK", force=True)
    assert scan(env, setups=["breakout"])["matched"] == 0

    # a missed session flags the row, keeps it, and can be hidden
    env.now = datetime(2026, 12, 30, 22, tzinfo=timezone.utc)
    r = scan(env, setups=["pullback"])
    assert r["stale"] == 4 and [x["status"] for x in r["rows"]] == ["stale"]
    assert scan(env, setups=["pullback"], hide_stale=True)["rows"] == []
    assert env.http.post("/api/screener", json={"lists": ["watchlist"]}).json()["rows"] == []


def test_screener_leaves_out_funds_and_reports_it(env):
    load(env, PLAIN=uptrend(), SPY=uptrend())
    r = env.http.post("/api/screener", json={"lists": ["watchlist"]}).json()
    assert [x["symbol"] for x in r["rows"]] == ["PLAIN"] and r["excluded_non_equity"] == 1 and r["universe"] == 1


def test_thin_sessions_are_flagged():
    assert scanner.short_session("XTSE", "2026-12-24") == (True, True)
    assert scanner.short_session("XNYS", "2026-12-15") == (False, False)


def test_saved_filters(env):
    add = lambda name, query: env.http.post("/api/filters", json={"name": name, "query": query})
    q = {"lists": ["tsx"], "setups": ["pullback"], "ranges": {"rsi": {"max": 50}}}
    first = add("  Quiet   dips ", q)
    assert first.status_code == 201
    i = first.json()["id"]
    assert add("quiet dips", q).status_code == 409
    assert add("", q).status_code == 422 and add("x", {"lists": ["nyse"]}).status_code == 422
    assert add("x", {"lists": ["tsx"], "extra": 1}).status_code == 422
    assert env.http.post("/api/filters", json={"name": "x"}).status_code == 422
    assert env.http.put(f"/api/filters/{i}", json={"name": "Dips"}).status_code == 204
    assert env.http.put(f"/api/filters/{i}", json={"query": {"lists": ["sp500"]}}).status_code == 204
    [saved] = env.http.get("/api/filters").json()
    assert saved["name"] == "Dips" and saved["query"] == {"lists": ["sp500"]}
    assert env.http.put("/api/filters/999", json={"name": "z"}).status_code == 404
    assert env.http.delete(f"/api/filters/{i}").status_code == 204
    assert env.http.delete(f"/api/filters/{i}").status_code == 404
    assert env.http.get("/api/filters").json() == []


def test_empty_database(env):
    r = env.http.get("/api/sectors", params={"market": "TSX"}).json()
    assert r["as_of"] is None and all(s["data"] == 0 and s["change_1d"] is None for s in r["sectors"])
    r = env.http.get("/api/relative-strength").json()
    assert r["items"] == [] and r["benchmark"]["reason"] == "not downloaded"
    assert env.http.get("/api/sectors", params={"market": "LSE"}).status_code == 422
    assert env.http.get("/api/relative-strength", params={"window": 5}).status_code == 422


def test_statement_periods_count_the_old_ones():
    rows = [{"statement_period": "2026-09-30", "statement_old": False},
            {"statement_period": "2025-01-31", "statement_old": True},
            {"statement_period": None, "statement_old": False}]
    assert screen.statement_periods(rows) == {"with": 2, "old": 1, "oldest": "2025-01-31", "latest": "2026-09-30"}
    assert screen.statement_periods([]) == {"with": 0, "old": 0, "oldest": None, "latest": None}


def test_parsed_documents_follow_their_content():
    assert parsed('{"a": 1}') is parsed('{"a": 1}') and parsed('{"a": 2}') == {"a": 2}


@pytest.mark.parametrize("path", ["/api/scanner", "/api/screener"])
def test_minimum_above_maximum_is_refused(tmp_path, path):
    http = TestClient(create_app(tmp_path), base_url="http://127.0.0.1")
    r = http.post(path, json={"lists": ["tsx"], "ranges": {"pe": {"min": 30, "max": 10}}})
    assert r.status_code == 422 and r.json()["detail"].startswith("P/E (TTM): the minimum is above the maximum")
    assert http.post(path, json={"lists": ["tsx"], "ranges": {"pe": {"min": 10, "max": 10}}}).status_code == 200
