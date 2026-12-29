"""Where data comes from, whether each source is answering, and the state of each ticker."""
import importlib
import os
import pkgutil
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
        return {k: row.get(k) for k in ("last_ok", "last_error_at", "last_error")}

    @api.get("/api/sources")
    def sources():
        log = source_log()
        return {"sources": [{"id": i, "use": u, "note": n, **outcome(log.get(i, {}))} for i, u, n in all_sources()]}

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
                          **{k: h.get(k) for k in ("last_success_at", "last_error_at", "last_error")}})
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
