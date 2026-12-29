"""Home page. Synthetic fixtures only."""
from app import home, market_clock as clock
from tests.test_m1 import no_wait, utc  # noqa: F401
from tests.test_m2 import env, run_scan, set_bar, uptrend  # noqa: F401


def test_session_status():
    s = lambda code, t: clock.session_status(code, utc(t))
    assert s("XNYS", "2026-12-29T15:00") == {"open": True, "changes_at": "2026-12-29T21:00:00+00:00"}
    assert s("XNYS", "2026-12-29T21:05") == {"open": False, "changes_at": "2026-12-30T14:30:00+00:00"}  # no settle delay
    assert s("XNYS", "2026-12-29T08:00")["changes_at"] == "2026-12-29T14:30:00+00:00"
    assert s("XTSE", "2026-12-28T15:00") == {"open": False, "changes_at": "2026-12-29T14:30:00+00:00"}  # holiday
    assert s("XNYS", "2026-12-24T18:30")["open"] is False  # early close


def test_home_empty_then_filled_then_stale(env):  # noqa: F811
    h = env.http.get("/api/home").json()
    assert h["data"]["downloaded"] == 0 and h["setups"] == {"breakout": [], "pullback": []} and h["trades"] == []
    df = uptrend()
    set_bar(df, -1, df.high.iloc[-51:-1].max() + 2, 2e6)
    df.index = clock.calendar("XNYS").sessions_window("2026-12-28", -len(df)).strftime("%Y-%m-%d")
    env.market.bars = df
    run_scan(env, "tsx")
    env.http.post("/api/executions", json={"symbol": "RY.TO", "date": "2026-12-22", "side": "entry", "price": 100, "shares": 10})
    h = env.http.get("/api/home").json()
    assert len(h["setups"]["breakout"]) == h["data"]["downloaded"] > 100 and h["trades"][0]["symbol"] == "RY.TO"
    env.now = utc("2026-12-31T22:00")
    h = env.http.get("/api/home").json()
    assert h["setups"]["breakout"] == [] and h["data"]["stale"] == h["data"]["downloaded"]



def test_regime_counts_what_it_could_not_check():
    row = {"close": 110.0, "sma50": 105.0, "sma200": 100.0, "status": "current"}
    vix = {"close": 15.0, "status": "current"}
    r = home.regime(row, row, vix, home.breadth([]))  # no stocks downloaded
    assert (r["passed"], r["checked"], r["of"], r["label"]) == (4, 4, 5, "Risk on")
    assert r["missing"] == "breadth not downloaded" and r["stale"] is False  # missing is not old
    r = home.regime(row, None, vix, home.breadth([]))
    assert (r["checked"], r["label"]) == (3, "Not enough data")
    assert r["missing"] == "S&P/TSX not downloaded; breadth not downloaded"
    short = row | {"sma200": None}
    assert home.regime(short, row, vix, None)["missing"].startswith("S&P 500 has too little history")
    assert home.regime(row | {"status": "stale"}, row, vix, None)["stale"] is True
