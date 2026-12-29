"""Ticker and company search: what you hold and watch, the built-in lists and downloaded tickers first,
then Yahoo (which covers TSX) and, when configured, SEC's US directory."""
import os
import re
from datetime import timedelta

import httpx
from fastapi import APIRouter

from ..listings import UNIVERSE
from ..providers import reference
from ..providers.base import ProviderError, RateLimited, Transient
from ..providers.news import text
from ..symbols import normalize

URL = "https://query1.finance.yahoo.com/v1/finance/search"
# Yahoo exchange codes whose symbols this app's format covers: US, TSX, TSX Venture.
EXCHANGES = ("NMS", "NGM", "NCM", "NYQ", "ASE", "PCX", "BTS", "TOR", "VAN")
INDEX_EXCHANGES = ("SNP", "DJI", "NIM", "TOR", "CBOE", "WCB")
LIMIT = 10

SOURCES = [("yahoo_search", "Company name search",
            "Unofficial Yahoo endpoint, no login. Asked only when your own lists have no exact match, and cached a day.")]


def yahoo_quotes(q):
    """[[symbol, name, exchange name]] for the listings the app can show."""
    try:
        r = httpx.get(URL, params={"q": q, "quotesCount": 12, "newsCount": 0},
                      headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
        if r.status_code == 429:
            raise RateLimited("Yahoo rate limit")
        if r.status_code >= 500:
            raise Transient(f"Yahoo answered {r.status_code}")
        r.raise_for_status()
        quotes = r.json()["quotes"]
    except ProviderError:
        raise
    except Exception as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from e
    return parse_quotes(quotes)


def parse_quotes(quotes):
    out = []
    for item in quotes:
        if not isinstance(item, dict):
            continue
        kind, exchange, symbol = item.get("quoteType"), item.get("exchange"), item.get("symbol")
        allowed = INDEX_EXCHANGES if kind == "INDEX" else EXCHANGES if kind in ("EQUITY", "ETF") else ()
        if exchange not in allowed or not isinstance(symbol, str):
            continue
        try:
            symbol = normalize(symbol)
        except ValueError:
            continue
        out.append([symbol, text(item.get("longname") or item.get("shortname"), 120) or symbol,
                    text(item.get("exchDisp"), 30)])
    return out


def match(q, symbol, name):
    """How well a ticker answers the query q (upper case): 0 is the ticker itself, None is no match."""
    base, name = symbol.split(".")[0], name.upper()
    if q in (symbol, base):
        return 0
    if symbol.startswith(q):
        return 1
    if name.startswith(q):
        return 2
    if re.search(r"(?<![A-Z0-9])" + re.escape(q), name):
        return 3
    return 4 if len(q) > 2 and q in name else None


def rank(q, candidates, held, watched):
    """candidates: {symbol: name}. An exact ticker first, then held, then watched, then the rest."""
    found = []
    for symbol, name in candidates.items():
        tier = match(q, symbol, name or "")
        if tier is not None:
            owner = 0 if symbol in held else 1 if symbol in watched else 2
            found.append((tier != 0, owner, tier, len(symbol), symbol, name, "held" if owner == 0 else
                          "watchlist" if owner == 1 else None))
    return [{"symbol": s, "name": n, "group": g} for *_, s, n, g in sorted(found, key=lambda f: f[:5])[:LIMIT]]


def router(ctx):
    api = APIRouter()

    def local():
        with ctx.db.connect() as con:
            names = {r["symbol"]: r["name"] for r in con.execute("SELECT symbol, name FROM series_meta")}
            watched = {r[0] for r in con.execute("SELECT DISTINCT symbol FROM watchlist_items")}
            held = {r[0] for r in con.execute(
                "SELECT symbol FROM executions GROUP BY symbol"
                " HAVING SUM(CASE side WHEN 'entry' THEN shares ELSE -shares END) > 0.000001")}
        candidates = {s: u["name"] for s, u in UNIVERSE.items()}
        for symbol in watched | held | names.keys():
            candidates[symbol] = names.get(symbol) or candidates.get(symbol) or ""
        return candidates, held, watched

    @api.get("/api/search")
    def search(q: str, remote: bool = True):
        q = q.strip().upper()[:40]
        out = {"results": [], "source": "your lists", "fetched_at": None, "stale": False}
        if not q:
            return out
        candidates, held, watched = local()
        out["results"] = rank(q, candidates, held, watched)
        # "SHOP" is SHOP.TO locally but also a US listing: only the full ticker settles it.
        if not remote or len(q) < 2 or q in candidates:
            return out
        more = {}
        try:
            key = f"search:{q}"
            doc = ctx.data.reference(key, "yahoo_search",
                                     lambda: ctx.data.yahoo(lambda: yahoo_quotes(q)), timedelta(days=1))
            more = {s: n for s, n, _ in doc["value"]}
            out.update(source="your lists and Yahoo", fetched_at=doc["fetched_at"], stale=doc["stale"])
            with ctx.db.connect() as con:  # old queries are not worth keeping
                con.execute("DELETE FROM kv_cache WHERE key LIKE 'search:%' AND fetched_at < ?",
                            ((ctx.now() - timedelta(days=7)).isoformat(timespec="seconds"),))
        except ProviderError as e:
            out["yahoo_error"] = str(e)
        if os.environ.get("SEC_USER_AGENT"):
            try:
                doc = ctx.data.reference("sec_tickers", "sec_edgar", reference.sec_tickers, timedelta(days=7))
                hits = rank(q, {t: n for t, n in doc["value"]}, held, watched)
                more = {r["symbol"]: r["name"] for r in hits} | more
            except ProviderError as e:
                out["sec_error"] = str(e)
        # One ranking over everything. Yahoo matches former names and nicknames too, so its hits that
        # do not contain the text still follow, unfiltered.
        ranked = rank(q, more | candidates, held, watched)
        have = {r["symbol"] for r in ranked}
        ranked += [{"symbol": s, "name": n, "group": None} for s, n in more.items() if s not in have]
        out["results"] = ranked[:LIMIT]
        return out

    return api
