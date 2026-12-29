"""Alerts, backup, restore, export and search. All prices are synthetic fixtures; no test touches the network."""
import csv
import io
import sqlite3
import time
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from app import alerts, backup, market_clock as clock, scanner, signals
from app.db import MIGRATIONS
from app.providers import reference
from app.providers.base import ProviderError
from app.routes import search
from tests.test_m1 import Env, Fake, make_bars, no_wait, utc  # noqa: F401

DAYS = lambda end, n: clock.calendar("XNYS").sessions_window(pd.Timestamp(end), -n).strftime("%Y-%m-%d")


def frame(closes, end="2026-12-28", volume=1e6):
    c = np.asarray(closes, dtype=float)
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c, "adj_close": c, "volume": volume},
                        index=DAYS(end, len(c)))


def setup_env(tmp_path, bars, now="2026-12-28T22:00"):
    fake = Fake(bars=bars)
    e = Env(tmp_path, fake, now=now)
    e.fake = fake
    return e


def extend(e, close, day, volume=1e6):
    """The next session arrives: the clock moves to after its close."""
    row = pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close, "adj_close": close,
                        "volume": volume}, index=[day])
    e.fake.bars = pd.concat([e.fake.bars, row])
    e.t = utc(day + "T22:00")


def add(e, kind="price", condition=None, repeat=False, symbol="AAPL"):
    r = e.http.post("/api/alerts", json={"kind": kind, "symbol": symbol, "repeat": repeat,
                                         "condition": condition or {"op": "above", "price": 110}})
    assert r.status_code == 201, r.text
    return r.json()


def check(e):
    return e.http.post("/api/alerts/check").json()


def events(e):
    return e.http.get("/api/alerts/events").json()


# -- conditions at their boundaries ------------------------------------------------
@pytest.mark.parametrize("op,price,hit", [("above", 110, True), ("above", 109.99, False), ("above", 110.01, True),
                                          ("below", 110, True), ("below", 110.01, False), ("below", 109.99, True)])
def test_price_boundary(op, price, hit):
    assert alerts.price_hit({"op": op, "price": 110}, price) is hit


def judged(rule, closes, kind="indicator", volume=1e6):
    done = frame(closes, volume=volume)
    truth, value = alerts.session_values(kind, rule, signals.evaluate(done))
    return truth, value


def test_sma_cross_needs_a_close_beyond_the_average():
    flat = [100] * 60
    for op, last, want in [("above", 100, False), ("above", 101, True), ("below", 100, False), ("below", 99, True)]:
        truth, value = judged({"metric": "sma", "op": op, "period": 20}, flat + [last])
        assert truth.iloc[-1] == want, (op, last)
    # the 200-day average is unknown with 61 bars, not false
    truth, _ = judged({"metric": "sma", "op": "above", "period": 200}, flat + [101])
    assert truth.isna().all()


def test_rsi_and_volume_boundaries():
    closes = list(100 + np.sin(np.arange(80)) * 3)
    _, rsi = judged({"metric": "rsi", "op": "above", "level": 50}, closes)
    last = float(rsi.iloc[-1])
    for op, level, want in [("above", last, True), ("above", last + 1e-6, False),
                            ("below", last, True), ("below", last - 1e-6, False)]:
        truth, _ = judged({"metric": "rsi", "op": op, "level": level}, closes)
        assert truth.iloc[-1] == want, (op, level)
    # 20 sessions of 1,000,000 then 2,000,000: exactly twice
    volume = [1e6] * 20 + [2e6]
    assert judged({"metric": "volume", "multiple": 2}, [100] * 21, volume=volume)[0].iloc[-1]
    assert not judged({"metric": "volume", "multiple": 2.0001}, [100] * 21, volume=volume)[0].iloc[-1]
    assert pd.isna(judged({"metric": "volume", "multiple": 2}, [100] * 20, volume=[1e6] * 20)[0].iloc[-1])


@pytest.mark.parametrize("kind,bad", [
    ("price", {"op": "above"}), ("price", {"op": "up", "price": 1}), ("price", {"op": "above", "price": 0}),
    ("price", {"op": "above", "price": "5"}), ("price", {"op": "above", "price": True}),
    ("indicator", {"metric": "rsi", "op": "above", "level": 101}), ("indicator", {"metric": "sma", "op": "above", "period": 30}),
    ("indicator", {"metric": "volume", "multiple": 0}), ("indicator", {"metric": "macd"}),
    ("setup", {"setup": "uptrend"}), ("other", {})])
def test_bad_conditions_are_refused(tmp_path, kind, bad):
    e = setup_env(tmp_path, frame([100] * 40))
    r = e.http.post("/api/alerts", json={"kind": kind, "symbol": "AAPL", "condition": bad})
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)


# -- firing -------------------------------------------------------------------------
def test_price_alert_fires_on_the_crossing_only(tmp_path):
    e = setup_env(tmp_path, frame([100] * 40))
    a = add(e)
    assert not a["already_true"] and a["status"] == "active" and a["description"] == "Price at or above 110.00 USD"
    assert check(e)["fired"] == 0
    extend(e, 110, "2026-12-29")  # exactly the level
    assert check(e) == {"checked": 1, "fired": 1, "waiting": 0}
    ev = events(e)
    assert [x["bar_date"] for x in ev] == ["2026-12-29"] and "110.00" in ev[0]["message"] and ev[0]["seen_at"] is None
    a = e.http.get("/api/alerts").json()[0]
    assert a["status"] == "triggered" and a["last_triggered"]
    assert check(e)["checked"] == 0 and len(events(e)) == 1


def test_already_true_at_creation_waits_and_says_so(tmp_path):
    e = setup_env(tmp_path, frame([120] * 40))
    a = add(e, repeat=True)
    assert a["already_true"] and a["note"] == alerts.WAITING
    extend(e, 121, "2026-12-29")
    assert check(e)["fired"] == 0
    extend(e, 100, "2026-12-30")  # falls back under: armed
    check(e)
    assert not e.http.get("/api/alerts").json()[0]["already_true"]
    extend(e, 115, "2026-12-31")
    assert check(e)["fired"] == 1


def test_repeat_fires_once_per_crossing_and_never_twice_per_bar(tmp_path):
    e = setup_env(tmp_path, frame([100] * 40))
    add(e, repeat=True)
    extend(e, 111, "2026-12-29")
    assert check(e)["fired"] == 1
    e.fake.bars.loc["2026-12-29", ["low", "close", "adj_close"]] = [90, 100, 100]
    e.t = utc("2026-12-29T23:00")
    e.data.daily("AAPL", force=True)
    check(e)
    e.fake.bars.loc["2026-12-29", ["high", "close", "adj_close"]] = [120, 112, 112]
    e.data.daily("AAPL", force=True)
    assert check(e)["fired"] == 0 and len(events(e)) == 1  # same bar
    extend(e, 100, "2026-12-30")
    check(e)
    extend(e, 130, "2026-12-31")
    assert check(e)["fired"] == 1 and len(events(e)) == 2
    assert e.http.get("/api/alerts").json()[0]["status"] == "active"


def test_no_duplicate_firing_after_a_restart(tmp_path):
    e = setup_env(tmp_path, frame([100] * 40))
    add(e, repeat=True)
    add(e, "indicator", {"metric": "sma", "op": "above", "period": 20}, repeat=True)
    extend(e, 111, "2026-12-29")
    assert check(e)["fired"] == 2
    again = setup_env(tmp_path, e.fake.bars, now="2026-12-30T01:00")
    assert check(again)["fired"] == 0 and len(events(again)) == 2


def test_completed_session_alerts_ignore_the_unfinished_bar(tmp_path):
    e = setup_env(tmp_path, frame([100] * 40))
    add(e, "indicator", {"metric": "sma", "op": "above", "period": 20})
    extend(e, 120, "2026-12-29")
    e.t = utc("2026-12-29T16:00")  # 11:00 in New York: the 29th is still trading
    assert check(e)["fired"] == 0
    e.t = utc("2026-12-29T22:00")
    assert check(e)["fired"] == 1
    assert "crossed above the 20-day average" in events(e)[0]["message"]


def test_price_alert_sees_the_session_in_progress(tmp_path):
    e = setup_env(tmp_path, frame([100] * 40))
    add(e)
    extend(e, 111, "2026-12-29")
    e.t = utc("2026-12-29T16:00")
    assert check(e)["fired"] == 1


def test_sessions_missed_while_closed_are_checked(tmp_path):
    e = setup_env(tmp_path, frame([100] * 40))
    add(e, "indicator", {"metric": "sma", "op": "above", "period": 20})
    extend(e, 120, "2026-12-29")
    extend(e, 90, "2026-12-30")  # crossed and fell back while the app was off
    assert check(e)["fired"] == 1 and events(e)[0]["bar_date"] == "2026-12-29"


def test_setup_alert_uses_the_shared_rules(tmp_path):
    e = setup_env(tmp_path, frame(np.linspace(50, 150, 300)))
    a = add(e, "setup", {"setup": "breakout"})
    assert not a["already_true"]
    extend(e, 165, "2026-12-29", volume=5e6)
    done = e.fake.bars
    assert bool(signals.evaluate(done).breakout.iloc[-1])
    assert check(e)["fired"] == 1 and "breakout setup matched on 2026-12-29" in events(e)[0]["message"]


def test_stale_price_data_is_not_judged(tmp_path):
    e = setup_env(tmp_path, frame([100] * 40))
    add(e)
    e.t = utc("2027-01-08T22:00")
    e.fake.error = ProviderError("down")
    assert check(e)["fired"] == 0
    assert "stale" in e.http.get("/api/alerts").json()[0]["note"]


def test_pause_resume_delete_and_history(tmp_path):
    e = setup_env(tmp_path, frame([100] * 40))
    a = add(e)
    assert e.http.post("/api/alerts", json={"kind": "price", "symbol": "AAPL",
                                             "condition": {"op": "above", "price": 110}}).status_code == 409
    url = f"/api/alerts/{a['id']}"
    assert e.http.patch(url, json={"status": "paused"}).json()["status"] == "paused"
    extend(e, 120, "2026-12-29")
    assert check(e)["checked"] == 0
    resumed = e.http.patch(url, json={"status": "active"}).json()
    assert resumed["already_true"] and check(e)["fired"] == 0  # what happened while paused does not fire
    extend(e, 100, "2026-12-30")
    check(e)
    extend(e, 120, "2026-12-31")
    assert check(e)["fired"] == 1
    ids = [x["id"] for x in events(e)]
    assert e.http.post("/api/alerts/events/seen", json={"ids": ids}).status_code == 204
    assert e.http.get("/api/alerts/events?unseen=true").json() == []
    assert e.http.patch(url, json={"status": "triggered"}).status_code == 422
    assert e.http.delete(url).status_code == 204
    assert events(e) == [] and e.http.delete(url).status_code == 404
    assert e.http.patch(url, json={"status": "paused"}).status_code == 404


def test_only_alerted_symbols_are_fetched(tmp_path):
    e = setup_env(tmp_path, frame([100] * 40))
    assert check(e)["checked"] == 0 and e.fake.calls == 0
    add(e)
    add(e, symbol="MSFT", condition={"op": "below", "price": 50})
    calls = e.fake.calls
    check(e)
    assert e.fake.calls == calls  # within 15 minutes nothing is asked again


# -- backup, restore, export -------------------------------------------------------
def seed(e):
    add(e)
    assert e.http.post("/api/watchlist", json={"symbol": "AAPL", "note": "=HYPERLINK(1)"}).status_code == 201
    assert e.http.post("/api/executions", json={"symbol": "AAPL", "date": "2026-12-24", "side": "entry", "price": 100,
                                                "shares": 10, "fees": 1, "note": "-trim"}).status_code == 201
    r = e.http.post("/api/plans", json={"symbol": "AAPL", "entry": 100, "stop": 95, "targets": [110, 120], "notes": "@me"})
    assert r.status_code == 201
    with e.http.app.state.ctx.db.connect() as con:
        con.execute("INSERT INTO auth_sessions (token_hash, created_at, expires_at) VALUES ('secret','a','b')")
        con.execute("INSERT OR REPLACE INTO kv_cache VALUES ('backtest_count:x','3','backtest','2026-12-01')")


def count(path, table, where=""):
    with sqlite3.connect(path) as con:
        return con.execute(f"SELECT COUNT(*) FROM {table} {where}").fetchone()[0]


def download(e, tmp_path, name, query=""):
    r = e.http.get("/api/backup" + query)
    assert r.status_code == 200
    path = tmp_path / name
    path.write_bytes(r.content)
    return path


def upload(e, data):
    return e.http.post("/api/restore", content=data, headers={"Content-Type": "application/octet-stream"})


def snapshot(e):
    with sqlite3.connect(e.http.app.state.ctx.db.path) as con:
        return list(con.iterdump())


def test_backup_leaves_out_sessions_and_optionally_prices(tmp_path):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    seed(e)
    full = download(e, tmp_path, "full.db")
    small = download(e, tmp_path, "small.db", "?prices=false")
    assert count(full, "auth_sessions") == 0 == count(small, "auth_sessions")
    assert b"secret" not in full.read_bytes() and b"secret" not in small.read_bytes()
    assert count(full, "bars") == 40 and count(small, "bars") == 0 == count(small, "series_meta")
    assert count(small, "kv_cache") == 1 and count(small, "executions") == 1
    assert not list((tmp_path / "data" / "backups").glob("tmp-*"))


def test_backup_change_restore(tmp_path):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    seed(e)
    full = download(e, tmp_path, "full.db").read_bytes()
    before = e.http.get("/api/export/executions.csv").text
    trade = e.http.get("/api/chart/AAPL").json()["executions"][0]["id"]
    assert e.http.delete(f"/api/executions/{trade}").status_code == 204
    e.http.post("/api/watchlists", json={"name": "New one"})
    r = upload(e, full)
    assert r.status_code == 200, r.text
    assert r.json()["kept_prices"] is False
    assert e.http.get("/api/export/executions.csv").text == before
    assert [w["name"] for w in e.http.get("/api/watchlists").json()] == ["Watchlist"]
    db = e.http.app.state.ctx.db.path
    assert count(db, "auth_sessions") == 1  # the current sign-ins stay
    with sqlite3.connect(db) as con:
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    safety = tmp_path / "data" / "backups" / r.json()["safety_copy"]
    assert count(safety, "executions") == 0 and count(safety, "watchlists") == 2
    assert not list((tmp_path / "data" / "backups").glob("tmp-*"))


def test_restoring_without_prices_keeps_downloaded_prices(tmp_path):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    seed(e)
    small = download(e, tmp_path, "small.db", "?prices=false").read_bytes()
    r = upload(e, small)
    assert r.status_code == 200 and r.json()["kept_prices"] is True
    db = e.http.app.state.ctx.db.path
    assert count(db, "bars") == 40 and count(db, "series_meta") == 1 and count(db, "executions") == 1
    assert count(db, "kv_cache", "WHERE source='backtest'") == 1


def make(tmp_path, name, *statements, base=None):
    path = tmp_path / name
    if base:
        path.write_bytes(base)
    with sqlite3.connect(path) as con:
        for s in statements:
            con.execute(s)
    return path.read_bytes()


def test_bad_files_are_refused_and_change_nothing(tmp_path):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    seed(e)
    good = download(e, tmp_path, "good.db").read_bytes()
    cases = {
        "not a database": (b"hello", "not a database file"),
        "empty": (b"", "not a database file"),
        "truncated": (good[: len(good) // 2], "incomplete"),
        "last bytes missing": (good[:-704], "incomplete"),  # SQLite's integrity check accepts this one
        "one page missing": (good[:-4096], "incomplete"),
        "scrambled": (good[:100] + b"\xff" * (len(good) - 100), ""),
        "foreign": (make(tmp_path, "f.db", "CREATE TABLE cats (name)"), "not a Swingdesk backup"),
        "newer": (make(tmp_path, "n.db", f"PRAGMA user_version={len(MIGRATIONS) + 1}", base=good), "newer version"),
        "missing table": (make(tmp_path, "m.db", "DROP TABLE alert_events", base=good), "not a Swingdesk backup"),
        "trigger": (make(tmp_path, "t.db", "CREATE TRIGGER x AFTER INSERT ON alerts BEGIN DELETE FROM bars; END",
                         base=good), "never creates"),
        "bad value": (make(tmp_path, "v.db", "PRAGMA ignore_check_constraints=1",
                           "UPDATE executions SET price = -1", base=good), ""),
        "bad json": (make(tmp_path, "j.db", "UPDATE alerts SET condition='{'", base=good), "unreadable"),
        "bad alert": (make(tmp_path, "a.db", "UPDATE alerts SET condition='{\"rule\":{\"op\":\"x\"}}'", base=good), "alert"),
        "bad settings": (make(tmp_path, "s.db", "INSERT OR REPLACE INTO settings VALUES ('settings','{\"account_size\":-1}')",
                              base=good), "settings"),
        "orphan": (make(tmp_path, "o.db", "INSERT INTO alert_events (alert_id,at,bar_date,message) VALUES (999,'a','b','c')",
                        base=good), "missing ones"),
    }
    before = snapshot(e)
    for name, (data, words) in cases.items():
        r = upload(e, data)
        assert r.status_code == 422, (name, r.text)
        assert words in r.json()["detail"], (name, r.json())
        assert snapshot(e) == before, name
    assert not list((tmp_path / "data" / "backups").glob("tmp-*"))
    assert e.http.post("/api/restore", content=good, headers={"Content-Type": "text/plain"}).status_code == 415


@pytest.mark.parametrize("broken", ["_swap", "export"])
def test_a_failure_part_way_leaves_the_data_as_it_was(tmp_path, monkeypatch, broken):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    seed(e)
    good = download(e, tmp_path, "good.db").read_bytes()
    e.http.post("/api/watchlists", json={"name": "Keep me"})
    before = snapshot(e)

    def fail(*a, **k):
        raise sqlite3.OperationalError("disk is full")
    monkeypatch.setattr(backup, broken, fail)
    r = upload(e, good)
    assert r.status_code == 422 and "disk is full" in r.json()["detail"]
    assert snapshot(e) == before


def test_restore_with_the_database_in_use(tmp_path):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    seed(e)
    good = download(e, tmp_path, "good.db").read_bytes()
    e.http.post("/api/watchlists", json={"name": "Later"})
    reader = sqlite3.connect(e.http.app.state.ctx.db.path)
    try:
        assert reader.execute("SELECT COUNT(*) FROM watchlists").fetchone()[0] == 2
        assert upload(e, good).status_code == 200
        assert reader.execute("SELECT COUNT(*) FROM watchlists").fetchone()[0] == 1
    finally:
        reader.close()


def test_restoring_an_older_backup_migrates_it(tmp_path):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    old = tmp_path / "old.db"
    with sqlite3.connect(old) as con:
        con.executescript("""
CREATE TABLE bars (symbol TEXT NOT NULL, date TEXT NOT NULL, open REAL NOT NULL, high REAL NOT NULL,
  low REAL NOT NULL, close REAL NOT NULL, adj_close REAL, volume INTEGER, PRIMARY KEY (symbol, date)) WITHOUT ROWID;
CREATE TABLE series_meta (symbol TEXT PRIMARY KEY, provider TEXT NOT NULL, fetched_at TEXT NOT NULL,
  name TEXT, currency TEXT, exchange TEXT, kind TEXT);
CREATE TABLE watchlist (symbol TEXT PRIMARY KEY, added_at TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');
CREATE TABLE executions (id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, date TEXT NOT NULL,
  side TEXT NOT NULL CHECK (side IN ('entry','exit')), price REAL NOT NULL CHECK (price > 0),
  shares REAL NOT NULL CHECK (shares > 0), note TEXT NOT NULL DEFAULT '');
INSERT INTO watchlist VALUES ('SHOP.TO','2026-01-02T00:00:00+00:00','old note');
""")
    r = upload(e, old.read_bytes())
    assert r.status_code == 200, r.text
    assert [(i["symbol"], i["note"]) for i in e.http.get("/api/watchlists").json()[0]["items"]] == [("SHOP.TO", "old note")]


def test_daily_copies_keep_seven(tmp_path):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    seed(e)
    db = e.http.app.state.ctx.db.path
    for day in range(1, 11):
        assert backup.daily(db, date(2026, 12, day))
    assert backup.daily(db, date(2026, 12, 10)) is None
    listed = e.http.get("/api/backups").json()["files"]
    assert sorted(f["name"] for f in listed) == [f"auto-2026-12-{d:02d}.db" for d in range(4, 11)]
    assert count(backup.folder(db) / "auto-2026-12-10.db", "bars") == 0
    name = listed[0]["name"]
    assert e.http.get(f"/api/backups/{name}").status_code == 200
    assert e.http.post(f"/api/backups/{name}/restore").status_code == 200
    assert (backup.folder(db) / name).exists() and count(db, "bars") == 40
    for bad in ("..%2Fswingdesk.db", "swingdesk.db", "auto-2000-01-01.db"):
        assert e.http.get(f"/api/backups/{bad}").status_code == 404
        assert e.http.post(f"/api/backups/{bad}/restore").status_code == 404


def rows(e, what):
    r = e.http.get(f"/api/export/{what}.csv")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    return list(csv.DictReader(io.StringIO(r.text.lstrip("\ufeff")))), r.text


def test_exports_round_trip_and_neutralise_formulas(tmp_path):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    seed(e)
    trade = e.http.get("/api/chart/AAPL").json()["executions"][0]["id"]
    assert e.http.put(f"/api/journal/{trade}", json={"thesis": "+1 idea", "tags": ["a", "b"]}).status_code == 200
    executions, text = rows(e, "executions")
    assert executions[0] | {"FX date": "", "FX to CAD": "", "Currency": ""} == {
        "Date": "2026-12-24", "Symbol": "AAPL", "Action": "Buy", "Quantity": "10.0", "Price": "100.0", "Commission": "1.0",
        "Currency": "", "FX to CAD": "", "FX date": "", "Note": "'-trim", "Plan id": ""}
    # the importer reads the file the export wrote
    preview = e.http.post("/api/import/preview", json={"csv": text, "source": "export"}).json()
    got = preview["rows"][0]["execution"]
    assert (got["symbol"], got["date"], got["side"], got["shares"], got["price"]) == ("AAPL", "2026-12-24", "entry", 10, 100)
    plans, _ = rows(e, "plans")
    assert plans[0]["Targets"] == "110 120" and plans[0]["Notes"] == "'@me" and plans[0]["Stop"] == "95.0"
    lists, _ = rows(e, "watchlists")
    assert lists[0]["Note"] == "'=HYPERLINK(1)" and lists[0]["Symbol"] == "AAPL"
    journal, _ = rows(e, "journal")
    assert journal[0]["Thesis"] == "'+1 idea" and journal[0]["Tags"] == "a, b"
    assert e.http.get("/api/export/secrets.csv").status_code == 404
    assert backup.cell(-5.0) == -5.0 and backup.cell("\t=1") == "'\t=1"


# -- search -------------------------------------------------------------------------
def test_ranking_puts_exact_then_held_then_watched():
    names = {"SHOP.TO": "Shopify", "SHOP": "Shopify", "SHO": "Sunstone Hotel", "SHW": "Sherwin-Williams",
             "AAA": "The Shoe Company", "BBB": "Workshop Inc"}
    got = search.rank("SHO", names, held={"AAA"}, watched={"SHW", "BBB"})
    assert [r["symbol"] for r in got] == ["SHO", "AAA", "BBB", "SHOP", "SHOP.TO"]
    assert got[1]["group"] == "held" and got[2]["group"] == "watchlist"
    assert [r["symbol"] for r in search.rank("SHOP", names, set(), set())][:2] == ["SHOP", "SHOP.TO"]
    assert search.rank("ZZZ", names, set(), set()) == []


def test_search_uses_local_names_without_the_network(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    asked = []

    def quotes(q):
        asked.append(q)
        return [["NTDOY", "Nintendo ADR", "OTC"]]
    monkeypatch.setattr(search, "yahoo_quotes", quotes)
    e = setup_env(tmp_path, frame([100] * 40))
    assert e.http.get("/api/search?q=apple").json()["results"][0]["symbol"] == "AAPL"
    assert asked == ["APPLE"]
    assert e.http.get("/api/search?q=AAPL").json()["results"][0]["symbol"] == "AAPL"
    assert e.http.get("/api/search?q=nintendo&remote=0").json()["results"] == []
    assert asked == ["APPLE"]  # a full ticker and remote=0 ask nobody
    for _ in range(2):
        assert e.http.get("/api/search?q=nintendo").json()["results"][0]["symbol"] == "NTDOY"
    assert asked == ["APPLE", "NINTENDO"]  # cached
    assert e.http.get("/api/search?q=").json()["results"] == []


def test_search_survives_yahoo_failing(tmp_path, monkeypatch):
    def down(q):
        raise ProviderError("down")
    monkeypatch.setattr(search, "yahoo_quotes", down)
    r = setup_env(tmp_path, frame([100] * 40)).http.get("/api/search?q=apple").json()
    assert r["results"][0]["symbol"] == "AAPL" and r["yahoo_error"] == "down"


def test_a_bare_ticker_also_finds_the_other_listing(tmp_path, monkeypatch):
    monkeypatch.setattr(search, "yahoo_quotes", lambda q: [["SHOP", "Shopify Inc.", "NASDAQ"]])
    r = setup_env(tmp_path, frame([100] * 40)).http.get("/api/search?q=shop").json()
    assert [x["symbol"] for x in r["results"]][:2] == ["SHOP", "SHOP.TO"]


def test_yahoo_quotes_keep_us_and_tsx_listings():
    q = lambda s, x, t="EQUITY": {"symbol": s, "exchange": x, "quoteType": t, "longname": s + " Inc"}
    got = search.parse_quotes([q("SHOP.TO", "TOR"), q("SHOP", "NMS"), q("SHOP.NE", "NEO"), q("SHOP.MX", "MEX"),
                               q("^GSPC", "SNP", "INDEX"), q("BTC-USD", "CCC", "CRYPTOCURRENCY"), "junk"])
    assert [s for s, *_ in got] == ["SHOP.TO", "SHOP", "^GSPC"]


@pytest.mark.parametrize("change", [
    "UPDATE executions SET price = 9e999", "UPDATE executions SET date = 'garbage'",
    "UPDATE executions SET shares = 1e300", "UPDATE watchlist_items SET added_at = 'never'",
    "INSERT INTO ui_state VALUES ('x', x'00ff', '2026-01-01T00:00:00+00:00')"])
def test_values_that_would_break_pages_are_refused(tmp_path, change):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    seed(e)
    e.http.post("/api/watchlist", json={"symbol": "AAPL"})
    good = download(e, tmp_path, "good.db").read_bytes()
    before = snapshot(e)
    r = upload(e, make(tmp_path, "bad.db", change, base=good))
    assert r.status_code == 422, r.text
    assert snapshot(e) == before
    assert upload(e, good).status_code == 200


def test_cloud_models_are_never_used(monkeypatch):
    from app.routes import brief
    local, cloud = {"name": "llama3.2:3b"}, {"name": "gpt-oss:120b-cloud"}
    remote = {"name": "renamed", "remote_host": "https://ollama.com:443"}
    monkeypatch.delenv("OLLAMA_URL", raising=False)

    def with_models(*models, wanted=None):
        monkeypatch.setattr(brief, "ask", lambda *a, **k: {"models": list(models)})
        monkeypatch.setenv("OLLAMA_MODEL", wanted or "")
        return brief.model()
    assert with_models(cloud, remote, local)[1] == "llama3.2:3b"
    assert with_models(cloud, remote)[:2] == (None, None)
    assert with_models(cloud, local, wanted=cloud["name"])[0] is None
    assert with_models(local, wanted="typo")[0] is None


def test_odd_input_and_other_websites_are_refused(tmp_path):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    assert e.http.get("/api/chart/A%0AB").status_code == 422
    assert e.http.delete("/api/executions/" + "9" * 23).status_code == 422
    for site, status in (("cross-site", 403), ("same-site", 403), ("same-origin", 200), ("none", 200)):
        assert e.http.get("/api/settings", headers={"Sec-Fetch-Site": site}).status_code == status


def wait_for_backtest(e, response):
    job, deadline = response.json(), time.monotonic() + 30  # a quick run answers with the result itself
    while job.get("running") and time.monotonic() < deadline:
        time.sleep(0.05)
        job = e.http.get("/api/backtests/job").json()
    assert "id" in job or (job.get("run_id") and not job.get("error")), job


# Every key the app stores in kv_cache through DataService.reference.
CACHED = ("splits:MSFT", "search:MIC", "statements:AAPL", "estimates:AAPL", "earnings:AAPL", "news:AAPL", "boc_rates",
          "boc_rates_policy", "sec_tickers", "sec_cik_list", "sec_names", "sec_index:320193", "sec_annual:320193",
          "cik:full:AAPL", "annual_yahoo:AAPL")


@pytest.mark.parametrize("query", ["", "?prices=false"])
def test_a_backup_of_every_kind_of_record_restores(tmp_path, query, monkeypatch):
    """Fill each table the app writes to, through the app, so a stricter check cannot refuse our own backups."""
    monkeypatch.setattr(reference, "boc_history", lambda c, start, end: {start: 1.4, end: 1.4})
    e = setup_env(tmp_path / "data", frame([100] * 320))
    seed(e)
    first = e.http.get("/api/executions").json()[0]["id"]
    ok = lambda r: r.status_code < 300 or pytest.fail(r.text)
    ok(e.http.put(f"/api/journal/{first}", json={"setup": "pullback", "thesis": "t", "tags": ["a"]}))
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 10
    ok(e.http.put(f"/api/journal/{first}/snapshot", content=png, headers={"Content-Type": "image/png"}))
    ok(e.http.put("/api/reviews/2026-12-21", json={"went_well": "waited"}))
    ok(e.http.post("/api/levels/AAPL", json={"price": 99.5, "label": "support"}))
    ok(e.http.post("/api/filters", json={"name": "Mine", "query": {"lists": ["sp500"]}}))
    ok(e.http.put("/api/ui/compare", json={"value": [1, None]}))
    ok(e.http.put("/api/settings", json={"account_size": 50000}))
    ok(e.http.post("/api/import", json={"csv": "Date,Action,Symbol,Quantity,Price,Currency\n"
                                               "2026-12-01,Buy,MSFT,3,100.125,USD\n"}))
    wait_for_backtest(e, e.http.post("/api/backtests", json={"symbols": ["AAPL"], "setups": ["pullback"]}))
    extend(e, 120, "2026-12-29")  # the price alert fires, leaving a history row
    assert check(e)["fired"] == 1
    data = e.http.app.state.ctx.data
    for key in CACHED:
        value = [{"date": "2026-12-28", "ratio": 2.0}] if key == "splits:MSFT" else {"n": [1.5, None, "x"]}
        data.reference(key, "test", lambda value=value: value, timedelta(hours=1))
    scanner.facts(data, e.http.app.state.ctx.db, ["AAPL"])
    assert [i["symbol"] for i in e.http.get("/api/splits").json()["issues"]] == ["MSFT"]  # a split still to decide
    path = download(e, tmp_path, "all.db", query)
    empty = [t for t in ("watchlist_items", "ui_state", "price_levels", "saved_filters", "trade_plans", "executions",
                         "journal_entries", "weekly_reviews", "alerts", "alert_events", "backtest_runs", "settings",
                         "kv_cache") if not count(path, t)]
    assert not empty
    if not query:  # a data-only copy keeps the backtest tally and none of the downloads
        assert count(path, "kv_cache") > len(CACHED) and count(path, "bars") and count(path, "fx_rates")
    assert e.http.delete(f"/api/executions/{first}").status_code == 204
    r = upload(e, path.read_bytes())
    assert r.status_code == 200, r.text
    assert e.http.get(f"/api/journal/{first}/snapshot").content == png


def test_a_database_from_the_first_version_restores(tmp_path):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    old = tmp_path / "v1.db"
    with sqlite3.connect(old) as con:
        MIGRATIONS[0](con)
        con.execute("PRAGMA user_version=1")
        con.execute("INSERT INTO bars VALUES ('AAPL','2026-12-24',100,101,99,100,100,1000000)")
        con.execute("INSERT INTO series_meta VALUES ('AAPL','yfinance','2026-12-24T22:00:00+00:00','Apple','USD','NMS',"
                    "'EQUITY',NULL)")
        con.execute("INSERT INTO watchlist VALUES ('AAPL','2026-12-24T22:00:00+00:00','')")
        con.execute("INSERT INTO executions (symbol,date,side,price,shares,note) VALUES ('AAPL','2026-12-24','entry',100,5,'')")
        con.execute("INSERT INTO kv_cache VALUES ('splits:AAPL','[]','yahoo_splits','2026-12-24T22:00:00+00:00')")
    r = upload(e, old.read_bytes())
    assert r.status_code == 200, r.text
    assert e.http.get("/api/executions").json()[0]["currency"] == "USD"


def test_exported_numbers_have_no_float_noise(tmp_path):
    e = setup_env(tmp_path / "data", frame([100] * 40))
    p = e.http.post("/api/plans", json={"symbol": "AAPL", "entry": 0.1 + 0.2 + 100, "stop": 95, "targets": [1234.5678]})
    assert p.status_code == 201, p.text
    for side, day, at in (("entry", "2026-12-23", 100.1), ("exit", "2026-12-24", 128.1729)):
        assert e.http.post("/api/executions", json={"symbol": "AAPL", "date": day, "side": side, "price": at,
                                                    "shares": 10, "plan_id": p.json()["id"]}).status_code == 201
    read = lambda what: list(csv.DictReader(io.StringIO(e.http.get(f"/api/export/{what}.csv").text.lstrip("\ufeff"))))
    # (128.1729 - 100.1) x 10 = 280.729; R = 280.729 / ((100.1 - 95) x 10) = 5.5045...
    trade = read("journal")[0]
    assert (trade["P/L"], trade["R"]) == ("280.73", "5.504")
    assert [(r["Entry"], r["Targets"]) for r in read("plans")] == [("100.3", "1234.5678")]
    assert read("executions")[1]["Price"] == "128.1729"
