"""Rules at their boundaries, with expected values worked by hand. Synthetic fixtures only."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app import backtest, bars, company, fundamentals, home, importers, journal, market_clock as clock, metrics
from app import plans, replay, scanner, signals, splits, technicals
from app.providers import events, reference
from app.settings import Settings
from tests.test_m1 import no_wait  # noqa: F401 (autouse fixture)
from tests.test_m2 import TODAY, calc, env, run_scan, st  # noqa: F401
from tests.test_scanner import facts_of
from tests.test_trading import FX, env as trading_env, offline, size, trade  # noqa: F401


def days(n, end="2026-12-28"):
    return pd.bdate_range(end=end, periods=n).strftime("%Y-%m-%d")


def flat(n=230, close=100.0):
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close, "adj_close": close,
                         "volume": 1e6}, index=days(n))


# -- setup rules -----------------------------------------------------------------
@pytest.fixture
def judge(monkeypatch):
    """The last bar's rules, with the indicators given instead of calculated."""
    def run(rule, change=lambda b: None, **indicator):
        def add_all(frame):
            d = frame.copy()
            defaults = dict(sma20=100.0, sma50=95.0, sma200=90.0, rsi14=50.0, atr14=2.0, vol_avg20=1e6)
            for name, value in {**defaults, **indicator}.items():
                d[name] = value
            return d
        monkeypatch.setattr(signals.indicators, "add_all", add_all)
        frame = flat()
        change(frame)
        return bool(signals.evaluate(frame)[f"{rule}_ok"].iloc[-1])
    return run


def at(column, back, value):
    def change(frame):
        frame.iloc[-1 - back, frame.columns.get_loc(column)] = value
    return change


def test_pullback_needs_one_and_a_half_atr_off_the_high(judge):
    assert judge("off_high", at("high", 5, 103.0))  # 103 - 100 = 1.5 x ATR 2
    assert not judge("off_high", at("high", 5, 102.9))


def test_pullback_may_be_half_an_atr_above_the_20_day_average(judge):
    assert judge("near_sma20", sma20=99.0)  # 99 + 0.5 x 2 = 100, the close
    assert not judge("near_sma20", sma20=98.9)


def test_pullback_rsi_bounds(judge):
    assert judge("rsi_min", rsi14=35.0) and not judge("rsi_min", rsi14=34.99)
    assert judge("rsi_max", rsi14=60.0) and not judge("rsi_max", rsi14=60.01)


def test_50_day_slope_looks_back_20_sessions(judge):
    for back, rising in ((20, True), (19, False), (21, False)):
        average = np.full(230, 96.0)
        average[-1] = 95.5
        average[-1 - back] = 95.0
        assert judge("sma50_rising", sma50=average) is rising


def test_breakout_high_covers_the_previous_50_sessions(judge):
    assert not judge("above_high50", at("high", 50, 110.0))
    assert judge("above_high50", at("high", 51, 110.0), sma50=95.0) is False  # close 100 is under the 101 highs
    above = lambda back: judge("above_high50", lambda f: (at("high", back, 110.0)(f), at("close", 0, 105.0)(f)))
    assert not above(50) and above(51)


def test_breakout_close_in_the_upper_half(judge):
    def bar(close):
        return judge("upper_half", lambda f: (at("high", 0, 104.0)(f), at("low", 0, 100.0)(f), at("close", 0, close)(f)))
    assert bar(102.0) and not bar(101.9)


# -- summary figures -------------------------------------------------------------
def test_52_week_distance_uses_the_highs_of_252_sessions():
    f = flat(300)
    at("high", 251, 125.0)(f)
    at("high", 252, 200.0)(f)  # one session too old
    assert technicals.summarize(f)["from_high"] == pytest.approx(-20)  # 100 / 125 - 1


def test_value_traded_averages_20_sessions():
    f = flat(60)
    f["volume"] = 1000.0
    at("volume", 20, 1e9)(f)
    assert technicals.summarize(f)["dollar_volume"] == 100_000


def test_weekly_high_is_the_highest_of_the_week():
    f = flat(5, 100.0)
    f.index = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
    at("high", 3, 105.0)(f)
    assert bars.weekly(f, "AAPL", "2026-12-18T23:00:00+00:00").high.tolist() == [105]


def test_sector_share_above_the_50_day_average(monkeypatch):
    def closes(spike_back):
        c = [100.0] * 62 + [101.0]
        c[-1 - spike_back] = 200.0
        return facts_of("2026-12-28", c)
    # spike inside the 50 closes: average 102.02, below. One session older: average 100.02, above.
    facts = {"A": closes(49), "B": closes(50), "C": facts_of("2026-12-28", [100] * 62 + [101])}
    monkeypatch.setattr(scanner, "UNIVERSE", {s: {"market": "US", "sector": "Energy"} for s in facts})
    monkeypatch.setattr(scanner, "eligible", lambda research: [{"symbol": s} for s in facts])
    monkeypatch.setattr(scanner, "facts", lambda data, db, symbols: facts)
    research = SimpleNamespace(data=SimpleNamespace(now=lambda: datetime(2026, 12, 28, 22, tzinfo=timezone.utc)), db=None)
    assert scanner.sectors(research, "US")["sectors"][0]["pct_above_sma50"] == 66.7


# -- home ------------------------------------------------------------------------
def test_breadth_counts_closes_above_and_needs_more_than_half():
    row = lambda close: {"close": close, "sma50": 100.0, "sma200": 100.0, "status": "current", "inactive": False,
                         "as_of": "2026-12-28"}
    width = home.breadth([row(101), row(102), row(103), row(99)] * 25)
    assert width["above_sma50"] == width["above_sma200"] == 75
    most = lambda share: home.regime(None, None, None, {"above_sma50": share, "count_sma50": 100})["rules"][3]["ok"]
    assert most(50.0) is False and most(50.1) is True
    few = home.regime(None, None, None, {"above_sma50": 100.0, "count_sma50": 99})
    assert few["rules"][3]["ok"] is None and "needs 100 downloaded stocks, has 99" in few["missing"]


def test_setups_are_ordered_by_value_traded_in_cad():
    row = lambda symbol, currency, traded: {"symbol": symbol, "currency": currency, "dollar_volume": traded,
                                            "status": "current", "setups": ["breakout"]}
    market = SimpleNamespace(research=SimpleNamespace(_fx=lambda: {"CAD": 1.0, "USD": 1.4}), wanted=["C.TO", "U"],
                             rows={"C.TO": row("C.TO", "CAD", 1000), "U": row("U", "USD", 800)})  # 800 USD = 1120 CAD
    assert [r["symbol"] for r in home.Market.setups(market)["breakout"]] == ["U", "C.TO"]


# -- ratios ----------------------------------------------------------------------
def quarters(*pairs):
    return [{"date": d, "value": v, "currency": "USD"} for d, v in pairs]


def test_margins_use_one_period_for_profit_and_revenue():
    s = st(revenue_ttm=1500, gross_profit_ttm=600, operating_income_ttm=250)
    s["revenue_ttm"][0]["date"] = "2026-12-28"  # a quarter ahead of the profit figures (2026-09-30)
    m = calc(s)
    assert m["gross_margin"]["value"] is None and m["operating_margin"]["value"] is None
    assert "different periods" in m["gross_margin"]["reason"]
    s["revenue_q"] = quarters(("2025-12-31", 200), ("2026-03-31", 200), ("2026-06-30", 300), ("2026-09-30", 300),
                              ("2026-12-28", 700))
    m = calc(s)  # 600 / 1000 and 250 / 1000, the four quarters to September
    assert (m["gross_margin"]["value"], m["operating_margin"]["value"]) == (60, 25)
    assert m["gross_margin"]["as_of"] == "2026-09-30"


@pytest.mark.parametrize("field,key", [("depreciation_ttm", "ev_ebitda"), ("tax_rate_ttm", "roic"),
                                       ("total_equity", "debt_equity"), ("current_liabilities", "current_ratio")])
def test_ratios_never_pair_figures_of_different_periods(field, key):
    s = st()
    s[field][0]["date"] = "2026-06-30"
    m = calc(s)[key]
    assert m["value"] is None and "different" in m["reason"]


def test_enterprise_value_adds_minority_and_preferred():
    # cap 4000 + debt 200 + minority 100 + preferred 50 - cash 100 = 4250, over EBITDA 300
    assert calc(st(minority=100, preferred=50))["ev_ebitda"]["value"] == pytest.approx(4250 / 300, abs=1e-4)


def test_market_cap_in_cad_for_sorting():
    assert calc(st())["market_cap_cad"]["value"] == 4000 * 1.4
    assert metrics.compute(st(), 40, "USD", "2026-12-28", {"CAD": 1.0}, TODAY)["market_cap_cad"]["value"] is None


def test_beta_uses_the_last_60_months():
    # 82 month-ends: the last is unfinished and the first has no return, leaving 80 returns.
    months = pd.date_range("2020-03-01", periods=82, freq="MS").strftime("%Y-%m-%d")
    r = np.random.default_rng(1).normal(0, 0.03, 82)
    own = r.copy()
    own[:-61] *= 3  # moved three times as much before the last 60 complete returns
    price = lambda x: pd.Series(100 * np.cumprod(1 + x), months)
    got = metrics.beta(price(own), price(r), "X")
    assert got["value"] == pytest.approx(1) and got["note"].startswith("60 months")


@pytest.mark.parametrize("back,matches", [(349, False), (350, True), (380, True), (381, False)])
def test_year_ago_quarter_window(back, matches):
    last = date(2026, 9, 30)
    then = date.fromordinal(last.toordinal() - back).isoformat()
    s = st() | {"revenue_q": quarters((then, 100), (last.isoformat(), 120))}
    assert (calc(s)["revenue_growth"]["value"] == 20) is matches


# -- backtest --------------------------------------------------------------------
def test_out_of_sample_is_measured_from_the_split():
    assert backtest.period_returns([110, 120, 150], 100, 2) == {
        "all": pytest.approx(50), "in_sample": pytest.approx(20), "out_of_sample": pytest.approx(25)}
    result = {"equity": [110, 120, 90, 150], "invested": [0, 0, 0, 0], "trades": [], "counts": {}}
    stats = backtest.report(list(days(4)), result, 100, 50, None, None)["stats"]["out_of_sample"]
    assert stats["return_pct"] == pytest.approx(25) and stats["max_drawdown_pct"] == pytest.approx(-25)  # from 120


def test_drawdown_counts_from_the_starting_capital():
    result = {"equity": [90, 95], "invested": [0, 0], "trades": [], "counts": {}}
    out = backtest.report(list(days(2)), result, 100, 0, None, None)
    assert [d["pct"] for d in out["drawdown"]] == [-10, -5] and out["stats"]["all"]["max_drawdown_pct"] == pytest.approx(-10)


def test_from_date_never_skips_the_warm_up():
    f = flat(300)
    warm = f.index[signals.WARMUP - 1]
    assert backtest.start_date({"A": f}, f.index[5]) == warm
    assert backtest.start_date({"A": f}, f.index[250]) == f.index[250]
    assert backtest.start_date({"A": f}, None) == warm


def test_buy_and_hold_waits_until_the_strategy_could_buy():
    old, new = flat(600), flat(300, 50.0)
    new.iloc[:signals.WARMUP, :5] = 10.0  # the listing day is far cheaper than the first tradable open
    sessions = list(old.index[-350:])
    frames = {"OLD": old, "NEW": new}
    held = backtest.buy_hold(backtest.tradable(frames), sessions, 1000, 0)
    assert held[-1] == pytest.approx(1000)  # NEW bought at 50, not 10
    assert backtest.joined_later(frames, sessions) == [(new.index[signals.WARMUP], "NEW")]
    assert backtest.joined_later({"NEW": new.iloc[:signals.WARMUP + 1]}, sessions[:-100]) == [(None, "NEW")]


def test_replay_open_profit_takes_the_fee_off():
    f = flat(230)
    state = replay.new_session(f, "A", "USD", 229, capital=10000, risk_pct=1, fee=5, slippage_pct=0, hidden=False)
    state["position"] = {"entry": 90.0, "stop": 80.0, "target": None, "shares": 10, "held": 1, "fee": 5,
                         "entry_date": f.index[-2]}
    pos = replay.view(state, f, 1.5)["position"]
    assert pos["pnl"] == 95 and pos["r"] == pytest.approx(0.95)  # 10 x (100 - 90) - 5, over 10 x 10 risked


# -- money -----------------------------------------------------------------------
OPEN = {"symbol": "RY.TO", "opening_execution_id": 1, "opened": "2026-12-01", "plan_id": 1, "currency": "CAD",
        "open_shares": 10, "avg_cost": 80.0, "cost_cad": 800.0}


def test_heat_counts_from_the_last_price_in_the_account_currency():
    out = plans.heat([OPEN], {1: {"stop": 90}}, {"RY.TO": {"last": 100.0}}, FX,
                     Settings(account_size=8000, account_currency="USD"))
    row = out["positions"][0]
    assert row["risk_cad"] == 100  # (100 - 90) x 10, not from the average cost of 80
    assert row["risk_account"] == pytest.approx(100 / FX["USD"][0]) and row["risk_pct"] == pytest.approx(100 / 1.4 / 80)
    assert out["fx_rates"] == [{"currency": "USD", "rate": 1.4, "date": FX["USD"][1]}]


@pytest.mark.parametrize("listing,account", [("CAD", "USD"), ("USD", "CAD"), ("USD", "USD")])
def test_sizing_reports_the_rate_it_used(listing, account):
    s = plans.sizing(10, 9, [], 1, listing, Settings(account_size=1000, account_currency=account), FX)
    assert (s["fx_currency"], s["fx_rate"], s["fx_date"]) == ("USD", *FX["USD"])
    assert plans.sizing(10, 9, [], 1, "CAD", Settings(account_size=1000), FX)["fx_rate"] is None


# -- journal and import ----------------------------------------------------------
def execution(i, day, side, price, shares, fees=0.0):
    return {"id": i, "symbol": "RY.TO", "date": day, "side": side, "price": price, "shares": shares, "fees": fees,
            "currency": "CAD", "fx_to_cad": 1.0, "plan_id": None}


def built(*executions):
    trades = journal.positions.build(list(executions))["trades"]
    return journal.attach(trades, [], {})[0]


def test_week_counts_every_exit_by_its_date():
    trades = built(execution(1, "2026-12-01", "entry", 100, 10), execution(2, "2026-12-18", "exit", 120, 2),
                   execution(3, "2026-12-27", "exit", 110, 3), execution(4, "2026-12-28", "exit", 130, 5))
    w = journal.week(trades, date(2026, 12, 21))  # Monday to Sunday the 27th
    assert w["stats"]["pnl_cad"] == 30 and w["stats"]["trades_closed"] == 0  # only the exit of the 27th
    assert [(x["date"], x["shares"], x["pnl_cad"]) for x in w["partial_exits"]] == [("2026-12-27", 3, 30)]
    assert w["stats"]["avg_r"] is None
    closing = journal.week(trades, date(2026, 12, 28))
    assert closing["stats"]["pnl_cad"] == 150 and closing["stats"]["trades_closed"] == 1 and not closing["partial_exits"]
    open_still = journal.stats(built(execution(1, "2026-12-01", "entry", 100, 10), execution(2, "2026-12-18", "exit", 120, 2)))
    assert (open_still["open_realized_count"], open_still["open_realized_cad"]) == (1, 40)


def test_average_entry_includes_fees_open_or_closed():
    opened = built(execution(1, "2026-12-01", "entry", 100, 10, fees=10))[0]
    closed = built(execution(1, "2026-12-01", "entry", 100, 10, fees=10), execution(2, "2026-12-02", "exit", 110, 10))[0]
    assert opened["entry_cost"] == closed["entry_cost"] == 101


def test_csv_side_comes_from_the_quantity_sign():
    parsed = importers.parse("Date,Symbol,Quantity,Price,Currency\n2026-12-01,AAPL,10,100,USD\n2026-12-02,AAPL,-10,110,USD\n")
    assert [r["execution"]["side"] for r in parsed["rows"]] == ["entry", "exit"]


# -- earnings estimate -----------------------------------------------------------
def test_a_passed_estimate_is_not_the_next_date():
    past = ["2026-05-03", "2026-08-02", "2026-11-02"]  # usual gap 92 days: 2027-02-02
    assert events.estimate_next(past, date(2027, 2, 2))[0] == "2027-02-02"
    assert events.estimate_next(past, date(2027, 2, 3)) == (None, "Expected around 2027-02-02, not seen yet")


# -- a split waiting for review ----------------------------------------------------
def test_pending_split_stops_cost_and_stop_claims(trading_env, monkeypatch):  # noqa: F811
    env = trading_env
    monkeypatch.setattr(company, "refresh_earnings", lambda data, symbol: None)  # no results-date sources here
    plan = env.http.post("/api/plans", json={"symbol": "NVDA", "entry": 830, "stop": 800, "targets": [900]}).json()
    trade(env, "NVDA", "2024-05-01", "entry", 830, 10, plan_id=plan["id"])
    monkeypatch.setattr(splits, "fetch_splits", lambda symbol: [{"date": "2024-06-10", "ratio": 10}])
    assert env.http.post("/api/splits/check").status_code == 200
    p = env.http.get("/api/brief").json()["positions"][0]
    assert p["change_from_cost"] is None and p["stop"] is None and "split" in p["change_reason"]
    said = " ".join(p["reasons"])
    assert "split" in said and "stop" not in said and "target" not in said
    held = env.http.get("/api/research/NVDA").json()["position"]
    assert held["avg_cost"] is None and "split" in held["reason"]


def test_an_unlinked_plan_gives_no_stop(trading_env):  # noqa: F811
    env = trading_env
    trade(env, "RY.TO", "2026-12-21", "entry", 100, 10)
    env.http.post("/api/plans", json={"symbol": "RY.TO", "entry": 100, "stop": 90})
    p = env.http.get("/api/brief").json()["positions"][0]
    assert p["stop"] is None and "No plan with a stop" in p["reasons"][0]
    assert env.http.get("/api/heat").json()["unknown"] == ["RY.TO"]


def test_a_week_with_only_a_partial_exit_is_listed(trading_env):
    trade(trading_env, "AAPL", "2026-12-01", "entry", 100, 10)
    trade(trading_env, "AAPL", "2026-12-08", "exit", 110, 4)
    assert "2026-12-07" in [w["week_start"] for w in trading_env.http.get("/api/reviews").json()]
