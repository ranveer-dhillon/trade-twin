"""Where data comes from, whether each source is answering, and the state of each ticker."""
import importlib
import os
import pkgutil
import re
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ..jobs import Job
from ..web import symbol_or_422

# Shown in the app so nothing missing looks like a bug, and nothing is faked.
SOURCES = [
    ("yfinance", "Daily prices (primary)", "Unofficial Yahoo client. Free, no key, no published limit, can break without notice."),
    ("yahoo_chart", "Daily prices (fallback)", "Direct Yahoo endpoint. Helps if the library breaks, not if Yahoo blocks you."),
    ("yahoo_fundamentals", "Financial statements", "Unofficial Yahoo endpoint, no login. Ratios are calculated by this app. Refreshed weekly."),
    ("yahoo_estimates", "Forward P/E, PEG, estimate revisions, short interest", "Unofficial, and needs a Yahoo session token that is often refused. Shown as N/A when it is."),
    ("bank_of_canada", "Exchange rates", "Official Valet API. Free, no key."),
    ("sec_edgar", "US ticker search", "Official. Free, max 10 requests/s. Needs SEC_USER_AGENT in .env. No TSX-only companies."),
]


NAMES = {"yfinance": "Yahoo Finance, yfinance library", "yahoo_chart": "Yahoo Finance chart data",
         "yahoo_fundamentals": "Yahoo Finance statements", "yahoo_estimates": "Yahoo Finance analyst data",
         "yahoo_news": "Yahoo Finance headlines", "yahoo_search": "Yahoo Finance name search",
         "yahoo_splits": "Yahoo Finance stock splits", "bank_of_canada": "Bank of Canada exchange rates",
         "bank_of_canada_feed": "Bank of Canada announcements", "sec_edgar": "SEC EDGAR ticker list",
         "sec_filings": "SEC EDGAR filings", "fred": "FRED (US economic data)", "ollama": "Ollama (local model)"}
# First match wins: what a technical message means in plain words.
PROBLEMS = [(r"\b429\b|rate.?limit|too many requests", "The source asked us to slow down."),
            (r"\b40[13]\b|forbidden|unauthorized|refused", "The source refused the request."),
            (r"tim(ed )?out", "The source did not answer in time."),
            (r"connect|resolve|network|proxy|unreachable|certificate", "Could not connect to the source."),
            (r"\b404\b|not found", "The source has nothing for this request."),
            (r"\b5\d\d\b", "The source had a server error.")]
# Error class names and addresses mark a message as written for programmers.
TECHNICAL = re.compile(r"https?://|\b\w*(Error|Exception)\b|^[A-Z][a-z]+[A-Z]\w*:|[{}<>]|Traceback")


def error_parts(message):
    """{last_error_text: a short plain sentence, last_error: the technical text without documentation links}."""
    if not message:
        return {"last_error_text": None, "last_error": message}
    detail = re.sub(r"\s*For more information check:\s*\S+", "", message).strip()
    if len(detail) <= 140 and not TECHNICAL.search(detail):
        plain = detail
    else:
        plain = next((text for pattern, text in PROBLEMS if re.search(pattern, detail, re.I)), "The request failed.")
    return {"last_error_text": plain, "last_error": detail}


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbols: list[str] = Field(min_length=1, max_length=50)


def jobs(ctx):
    return [Job("refresh_prices", every=300, run=ctx.research.scan.refresh_due, delay=15)]


def all_sources():
    """SOURCES of every route module, first mention of an id wins."""
    found = {}
    package = __name__.rpartition(".")[0]
    for m in sorted(pkgutil.iter_modules([os.path.dirname(__file__)]), key=lambda m: m.name):
        for entry in getattr(importlib.import_module(f"{package}.{m.name}"), "SOURCES", []):
            found.setdefault(entry[0], entry)
    return list(found.values())


def router(ctx):
    api = APIRouter()

    def source_log():
        with ctx.db.connect() as con:
            return {r["source"]: dict(r) for r in con.execute("SELECT * FROM source_log")}

    def outcome(row):
        return {"last_ok": row.get("last_ok"), "last_error_at": row.get("last_error_at"),
                **error_parts(row.get("last_error"))}

    @api.get("/api/sources")
    def sources():
        log = source_log()
        return {"sources": [{"id": i, "name": NAMES.get(i, i.replace("_", " ")), "use": u, "note": n, **outcome(log.get(i, {}))} for i, u, n in all_sources()]}

    @api.get("/api/health/data")
    def health(status: Literal["current", "delayed", "stale", "failing", "inactive"] | None = None,
               limit: int = Query(50, ge=1, le=500), before: str | None = None):
        overview = ctx.data.overview()
        with ctx.db.connect() as con:
            tried = {r["symbol"]: dict(r) for r in con.execute("SELECT * FROM ticker_health")}
        items = []
        for symbol in sorted(overview.keys() | tried.keys()):
            o, h = overview.get(symbol, {}), tried.get(symbol, {})
            items.append({"symbol": symbol, "status": o.get("status"), "inactive": o.get("inactive", False),
                          "last_bar": o.get("last_bar"), "fetched_at": o.get("fetched_at"),
                          "failure_count": h.get("failure_count", 0),
                          "last_success_at": h.get("last_success_at"), "last_error_at": h.get("last_error_at"),
                          **error_parts(h.get("last_error"))})
        matches = {"failing": lambda i: i["failure_count"] > 0, "inactive": lambda i: i["inactive"]}
        size = sum(os.path.getsize(p) for p in (ctx.db.path, ctx.db.path + "-wal") if os.path.exists(p))
        summary = {"tickers": len(overview), "db_bytes": size, "bars": sum(o["bars"] for o in overview.values()),
                   **{s: sum(i["status"] == s for i in items) for s in ("current", "delayed", "stale")},
                   **{k: sum(map(test, items)) for k, test in matches.items()}}
        if status:
            test = matches.get(status, lambda i: i["status"] == status)
            items = [i for i in items if test(i)]
        if before:  # cursor: the last ticker of the previous page
            items = [i for i in items if i["symbol"] > before]
        page = items[:limit]
        return {"summary": summary,
                "jobs": [{"name": k[4:], **outcome(v)} for k, v in sorted(source_log().items()) if k.startswith("job:")],
                "items": page, "next": page[-1]["symbol"] if len(items) > limit else None}

    @api.post("/api/health/refresh", status_code=202)
    def refresh(q: RefreshRequest):
        return {"queued": ctx.research.scan.request([symbol_or_422(s) for s in q.symbols])}

    return api
