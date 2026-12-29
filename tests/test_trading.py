"""Plans, sizing, heat, correlation, statistics, reviews, splits and broker import. Synthetic data only."""
import base64
from datetime import date

import pandas as pd
import pytest

from app import importers, journal, plans, splits
from app.providers import reference
from app.settings import Settings
from tests.test_m1 import Env, Fake, make_bars, no_wait  # noqa: F401 (no_wait is an autouse fixture)

FX = {"CAD": (1.0, None), "USD": (1.4, "2026-12-28")}
SETTINGS = Settings(account_size=50000, risk_per_trade_pct=1)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(reference, "boc_history", lambda c, start, end: {d.strftime("%Y-%m-%d"): 1.4 for d in pd.date_range(start, end)})
    monkeypatch.setattr(reference, "boc_rates", lambda: {"USD": {"cad": 1.4, "date": "2026-12-28"}})
    monkeypatch.setattr(splits, "fetch_splits", lambda symbol: [])


class Flat(Fake):
    """Flat prices: every day 100, range 99 to 101, in the listing's own currency."""
    def daily(self, symbol, years):
        series = super().daily(symbol, years)
        series.currency = "CAD" if symbol.endswith(".TO") else "USD"
        return series


@pytest.fixture
def env(tmp_path):
    bars = make_bars("2026-12-28")
    bars["close"] = bars["open"] = bars["adj_close"] = 100.0
    bars["high"], bars["low"] = 101.0, 99.0
    return Env(tmp_path, Flat(bars=bars))


def trade(env, symbol, day, side, price, shares, **extra):
    r = env.http.post("/api/executions", json={"symbol": symbol, "date": day, "side": side, "price": price,
                                               "shares": shares, **extra})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def plan(env, symbol, entry, stop, targets=(), **extra):
    r = env.http.post("/api/plans", json={"symbol": symbol, "entry": entry, "stop": stop, "targets": list(targets), **extra})
    assert r.status_code == 201, r.text
    return r.json()


def size(env, **values):
    assert env.http.put("/api/settings", json={"account_size": 50000, "risk_per_trade_pct": 1, **values}).status_code == 200


# -- sizing
def test_sizing_cad():
    s = plans.sizing(150, 145, [160, 170], None, "CAD", SETTINGS, FX)
    # budget 500, risk 5 a share: 100 shares, costing 15,000 (30% of the account)
    assert (s["suggested_shares"], s["risk_account"], s["value_account"], s["account_pct"]) == (100, 500, 15000, 30)
    assert s["reward_to_risk"] == [2, 4] and s["fx_rate"] is None


def test_sizing_usd_rounds_down():
    s = plans.sizing(200, 190, [], None, "USD", Settings(account_size=100000), FX)
    # budget 1,000 CAD, risk 10 USD = 14 CAD a share: 71.4 shares, so 71
    assert s["suggested_shares"] == 71 and s["risk_cad"] == pytest.approx(994)
    assert s["value_cad"] == pytest.approx(19880) and (s["fx_rate"], s["fx_date"]) == (1.4, "2026-12-28")
    usd = plans.sizing(200, 190, [], None, "USD", Settings(account_currency="USD", account_size=100000), FX)
    assert usd["suggested_shares"] == 100 and usd["risk_account"] == pytest.approx(1000)


def test_sizing_limits_and_missing_inputs():
    capped = plans.sizing(100, 99.9, [], None, "CAD", Settings(account_size=10000), FX)
    assert capped["suggested_shares"] == 100 and "Capped" in capped["warnings"][0]
    none = plans.sizing(100, 90, [], None, "CAD", Settings(), FX)
    assert none["suggested_shares"] is None and "Settings" in none["sizing_reason"]
    tiny = plans.sizing(1000, 100, [], None, "CAD", Settings(account_size=1000), FX)
    assert tiny["suggested_shares"] == 0 and "risks more" in tiny["sizing_reason"]
    nofx = plans.sizing(100, 90, [], None, "USD", SETTINGS, {"CAD": (1.0, None), "USD": None})
    assert nofx["risk_cad"] is None and "exchange rate" in nofx["sizing_reason"]
    over = plans.sizing(100, 90, [], 800, "CAD", SETTINGS, FX)
    assert len(over["warnings"]) == 2


def test_plan_api(env):
    size(env)
    p = plan(env, "ry.to", 150, 145, [170, 160], setup="breakout")
    assert p["symbol"] == "RY.TO" and p["targets"] == [160, 170] and p["reward_to_risk"] == [2, 4]
    assert p["suggested_shares"] == 100 and p["status"] == "planned"
    body = {"symbol": "RY.TO", "entry": 100, "stop": 100}
    assert env.http.post("/api/plans", json=body).status_code == 422
    assert env.http.post("/api/plans", json=body | {"stop": 90, "targets": [95]}).status_code == 422
    assert env.http.put("/api/plans/99", json=body | {"stop": 90}).status_code == 404
    pre = env.http.get("/api/plans/preview?symbol=AAPL&entry=200&stop=190&targets=230").json()
    assert pre["reward_to_risk"] == [3] and pre["suggested_shares"] == 35  # 500 / 14
    ctx = env.http.get("/api/plans/context?symbol=AAPL&entry=100").json()
    assert ctx["holding_until"] == "2027-01-27" and ctx["stops"][0]["price"] == pytest.approx(96, abs=0.01)
    assert env.http.delete(f"/api/plans/{p['id']}").status_code == 204


def test_holding_period_counts_sessions():
    assert plans.holding_until("AAPL", pd.Timestamp("2026-12-24T12:00Z"), 2) == "2026-12-29"


# -- executions and R
def test_execution_gets_rate_plan_status_and_r(env):
    p = plan(env, "AAPL", 100, 95)
    first = trade(env, "AAPL", "2026-12-01", "entry", 100, 10, plan_id=p["id"], fees=1)
    row = env.http.get("/api/executions?symbol=AAPL").json()[0]
    assert (row["currency"], row["fx_to_cad"], row["fx_date"], row["fees"]) == ("USD", 1.4, "2026-12-01", 1)
    assert env.http.get("/api/plans").json()[0]["status"] == "open"
    trade(env, "AAPL", "2026-12-10", "exit", 110, 10, fees=1)
    assert env.http.get("/api/plans").json()[0]["status"] == "closed"
    # moving the stop afterwards must not change the recorded R: (100 - 2) / (100.1.. - 95) / 10
    env.http.put(f"/api/plans/{p['id']}", json={"symbol": "AAPL", "entry": 100, "stop": 99, "status": "closed"})
    t = env.http.get(f"/api/journal/{first}").json()["trade"]
    assert t["realized_pnl"] == pytest.approx(98) and t["r_multiple"] == pytest.approx(98 / 50)
    assert t["realized_pnl_cad"] == pytest.approx(98 * 1.4, abs=0.01)
    wrong = {"symbol": "RY.TO", "date": "2026-12-01", "side": "entry", "price": 1, "shares": 1, "plan_id": p["id"]}
    assert env.http.post("/api/executions", json=wrong).status_code == 422


def test_backfill_fills_missing_rates(env):
    from app.routes.trades import backfill_rates
    env.http.get("/api/chart/AAPL")
    ctx = env.http.app.state.ctx
    with ctx.db.connect() as con:
        con.execute("INSERT INTO executions (symbol,date,side,price,shares) VALUES ('AAPL','2026-12-01','entry',100,1)")
    backfill_rates(ctx)
    row = env.http.get("/api/executions?symbol=AAPL").json()[0]
    assert (row["currency"], row["fx_to_cad"]) == ("USD", 1.4)


# -- heat and correlation
def test_heat_unknown_stop_is_never_zero(env):
    size(env)
    env.http.get("/api/chart/AAPL")
    env.http.get("/api/chart/RY.TO")
    p = plan(env, "RY.TO", 98, 90)
    trade(env, "RY.TO", "2026-12-01", "entry", 100, 50, plan_id=p["id"])
    trade(env, "AAPL", "2026-12-01", "entry", 100, 20)
    h = env.http.get("/api/heat").json()
    # RY: (100 - 90) x 50 = 500 CAD, 1% of 50,000. AAPL has no stop.
    assert h["total_risk_account"] == 500 and h["total_risk_pct"] == 1 and h["unknown"] == ["AAPL"]
    aapl = next(r for r in h["positions"] if r["symbol"] == "AAPL")
    assert aapl["risk_account"] is None and "stop" in aapl["reason"] and aapl["value_account"] == pytest.approx(2800)
    assert aapl["unrealized_pnl_cad"] == pytest.approx(0)
    assert any("higher" in w for w in h["warnings"])
    assert h["sectors"][0]["value_account"] == 5000
    pos = env.http.get("/api/positions").json()
    assert [x["symbol"] for x in pos["positions"]] == ["AAPL", "RY.TO"] and pos["split_issues"] == []


def test_heat_price_below_stop_is_unknown():
    position = {"symbol": "X", "plan_id": 1, "currency": "CAD", "open_shares": 10, "avg_cost": 100, "cost_cad": 1000,
                "opening_execution_id": 1, "opened": "2026-12-01"}
    out = plans.heat([position], {1: {"stop": 95}}, {"X": {"last": 90, "status": "current", "currency": "CAD"}}, FX, SETTINGS)
    assert out["total_risk_account"] is None and out["unknown"] == ["X"] and "below the stop" in out["positions"][0]["reason"]
    assert plans.heat([], {}, {}, FX, SETTINGS)["total_risk_account"] == 0


def test_correlation_aligns_dates():
    days = pd.bdate_range("2026-08-03", periods=61).strftime("%Y-%m-%d")
    a = pd.Series([100 * 1.01 ** (i % 5) for i in range(61)], index=days)
    assert plans.correlation({"A": a, "B": a * 3})[0]["value"] == pytest.approx(1)
    inverse = pd.Series((1 - a.pct_change().fillna(0)).cumprod(), index=days)
    assert plans.correlation({"A": a, "B": inverse})[0]["value"] == pytest.approx(-1)
    holiday = a.drop(days[30])  # only one exchange closed: that date is left out of the pair
    pair = plans.correlation({"A": a, "B": holiday})[0]
    assert pair["value"] == pytest.approx(1) and pair["sessions"] == 59
    short = plans.correlation({"A": a, "B": a.iloc[-20:]})[0]
    assert short["value"] is None and "shared sessions" in short["reason"]
    assert len(plans.correlation_warnings(plans.correlation({"A": a, "B": a}))) == 1


# -- statistics and weeks
def closed(n, pnl, r, day, setup="pullback"):
    return {"id": n, "closed": day, "opened": day, "realized_pnl": pnl, "realized_pnl_cad": pnl, "r_multiple": r, "setup": setup}


def test_statistics_by_hand():
    trades = [closed(1, 100, 1.0, "2026-12-01"), closed(2, -50, -0.5, "2026-12-02"), closed(3, -80, -0.8, "2026-12-03"),
              closed(4, -30, None, "2026-12-04"), closed(5, 200, 2.0, "2026-12-07", "breakout")]
    s = journal.stats(trades)
    # cumulative: 100, 50, -30, -60, 140: worst fall from the peak of 100 is 160
    assert s["max_drawdown_cad"] == 160 and s["pnl_cad"] == 140
    assert s["win_rate"] == 40 and s["r_trades"] == 4 and s["avg_r"] == pytest.approx((1 - .5 - .8 + 2) / 4)
    assert s["profit_factor"] == pytest.approx(300 / 160) and s["avg_loss_cad"] == pytest.approx(-160 / 3)
    assert s["small_sample"] and "no R" in s["reasons"]["r"]
    assert [g["setup"] for g in journal.stats_by_setup(trades)] == ["breakout", "pullback"]
    assert journal.drawdown([("2026-12-01", -10)])[1] == 10
    empty = journal.stats([])
    assert empty["win_rate"] is None and empty["reasons"]["all"]
    assert journal.stats(trades[:1])["profit_factor"] is None


def test_journal_review_and_snapshot(env):
    first = trade(env, "RY.TO", "2026-12-21", "entry", 100, 10)
    trade(env, "RY.TO", "2026-12-23", "exit", 105, 10)
    r = env.http.put(f"/api/journal/{first}", json={"setup": "pullback", "thesis": "t", "tags": ["a", "a", " b "]})
    assert r.json()["tags"] == ["a", "b"] and r.json()["has_snapshot"] is False
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 10
    url = f"/api/journal/{first}/snapshot"
    assert env.http.get(url).status_code == 404
    assert env.http.put(url, content=png, headers={"Content-Type": "image/jpeg"}).status_code == 415
    assert env.http.put(url, content=b"nope", headers={"Content-Type": "image/png"}).status_code == 415
    big = png + b"0" * (2 * 1024 * 1024)
    assert env.http.put(url, content=big, headers={"Content-Type": "image/png"}).status_code == 413
    assert env.http.put(url, content=png, headers={"Content-Type": "image/png"}).status_code == 204
    assert env.http.get(url).content == png
    assert env.http.get("/api/journal?tag=b").json()[0]["entry"]["thesis"] == "t"
    stats = env.http.get("/api/journal/stats").json()
    assert stats["overall"]["pnl_cad"] == 50 and stats["by_setup"][0]["setup"] == "pullback"
    week = env.http.put("/api/reviews/2026-12-21", json={"went_well": "waited"}).json()
    assert week["stats"]["trades_closed"] == 1 and week["stats"]["pnl_cad"] == 50 and week["went_well"] == "waited"
    assert week["stats"]["avg_r"] is None and "no R" in week["stats"]["reason"]
    assert [w["week_start"] for w in env.http.get("/api/reviews").json()] == ["2026-12-28", "2026-12-21"]
    assert env.http.get("/api/reviews/2026-12-22").status_code == 422
    assert env.http.put("/api/reviews/bad", json={}).status_code == 422
    assert env.http.get("/api/journal/999").status_code == 404


def test_notes_follow_the_trade_when_its_first_entry_is_deleted(env):
    first = trade(env, "RY.TO", "2026-12-01", "entry", 100, 10)
    second = trade(env, "RY.TO", "2026-12-02", "entry", 100, 10)
    env.http.put(f"/api/journal/{first}", json={"thesis": "keep me"})
    assert env.http.delete(f"/api/executions/{first}").status_code == 204
    assert env.http.get(f"/api/journal/{second}").json()["trade"]["entry"]["thesis"] == "keep me"


# -- splits
def test_split_reply_is_parsed():
    payload = {"chart": {"result": [{"meta": {"exchangeTimezoneName": "America/New_York"}, "events": {"splits": {
        "1": {"date": 1718026200, "numerator": 10, "denominator": 1}}}}]}}
    assert splits.parse_splits(payload) == [{"date": "2024-06-10", "ratio": 10}]


def test_split_review():
    done = [{"date": "2026-12-10", "ratio": 4.0}]
    ex = lambda i, day, price: {"id": i, "symbol": "X", "date": day, "side": "entry", "price": price, "shares": 10}
    rows = [ex(1, "2026-12-01", 400), ex(2, "2026-12-01", 100), ex(3, "2026-12-11", 100), ex(4, "2026-12-01", 250)]
    out = splits.review(rows, done, lambda day: (99, 101), "2026-12-28", "2026-12-29", {})
    assert [(i["execution_id"], i["status"]) for i in out] == [(1, "as_traded"), (4, "unclear")]
    assert out[0]["new_price"] == 100 and out[0]["new_shares"] == 40
    # prices downloaded before the split are not adjusted yet: no verdict either way
    assert splits.review(rows[:1], done, lambda day: (399, 401), "2026-12-02", "2026-12-29", {})[0]["status"] == "unclear"
    far = splits.review([ex(5, "2026-12-01", 300)], [], lambda day: (99, 101), "2026-12-28", "2026-12-29", {})
    assert far[0]["status"] == "far_price"


def test_split_warns_then_adjusts_only_on_request(env, monkeypatch):
    monkeypatch.setattr(splits, "fetch_splits", lambda s: [{"date": "2026-12-10", "ratio": 4.0}])
    size(env)
    env.http.get("/api/chart/AAPL")
    p = plan(env, "AAPL", 400, 360, [480])
    with env.http.app.state.ctx.db.connect() as con:  # a plan written before the split
        con.execute("UPDATE trade_plans SET created_at='2026-12-01T00:00:00+00:00'")
    first = trade(env, "AAPL", "2026-12-01", "entry", 400, 10, plan_id=p["id"])
    assert env.http.post("/api/executions", json={"symbol": "AAPL", "date": "2026-12-20", "side": "exit",
                                                  "price": 100, "shares": 40}).status_code == 422
    env.http.post("/api/splits/check")
    over = env.http.post("/api/executions", json={"symbol": "AAPL", "date": "2026-12-20", "side": "exit",
                                                  "price": 100, "shares": 40}).json()["detail"]
    assert "(Plans, Open positions and heat)" in over
    ctx = env.http.app.state.ctx
    assert plans.split_flags(ctx.db, ctx.data, ctx.now().date().isoformat(), ["AAPL", "RY.TO"]) == {"AAPL"}
    issues = env.http.post("/api/splits/check").json()["issues"]
    assert issues[0]["status"] == "as_traded" and issues[0]["new_shares"] == 40
    heat = env.http.get("/api/heat").json()
    assert heat["unknown"] == ["AAPL"] and heat["positions"][0]["value_account"] is None
    assert env.http.get("/api/executions?symbol=AAPL").json()[0]["price"] == 400  # untouched until confirmed
    assert env.http.post("/api/splits/AAPL/apply", json={"execution_ids": [999]}).status_code == 422
    assert env.http.post("/api/splits/AAPL/apply", json={"execution_ids": [first]}).json()["issues"] == []
    row = env.http.get("/api/executions?symbol=AAPL").json()[0]
    assert (row["price"], row["shares"]) == (100, 40) and "was 10 at 400" in row["note"] and row["fingerprint"]
    adjusted = env.http.get("/api/plans").json()[0]
    assert (adjusted["entry"], adjusted["stop"], adjusted["targets"]) == (100, 90, [120])
    assert env.http.get("/api/heat").json()["total_risk_cad"] == pytest.approx(10 * 40 * 1.4)
    # importing the as-traded fill again finds it
    csv = "Date,Action,Symbol,Quantity,Price,Currency\n2026-12-01,Buy,AAPL,10,400,USD\n"
    assert env.http.post("/api/import", json={"csv": csv}).json() == {
        "imported": 0, "duplicates": 1, "rejected": 0, "skipped": 0, "symbols": []}


def test_split_dismissed_is_not_raised_again(env, monkeypatch):
    env.http.get("/api/chart/AAPL")
    first = trade(env, "AAPL", "2026-12-01", "entry", 300, 1)
    assert env.http.get("/api/splits").json()["issues"][0]["status"] == "far_price"
    assert env.http.post("/api/splits/AAPL/dismiss", json={"execution_ids": [first]}).status_code == 204
    assert env.http.get("/api/splits").json()["issues"] == []


# -- import
QUESTRADE = """Transaction Date,Settlement Date,Action,Symbol,Description,Quantity,Price,Gross Amount,Commission,Net Amount,Currency,Account #,Activity Type,Account Type
2026-12-04 12:00:00 AM,2026-12-07,Sell,SHOP.TO,SHOPIFY,-10,"1,210.50",12105.00,-4.95,12100.05,CAD,123,Trades,Individual
2026-12-01 12:00:00 AM,2026-12-02,Buy,SHOP.TO,SHOPIFY,10,1200.00,-12000.00,-4.95,-12004.95,CAD,123,Trades,Individual
2026-12-03 12:00:00 AM,2026-12-03,DIV,RY.TO,ROYAL BANK DIVIDEND,0,0,0,0,25.00,CAD,123,Dividends,Individual
2026-12-03 12:00:00 AM,2026-12-03,CON,,DEPOSIT,0,0,0,0,500,CAD,123,Deposits,Individual
"""
WEALTHSIMPLE = """transaction_date,settlement_date,account_id,account_type,activity_type,activity_sub_type,direction,symbol,name,currency,quantity,unit_price,commission,net_cash_amount
2026-12-01,2026-12-02,A1,TFSA,Trade,BUY,LONG,AAPL,Apple Inc,USD,5,100,0,-500
2026-12-01,2026-12-02,A1,TFSA,Trade,BUY,LONG,AAPL,Apple Inc,USD,5,100,0,-500
2026-12-02,2026-12-02,A1,TFSA,Dividend,,LONG,AAPL,Apple Inc,USD,0,0,0,1.2
2026-12-09,2026-12-10,A1,TFSA,Trade,SELL,LONG,AAPL,Apple Inc,USD,-4,101.5,0,406
2026-12-09,2026-12-10,A1,TFSA,MoneyMovement,TRANSFER,,,Transfer,CAD,0,0,0,100
"""
FLEX = """"Symbol","TradeDate","Quantity","TradePrice","IBCommission","CurrencyPrimary","Buy/Sell","AssetClass","ListingExchange"
"SHOP","20261201","10","150.25","-1","CAD","BUY","STK","TSE"
"AAPL","20261201","3","100","-1","USD","BUY","STK","NASDAQ"
"AAPL  270115C00200000","20261201","1","5","-1","USD","BUY","OPT","CBOE"
"USD.CAD","20261201","1000","1.4","-2","CAD","BUY","CASH","IDEALFX"
"MSFT","20261202","-5","100","-1","USD","SELL","STK","NASDAQ"
"""
ACTIVITY = """Statement,Header,Field Name,Field Value
Statement,Data,Title,Activity Statement
Trades,Header,DataDiscriminator,Asset Category,Currency,Symbol,Date/Time,Quantity,T. Price,C. Price,Proceeds,Comm/Fee,Code
Trades,Data,Order,Stocks,USD,NVDA,"2026-12-01, 10:30:00","1,000",100.5,101,-100500,-5,O
Trades,Data,Order,Stocks,USD,NVDA,"2026-12-08, 15:59:00",-400,103,103,41200,-2,C
Trades,SubTotal,,Stocks,USD,NVDA,,600,,,,,
Dividends,Header,Currency,Date,Description,Amount
Dividends,Data,USD,2026-12-03,NVDA dividend,4
"""
TD = """Trade Date,Settle Date,Action,Symbol,Description,Quantity,Price,Commission,Net Amount,Security Type,Currency
04 Dec 2026,06 Dec 2026,BUY,TD,TORONTO-DOMINION BANK café,100,"$75.25",$9.99,"($7,534.99)",Equity,CAD
14 Dec 2026,16 Dec 2026,SELL,TD,TORONTO-DOMINION BANK,(40),76,9.99,3030.01,Equity,CAD
"""
RBC = """"Activity Export as of Dec 29, 2026"

"Date","Activity","Symbol","Symbol Description","Quantity","Price","Settlement Date","Account","Value","Currency","Description"
"December 1, 2026","Buy","ENB","ENBRIDGE INC","20","60.10","December 2, 2026","123","-1202","CAD","ENBRIDGE"
"December 1, 2026","Dividends","ENB","ENBRIDGE INC","0","","December 1, 2026","123","12","CAD","DIV"
"""
SCHWAB = """"Date","Action","Symbol","Description","Quantity","Price","Fees & Comm","Amount"
"12/01/2026","Buy","AAPL","APPLE INC","10","$100.00","$0.65","-$1,000.65"
"12/02/2026","Sell Short","TSLA","TESLA","5","$200.00","","$1,000"
"12/15/2026","Sell","AAPL","APPLE INC","10","$104.00","$0.65","$1,039.35"
"""


def importing(env, text, commit=True, **mapping):
    body = {"csv_base64": base64.b64encode(text if isinstance(text, bytes) else text.encode()).decode(),
            "mapping": mapping or None}
    r = env.http.post("/api/import" if commit else "/api/import/preview", json=body)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("text, layout, imported, skipped, rejected", [
    (QUESTRADE, "Questrade", 2, 2, 0),
    (WEALTHSIMPLE, "Wealthsimple", 3, 2, 0),
    (FLEX, "IBKR Flex query", 2, 2, 1),  # MSFT sells shares never bought
    (ACTIVITY, "IBKR activity statement", 2, 0, 0),
    (TD.encode("cp1252"), "TD", 2, 0, 0),
    ("\ufeff" + RBC, "RBC Direct Investing", 1, 1, 0),
    (SCHWAB, "Schwab", 2, 1, 0),
])
def test_import_layouts_and_reimport_adds_nothing(env, text, layout, imported, skipped, rejected):
    default = {"default_currency": "USD"} if layout == "Schwab" else {}
    preview = importing(env, text, commit=False, **default)
    assert preview["layout"] == layout and preview["needs"] == []
    assert env.http.get("/api/executions").json() == []  # a preview saves nothing
    out = importing(env, text, **default)
    assert (out["imported"], out["skipped"], out["rejected"]) == (imported, skipped, rejected), preview["rows"]
    again = importing(env, text, **default)
    assert again["imported"] == 0 and again["duplicates"] == imported
    assert len(env.http.get("/api/executions").json()) == imported


def test_import_values(env):
    importing(env, QUESTRADE)
    rows = env.http.get("/api/executions?symbol=SHOP.TO").json()
    assert [(r["side"], r["price"], r["shares"], r["fees"], r["currency"], r["fx_to_cad"]) for r in rows] == \
        [("entry", 1200, 10, 4.95, "CAD", 1), ("exit", 1210.5, 10, 4.95, "CAD", 1)]
    importing(env, FLEX)
    assert env.http.get("/api/executions?symbol=SHOP.TO").json()[0]["symbol"] == "SHOP.TO"
    importing(env, TD)
    assert env.http.get("/api/executions?symbol=TD.TO").json()[1]["shares"] == 40


def test_import_asks_instead_of_guessing(env):
    text = "Date,Action,Symbol,Quantity,Price\n03/04/2026,Buy,AAPL,1,100\n"
    pre = importing(env, text, commit=False)
    assert pre["needs"] == ["date_format", "default_currency"]
    assert env.http.post("/api/import", json={"csv": text}).status_code == 422
    out = importing(env, text, date_format="dmy", default_currency="USD")
    assert out["imported"] == 1 and env.http.get("/api/executions").json()[0]["date"] == "2026-04-03"
    odd = "When,What,Code,Units held,Cost\n2026-12-01,Buy,AAPL,1,100\n"
    pre = importing(env, odd, commit=False)
    assert pre["needs"] == ["columns"]
    mapped = importing(env, odd, commit=False, default_currency="USD",
                       columns={"date": "When", "side": "What", "symbol": "Code", "quantity": "Units held", "price": "Cost"})
    assert mapped["counts"]["new"] == 1


def test_import_typed_entry_is_a_duplicate_and_wrong_currency_rejected(env):
    trade(env, "AAPL", "2026-12-01", "entry", 100, 5)
    out = importing(env, WEALTHSIMPLE)
    assert out["duplicates"] == 1 and out["imported"] == 2
    bad = "Date,Action,Symbol,Quantity,Price,Currency\n2026-12-01,Buy,AAPL,1,100,CAD\n2026-12-01,Buy,RY,1,100,CAD\n"
    pre = importing(env, bad, commit=False)
    assert [r["status"] for r in pre["rows"]] == ["new", "new"]
    assert pre["rows"][0]["execution"]["symbol"] == "AAPL.TO"  # a CAD row is a TSX ticker
    usd = "Date,Action,Symbol,Quantity,Price,Currency\n2026-12-01,Buy,RY.TO,1,100,USD\n"
    assert "trades in CAD" in importing(env, usd, commit=False)["rows"][0]["reason"]


def test_import_helpers():
    assert [importers.number(s) for s in ("$1,234.50", "(12)", "1.234,5", "12,50", "1,234", "--")] == \
        [1234.5, -12, 1234.5, 12.5, 1234, None]
    assert importers.date_order(["01/02/2026", "13/02/2026"]) == "dmy"
    assert importers.date_order(["01/02/2026"]) is None
    assert importers.to_symbol("RCI.B", "CAD", "", {}) == "RCI-B.TO"
    assert importers.to_symbol("BRK.B", "USD", "NYSE", {}) == "BRK-B"
    with pytest.raises(ValueError):
        importers.decode("x" * (importers.MAX_BYTES + 1))
    with pytest.raises(ValueError):
        importers.decode(data_base64="!!!")


def test_one_large_position_is_warned_alike_on_the_plan_and_heat(env):
    size(env)
    env.http.get("/api/chart/RY.TO")
    q = {"symbol": "RY.TO", "entry": 100, "stop": 99, "shares": 150}  # 15,000 of 50,000 CAD: 30%
    said = "RY.TO is 30% of the account."
    assert said in env.http.get("/api/plans/preview", params=q).json()["warnings"]
    # 125 shares is exactly 25%, which is not over
    assert env.http.get("/api/plans/preview", params=q | {"shares": 125}).json()["warnings"] == []
    p = plan(env, "RY.TO", 100, 99, shares=150)
    assert said in p["warnings"]
    trade(env, "RY.TO", "2026-12-01", "entry", 100, 150, plan_id=p["id"])
    assert said in env.http.get("/api/heat").json()["warnings"]


def test_an_index_cannot_be_planned(env):
    for r in (env.http.get("/api/plans/context?symbol=^GSPC"),
              env.http.get("/api/plans/preview?symbol=^gspc&entry=10&stop=9"),
              env.http.post("/api/plans", json={"symbol": "^GSPC", "entry": 10, "stop": 9})):
        assert r.status_code == 422 and "is an index" in r.json()["detail"], r.text
    p = plan(env, "AAPL", 100, 95)
    r = env.http.put(f"/api/plans/{p['id']}", json={"symbol": "^GSPC", "entry": 100, "stop": 95})
    assert r.status_code == 422


def test_weekly_review_lists_a_week_with_only_an_entry(env):
    trade(env, "AAPL", "2026-12-01", "entry", 100, 5)
    week = next(w for w in env.http.get("/api/reviews").json() if w["week_start"] == "2026-11-30")
    assert [t["symbol"] for t in week["opened"]] == ["AAPL"] and week["closed"] == []


def test_counts_of_one_read_as_one():
    one = journal.stats([closed(1, 10, None, "2026-12-01")])
    assert one["reasons"]["r"].startswith("1 of 1 trade has no R")
    both = journal.stats([closed(1, 10, None, "2026-12-01"), closed(2, -5, None, "2026-12-02")])
    assert both["reasons"]["r"].startswith("2 of 2 trades have no R")
    mixed = [closed(1, 10, 1, "2026-12-01", "pullback"), closed(2, 10, 1, "2026-12-02", "Pullback")]
    assert [(s["setup"], s["trades"]) for s in journal.stats_by_setup(mixed)] == [("pullback", 2)]


@pytest.mark.parametrize("data", [b"PK\x03\x04\x14\x00\x06\x00[Content_Types].xml", b"\x89PNG\r\n\x1a\n\x00\x00",
                                  b"%PDF-1.7 text", b"Date,Symbol\x00,Price\n"])
def test_import_refuses_a_file_that_is_not_text(env, data):
    r = env.http.post("/api/import/preview", json={"csv_base64": base64.b64encode(data).decode()})
    assert r.status_code == 422 and "export it as CSV" in r.json()["detail"], r.text
    # UTF-16 text has NUL bytes too and is still read
    text = "Date,Action,Symbol,Quantity,Price,Currency\n2026-12-01,Buy,AAPL,1,100,USD\n".encode("utf-16")
    assert importing(env, text, commit=False)["counts"]["new"] == 1


def test_an_index_cannot_be_traded(env):
    r = env.http.post("/api/executions", json={"symbol": "^GSPC", "date": "2026-12-21", "side": "entry", "price": 1, "shares": 1})
    assert r.status_code == 422 and "is an index" in r.json()["detail"]
