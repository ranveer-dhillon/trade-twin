"""Watchlists, CSV reading, weekly chart, compare, levels and UI state. Synthetic data only."""
import pytest

from app import watchlists as wl
from app.providers.base import NotFound, ProviderError, RateLimited
from app.routes import compare
from tests.test_m1 import Env, Fake as _Fake, make_bars, no_wait  # noqa: F401 (no_wait is an autouse fixture)


class Fake(_Fake):
    def __init__(self, error=None):
        super().__init__(bars=make_bars("2026-12-28"), error=error)


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path, Fake())


def first_list(env):
    return env.http.get("/api/watchlists").json()[0]


def symbols(env, list_id):
    [found] = [w for w in env.http.get("/api/watchlists").json() if w["id"] == list_id]
    assert [i["position"] for i in found["items"]] == sorted(i["position"] for i in found["items"])
    return [i["symbol"] for i in found["items"]]


# -- CSV and pasted text
def test_split_text():
    assert wl.split_text(["aapl, msft;tsx: shop\nRY.TO\t BRK.B"]) == ["aapl", "msft", "tsx:shop", "RY.TO", "BRK.B"]


@pytest.mark.parametrize("text, want", [
    ('\ufeffSymbol,Name\r\nAAPL,"Apple, Inc."\r\nSHOP.TO,Shopify\r\n', ["AAPL", "SHOP.TO"]),
    ('Account,123\nAs of,today\n"Ticker";"Qty"\nMSFT;1\n;2\nRY;3', ["MSFT", "RY"]),
    ("Name\tSymbol\tExchange\nRogers\tRCI.B\tTSX\nApple\tAAPL\tNASDAQ\nX\tABC\tTSXV\nY\tTD.TO\tTSX",
     ["RCI.B.TO", "AAPL", "ABC.V", "TD.TO"]),
    ("AAPL\nMSFT\n", ["AAPL", "MSFT"]),
    ("AAPL,MSFT, TSX:RY", ["AAPL", "MSFT", "TSX:RY"]),
])
def test_read_csv(text, want):
    assert wl.read_csv(text) == want


def test_read_csv_without_a_symbol_column():
    with pytest.raises(ValueError, match="Symbol or Ticker"):
        wl.read_csv("Name,Price\nApple,1\n")


def test_clean_limits_and_junk():
    good, bad = wl.clean(["aapl", "AAPL", "tsx:shop", "<script>", "<script>"])
    assert [s for _, s in good] == ["AAPL", "SHOP.TO"] and bad == [{"input": "<script>", "reason": "Not a ticker format."}]
    assert len(wl.clean([f"A{i}" for i in range(500)])[0]) == 500
    with pytest.raises(ValueError, match="At most 500"):
        wl.clean([f"A{i}" for i in range(501)])


# -- lists
def test_the_list_made_by_the_migration_is_visible(env):
    assert [(w["name"], w["items"]) for w in env.http.get("/api/watchlists").json()] == [("Watchlist", [])]


def test_old_endpoints_and_the_named_lists_agree(env):
    env.http.post("/api/watchlist", json={"symbol": "tsx:shop", "note": "breakout"})
    env.http.post("/api/watchlist", json={"symbol": "SHOP.TO"})
    w = first_list(env)
    assert w["name"] == "Watchlist" and [(i["symbol"], i["note"]) for i in w["items"]] == [("SHOP.TO", "breakout")]


def test_list_create_rename_reorder_delete(env):
    first = first_list(env)["id"]
    new = env.http.post("/api/watchlists", json={"name": "  Energy   names "}).json()["id"]
    assert env.http.post("/api/watchlists", json={"name": "energy names"}).status_code == 409
    assert env.http.post("/api/watchlists", json={"name": " "}).status_code == 422
    assert env.http.patch(f"/api/watchlists/{new}", json={"position": 0}).status_code == 204
    assert [w["name"] for w in env.http.get("/api/watchlists").json()] == ["Energy names", "Watchlist"]
    assert env.http.patch(f"/api/watchlists/{new}", json={"name": "Watchlist"}).status_code == 409
    assert env.http.patch(f"/api/watchlists/{new}", json={"name": "Oil"}).status_code == 204
    assert env.http.delete(f"/api/watchlists/{first}").status_code == 204
    assert env.http.delete(f"/api/watchlists/{first}").status_code == 404
    assert env.http.patch("/api/watchlists/999", json={"name": "x"}).status_code == 404


def test_bulk_add_reports_every_entry(tmp_path):
    class Picky(Fake):
        def daily(self, symbol, years):
            if symbol == "ZZZQ":
                self.calls += 1
                raise NotFound("none")
            return super().daily(symbol, years)

    provider = Picky()
    env = Env(tmp_path, provider)
    target = first_list(env)["id"]
    url = f"/api/watchlists/{target}/items"
    out = env.http.post(url, json={"symbols": ["AAPL RY.TO, ??? ABCD ZZZQ"], "check": False}).json()
    assert out["added"] == ["AAPL", "RY.TO"] and out["unchecked"] == ["ABCD", "ZZZQ"] and provider.calls == 0
    assert out["rejected"] == [{"input": "???", "reason": "Not a ticker format."}]
    out = env.http.post(url, json={"symbols": ["ABCD", "ZZZQ", "aapl"]}).json()
    assert out["added"] == ["ABCD"] and out["existing"] == ["AAPL"] and out["rejected"][0]["input"] == "ZZZQ"
    assert symbols(env, target) == ["AAPL", "RY.TO", "ABCD"]
    assert env.http.post(url, json={"csv": "Ticker\nMSFT\n"}).json()["added"] == ["MSFT"]
    assert env.http.post(url, json={"csv": "a,b\n1,2\n"}).status_code == 422
    assert env.http.post(url, json={"symbols": [" "]}).status_code == 422
    assert env.http.post(url, json={}).status_code == 422
    assert env.http.post(url, json={"symbols": [f"A{i}" for i in range(501)]}).status_code == 422
    assert env.http.post("/api/watchlists/999/items", json={"symbols": ["AAPL"]}).status_code == 404


def test_checks_are_limited_and_stop_at_a_rate_limit(tmp_path):
    env = Env(tmp_path, Fake())
    url = f"/api/watchlists/{first_list(env)['id']}/items"
    out = env.http.post(url, json={"symbols": [f"QQ{i}" for i in range(25)]}).json()
    assert len(out["added"]) == wl.MAX_CHECKS and len(out["unchecked"]) == 5
    provider = Fake(error=RateLimited("slow down"))
    env = Env(tmp_path / "b", provider)
    url = f"/api/watchlists/{first_list(env)['id']}/items"
    out = env.http.post(url, json={"symbols": ["QQA", "QQB", "AAPL"]}).json()
    assert provider.calls == 1 and out["added"] == ["AAPL"] and len(out["rejected"]) == 2
    env = Env(tmp_path / "c", Fake(error=ProviderError("down")))
    url = f"/api/watchlists/{first_list(env)['id']}/items"
    assert "down" in env.http.post(url, json={"symbols": ["QQA"]}).json()["rejected"][0]["reason"]


def test_item_note_order_move_and_copy(env):
    a = first_list(env)["id"]
    b = env.http.post("/api/watchlists", json={"name": "B"}).json()["id"]
    env.http.post(f"/api/watchlists/{a}/items", json={"symbols": ["AAPL", "MSFT", "NVDA"]})
    item = f"/api/watchlists/{a}/items/"
    assert env.http.patch(item + "NVDA", json={"position": 0, "note": "watch"}).status_code == 204
    assert symbols(env, a) == ["NVDA", "AAPL", "MSFT"]
    assert env.http.patch(item + "NVDA", json={"copy_to": b}).status_code == 204
    assert env.http.patch(item + "NVDA", json={"copy_to": b}).status_code == 409
    assert env.http.patch(item + "AAPL", json={"move_to": b}).status_code == 204
    assert symbols(env, a) == ["NVDA", "MSFT"] and symbols(env, b) == ["NVDA", "AAPL"]
    assert env.http.get("/api/watchlists").json()[1]["items"][0]["note"] == "watch"
    assert env.http.patch(item + "MSFT", json={"move_to": 999}).status_code == 404
    assert env.http.patch(item + "TSLA", json={"note": "x"}).status_code == 404
    assert env.http.delete(item + "MSFT").status_code == 204
    assert env.http.delete(item + "MSFT").status_code == 404


def test_rows_use_downloaded_data_only(tmp_path):
    provider = Fake()
    env = Env(tmp_path, provider)
    a = first_list(env)["id"]
    env.http.get("/api/chart/MSFT")
    env.http.post(f"/api/watchlists/{a}/items", json={"symbols": ["AAPL", "MSFT"], "check": False})
    calls = provider.calls
    out = env.http.get(f"/api/watchlists/{a}/rows").json()
    assert [r["symbol"] for r in out["rows"]] == ["MSFT"] and out["missing"] == ["AAPL"] and provider.calls == calls
    assert env.http.get("/api/watchlists/999/rows").status_code == 404


# -- weekly chart
def test_weekly_chart(env):
    daily = env.http.get("/api/chart/AAPL").json()
    weekly = env.http.get("/api/chart/AAPL?tf=1w").json()
    assert weekly["meta"]["timeframe"] == "1w" and len(weekly["bars"]) < len(daily["bars"])
    last = weekly["bars"][-1]
    assert last["time"] == daily["bars"][-1]["time"] and last["close"] == daily["bars"][-1]["close"]
    assert isinstance(last["complete"], bool) and 1 <= last["sessions"] <= 5
    closes = [b["close"] for b in weekly["bars"]]
    assert last["sma20"] == pytest.approx(sum(closes[-20:]) / 20, abs=1e-3)  # an average of 20 weeks
    assert env.http.get("/api/chart/AAPL?tf=1h").status_code == 422


# -- compare
def test_compare_by_hand():
    closes = {"A": {"2026-01-05": 10.0, "2026-01-06": 11.0, "2026-01-07": 12.0},
              "B.TO": {"2026-01-06": 50.0, "2026-01-07": 45.0}}
    base, points = compare.normalise(closes, None)
    assert base == "2026-01-06"
    assert points["A"] == [{"time": "2026-01-06", "pct": 0}, {"time": "2026-01-07", "pct": pytest.approx(9.0909)}]
    assert points["B.TO"][-1]["pct"] == pytest.approx(-10)
    assert compare.normalise({"A": {"2026-01-05": 1.0}, "B": {"2026-01-06": 1.0}}, None) == (None, {})
    old = {"A": {"2025-01-06": 5.0, "2026-01-05": 10.0, "2026-04-06": 15.0}}
    assert compare.normalise(old, 3)[0] == "2026-04-06" and compare.normalise(old, 12)[0] == "2026-01-05"
    assert compare.week_of("2026-12-24") == compare.week_of("2026-12-25") == "2026-12-21"


def test_compare_endpoint(env):
    body = env.http.get("/api/compare?symbols=AAPL,SHOP.TO,<x>&range=3M").json()
    assert [s["symbol"] for s in body["series"]] == ["AAPL", "SHOP.TO"] and body["failed"][0]["symbol"] == "<X>"
    a = body["series"][0]
    assert a["points"][0] == {"time": body["base_date"], "pct": 0}
    assert a["return_pct"] == pytest.approx((a["last_close"] / a["base_close"] - 1) * 100, abs=1e-3)
    assert env.http.get("/api/compare?symbols=AAPL&tf=1w").json()["base_date"]
    assert env.http.get("/api/compare?symbols=").status_code == 422
    assert env.http.get("/api/compare?symbols=A,B,C,D,E,F,G").status_code == 422
    assert env.http.get("/api/compare?symbols=A&range=1D").status_code == 422


def test_an_index_has_no_currency(env):
    assert env.http.get("/api/chart/^GSPC").json()["meta"]["currency"] is None
    assert env.http.get("/api/chart/AAPL").json()["meta"]["currency"]
    series = env.http.get("/api/compare?symbols=^GSPC,AAPL").json()["series"]
    assert series[0]["currency"] is None and series[1]["currency"]


# -- levels and ui state
def test_levels(env):
    url = "/api/levels/AAPL"
    assert env.http.get(url).json() == []
    made = env.http.post(url, json={"price": 101.5, "kind": "support", "label": " June low "})
    assert made.status_code == 201
    [level] = env.http.get(url).json()
    assert (level["price"], level["kind"], level["label"]) == (101.5, "support", "June low")
    for bad in ({"price": 0}, {"price": -1}, {"price": 1e12}, {"price": "x"}, {"price": 1, "kind": "buy"},
                {"price": 1, "label": "x" * 41}, {}):
        assert env.http.post(url, json=bad).status_code == 422
    assert env.http.delete(f"/api/levels/MSFT/{level['id']}").status_code == 404
    assert env.http.delete(f"{url}/{level['id']}").status_code == 204
    assert env.http.delete(f"{url}/{level['id']}").status_code == 404


def test_ui_state(env):
    assert env.http.get("/api/ui/chart").json()["value"] is None
    value = {"tabs": ["AAPL"], "show": {"rsi": False}}
    assert env.http.put("/api/ui/chart", json={"value": value}).status_code == 200
    assert env.http.get("/api/ui/chart").json()["value"] == value
    assert env.http.put("/api/ui/Bad%20key", json={"value": 1}).status_code == 422
    assert env.http.put("/api/ui/big", json={"value": "x" * 70000}).status_code == 422
