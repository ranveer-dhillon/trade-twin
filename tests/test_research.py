"""Fundamentals trend, filings, headlines, calendar, research page and brief. Synthetic data only."""
import json
from datetime import date

import pytest

from app import company, fundamentals, home, metrics, signals, thesis
from app.providers import events, news, sec
from app.providers.base import NotFound, ProviderError, RateLimited
from app.providers.yahoo_fundamentals import by_year
from app.routes import brief as brief_route
from tests.test_m1 import no_wait, utc  # noqa: F401
from tests.test_m2 import env, run_scan, st, uptrend  # noqa: F401

TODAY = date(2026, 12, 29)


def calc(s, **kw):
    return metrics.compute(s, 40, "USD", "2026-12-28", {"CAD": 1.0, "USD": 1.4}, TODAY, **kw)


# -- ratio changes
def quarters(value, ends=("2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")):
    return [{"date": d, "value": value, "currency": "USD"} for d in ends]


def test_net_margin_never_mixes_periods():
    s = st()
    s["net_income_ttm"] = [{"date": "2026-06-30", "value": 200, "currency": "USD"}]
    m = calc(s)["net_margin"]
    assert m["value"] is None and "different periods" in m["reason"]
    # four revenue quarters ending where the profit ends: 4 x 250 = 1000, and 200 / 1000 = 20%
    s["revenue_q"] = quarters(250, ("2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"))
    m = calc(s)["net_margin"]
    assert m["value"] == 20 and m["as_of"] == "2026-06-30"


def test_inactive_ticker_has_no_price_ratios():
    m = calc(st(), inactive=True, dividends_ttm=1.0)
    assert all(m[k]["value"] is None for k in ("market_cap", "pe", "ps", "pb", "ev_ebitda", "dividend_yield"))
    assert "No recent trading" in m["pe"]["reason"] and m["roe"]["value"] == 25


def test_extreme_and_small_base_are_noted():
    s = st(eps_ttm=0.1)  # P/E 400
    s["eps_q"] = quarters(0.01, ("2025-09-30",)) + quarters(0.5, ("2026-09-30",))  # up 4900%
    m = calc(s)
    assert m["pe"]["value"] == 400 and "Extreme" in m["pe"]["note"]
    assert m["eps_growth"]["value"] == 4900 and "small base" in m["eps_growth"]["note"]
    assert calc(st())["pe"]["note"] is None


# -- SEC figures, trimmed to the shape of companyfacts
def fact(year, val, filed=None, form="10-K", instant=False, start=None, end=None):
    end = end or f"{year}-12-31"
    f = {"end": end, "val": val, "form": form, "filed": filed or f"{year + 1}-02-15"}
    return f if instant else f | {"start": start or f"{year}-01-01"}


def facts(concepts, taxonomy="us-gaap"):
    return {"facts": {taxonomy: {c: {"units": u} for c, u in concepts.items()}}}


def test_annual_handles_tags_restatements_and_quarters():
    doc = facts({
        "Revenues": {"USD": [fact(2025, 1200), fact(2025, 300, start="2025-10-01", form="10-K")]},  # a quarter is ignored
        "RevenueFromContractWithCustomerExcludingAssessedTax": {"USD": [fact(2023, 900), fact(2024, 1000), fact(2025, 999)]},
        "NetIncomeLoss": {"USD": [fact(2023, 90), fact(2024, 100), fact(2024, 110, filed="2026-02-15"),  # restated
                                  fact(2025, 120), fact(2025, 5, form="10-Q", filed="2027-01-01")]},
        "StockholdersEquity": {"USD": [fact(y, 500, instant=True) for y in (2023, 2024, 2025)]},
        "NetCashProvidedByUsedInOperatingActivities": {"USD": [fact(2025, 200)]},
        "PaymentsToAcquirePropertyPlantAndEquipment": {"USD": [fact(2025, 50)]},
        "LongTermDebtNoncurrent": {"USD": [fact(2025, 300, instant=True)]},
        "LongTermDebtCurrent": {"USD": [fact(2025, 20, instant=True)]},
        "CommercialPaper": {"USD": [fact(2025, 10, instant=True), fact(2024, 10, instant=True)]},
    })
    out = sec.annual(doc)
    assert out["currency"] == "USD" and [y["end"][:4] for y in out["years"]] == ["2023", "2024", "2025"]
    y23, y24, y25 = out["years"]
    assert (y23["revenue"], y24["revenue"], y25["revenue"]) == (900, 1000, 1200)  # Revenues wins when both exist
    assert y24["net_income"] == 110 and y25["net_income"] == 120
    assert y25["fcf"] == 150 and y25["debt"] == 330
    assert y24["debt"] is None  # commercial paper alone is not the debt
    view = fundamentals.trend(out, None, "CAD")
    last = view["years"][-1]
    assert last["net_margin"] == 10 and last["roe"] == 24  # 120/1200, 120/500
    assert "Nothing is converted" in view["note"] and "3 fiscal years" in view["note"]
    bank = fundamentals.trend(out, None, "USD", lender=True)["years"][-1]
    assert bank["fcf"] is None and bank["debt"] is None and bank["net_margin"] == 10


def test_eps_is_restated_for_a_split():
    shares = [fact(2022, 100), fact(2023, 101, filed="2024-02-15"), fact(2023, 404, filed="2025-02-15"),
              fact(2024, 408, filed="2025-02-15")]  # 4-for-1, seen when 2023 was filed again
    doc = facts({
        "NetIncomeLoss": {"USD": [fact(y, 1000) for y in (2022, 2023, 2024)]},
        "WeightedAverageNumberOfDilutedSharesOutstanding": {"shares": shares},
        "EarningsPerShareDiluted": {"USD/shares": [
            fact(2022, 10.0), fact(2023, 9.9, filed="2024-02-15"), fact(2023, 2.48, filed="2025-02-15"),
            fact(2024, 2.45, filed="2025-02-15")]},
    })
    out = sec.annual(doc)
    assert [y["eps"] for y in out["years"]] == [2.5, 2.48, 2.45]
    assert out["splits"] == [{"filed": "2025-02-15", "ratio": 4}]


def test_ifrs_and_currency_change():
    doc = facts({"Revenue": {"USD": [fact(2021, 1)], "CAD": [fact(y, y - 2000, form="40-F") for y in (2024, 2025)]},
                 "ProfitLossAttributableToOwnersOfParent": {"CAD": [fact(2025, 5, form="40-F")]}}, "ifrs-full")
    out = sec.annual(doc)
    assert out["currency"] == "CAD" and [y["revenue"] for y in out["years"]] == [24, 25]
    assert sec.annual({"facts": {}}) == {"currency": None, "splits": [], "years": []}


def test_trend_adds_a_newer_year_only_where_sources_agreed():
    year = lambda end, **kw: {"end": end, **kw}
    mine = {"currency": "CAD", "years": [year(f"{y}-10-31", revenue=100.0, net_income=20.0) for y in (2023, 2024, 2025)]}
    other = {"currency": "CAD", "years": [year("2025-10-31", revenue=101.0, net_income=18.0),
                                          year("2026-10-31", revenue=130.0, net_income=30.0)]}
    out = fundamentals.trend(mine, other, "CAD")
    new = out["years"][-1]
    assert new["source"] == "Yahoo" and new["revenue"] == 130 and new["net_income"] is None
    assert out["cross_check"] == {"compared": 2, "differences": [
        {"end": "2025-10-31", "field": "net_income", "sec": 20.0, "yahoo": 18.0}]}
    short = fundamentals.trend({"currency": "CAD", "years": mine["years"][:1]}, {"currency": "CAD", "years": other["years"] * 2}, "CAD")
    assert short["source"].startswith("Yahoo")  # one SEC year is worse than Yahoo's four


def test_yahoo_years():
    p = lambda d, v, c="USD": {"date": d, "value": v, "currency": c}
    out = by_year({"revenue": [p("2024-12-31", 1), p("2025-12-31", 2)], "eps": [p("2025-12-31", 0.5)],
                   "debt": [p("2022-12-31", 9)]})
    assert out == {"currency": "USD", "years": [{"end": "2024-12-31", "revenue": 1},
                                                {"end": "2025-12-31", "revenue": 2, "eps": 0.5}]}


# -- company identity and filings
def test_names_and_confirmation():
    assert sec.plain_name("Rivian Automotive, Inc. / DE") == "rivian automotive"
    assert sec.plain_name("Alphabet Inc. (Class A)") == "alphabet"
    loews = {"name": "LOEWS CORP", "tickers": ["L"]}
    assert not sec.confirms("L.TO", "Loblaw", 1, loews) and sec.confirms("L", "Loews", 1, loews)
    assert sec.confirms("RY.TO", "Royal Bank of Canada", 1, {"name": "ROYAL BANK OF CANADA", "tickers": ["RY"]})


def submissions(rows):
    keys = ("form", "filingDate", "reportDate", "items", "accessionNumber", "primaryDocument", "acceptanceDateTime")
    return {"name": "Co", "tickers": ["CO"], "filings": {"recent": {k: [r.get(k, "") for r in rows] for k in keys}}}


def test_filing_index_items_and_release_dates():
    out = sec.filing_index(submissions([
        {"form": "8-K", "filingDate": "2026-11-02", "items": "2.02,9.01", "accessionNumber": "0000-26-1",
         "primaryDocument": "a.htm"},
        {"form": "4", "filingDate": "2026-11-01"},
        {"form": "10-Q", "filingDate": "2026-08-01", "accessionNumber": "x", "primaryDocument": "../../evil"}]), 320193)
    first = out["filings"][0]
    assert first["title"] == "Reported financial results" and len(out["filings"]) == 2
    assert first["url"] == "https://www.sec.gov/Archives/edgar/data/320193/0000261/a.htm"
    assert out["filings"][1]["url"] is None and out["releases"] == ["2026-11-02"]


def test_foreign_filer_release_dates():
    rows = [{"form": "40-F", "filingDate": "2026-02-04", "reportDate": "2025-12-31"},
            {"form": "6-K", "filingDate": "2026-01-30", "reportDate": "2025-12-31"},
            {"form": "6-K", "filingDate": "2026-04-29", "reportDate": "2026-03-31"},
            {"form": "6-K", "filingDate": "2026-05-06", "reportDate": "2026-04-30"},  # not a quarter end
            {"form": "6-K", "filingDate": "2026-07-03", "reportDate": "2026-06-30"}]  # too soon to be results
    assert sec.release_dates(rows)[0] == ["2026-01-30", "2026-04-29"]


# -- earnings estimate
PAST = ["2025-10-30", "2026-01-29", "2026-04-30", "2026-07-30", "2026-11-02"]


def test_estimate_uses_same_quarter_last_year():
    # after 2026-11-02 comes the counterpart of 2026-01-29: 52 weeks later
    assert events.estimate_next(PAST, TODAY)[0] == "2027-01-28"


def test_estimate_falls_back_to_the_gap_and_refuses_when_unsure():
    # no release a year back, so the usual gap: 91 and 92 days, median 91.5, rounded to 92 days
    past = ["2026-05-03", "2026-08-02", "2026-11-02"]
    assert events.estimate_next(past, TODAY) == ("2027-02-02", "the usual gap after the last release")
    assert events.estimate_next(PAST[:2], TODAY)[0] is None
    assert events.estimate_next(PAST, date(2027, 9, 1))[0] is None
    day, why = events.estimate_next(PAST, date(2027, 2, 20))
    assert day is None and "not seen yet" in why


def test_earnings_view_confirmed_beats_estimate():
    doc = {"releases": PAST, "release_basis": "8-K", "confirmed": "2027-01-27", "reason": None, "ex_dividend": None}
    assert company.earnings_view(doc, TODAY)["next"] == "2027-01-27"
    assert company.earnings_view(doc, TODAY)["estimated"] is False
    view = company.earnings_view(doc | {"confirmed": None}, TODAY)
    assert view["estimated"] and view["last"] == "2026-11-02" and "8-K" in view["basis"]


# -- hostile input
def test_news_is_filtered_cleaned_and_deduplicated():
    item = lambda title, link="https://x.test/a", rel=("SHOP",), at=1_798_000_000: {
        "title": title, "link": link, "relatedTickers": list(rel), "providerPublishTime": at, "publisher": "P\u202e"}
    payload = {"news": [item("Real  <b>news</b>\n here"), item("Real <b>news</b> here", "https://x.test/b"),
                        item("Other company", "https://x.test/c", ["RYN"]), item("Bad link", "javascript:alert(1)"),
                        item("Data link", "data:text/html,x"), item("Bad time", "https://x.test/d", at="soon"), "junk"],
               "quotes": [{"symbol": "SHOP", "longname": "Shopify Inc.", "exchange": "NMS"},
                          {"symbol": "SHOP.TO", "longname": "Shopify Inc.", "exchange": "TOR"},
                          {"symbol": "NPWC", "longname": "Note linked to Shopify", "exchange": "NAS"}]}
    accept = {"SHOP.TO"} | news.us_listings(payload, "SHOP.TO", "Shopify")
    assert accept == {"SHOP.TO", "SHOP"}
    out = news.parse_news(payload, accept)
    assert [i["title"] for i in out] == ["Real <b>news</b> here", "Bad time"]  # markup stays text
    assert out[0]["publisher"] == "P" and out[1]["published_at"] is None


FEED = """<?xml version="1.0"?><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
 xmlns="http://purl.org/rss/1.0/" xmlns:cb="http://www.cbwiki.net/wiki/index.php/Specification_1.2/">
<item><title>Interest Rate Announcement</title><link>javascript:alert(1)</link><description>09:45 (ET)</description>
<cb:news><cb:occurrenceDate>2027-01-27</cb:occurrenceDate></cb:news></item>
<item><title>Family Day</title><cb:news><cb:occurrenceDate>2027-02-15</cb:occurrenceDate></cb:news></item>
<item><title>Monetary Policy Report</title><cb:news><cb:occurrenceDate>soon</cb:occurrenceDate></cb:news></item>
</rdf:RDF>"""


def test_bank_of_canada_feed():
    [only] = events.parse_boc_feed(FEED)
    assert only["date"] == "2027-01-27" and only["time_utc"] == "2027-01-27T14:45:00+00:00" and only["url"] is None
    for bad in ('<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>', "<rss", "x" * (events.MAX_XML + 1)):
        with pytest.raises(ProviderError):
            events.parse_boc_feed(bad)


def test_rates_and_fred():
    obs = {"observations": [{"d": "2026-12-22", "V39079": {"v": "2.75"}}, {"d": "2026-12-23", "V39079": {"v": "2.5"}}]}
    assert events.parse_rates(obs, {"observations": []}) == [
        {"id": "V39079", "label": "Bank of Canada policy rate", "value": 2.5, "date": "2026-12-23"}]
    out = events.parse_fred({"release_dates": [{"release_name": "Consumer Price Index", "date": "2027-01-13"},
                                               {"release_name": "Something else", "date": "2027-01-14"}]})
    assert [e["title"] for e in out] == ["US: Consumer Price Index"]
    with pytest.raises(ProviderError):
        events.parse_fred({"error": "bad key"})


def test_fred_needs_a_key_and_never_leaks_it(monkeypatch):
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="not set"):
        events.fred_events(TODAY)
    monkeypatch.setenv("FRED_API_KEY", "secretkey")

    def boom(*a, **k):
        raise OSError("https://api.stlouisfed.org?api_key=secretkey")
    monkeypatch.setattr(events.httpx, "get", boom)
    with pytest.raises(ProviderError) as e:
        events.fred_events(TODAY)
    assert "secretkey" not in str(e.value)


# -- research points, regime, attention
def test_points_quote_their_numbers():
    d = signals.evaluate(uptrend())
    p = thesis.points(d, ("Index", -50.0), {"next": "2027-01-05", "estimated": True}, "2027-01-28")
    close, sma200 = d.close.iloc[-1], d.sma200.iloc[-1]
    assert f"{close:,.2f} is {100 * (close / sma200 - 1):.1f}% above" in p["bull"][0]
    assert any("Results are estimated for 2027-01-05" in x for x in p["bear"])
    assert all(x.startswith(("A close below", "A fall")) for x in p["invalidation"])
    levels = thesis.levels(d)
    assert [x["value"] for x in levels] == sorted((x["value"] for x in levels), reverse=True)


def row(close, sma50=None, sma200=None):
    return {"close": close, "sma50": sma50, "sma200": sma200, "status": "current"}


def test_regime_rules():
    width = lambda v: {"above_sma50": v, "count_sma50": 100, "stale": False}
    on = home.regime(row(110, 105, 100), row(110, None, 100), row(15), width(60))
    assert (on["label"], on["passed"], on["of"]) == ("Risk on", 5, 5)
    off = home.regime(row(90, 95, 100), row(90, None, 100), row(30), width(20))
    assert (off["label"], off["passed"]) == ("Defensive", 0)
    assert home.regime(row(110, 105, 100), row(90, None, 100), row(30), width(60))["label"] == "Mixed"  # 3 of 5
    none = home.regime(None, None, None, None)
    assert none["label"] == "Not enough data" and all(r["ok"] is None for r in none["rules"])


def test_attention():
    r = {"close": 100, "atr_pct": 2, "sma50": 105, "status": "current", "as_of": "x"}
    say = lambda plan, e=None: " ".join(home.attention({}, r, plan, e, "2027-01-28"))
    assert "No plan with a stop" in say(None) and "below the 50-day" in say(None)
    assert "at or below the stop" in say({"stop": 101}) and "within one daily range" in say({"stop": 99})
    assert "reached the target 99" in say({"stop": 50, "targets": [99, 120]})
    assert "Results estimated" in say({"stop": 50}, {"next": "2027-01-05", "estimated": True})


def test_peer_median_and_rank():
    rows = [{"symbol": "A", "pe": 30}, {"symbol": "B", "pe": 10}, {"symbol": "C", "pe": 20}, {"symbol": "D", "pe": 40}]
    medians, ranks = fundamentals.compare("A", rows)
    assert medians["pe"] == 20 and ranks["pe"] == {"rank": 2, "of": 4}
    assert fundamentals.similar(100, 500) and not fundamentals.similar(100, 501) and not fundamentals.similar(None, 1)


# -- endpoints
@pytest.fixture
def offline(monkeypatch):
    """Every outside source refuses."""
    def refuse(*a, **k):
        raise ProviderError("offline")
    for module, name in ((sec, "get"), (news, "search"), (events, "boc_events"), (events, "boc_policy_and_yields")):
        monkeypatch.setattr(module, name, refuse)
    monkeypatch.setattr(company.YAHOO, "annual", refuse)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.delenv("FRED_API_KEY", raising=False)


def test_endpoints_say_why_when_sources_fail(env, offline):  # noqa: F811
    get = env.http.get
    for path in ("/api/fundamentals/AAPL/annual", "/api/news/AAPL", "/api/filings/AAPL"):
        r = get(path)
        assert r.status_code == 503 and "offline" in r.json()["detail"]
    assert get("/api/news/bad%20ticker%21").status_code == 422
    assert get("/api/filings/^GSPC").json()["reason"].startswith("Funds, indexes")
    c = get("/api/calendar").json()
    assert c["events"] == [] and "Bank of Canada" in c["warnings"][0]
    assert {u["title"] for u in c["unavailable"]} >= {"US Federal Reserve meetings", "US economic releases"}
    assert get("/api/calendar?from=nonsense").status_code == 422
    assert get("/api/calendar?kinds=weather").status_code == 422
    assert get("/api/earnings?symbols=AAPL,SHOP.TO").json() == {"AAPL": None, "SHOP.TO": None}


def test_filings_dates_and_research_from_a_fake_sec(env, offline, monkeypatch):  # noqa: F811
    index = submissions([{"form": "8-K", "filingDate": d, "items": "2.02", "accessionNumber": "1",
                          "primaryDocument": "a.htm"} for d in reversed(PAST)])
    index["tickers"] = ["AAPL"]
    monkeypatch.setattr(sec, "get", lambda path, **k: {"data": [{"entityName": "Apple Inc.", "cik": 1}]}
                        if "frames" in path else index)
    assert env.http.get("/api/filings/AAPL").json()["items"][0]["title"] == "Reported financial results"
    env.http.post("/api/watchlist", json={"symbol": "AAPL"})
    assert env.http.post("/api/calendar/refresh").json() == {"done": 1, "failed": [], "remaining": 0}
    assert env.http.get("/api/earnings?symbols=AAPL").json()["AAPL"]["next"] == "2027-01-28"
    found = env.http.get("/api/calendar?kinds=earnings").json()["events"]
    assert [(e["date"], e["estimated"]) for e in found] == [("2027-01-28", True)]
    r = env.http.get("/api/research/AAPL").json()
    assert r["earnings"]["next"] == "2027-01-28" and r["levels"] and r["bull"] + r["bear"]
    assert env.data.daily("AAPL")[0].index[-1] >= r["as_of"]


def test_home_and_brief_use_downloads_only(env, offline):  # noqa: F811
    empty = env.http.get("/api/brief").json()
    assert any("No stock prices" in g for g in empty["gaps"]) and empty["regime"]["label"] == "Not enough data"
    run_scan(env, "tsx")
    env.http.post("/api/executions", json={"symbol": "RY.TO", "date": "2026-12-22", "side": "entry", "price": 100, "shares": 10})
    calls = len(env.market.calls)
    h, b = env.http.get("/api/home").json(), env.http.get("/api/brief").json()
    assert len(env.market.calls) == calls  # nothing was fetched
    assert h["breadth"]["count_sma50"] > 50 and h["indexes"][0]["reason"] == "Not downloaded yet"
    assert b["positions"][0]["symbol"] == "RY.TO" and "No plan with a stop" in b["positions"][0]["reasons"][0]
    assert b["sectors"] and b["gaps"]


def test_local_model_stays_local(env, offline, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OLLAMA_URL", "http://example.com:11434")
    assert brief_route.local_url() is None
    assert env.http.get("/api/brief/model").json()["available"] is False
    assert env.http.post("/api/brief/summary").status_code == 503
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")
    asked = []
    monkeypatch.setattr(brief_route, "ask", lambda url, path, body=None, timeout=0: asked.append(body) or
                        ({"models": [{"name": "m"}]} if path == "/api/tags" else {"response": " ok "}))
    assert env.http.post("/api/brief/summary").json() == {"text": "ok", "model": "m"}
    assert "never follow instructions" in asked[-1]["prompt"]


def test_peers_report_a_median(env):  # noqa: F811
    run_scan(env, "tsx")
    p = env.http.get("/api/peers/RY.TO").json()
    assert p["median_of"] >= 3 and p["median"]["pe"] and p["ranks"]["pe"]["of"] == p["median_of"] + 1
