"""Results dates, dividends and central bank and economic events."""
from datetime import date, datetime, timedelta

from fastapi import APIRouter, HTTPException, Query

from .. import company
from ..jobs import Job
from ..providers.base import ProviderError, RateLimited
from ..web import symbol_or_422

SOURCES = [
    ("bank_of_canada_feed", "Bank of Canada announcement dates", "Official RSS feed. Free, no key."),
    ("fred", "US economic release dates", "Official FRED API. Needs a free FRED_API_KEY; off without it."),
]
RECHECK = timedelta(hours=20)
WARM_PER_RUN = 40
NEWS_PER_RUN = 10


def due(ctx, symbols):
    """Those whose results dates have not been looked up recently."""
    out = []
    for symbol in symbols:
        doc = company.peek(ctx.db, f"earnings:{symbol}")
        if not doc or ctx.now() - datetime.fromisoformat(doc["fetched_at"]) >= RECHECK:
            out.append(symbol)
    return out


def look_up(ctx, symbols):
    """Refreshes each ticker; returns (done, [{symbol, error}]). Stops if a source says to slow down."""
    done, failed = 0, []
    for symbol in symbols:
        try:
            company.refresh_earnings(ctx.data, symbol)
            done += 1
        except RateLimited as e:
            failed.append({"symbol": symbol, "error": str(e)})
            break
        except ProviderError as e:
            failed.append({"symbol": symbol, "error": str(e)})
    return done, failed


def warm(ctx):
    company.market_events(ctx.data)
    symbols = company.followed_symbols(ctx.db)  # held first, then planned, then watched
    look_up(ctx, due(ctx, symbols)[:WARM_PER_RUN])
    for symbol in ["^GSPC", "^GSPTSE", *symbols[:NEWS_PER_RUN]]:
        try:
            company.news(ctx.data, symbol)
        except ProviderError:
            pass  # recorded in source_log


def jobs(ctx):
    return [Job("research_warm", every=600, run=lambda: warm(ctx), delay=15)]


def _day(text, fallback):
    if not text:
        return fallback.isoformat()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise HTTPException(422, "Dates must be YYYY-MM-DD")


def router(ctx):
    api = APIRouter()

    def symbols_of(text):
        return list(dict.fromkeys(symbol_or_422(s) for s in text.split(",") if s.strip()))[:500]

    @api.get("/api/calendar")
    def calendar(start: str | None = Query(None, alias="from"), end: str | None = Query(None, alias="to"),
                 kinds: str | None = None, symbols: str | None = None):
        today = ctx.now().date()
        first, last = _day(start, today - timedelta(days=7)), _day(end, today + timedelta(days=90))
        wanted = tuple(k for k in kinds.split(",") if k) if kinds else company.KINDS
        if set(wanted) - set(company.KINDS):
            raise HTTPException(422, f"Event types are {', '.join(company.KINDS)}")
        tickers = symbols_of(symbols) if symbols else company.followed_symbols(ctx.db)
        found, unavailable, warnings, stale = company.market_events(ctx.data)
        found += company.ticker_events(ctx.data, tickers)
        known = company.earnings(ctx.db, tickers, today)
        return {"from": first, "to": last, "events": company.in_range(found, first, last, wanted),
                "stale": stale, "warnings": warnings, "unavailable": unavailable, "symbols": tickers,
                "no_earnings_date": [{"symbol": s, "reason": e["basis"] if e else "Not looked up yet"}
                                     for s, e in known.items() if not e or not e["next"]]}

    @api.post("/api/calendar/refresh")
    def refresh():
        """Looks up results dates for your tickers now, a few at a time."""
        pending = due(ctx, company.followed_symbols(ctx.db))
        done, failed = look_up(ctx, pending[:15])
        return {"done": done, "failed": failed, "remaining": len(pending) - done}

    @api.get("/api/earnings")
    def earnings(symbols: str):
        """Cached only: never waits for a source."""
        return company.earnings(ctx.db, symbols_of(symbols), ctx.now().date())

    return api
