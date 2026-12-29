"""Shared modules and contracts. Synthetic data only; no test touches the network."""
import sqlite3
import time
from datetime import date

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import bars, config, money, positions, signals, technicals
from app.db import DB, MIGRATIONS
from app.jobs import Job, Scheduler
from app.main import create_app
from app.providers import reference
from app.providers.base import NotFound, ProviderError
from tests.test_m1 import Env, Fake, make_bars, no_wait, utc  # noqa: F401
from tests.test_m2 import set_bar, uptrend

# The schema as it was before versioning.
OLD = """
CREATE TABLE bars (symbol TEXT NOT NULL, date TEXT NOT NULL, open REAL NOT NULL, high REAL NOT NULL,
  low REAL NOT NULL, close REAL NOT NULL, adj_close REAL, volume INTEGER, PRIMARY KEY (symbol, date)) WITHOUT ROWID;
CREATE TABLE series_meta (symbol TEXT PRIMARY KEY, provider TEXT NOT NULL, fetched_at TEXT NOT NULL,
  name TEXT, currency TEXT, exchange TEXT, kind TEXT, dividends_ttm REAL);
CREATE TABLE watchlist (symbol TEXT PRIMARY KEY, added_at TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');
CREATE TABLE executions (id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, date TEXT NOT NULL,
  side TEXT NOT NULL CHECK (side IN ('entry','exit')), price REAL NOT NULL CHECK (price > 0),
  shares REAL NOT NULL CHECK (shares > 0), note TEXT NOT NULL DEFAULT '');
INSERT INTO series_meta VALUES ('AAPL','p','t','Apple','USD','NMS','EQUITY',1.0);
INSERT INTO series_meta VALUES ('RY.TO','p','t','Royal','CAD','TOR','EQUITY',1.0);
INSERT INTO watchlist VALUES ('SHOP.TO','2026-01-02T00:00:00+00:00','note a'), ('AAPL','2026-01-01T00:00:00+00:00','');
INSERT INTO executions VALUES (7,'AAPL','2026-01-05','entry',100,10,'kept'), (8,'RY.TO','2026-01-06','entry',150,2,'');
"""


def dump(path):
    con = sqlite3.connect(path)
    try:
        return list(con.iterdump()), con.execute("PRAGMA user_version").fetchone()[0]
    finally:
        con.close()


def test_migrating_an_old_database_keeps_data_and_runs_once(tmp_path):
    path = tmp_path / "swingdesk.db"
    con = sqlite3.connect(path)
    con.executescript(OLD)
    con.close()
    db = DB(path)
    with db.connect() as c:
        lists = c.execute("SELECT * FROM watchlists").fetchall()
        items = c.execute("SELECT symbol, position, note FROM watchlist_items ORDER BY position").fetchall()
        trades = c.execute("SELECT id, note, fees, currency, fx_to_cad, fx_date FROM executions ORDER BY id").fetchall()
        assert c.execute("SELECT COUNT(*) FROM watchlist_v1").fetchone()[0] == 2
    assert [r["name"] for r in lists] == ["Watchlist"]
    assert [tuple(r) for r in items] == [("AAPL", 0, ""), ("SHOP.TO", 1, "note a")]
    assert [tuple(r) for r in trades] == [(7, "kept", 0, "USD", None, None), (8, "", 0, "CAD", 1, "2026-01-06")]
    before = dump(path)
    assert before[1] == len(MIGRATIONS)
    DB(path)
    assert dump(path) == before


def test_failed_migration_changes_nothing(tmp_path, monkeypatch):
    path = tmp_path / "x.db"
    con = sqlite3.connect(path)
    con.executescript(OLD)
    con.close()
    DB(path)
    before = dump(path)

    def broken(con):
        con.execute("CREATE TABLE half (x)")
        raise RuntimeError("stop")
    monkeypatch.setattr("app.db.MIGRATIONS", MIGRATIONS + [broken])
    with pytest.raises(RuntimeError):
        DB(path)
    assert dump(path) == before


# -- signals
def walk(n=600, seed=5):
    """A trending random walk, so every setup occurs."""
    r = np.random.default_rng(seed)
    days = pd.bdate_range(end="2026-12-28", periods=n).strftime("%Y-%m-%d")
    close = 100 * np.cumprod(1 + r.normal(0.002, 0.015, n))
    return pd.DataFrame({"open": close, "high": close * (1 + r.uniform(0, 0.01, n)),
                         "low": close * (1 - r.uniform(0, 0.01, n)), "close": close, "adj_close": close,
                         "volume": r.integers(5e5, 3e6, n).astype(float)}, index=days)


def test_signals_do_not_look_ahead():
    df = walk()
    full = signals.evaluate(df)
    assert full.pullback.sum() > 0 and full.breakout.sum() > 0
    for cut in (1, 219, 220, 301, 455, 599):
        pd.testing.assert_frame_equal(full.iloc[:cut], signals.evaluate(df.iloc[:cut]))


def test_signals_match_the_summary_and_explain_why():
    df = walk()
    full = signals.evaluate(df)
    for t in [100, 219, *range(230, 600, 7)]:
        s, row = technicals.summarize(df.iloc[:t + 1]), full.iloc[t]
        flags = [None if pd.isna(row[k]) else bool(row[k]) for k in ("uptrend", "pullback", "breakout_price")]
        assert flags == [s["uptrend"], s["pullback"], s["breakout_price"]]
    assert pd.isna(full.uptrend.iloc[218]) and not pd.isna(full.uptrend.iloc[219])
    hit = full[full.pullback.fillna(False)].iloc[0]
    rules = signals.explain(hit, "pullback")
    assert all(r["ok"] for r in rules) and len(rules) == 8
    assert signals.explain(full.iloc[10], "uptrend")[0] == {
        "id": "above_sma200", "label": "Close above 200-day average", "op": ">", "unit": "price",
        "value": pytest.approx(df.close.iloc[10], abs=1e-4), "threshold": None, "ok": None}


def test_signal_volume_multiple():
    df = uptrend()
    set_bar(df, -1, df.high.iloc[-51:-1].max() + 2, 2e6)
    assert signals.evaluate(df, 2.0).breakout.iloc[-1]
    row = signals.evaluate(df, 2.5).iloc[-1]
    assert row.breakout_price and not row.breakout and row.volume_value == 2 and row.volume_threshold == 2.5


# -- weekly bars
def daily(dates):
    n = np.arange(1.0, len(dates) + 1)
    return pd.DataFrame({"open": n, "high": n + 10, "low": n - 0.5, "close": n + 0.5, "adj_close": n + 0.5,
                         "volume": n * 100}, index=dates)


def test_weekly_with_a_holiday_week():
    # NYSE: shut Friday 2026-12-25, so Thursday the 24th ends that week.
    df = daily(["2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"])
    w = bars.weekly(df, "AAPL", "2026-12-24T22:00:00+00:00")
    assert w.index.tolist() == ["2026-12-18", "2026-12-24"] and w.complete.tolist() == [True, True]
    assert w.loc["2026-12-24", ["open", "high", "low", "close", "volume", "sessions"]].tolist() == [2, 15, 1.5, 5.5, 1400, 4]
    # fetched while Thursday was still trading
    assert not bars.weekly(df, "AAPL", "2026-12-24T16:00:00+00:00").complete.iloc[-1]
    # TSX shut Monday the 28th: the week runs to Thursday the 31st
    w = bars.weekly(daily(["2026-12-29", "2026-12-30"]), "RY.TO", "2026-12-30T23:00:00+00:00")
    assert w.complete.tolist() == [False] and w.sessions.tolist() == [2]
    assert not bars.weekly(daily(["2026-12-29"]), "RY.TO", "2026-12-29T23:00:00+00:00").complete.any()
    assert bars.weekly(df.iloc[:0], "AAPL", "2026-12-24T22:00:00+00:00").empty


def test_completed_drops_only_an_unfinished_bar():
    df = daily(["2026-12-28", "2026-12-29"])
    assert len(bars.completed(df, "AAPL", "2026-12-29T16:00:00+00:00")) == 1
    assert len(bars.completed(df, "AAPL", "2026-12-29T22:00:00+00:00")) == 2


# -- money
def test_money(tmp_path, monkeypatch):
    rates = {"2026-12-18": 1.39, "2026-12-23": 1.40}
    assert money.pick_rate(rates, "2026-12-24") == (1.40, "2026-12-23")
    assert money.pick_rate(rates, "2026-12-22") == (1.39, "2026-12-18")
    assert money.pick_rate(rates, "2027-01-04") is None and money.pick_rate(rates, "2026-12-01") is None
    assert money.to_cad(10, "USD", (1.4, "2026-12-23")) == {"value": 14, "rate": 1.4, "rate_date": "2026-12-23", "reason": None}
    assert money.to_cad(10, "CAD")["value"] == 10
    for bad in (money.to_cad(10, "USD"), money.to_cad(None, "CAD"), money.to_cad(10, None)):
        assert bad["value"] is None and bad["reason"]

    calls = []
    def get(url, headers=None):
        calls.append(url)
        return {"observations": [{"d": "2026-12-23", "FXUSDCAD": {"v": "1.4"}}]}
    monkeypatch.setattr(reference, "_get", get)
    e = Env(tmp_path, Fake())
    for _ in range(2):
        assert money.on_date(e.data.db, e.data, "USD", "2026-12-23") == (1.4, "2026-12-23")
    assert len(calls) == 1 and "start_date=2026-12-18" in calls[0]
    assert money.latest(e.data, "USD") == (1.4, "2026-12-23")
    e.t = utc("2027-01-10T12:00")
    assert money.latest(e.data, "USD") is None

    def down(url, headers=None):
        raise ProviderError("down")
    monkeypatch.setattr(reference, "_get", down)
    assert money.on_date(e.data.db, e.data, "USD", "2025-03-03") is None


# -- positions
def ex(i, day, side, price, shares, fees=0, fx=None, symbol="AAPL", **extra):
    return {"id": i, "symbol": symbol, "date": day, "side": side, "price": price, "shares": shares,
            "fees": fees, "fx_to_cad": fx, "currency": "USD", **extra}


def test_fifo_by_hand():
    rows = [ex(1, "2026-01-05", "entry", 100, 10, fees=5, fx=1.40, plan_id=1),
            ex(2, "2026-01-06", "entry", 110, 10, fees=5, fx=1.41),
            ex(3, "2026-01-08", "exit", 120, 15, fees=6, fx=1.35)]
    out = positions.build(rows, {1: {"stop": 95}})
    [t] = out["positions"]
    # first lot: 10 x (120-100) - 5 - 4 = 191; second: 5 x (120-110) - 2.5 - 2 = 45.5
    assert [m["pnl"] for m in t["matches"]] == pytest.approx([191, 45.5])
    assert t["realized_pnl"] == pytest.approx(236.5)
    # CAD: proceeds at 1.35, cost at the entry day's rate
    assert t["realized_pnl_cad"] == pytest.approx((1200 - 4) * 1.35 - 1005 * 1.40 + (600 - 2) * 1.35 - 552.5 * 1.41)
    assert t["open_shares"] == 5 and t["avg_cost"] == pytest.approx(110.5) and t["cost_cad"] == pytest.approx(552.5 * 1.41)
    assert t["avg_entry"] == pytest.approx((10 * 100 + 5 * 110) / 15) and t["avg_exit"] == 120 and t["fees"] == 16
    # R on the 15 sold: risk per share 103.333 - 95
    assert t["r_multiple"] == pytest.approx(236.5 / ((1550 / 15 - 95) * 15)) and t["closed"] is None

    out = positions.build(rows + [ex(4, "2026-01-09", "exit", 90, 5), ex(5, "2026-02-01", "entry", 50, 1)])
    first, second = out["trades"]
    assert first["closed"] == "2026-01-09" and first["realized_pnl"] == pytest.approx(236.5 - 102.5 - 0)
    assert first["realized_pnl_cad"] is None and "rate" in first["cad_reason"]  # exit 4 has no rate
    assert first["r_multiple"] is None and "plan" in first["r_reason"]
    assert second["opening_execution_id"] == 5 and out["positions"] == [second] and not out["warnings"]


def test_old_oversold_rows_do_not_crash():
    out = positions.build([ex(1, "2026-01-05", "exit", 100, 5), ex(2, "2026-01-06", "entry", 90, 2),
                           ex(3, "2026-01-07", "exit", 95, 3)])
    assert len(out["warnings"]) == 2 and out["trades"][0]["realized_pnl"] == pytest.approx(10)


@pytest.mark.parametrize("change", [{"price": 1e308}, {"price": 0}, {"price": float("nan")}, {"shares": 1e308},
                                    {"shares": -1}, {"fees": -1}, {"date": "1900-01-01"}, {"date": "2027-01-05"},
                                    {"side": "exit", "shares": 11}, {"side": "exit", "date": "2026-01-04"}])
def test_validation_rejects(change):
    held = [ex(1, "2026-01-05", "entry", 100, 10)]
    good = {"date": "2026-01-06", "side": "entry", "price": 100, "shares": 10}
    positions.validate_execution(good, held, date(2026, 12, 29))
    positions.validate_execution(good | {"side": "exit"}, held, date(2026, 12, 29))
    with pytest.raises(ValueError):
        positions.validate_execution(good | change, held, date(2026, 12, 29))


def test_trade_entry_is_checked(tmp_path):
    e = Env(tmp_path, Fake(error=NotFound("No data for ZZZZ")))
    entry = {"symbol": "ZZZZ", "date": "2026-12-22", "side": "entry", "price": 100, "shares": 10}
    assert e.http.post("/api/executions", json=entry).status_code == 404
    entry["symbol"] = "RY.TO"  # in a built-in list: accepted without a download
    first = e.http.post("/api/executions", json=entry).json()["id"]
    assert e.http.post("/api/executions", json=entry | {"side": "exit", "shares": 11}).status_code == 422
    assert e.http.post("/api/executions", json=entry | {"price": 1e308}).status_code == 422
    out = e.http.post("/api/executions", json=entry | {"side": "exit"}).json()["id"]
    assert e.http.delete(f"/api/executions/{first}").status_code == 422
    assert e.http.delete(f"/api/executions/{out}").status_code == 204
    assert e.http.delete(f"/api/executions/{first}").status_code == 204


# -- jobs
def test_jobs_log_failures_and_keep_running(tmp_path):
    db, runs = DB(tmp_path / "x.db"), []

    def flaky():
        runs.append(1)
        if len(runs) == 1:
            raise ProviderError("down")
    s = Scheduler(db, [Job("t", 0.01, flaky, delay=0)], lambda: utc("2026-12-29T00:00"))
    s.start()
    deadline = time.monotonic() + 5
    while len(runs) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    s.stop()
    n = len(runs)
    time.sleep(0.05)
    assert n >= 3 and len(runs) == n
    with db.connect() as con:
        row = con.execute("SELECT * FROM source_log WHERE source='job:t'").fetchone()
    assert "down" in row["last_error"] and row["last_ok"]


def test_route_jobs_start_only_with_the_app(tmp_path, monkeypatch):
    from app.routes import system
    ran = []
    monkeypatch.setattr(system, "jobs", lambda ctx: [Job("probe", 60, lambda: ran.append(1), delay=0)], raising=False)
    app = create_app(tmp_path, {"yfinance": Fake()})
    assert "probe" in [j.name for j in app.state.jobs.jobs]
    TestClient(app, base_url="http://127.0.0.1").get("/api/health")
    assert ran == []
    with TestClient(app, base_url="http://127.0.0.1"):
        deadline = time.monotonic() + 5
        while not ran and time.monotonic() < deadline:
            time.sleep(0.01)
    assert ran == [1]


# -- app
def test_unexpected_errors_are_plain(tmp_path):
    app = create_app(tmp_path, {"yfinance": Fake(error=RuntimeError("secret detail"))})
    r = TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False).get("/api/chart/AAPL")
    assert r.status_code == 500 and "secret" not in r.text and "Swingdesk" in r.json()["detail"]


def test_env_file_with_byte_order_mark_and_bad_port(tmp_path, monkeypatch):
    monkeypatch.delenv("SWINGDESK_TEST_KEY", raising=False)
    (tmp_path / ".env").write_bytes(b"\xef\xbb\xbfSWINGDESK_TEST_KEY=x\n")
    config.load_env(tmp_path / ".env")
    import os
    assert os.environ.pop("SWINGDESK_TEST_KEY") == "x"
    assert config.port(None) == 8765 and config.port(" 9000 ") == 9000
    for bad in ("abc", "0", "70000", "8.5"):
        with pytest.raises(SystemExit, match="SWINGDESK_PORT"):
            config.port(bad)


def test_validation_errors_do_not_repeat_the_input(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    http = TestClient(create_app(tmp_path), base_url="http://127.0.0.1", raise_server_exceptions=False)
    r = http.post("/api/watchlist", content=b'{"symbol": {"secret": "\\ud800 hunter2"}}',
                  headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and "hunter2" not in r.text and r.json()["detail"][0]["msg"]
