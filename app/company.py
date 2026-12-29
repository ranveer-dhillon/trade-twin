"""What is known about one company from outside sources: its SEC identity, filings, multi-year
figures, headlines and results dates. Everything is cached; see DataService.reference."""
import json
import os
from datetime import date, datetime, timedelta, timezone

from . import fundamentals, positions
from .listings import UNIVERSE, market_of
from .providers import events, news as yahoo_news, sec
from .providers.base import NotFound, ProviderError
from .providers.yahoo_fundamentals import YahooStatements

YAHOO = YahooStatements()
SEDAR = "https://www.sedarplus.ca/"


def peek(db, key):
    """A cached document as {value, source, fetched_at}, or None. Never fetches."""
    with db.connect() as con:
        row = con.execute("SELECT value, source, fetched_at FROM kv_cache WHERE key=?", (key,)).fetchone()
    return row and {"value": json.loads(row["value"]), "source": row["source"], "fetched_at": row["fetched_at"]}


def meta_of(data, symbol):
    with data.db.connect() as con:
        row = con.execute("SELECT name, kind, currency FROM series_meta WHERE symbol=?", (symbol,)).fetchone()
    return dict(row) if row else {"name": None, "kind": None, "currency": None}


def name_of(data, symbol):
    return UNIVERSE.get(symbol, {}).get("name") or meta_of(data, symbol)["name"]


def is_fund_or_index(data, symbol):
    return symbol.startswith("^") or "=" in symbol or meta_of(data, symbol)["kind"] in ("ETF", "INDEX", "MUTUALFUND")


# -- SEC ----------------------------------------------------------------------
def filing_index(data, cik):
    return data.reference(f"sec_index:{cik}", "sec_filings",
                          lambda: sec.filing_index(sec.get(f"/submissions/CIK{cik:010d}.json"), cik), timedelta(hours=12))


def _candidates(data, symbol, names):
    """Possible CIK numbers, best source first. Each is confirmed before use."""
    plains = list(dict.fromkeys(filter(None, map(sec.plain_name, names))))
    if os.environ.get("SEC_USER_AGENT"):
        listed = data.reference("sec_cik_list", "sec_edgar", sec.ticker_file, timedelta(days=7))["value"]
        for ticker, title, cik in listed:
            if ("." not in symbol and ticker == symbol) or sec.plain_name(title) in plains:
                yield cik
    if symbol in sec.CROSS_LISTED:
        yield sec.CROSS_LISTED[symbol]
    if plains:
        known = data.reference("sec_names", "sec_filings", lambda: sec.names_from_frames(data.now().date()),
                               timedelta(days=30))["value"]
        for plain in plains:
            if plain in known:
                yield known[plain]
        if "." not in symbol:  # "Altria" is "Altria Group" there; the ticker check keeps this safe
            yield from [cik for n, cik in known.items() if any(n.startswith(p + " ") for p in plains)][:6]


def sec_identity(data, symbol):
    """{cik} for a company that files with the SEC, else {cik: None, reason}."""
    if is_fund_or_index(data, symbol):
        return {"cik": None, "reason": "Funds, indexes and futures do not file company reports."}
    names = [n for n in (meta_of(data, symbol)["name"], UNIVERSE.get(symbol, {}).get("name")) if n]

    def find():
        tried = set()
        for cik in _candidates(data, symbol, names):
            if cik in tried:
                continue
            tried.add(cik)
            try:
                index = filing_index(data, cik)["value"]
            except NotFound:
                continue
            if any(sec.confirms(symbol, n, cik, index) for n in names or [None]):
                return {"cik": cik, "reason": None}
        hint = "" if os.environ.get("SEC_USER_AGENT") else \
            " Setting SEC_USER_AGENT in .env lets the app use SEC's own ticker list."
        if market_of(symbol) == "TSX":
            return {"cik": None, "reason": "No SEC filer was found for this company. Companies listed only in Canada "
                                           "file on SEDAR+." + hint}
        return {"cik": None, "reason": "The company could not be matched to an SEC filer." + hint}

    mode = "identified" if os.environ.get("SEC_USER_AGENT") else "anonymous"
    return data.reference(f"cik:{mode}:{symbol}", "sec_filings", find, timedelta(days=14))["value"]


def filings(data, symbol):
    identity = sec_identity(data, symbol)
    sedar = SEDAR if market_of(symbol) == "TSX" else None
    empty = {"items": [], "source": "SEC EDGAR", "fetched_at": None, "stale": False, "sedar_url": sedar}
    if not identity["cik"]:
        reason = identity["reason"]
        if sedar:
            reason += " SEDAR+ has no free data feed, so search it on the website."
        return empty | {"reason": reason}
    doc = filing_index(data, identity["cik"])
    items = [{k: f[k] for k in ("title", "form", "url", "published_at", "items")} for f in doc["value"]["filings"]]
    note = "Canadian filings that are not sent to the SEC are on SEDAR+." if sedar else None
    return empty | {"items": items[:25], "fetched_at": doc["fetched_at"], "stale": doc["stale"],
                    "warning": doc["warning"], "reason": note}


def annual(data, symbol):
    """Five fiscal years where the SEC has them, else what Yahoo keeps."""
    known = UNIVERSE.get(symbol, {})
    lender = any(w in known.get("industry", "") for w in fundamentals.LENDERS)
    base = {"symbol": symbol, "currency": None, "source": None, "fetched_at": None, "stale": False, "years": [],
            "note": None, "cross_check": {"compared": 0, "differences": []}}
    if is_fund_or_index(data, symbol):
        return base | {"note": "Funds and indexes have no financial statements."}
    docs, warnings, failures = {}, [], []
    try:
        docs["yahoo"] = data.reference(f"annual_yahoo:{symbol}", "yahoo_fundamentals",
                                       lambda: data.yahoo(lambda: YAHOO.annual(symbol)), timedelta(days=7))
    except NotFound:
        pass
    except ProviderError as e:
        failures.append(e)
        warnings.append(f"Yahoo figures unavailable. {e}")
    try:
        identity = sec_identity(data, symbol)
        if identity["cik"]:
            cik = identity["cik"]
            docs["sec"] = data.reference(
                f"sec_annual:{cik}", "sec_filings",
                lambda: sec.annual(sec.get(f"/api/xbrl/companyfacts/CIK{cik:010d}.json")), timedelta(days=7))
        else:
            warnings.append(identity["reason"])
    except NotFound:
        warnings.append("The SEC has no XBRL figures for this company.")
    except ProviderError as e:
        failures.append(e)
        warnings.append(f"SEC figures unavailable. {e}")
    if not docs and failures:
        raise failures[0]
    listing = meta_of(data, symbol)["currency"]
    out = fundamentals.trend(docs.get("sec", {}).get("value"), docs.get("yahoo", {}).get("value"), listing, lender)
    used = [d for k, d in docs.items() if (k == "sec") == (out["source"] or "").startswith("SEC")]
    if out["source"] and not out["source"].startswith("SEC") and warnings:
        out["note"] = " ".join(filter(None, [out["note"], *warnings]))
    elif not out["years"]:
        out["note"] = " ".join(warnings) or "No annual figures are published for this ticker."
    return base | out | {"fetched_at": used[0]["fetched_at"] if used else None,
                         "stale": any(d["stale"] for d in docs.values())}


# -- headlines ------------------------------------------------------------------
def news(data, symbol):
    name = name_of(data, symbol)
    # Yahoo returns nothing for TSX tickers by symbol, so ask by company name.
    query = name if market_of(symbol) == "TSX" and name else symbol

    def load():
        payload = data.yahoo(lambda: yahoo_news.search(query))
        accept = {symbol} | yahoo_news.us_listings(payload, symbol, name)
        if symbol in sec.CROSS_LISTED:
            index = peek(data.db, f"sec_index:{sec.CROSS_LISTED[symbol]}")
            accept |= set(index["value"]["tickers"][:1]) if index else set()
        return yahoo_news.parse_news(payload, accept)

    doc = data.reference(f"news:{symbol}", "yahoo_news", load, timedelta(minutes=30))
    return {"items": doc["value"], "source": "Yahoo Finance (unofficial)", "fetched_at": doc["fetched_at"],
            "stale": doc["stale"], "warning": doc["warning"]}


# -- results and dividend dates -------------------------------------------------
def _day(timestamp):
    try:
        return datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat() if timestamp else None
    except (OverflowError, OSError, ValueError):
        return None


def refresh_earnings(data, symbol):
    """Stores what is known about a company's results dates, for the cache-only /api/earnings."""
    doc = {"releases": [], "release_basis": None, "confirmed": None, "ex_dividend": None, "reason": None}
    if is_fund_or_index(data, symbol):
        doc["reason"] = "Funds and indexes do not report results."
    else:
        identity = sec_identity(data, symbol)
        if identity["cik"]:
            index = filing_index(data, identity["cik"])["value"]
            doc |= {"releases": index["releases"], "release_basis": index["release_basis"]}
        else:
            doc["reason"] = "No past release dates: " + identity["reason"]
        try:
            est = data.estimates(symbol)["value"]
        except ProviderError:
            est = {}
        start = _day(est.get("earnings_at"))
        # One announced day; a range or an "estimate" flag means the company has not confirmed it.
        if start and est.get("earnings_estimated") is False and _day(est.get("earnings_end")) in (None, start):
            doc["confirmed"] = start
        doc["ex_dividend"] = _day(est.get("ex_dividend_at"))
    at = data.now().isoformat(timespec="seconds")
    with data.db.connect() as con:
        con.execute("INSERT OR REPLACE INTO kv_cache VALUES (?,?,?,?)",
                    (f"earnings:{symbol}", json.dumps(doc), "sec_filings", at))


def earnings_view(doc, today: date):
    """{next, estimated, last, basis, source} from a stored document."""
    past = [d for d in doc["releases"] if d <= today.isoformat()]
    out = {"next": None, "estimated": True, "last": max(past, default=None), "basis": None, "source": None}
    if doc["confirmed"] and doc["confirmed"] >= today.isoformat():
        return out | {"next": doc["confirmed"], "estimated": False, "basis": "announced date", "source": "Yahoo"}
    if not doc["releases"]:
        return out | {"basis": doc["reason"] or "No past release dates are known"}
    day, how = events.estimate_next(doc["releases"], today)
    if day:
        how = f"{how}, from {doc['release_basis']}"
    return out | {"next": day, "basis": how, "source": "SEC EDGAR"}


def earnings(db, symbols, today):
    """{symbol: view or None} from what has been stored; never fetches."""
    with db.connect() as con:
        docs = {r["key"][9:]: json.loads(r["value"]) for r in
                con.execute("SELECT key, value FROM kv_cache WHERE key LIKE 'earnings:%'")}
    return {s: earnings_view(docs[s], today) if s in docs else None for s in symbols}


def followed(db):
    """(held, planned, watched) tickers, in the order they matter."""
    with db.connect() as con:
        executions = [dict(r) for r in con.execute("SELECT * FROM executions")]
        planned = [r[0] for r in con.execute(
            "SELECT DISTINCT symbol FROM trade_plans WHERE status IN ('planned','open') ORDER BY symbol")]
        watched = [r[0] for r in con.execute("SELECT DISTINCT symbol FROM watchlist_items ORDER BY symbol")]
    held = [p["symbol"] for p in positions.build(executions)["positions"]]
    return held, planned, watched


def followed_symbols(db):
    return list(dict.fromkeys(s for group in followed(db) for s in group))


# -- calendar -------------------------------------------------------------------
KINDS = ("earnings", "dividend", "central_bank", "economic")
FED_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
# Event types with no source this app can read. Dates are never typed in by hand.
UNAVAILABLE = [
    {"kind": "central_bank", "title": "US Federal Reserve meetings", "url": FED_URL,
     "reason": "The Federal Reserve publishes its schedule as a web page only, which this app does not read."},
    {"kind": "economic", "title": "Canadian economic releases",
     "url": "https://www150.statcan.gc.ca/n1/dai-quo/index-eng.htm",
     "reason": "Statistics Canada has no release-date feed this app can read."},
]
FRED_UNAVAILABLE = {"kind": "economic", "title": "US economic releases", "url": "https://www.bls.gov/schedule/"}


def market_events(data):
    """Bank of Canada and FRED events, refreshed through the cache: (events, unavailable, warnings, stale)."""
    found, missing, warnings, stale = [], list(UNAVAILABLE), [], False
    sources = [("boc_events", "bank_of_canada_feed", events.boc_events, "Bank of Canada schedule")]
    if os.environ.get("FRED_API_KEY"):
        sources.append(("fred_events", "fred", lambda: events.fred_events(data.now().date()), "US economic releases"))
    else:
        missing.append(FRED_UNAVAILABLE | {"reason": "US release dates come from FRED, which needs a free key. "
                                                     "Set FRED_API_KEY in .env and restart."})
    for key, source, loader, label in sources:
        try:
            doc = data.reference(key, source, loader, timedelta(hours=6))
        except ProviderError as e:
            warnings.append(f"{label} unavailable: {e}")
            continue
        stale |= doc["stale"]
        if doc["warning"]:
            warnings.append(f"{label}: {doc['warning']}")
        found += [e | {"fetched_at": doc["fetched_at"]} for e in doc["value"]]
    return found, missing, warnings, stale


def cached_market_events(db):
    out = []
    for key in ("boc_events", "fred_events"):
        doc = peek(db, key)
        out += [e | {"fetched_at": doc["fetched_at"]} for e in doc["value"]] if doc else []
    return out


def ticker_events(data, symbols):
    """Results and ex-dividend dates from stored documents only."""
    today, out = data.now().date(), []
    for symbol in symbols:
        dividends = {}
        history = peek(data.db, f"history:{symbol}")
        for day, amount in (history and history["value"].get("dividends")) or []:
            dividends[day] = (f"{symbol} ex-dividend {amount:g} per share", "Yahoo", history["fetched_at"])
        doc = peek(data.db, f"earnings:{symbol}")
        if doc:
            view = earnings_view(doc["value"], today)
            ex = doc["value"]["ex_dividend"]
            if ex and ex not in dividends:
                dividends[ex] = (f"{symbol} ex-dividend", "Yahoo", doc["fetched_at"])
            event = {"kind": "earnings", "symbol": symbol, "time_utc": None, "url": None, "source": "SEC EDGAR",
                     "fetched_at": doc["fetched_at"]}
            if view["next"]:
                out.append(event | {"date": view["next"], "estimated": view["estimated"], "source": view["source"],
                                    "title": f"{symbol} results", "basis": view["basis"]})
            if view["last"]:
                out.append(event | {"date": view["last"], "estimated": False, "title": f"{symbol} reported results",
                                    "basis": doc["value"]["release_basis"]})
        out += [{"kind": "dividend", "symbol": symbol, "date": day, "time_utc": None, "title": title, "url": None,
                 "estimated": False, "source": source, "fetched_at": at}
                for day, (title, source, at) in dividends.items()]
    return out


def in_range(found, start, end, kinds=KINDS):
    return sorted((e for e in found if start <= e["date"] <= end and e["kind"] in kinds),
                  key=lambda e: (e["date"], e["time_utc"] or "", e["symbol"] or ""))
