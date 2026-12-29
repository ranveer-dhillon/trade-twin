"""Backtest and replay rules, with hand-worked numbers. Synthetic data only."""
import csv
import io
import math
import time

import numpy as np
import pandas as pd
import pytest

from app import backtest, market_clock as clock, replay, signals
from app.routes.backtests import trades_csv
from tests.test_arch import walk
from tests.test_m1 import Env, Fake, no_wait  # noqa: F401 (no_wait is an autouse fixture)

P = {"capital": 10_000, "risk_pct": 1, "max_positions": 10, "stop_atr": 2, "target_r": 2, "max_hold": 20,
     "trend_exit": False, "fee": 0, "slippage_pct": 0}
DAYS = [f"2026-01-{d:02d}" for d in (5, 6, 7, 8, 9)]


def bar(o, h=None, lo=None, c=None, sma50=0.0):
    return (o, h if h is not None else o + 1, lo if lo is not None else o - 1, c if c is not None else o, sma50)


def symbol(rows, signals_on=(0,), atr=5.0, rank=0.0, days=DAYS):
    """Prepared arrays with a signal at the close of the given bar numbers."""
    a = {k: np.array([r[i] for r in rows], float) for i, k in enumerate(("open", "high", "low", "close", "sma50"))}
    a["index"] = {d: i for i, d in enumerate(days[:len(rows)])}
    return a, {days[i]: ("pullback", atr, rank) for i in signals_on}


def run(prepared, days=DAYS, **p):
    return backtest.simulate(prepared, days, P | p)


# entry 100 at the open of the second day, stop 90 (2 x ATR 5), target 120, 1% of 10,000 = 100 / 10 = 10 shares
def test_entry_next_open_and_target():
    out = run({"A": symbol([bar(99), bar(100), bar(105, 121, 104, 118), bar(118), bar(118)])})
    [t] = out["trades"]
    assert (t["signal_date"], t["entry_date"], t["entry"], t["stop"], t["target"], t["shares"]) == \
        (DAYS[0], DAYS[1], 100, 90, 120, 10)
    assert (t["exit"], t["exit_reason"], t["pnl"], t["r"], t["hold"]) == (120, "target", 200, 2, 2)
    assert out["equity"] == [10_000, 10_000, 10_200, 10_200, 10_200]


def test_stop_and_target_in_one_bar_takes_the_stop():
    out = run({"A": symbol([bar(99), bar(100), bar(100, 125, 85, 100), bar(100), bar(100)])})
    assert (out["trades"][0]["exit"], out["trades"][0]["exit_reason"], out["trades"][0]["pnl"]) == (90, "stop", -100)


def test_gap_through_the_stop_fills_at_the_open():
    out = run({"A": symbol([bar(99), bar(100), bar(80), bar(80), bar(80)])})
    t = out["trades"][0]
    assert (t["exit"], t["exit_reason"], t["pnl"], t["r"]) == (80, "stop_gap", -200, -2)


def test_gap_above_the_target_fills_at_the_open():
    out = run({"A": symbol([bar(99), bar(100), bar(130), bar(130), bar(130)])})
    assert (out["trades"][0]["exit"], out["trades"][0]["exit_reason"]) == (130, "target_gap")


def test_stop_on_the_entry_day():
    out = run({"A": symbol([bar(99), bar(100, 101, 89, 95), bar(95), bar(95), bar(95)])})
    t = out["trades"][0]
    assert (t["exit_date"], t["exit"], t["hold"]) == (DAYS[1], 90, 1)


def test_max_hold_exits_at_that_close():
    out = run({"A": symbol([bar(99), bar(100), bar(101, c=102), bar(103, c=104), bar(105)])}, max_hold=3)
    t = out["trades"][0]
    assert (t["exit_date"], t["exit"], t["exit_reason"], t["hold"]) == (DAYS[3], 104, "max_hold", 3)


def test_trend_exit_fills_at_the_next_open():
    rows = [bar(99), bar(100, c=96, sma50=97), bar(95), bar(95), bar(95)]
    t = run({"A": symbol(rows)}, trend_exit=True)["trades"][0]
    assert (t["exit_date"], t["exit"], t["exit_reason"], t["hold"]) == (DAYS[2], 95, "trend", 2)


def test_fees_and_slippage():
    out = run({"A": symbol([bar(99), bar(100), bar(105, 130, 104, 118), bar(118), bar(118)])},
              fee=5, slippage_pct=1)
    t = out["trades"][0]
    # buy 101, stop 91, target 121; 100 / 10 = 10 shares; sell 121 less 1% = 119.79
    assert (t["entry"], t["stop"], t["target"], t["shares"]) == (101, 91, 121, 10)
    assert t["exit"] == pytest.approx(119.79) and t["fees"] == 10
    assert t["pnl"] == pytest.approx((119.79 - 101) * 10 - 10) and t["r"] == pytest.approx(177.9 / 100)
    assert out["equity"][-1] == pytest.approx(10_000 + t["pnl"])


def test_whole_shares_and_cash_limit():
    assert backtest.position_size(10_000, 10_000, 1, 100, 93, 0) == 14  # 100 / 7 = 14.28
    assert backtest.position_size(10_000, 1000, 1, 100, 93, 5) == 9     # cash buys 9.95
    assert backtest.position_size(10_000, 500, 1, 100, 93, 0) == 0      # under half the wanted size
    assert backtest.position_size(10_000, 10_000, 1, 100, 100, 0) == 0
    # one 10,000 position needs all the cash: the second signal is skipped, and there is no leverage
    flat = [bar(100)] * 5
    out = run({"A": symbol(flat, atr=0.5, rank=1.0), "B": symbol(flat, atr=0.5)}, risk_pct=1)
    assert [t["symbol"] for t in out["trades"]] == ["A"] and out["counts"]["no_cash"] == 1
    assert out["trades"][0]["shares"] == 100


def test_slot_order_is_return_rank_then_ticker():
    flat = [bar(100)] * 5
    out = run({s: symbol(flat, rank=r) for s, r in [("C", 0.1), ("B", 0.3), ("A", 0.1)]}, max_positions=2)
    # B first (highest return), then A before C on a tie
    assert sorted(t["symbol"] for t in out["trades"]) == ["A", "B"] and out["counts"]["no_slot"] == 1


def test_open_trades_close_at_the_last_close_and_are_marked():
    t = run({"A": symbol([bar(99), bar(100), bar(101), bar(102), bar(103, c=103.5)])})["trades"][0]
    assert (t["exit_date"], t["exit"], t["exit_reason"]) == (DAYS[4], 103.5, "end_of_data")


def test_a_missing_bar_lapses_the_order():
    rows = [bar(99), bar(100), bar(101), bar(102)]
    a = symbol(rows, days=[DAYS[0], DAYS[2], DAYS[3], DAYS[4]])
    out = run({"A": a})
    assert not out["trades"] and out["counts"]["no_bar"] == 1


@pytest.mark.parametrize("code,holiday,open_on_other", [("XNYS", "2026-11-26", "2026-08-03"),
                                                        ("XTSE", "2026-08-03", "2026-11-26")])
def test_both_holiday_calendars(code, holiday, open_on_other):
    days = [d.strftime("%Y-%m-%d") for d in clock.calendar(code).sessions_in_range("2026-07-01", "2026-12-15")]
    assert holiday not in days and open_on_other in days
    # a signal on the day before the holiday fills on the day after it
    before = max(d for d in days if d < holiday)
    a = {k: np.full(len(days), v) for k, v in (("open", 100.0), ("high", 101.0), ("low", 99.0), ("close", 100.0))}
    a |= {"sma50": np.zeros(len(days)), "index": {d: i for i, d in enumerate(days)}}
    out = run({"A": (a, {before: ("pullback", 5.0, 0.0)})}, days)
    assert out["trades"][0]["entry_date"] == min(d for d in days if d > holiday)


# -- whole runs on random walks ---------------------------------------------------
def frames(n=4, length=700):
    return {f"S{k}": walk(length, seed=k + 3) for k in range(n)}


def full(fr, sessions, **p):
    prepared = {s: backtest.prepare(f, ["pullback", "breakout"], 1.2) for s, f in fr.items()}
    return backtest.simulate(prepared, sessions, P | {"capital": 100_000, "fee": 5, "slippage_pct": 0.1,
                                                      "max_positions": 2} | p)


def slow(fr, sessions, p):
    """The same rules written the long way: signals recomputed from truncated data each day."""
    cash, held, orders, trades, curve = p["capital"], {}, [], [], []
    slip, fee = p["slippage_pct"] / 100, p["fee"]
    table = {s: signals.evaluate(f, 1.2) for s, f in fr.items()}

    def sell(s, day, raw):
        nonlocal cash
        pos = held.pop(s)
        price = raw * (1 - slip)
        cash += price * pos["n"] - fee
        trades.append((s, pos["day"], day, round((price - pos["entry"]) * pos["n"] - 2 * fee, 6)))

    for i, day in enumerate(sessions):
        for s in sorted(held):
            o = fr[s].open[day]
            if o <= held[s]["stop"] or o >= held[s]["target"]:
                sell(s, day, o)
        for s, atr in orders:
            if len(held) >= p["max_positions"]:
                continue
            entry = fr[s].open[day] * (1 + slip)
            stop = entry - p["stop_atr"] * atr
            wanted = int(curve[-1] * p["risk_pct"] / 100 / (entry - stop))
            can = int((cash - fee) / entry)
            n = min(wanted, can) if can * 2 >= wanted else 0
            if n < 1:
                continue
            cash -= n * entry + fee
            held[s] = {"n": n, "entry": entry, "stop": stop, "day": day, "age": 0,
                       "target": entry + p["target_r"] * (entry - stop)}
        orders = []
        for s in sorted(held):
            row = fr[s].loc[day]
            held[s]["age"] += 1
            if row.low <= held[s]["stop"]:
                sell(s, day, held[s]["stop"])
            elif row.high >= held[s]["target"]:
                sell(s, day, held[s]["target"])
            elif held[s]["age"] >= p["max_hold"] or i == len(sessions) - 1:
                sell(s, day, row.close)
        curve.append(cash + sum(x["n"] * fr[s].close[day] for s, x in held.items()))
        found = []
        for s, t in table.items():
            row = t.loc[day]
            if s not in held and (row.pullback is True or row.pullback == True or row.breakout == True):  # noqa: E712
                found.append((-(row.close / t.close.shift(63)[day] - 1), s, row.atr14))
        orders = [(s, atr) for _, s, atr in sorted(found)]
    return trades, curve


def test_matches_a_slow_loop_and_reconciles():
    fr = frames()
    sessions = list(fr["S0"].index[250:])
    out = full(fr, sessions)
    trades, curve = slow(fr, sessions, P | {"capital": 100_000, "fee": 5, "slippage_pct": 0.1, "max_positions": 2})
    assert len(trades) > 20
    assert sorted((t["symbol"], t["entry_date"], t["exit_date"], round(t["pnl"], 6)) for t in out["trades"]) == \
        sorted(trades)
    assert out["equity"] == pytest.approx(curve)
    assert out["equity"][-1] - 100_000 == pytest.approx(sum(t["pnl"] for t in out["trades"]))
    assert min(out["equity"]) > 0 and max(out["invested"]) <= 1.0001  # never borrowed


def test_no_look_ahead():
    fr = frames()
    sessions = list(fr["S0"].index[250:])
    base = full(fr, sessions)
    for cut in (320, 500):
        day = fr["S0"].index[cut]
        bad = {}
        for s, f in fr.items():
            g = f.copy()
            g.iloc[cut + 1:, :4] = np.random.default_rng(1).uniform(1, 1000, (len(g) - cut - 1, 4))
            bad[s] = g
        other = full(bad, sessions)
        k = sessions.index(day) + 1
        assert other["equity"][:k] == base["equity"][:k] and other["invested"][:k] == base["invested"][:k]
        done = lambda r: [t for t in r["trades"] if t["exit_date"] <= day]
        assert done(other) == done(base)
        opened = lambda r: sorted((t["symbol"], t["entry_date"], t["entry"], t["shares"], t["stop"])
                                  for t in r["trades"] if t["entry_date"] <= day)
        assert opened(other) == opened(base)


def test_buy_and_hold_by_hand():
    days = DAYS[:3]
    a = pd.DataFrame({"open": [10, 11, 12], "close": [11, 12, 15]}, index=days, dtype=float)
    b = pd.DataFrame({"open": [20.0], "close": [30.0]}, index=days[2:])
    # 500 each: A buys 50 at 10; B waits in cash, then buys 25 at 20
    assert backtest.buy_hold({"A": a, "B": b}, days, 1000, 0) == [1050, 1100, 1500]
    assert backtest.buy_hold({"A": a}, days, 1000, 1)[0] == pytest.approx(1000 / 10.1 * 11)
    assert backtest.buy_hold({}, days, 1000, 0) is None


def test_statistics_by_hand():
    values = [110.0, 99.0, 104.5, 121.0, 108.9]
    dates = ["2025-01-01", "2025-06-01", "2025-09-01", "2026-01-01", "2027-01-01"]
    s = backtest.curve_stats(values, dates, 100)
    assert s["return_pct"] == pytest.approx(8.9) and s["max_drawdown_pct"] == pytest.approx(-10)
    assert s["max_drawdown_sessions"] == 2
    assert s["cagr_pct"] == pytest.approx((1.089 ** (365.25 / 730) - 1) * 100)
    t = backtest.trade_stats([{"pnl": p, "r": r, "hold": h} for p, r, h in [(200, 2, 4), (-100, -1, 2), (-50, -.5, 3)]])
    assert t["win_rate"] == pytest.approx(100 / 3) and t["avg_r"] == pytest.approx(0.5 / 3) and t["median_r"] == -0.5
    assert t["expectancy"] == pytest.approx(50 / 3) and t["profit_factor"] == pytest.approx(200 / 150)
    assert t["avg_hold"] == 3 and backtest.trade_stats([])["win_rate"] is None


def test_split_by_date():
    days = [f"2026-02-{d:02d}" for d in range(1, 11)]
    result = {"equity": [100.0] * 7 + [110, 120, 130], "invested": [0.5] * 10, "counts": {},
              "trades": [{"entry_date": days[2], "pnl": 1, "r": 1, "hold": 1, "fees": 0},
                         {"entry_date": days[8], "pnl": -1, "r": -1, "hold": 1, "fees": 0}]}
    s = backtest.report(days, result, 100, 30, None, None)["stats"]
    assert s["split_date"] == days[7] and s["in_sample"]["trades"] == 1 and s["out_of_sample"]["trades"] == 1
    assert s["in_sample"]["return_pct"] == 0 and s["out_of_sample"]["return_pct"] == pytest.approx(30)
    assert backtest.report(days, result, 100, 0, None, None)["stats"]["out_of_sample"] is None


def test_start_waits_for_half_the_symbols():
    days = pd.bdate_range("2024-01-01", periods=400).strftime("%Y-%m-%d")
    fr = {n: pd.DataFrame(index=days[n:]) for n in (0, 10, 20)}
    assert backtest.start_date(fr, None) == days[10 + 219]
    assert backtest.start_date(fr, "2025-06-02") == "2025-06-02"


def test_csv_is_formula_safe():
    text = trades_csv([{"symbol": "=1+1", "setup": "@x", "pnl": -12.5}])
    row = next(csv.DictReader(io.StringIO(text)))
    assert row["symbol"] == "'=1+1" and row["setup"] == "'@x" and row["pnl"] == "-12.5"


# -- selection luck ----------------------------------------------------------------
BASE = P | {"capital": 100_000, "fee": 5, "slippage_pct": 0.1, "max_positions": 2}


def luck_of(fr, sessions, **p):
    prepared = {s: backtest.prepare(f, ["pullback", "breakout"], 1.2) for s, f in fr.items()}
    result = backtest.simulate(prepared, sessions, BASE | p)
    return prepared, result, backtest.selection_luck(prepared, sessions, BASE | p, result, 30)


def test_random_order_is_repeatable_and_reorders_only_real_signals():
    fr = frames()
    sessions = list(fr["S0"].index[250:])
    prepared, result, luck = luck_of(fr, sessions)
    assert result["counts"]["no_slot"] > 0 and luck["runs"] == 30
    assert luck == luck_of(fr, sessions)[2]
    assert luck["all"]["min"] <= luck["all"]["p10"] <= luck["all"]["median"] <= luck["all"]["p90"] <= luck["all"]["max"]
    assert luck["all"]["min"] < luck["all"]["max"] and luck["all"]["actual"] == pytest.approx(
        (result["equity"][-1] / 100_000 - 1) * 100)
    signals_before = {s: dict(found) for s, (_, found) in prepared.items()}
    for seed in (0, 1):
        other = backtest.simulate(prepared, sessions, BASE, seed=seed)
        assert all(t["signal_date"] in prepared[t["symbol"]][1] for t in other["trades"])
    assert {s: found for s, (_, found) in prepared.items()} == signals_before


def test_random_order_does_not_look_ahead():
    fr = frames()
    sessions = list(fr["S0"].index[250:])
    cut = 450
    bad = {}
    for s, f in fr.items():
        g = f.copy()
        g.iloc[cut + 1:, :4] = np.random.default_rng(1).uniform(1, 1000, (len(g) - cut - 1, 4))
        bad[s] = g
    a, b = (backtest.simulate({s: backtest.prepare(f, ["pullback", "breakout"], 1.2) for s, f in data.items()},
                              sessions, BASE, seed=7) for data in (fr, bad))
    k = sessions.index(fr["S0"].index[cut]) + 1
    assert a["equity"][:k] == b["equity"][:k]


def test_nothing_skipped_means_no_check_and_the_same_result_in_any_order():
    fr = frames()
    sessions = list(fr["S0"].index[250:])
    free = {"max_positions": 100, "capital": 10_000_000, "risk_pct": 0.1}
    prepared, result, luck = luck_of(fr, sessions, **free)
    assert result["counts"]["no_slot"] == result["counts"]["no_cash"] == 0
    assert luck["runs"] == 0 and "No signal was skipped" in luck["reason"]
    other = backtest.simulate(prepared, sessions, BASE | free, seed=3)
    assert other["equity"] == pytest.approx(result["equity"])


def test_spread_and_sentence_by_hand():
    s = backtest.spread([float(v) for v in range(0, 30)], 28.0)
    assert (s["median"], s["min"], s["max"], s["below"]) == (14.5, 0, 29, 28)
    assert s["percentile"] == pytest.approx(95)
    assert "depends heavily" in backtest.verdict(s, 30)
    assert "worse than chance" in backtest.verdict(backtest.spread(list(range(30)), 1), 30)
    assert "matters a lot" in backtest.verdict(backtest.spread(list(range(30)), 15), 30)
    assert "little difference" in backtest.verdict(backtest.spread([1.0, 2.0] * 15, 50), 30)
    assert "modest" in backtest.verdict(backtest.spread(list(range(15)) * 2, 7), 30)


def test_the_check_can_be_cancelled():
    fr = frames()
    sessions = list(fr["S0"].index[250:])
    prepared = {s: backtest.prepare(f, ["pullback", "breakout"], 1.2) for s, f in fr.items()}
    result = backtest.simulate(prepared, sessions, BASE)

    def stop(n):
        if n == 2:
            raise backtest.Cancelled
    with pytest.raises(backtest.Cancelled):
        backtest.selection_luck(prepared, sessions, BASE, result, 30, stop)


# -- API ---------------------------------------------------------------------------
class Walk(Fake):
    def daily(self, symbol, years):
        series = super().daily(symbol, years)
        series.currency = "CAD" if symbol.endswith(".TO") else "USD"
        return series


@pytest.fixture
def env(tmp_path):
    e = Env(tmp_path, Walk(bars=walk(600)))
    for s in ("AAPL", "MSFT", "RY.TO"):
        e.data.daily(s)
    return e


def finished(env, response):
    job = response.json()
    deadline = time.monotonic() + 30
    while job.get("running") and time.monotonic() < deadline:
        time.sleep(0.05)
        job = env.http.get("/api/backtests/job").json()
    if "run_id" not in job:
        return job
    assert not job["error"], job
    return env.http.get(f"/api/backtests/{job['run_id']}").json()


def test_run_save_reopen_download_delete(env):
    body = {"symbols": ["AAPL", "MSFT", "NVDA"], "setups": ["pullback", "breakout"], "volume_multiple": 1.2}
    out = finished(env, env.http.post("/api/backtests", json=body))
    assert out["currency"] == "USD" and out["symbols"]["missing"] == ["NVDA"] and out["runs_on_same_tickers"] == 1
    assert out["stats"]["all"]["trades"] == len(out["trades"]) > 0
    assert out["equity"][-1]["value"] - 100_000 == pytest.approx(sum(t["pnl"] for t in out["trades"]), abs=0.1)
    assert out["stats"]["in_sample"] and out["stats"]["out_of_sample"] and out["equity"][0]["buy_hold"]
    assert any("Survivorship" in w for w in out["warnings"]) and out["benchmark"]["reason"]
    assert out["luck"]["runs"] in (0, 30)
    assert finished(env, env.http.post("/api/backtests", json=body))["runs_on_same_tickers"] == 2
    listed = env.http.get("/api/backtests").json()
    assert [r["id"] for r in listed] == [2, 1] and listed[0]["summary"]["trades"] == len(out["trades"])
    assert listed[0]["summary"]["typical_return_pct"] is not None
    r = env.http.get("/api/backtests/1/trades.csv")
    assert r.text.startswith("symbol,setup") and "attachment" in r.headers["content-disposition"]
    assert env.http.delete("/api/backtests/1").status_code == 204
    assert env.http.get("/api/backtests/1").status_code == 404
    assert env.http.delete("/api/backtests/1").status_code == 404
    assert finished(env, env.http.post("/api/backtests", json=body))["runs_on_same_tickers"] == 3


def test_run_errors(env):
    def post(**body):
        return env.http.post("/api/backtests", json={"setups": ["pullback"]} | body)
    assert "Choose a list" in post().json()["detail"]
    assert "mixes" in post(symbols=["AAPL", "RY.TO"]).json()["detail"]
    assert post(symbols=["AAPL", "RY.TO"], market="US").status_code in (201, 202)
    for _ in range(100):
        if not env.http.get("/api/backtests/job").json()["running"]:
            break
        time.sleep(0.05)
    assert "No prices" in post(symbols=["NVDA"]).json()["detail"]
    assert post(symbols=["^GSPC"]).status_code == 422
    assert post(symbols=["AAPL"], setups=[]).status_code == 422
    assert post(symbols=["AAPL"], **{"from": "2026-01-01", "to": "2025-01-01"}).status_code == 422
    assert "Fewer than 20" in post(symbols=["AAPL"], to="2024-01-01").json()["detail"]
    assert post(list="watchlist:99").status_code == 404
    options = env.http.get("/api/backtests/options").json()
    assert options["lists"][0]["symbols"] > 400 and options["defaults"]["capital"] == 100_000


# -- replay --------------------------------------------------------------------------
def flat(rows):
    days = pd.bdate_range("2026-01-05", periods=len(rows)).strftime("%Y-%m-%d")
    f = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=days, dtype=float)
    return f.assign(adj_close=f.close, volume=1000.0)


def practice(rows, stop, target, **kw):
    f = flat(rows)
    s = replay.new_session(f, "AAPL", "USD", 0, capital=10_000, risk_pct=1, fee=5, slippage_pct=0, hidden=False)
    s["order"] = {"stop": stop, "target": target, "placed": s["cursor"]}
    while replay.step(s, f):
        pass
    replay.finish(s, f)
    return s


def test_practice_fills_like_the_backtest():
    s = practice([(99, 99, 99, 99), (100, 101, 99, 100), (100, 125, 85, 100)], 90, 120)
    [t] = s["trades"]
    assert (t["entry"], t["shares"], t["exit"], t["exit_reason"], t["pnl"]) == (100, 10, 90, "stop", -110)
    assert s["cash"] == 9890
    gap = practice([(99, 99, 99, 99), (100, 101, 99, 100), (80, 81, 79, 80)], 90, None)["trades"][0]
    assert (gap["exit"], gap["exit_reason"]) == (80, "stop_gap")
    held = practice([(99, 99, 99, 99), (100, 101, 99, 100), (101, 102, 100, 102)], 90, 120)["trades"][0]
    assert (held["exit"], held["exit_reason"]) == (102, "end_of_data")
    assert practice([(99, 99, 99, 99), (89, 90, 88, 89)], 90, 120)["trades"] == []


def test_replay_never_sends_later_bars(env):
    last = env.data.cached("AAPL")[0].index[-1]
    cut = env.data.cached("AAPL")[0].index[400]
    r = env.http.get(f"/api/replay/AAPL?end={cut}&count=50").json()
    assert len(r["bars"]) == 50 and r["bars"][-1]["time"] == cut and r["next"] is True
    assert all(b["time"] <= cut for b in r["bars"]) and last not in str(r)

    v = env.http.post("/api/replay/session", json={"symbol": "AAPL", "from": cut}).json()
    assert v["date"] == cut and v["bars"][-1]["time"] == cut and last not in str(v)
    assert v["signals"]["pullback"]["rules"]
    order = env.http.post("/api/replay/session/order",
                          json={"stop": v["close"] * 0.5, "target": v["close"] * 3}).json()
    assert order["order"] and order["bars"] == v["bars"]
    v2 = env.http.post("/api/replay/session/step", json={"bars": 1}).json()
    nxt = env.data.cached("AAPL")[0].index[401]
    assert v2["date"] == nxt and v2["position"]["entry_date"] == nxt and v2["day"] == 1
    assert env.http.get("/api/replay/session").json() == v2  # survives a reload
    assert env.http.post("/api/replay/session/order", json={"stop": 1}).status_code == 409
    end = env.http.post("/api/replay/session/finish").json()
    assert end["finished"] and end["trades"][0]["exit_reason"] == "session_end"
    assert env.http.post("/api/replay/session/step", json={}).status_code == 409
    [result] = env.http.get("/api/replay/results").json()
    assert result["symbol"] == "AAPL" and result["trades"] == 1
    assert env.http.get("/api/executions/AAPL").status_code in (404, 405)
    with env.data.db.connect() as con:
        assert con.execute("SELECT COUNT(*) FROM executions").fetchone()[0] == 0
    assert env.http.delete("/api/replay/results").status_code == 204
    assert env.http.get("/api/replay/results").json() == []


def test_hidden_replay_gives_nothing_away(env):
    v = env.http.post("/api/replay/session", json={"symbol": "AAPL", "hidden": True}).json()
    text = str(v)
    assert v["symbol"] is None and v["name"] is None and v["date"] is None and "AAPL" not in text
    real = env.data.cached("AAPL")[0].index
    assert not any(day in text for day in real) and v["bars"][-1]["day"] == 0
    v = env.http.post("/api/replay/session/finish").json()
    assert v["symbol"] == "AAPL" and v["date"] and v["bars"][-1]["time"] == v["date"]


def test_replay_errors(env):
    post = lambda **b: env.http.post("/api/replay/session", json=b)
    assert env.http.get("/api/replay/session").json() == {"active": False}
    assert env.http.post("/api/replay/session/step", json={}).status_code == 404
    assert post(symbol="NVDA").status_code == 404
    assert post(symbol="AAPL", **{"from": "2000-01-03"}).status_code == 422
    assert "nothing to play" in post(symbol="AAPL", **{"from": "2030-01-01"}).json()["detail"]
    v = post(symbol="AAPL").json()
    assert env.http.post("/api/replay/session/order", json={"stop": v["close"] + 1}).status_code == 422
    assert env.http.post("/api/replay/session/exit").status_code == 409
    assert env.http.get("/api/replay/AAPL?end=2000-01-03").status_code == 422
    assert post(market="US").status_code == 201  # a random ticker among the downloaded ones


def test_one_run_at_a_time_and_cancel(env, monkeypatch):
    import threading

    from app.routes import backtests
    release = threading.Event()
    real = backtest.prepare
    monkeypatch.setattr(backtests, "QUICK", 0.05)
    monkeypatch.setattr(backtest, "prepare", lambda *a: release.wait(10) and real(*a))
    body = {"symbols": ["AAPL", "MSFT"], "setups": ["pullback"]}
    r = env.http.post("/api/backtests", json=body)
    assert r.status_code == 202 and r.json()["running"]
    assert env.http.post("/api/backtests", json=body).status_code == 409
    assert env.http.delete("/api/backtests/job").status_code == 204
    release.set()
    for _ in range(100):
        job = env.http.get("/api/backtests/job").json()
        if not job["running"]:
            break
        time.sleep(0.05)
    assert "Cancelled" in job["error"] and env.http.get("/api/backtests").json() == []


@pytest.mark.parametrize("way", ["sell", "stop", "target"])
def test_replay_answers_the_request_in_which_a_trade_closes(env, way):
    http, url = env.http, "/api/replay/session"
    view = http.post(url, json={"symbol": "AAPL"}).json()
    order = {"sell": {"stop": 0.01}, "stop": {"stop": view["close"] - 0.01},
             "target": {"stop": 0.01, "target": view["close"] + 0.01}}[way]
    assert http.post(url + "/order", json=order).status_code == 200
    for _ in range(40):
        r = http.post(url + "/step", json={"bars": 1})
        assert r.status_code == 200, r.text
        v = r.json()
        if v["trades"] or not v["has_next"]:
            break
        if way == "sell" and v["position"]:
            assert http.post(url + "/exit").status_code == 200
    if v["trades"]:
        assert isinstance(v["totals"]["wins"], int) and v["totals"]["trades"] == 1
    else:
        assert way != "sell"


def test_counts_in_notes_read_as_singular_or_plural():
    from app.routes.backtests import plural
    assert plural(1, "trade") == "1 trade" and plural(3, "trade") == "3 trades"
    assert plural(1, "ticker has", "tickers have") == "1 ticker has"
    assert plural(0, "ticker has", "tickers have") == "0 tickers have"
