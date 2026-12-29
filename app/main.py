from datetime import date, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import config, indicators, research as research_mod, settings as settings_mod
from .data import FX_MAX_AGE_DAYS, DataService
from .db import DB
from .providers import reference
from .providers.base import NotFound, ProviderError
from .providers.yahoo_chart import YahooChartProvider
from .providers.yahoo_fundamentals import YahooStatements, estimates as yahoo_estimates
from .providers.yfinance_provider import YFinanceProvider
from .symbols import normalize, tradingview_url

STATIC = Path(__file__).parent / "static"

# Shown in the app so nothing missing looks like a bug, and nothing is faked.
SOURCES = [
    ("yfinance", "Daily prices (primary)", "Unofficial Yahoo client. Free, no key, no published limit, can break without notice."),
    ("yahoo_chart", "Daily prices (fallback)", "Direct Yahoo endpoint. Helps if the library breaks, not if Yahoo blocks you."),
    ("yahoo_fundamentals", "Financial statements", "Unofficial Yahoo endpoint, no login. Ratios are calculated by this app. Refreshed weekly."),
    ("yahoo_estimates", "Forward P/E, PEG, estimate revisions, short interest", "Unofficial, and needs a Yahoo session token that is often refused. Shown as N/A when it is."),
    ("bank_of_canada", "Exchange rates", "Official Valet API. Free, no key."),
    ("sec_edgar", "US ticker search", "Official. Free, max 10 requests/s. Needs SEC_USER_AGENT in .env. No TSX-only companies."),
]
PLANNED = [
    ("Alerts, risk, trade journal", "Milestone 3"),
    ("News, calendar, market overview (FRED, RSS, GDELT)", "Milestone 4"),
    ("Backtester", "Milestone 5"),
    ("AI summaries (Ollama) and morning brief", "Milestone 6"),
]


class WatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str
    note: str = Field("", max_length=200)


ListName = Literal["sp500", "tsx", "watchlist"]


class ScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lists: list[ListName] = Field(min_length=1)


class Range(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    min: float | None = None
    max: float | None = None


class Screen(ScanRequest):
    sectors: list[str] = []
    setups: list[Literal["pullback", "breakout"]] = []
    uptrend: bool = False
    ranges: dict[Literal[tuple(f[0] for f in research_mod.FIELDS)], Range] = {}


class Execution(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    symbol: str
    date: date
    side: Literal["entry", "exit"]
    price: float = Field(gt=0)
    shares: float = Field(gt=0)
    note: str = Field("", max_length=500)


def symbol_or_422(raw):
    try:
        return normalize(raw)
    except ValueError as e:
        raise HTTPException(422, str(e))


def create_app(data_dir=config.DATA_DIR, providers=None, now=None, statements=None, estimates=None):
    db = DB(data_dir / "swingdesk.db")
    if providers is None:
        providers = {p.name: p for p in (YFinanceProvider(data_dir / "yfinance"), YahooChartProvider())}
    data = DataService(db, providers, lambda: settings_mod.load(db), **({"now": now} if now else {}),
                       statements=statements or YahooStatements(), estimates=estimates or yahoo_estimates)
    research = research_mod.Research(db, data)
    app = FastAPI(title="Swingdesk", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.data, app.state.research = data, research

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Other websites open in the same browser must not be able to change local data.
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD") and origin and \
                urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Cross-origin request refused"}, 403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:;"
            " frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not request.url.path.startswith("/static/vendor"):
            response.headers["Cache-Control"] = "no-store"
        return response

    # Blocks DNS rebinding: only local names are served.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.get("/api/health")
    def health():
        return {"app": "swingdesk", "ok": True}

    @app.get("/api/settings")
    def get_settings():
        return settings_mod.load(db)

    @app.put("/api/settings")
    def put_settings(new: settings_mod.Settings):
        settings_mod.save(db, new)
        return new

    # One place turns data-source failures into HTTP errors.
    @app.exception_handler(ProviderError)
    def provider_error(_, e: ProviderError):
        if isinstance(e, NotFound):
            return JSONResponse({"detail": str(e)}, 404)
        return JSONResponse({"detail": f"Data unavailable: {e}"}, 503)

    @app.get("/api/chart/{raw}")
    def chart(raw: str):
        symbol = symbol_or_422(raw)
        bars, meta = data.daily(symbol)
        full = indicators.add_all(bars).round(4)
        full = full.astype(object).where(full.notna(), None)
        return {"meta": {**meta, "tradingview_url": tradingview_url(symbol, meta["exchange"])},
                "bars": [{"time": t, **row} for t, row in zip(full.index, full.to_dict("records"))],
                "executions": list_executions(symbol)}

    @app.get("/api/search")
    def search(q: str):
        q = q.strip().upper()[:40]
        if not q:
            return {"results": []}
        try:
            doc = data.reference("sec_tickers", "sec_edgar", reference.sec_tickers, timedelta(days=7))
        except ProviderError as e:
            raise HTTPException(503, f"Ticker search unavailable: {e}. You can still type a ticker.")
        hits = [(t != q, not t.startswith(q), i, t, n) for i, (t, n) in enumerate(doc["value"])
                if t.startswith(q) or q in n.upper()]
        return {"results": [{"symbol": t, "name": n} for *_, t, n in sorted(hits)[:10]],
                "source": doc["source"], "fetched_at": doc["fetched_at"], "stale": doc["stale"]}

    @app.get("/api/fx/usdcad")
    def fx():
        try:
            doc = data.fx()[1]
        except ProviderError as e:
            raise HTTPException(503, f"USD/CAD unavailable: {e}")
        usd = doc["value"]["USD"]
        age = (data.now().date() - date.fromisoformat(usd["date"])).days
        return {**doc, "value": {"rate": usd["cad"], "date": usd["date"]}, "stale": doc["stale"] or age > FX_MAX_AGE_DAYS}

    @app.get("/api/fundamentals/{raw}")
    def fundamentals(raw: str):
        return research.fundamentals(symbol_or_422(raw))

    @app.get("/api/peers/{raw}")
    def peers(raw: str):
        return research.peers(symbol_or_422(raw))

    @app.get("/api/row/{raw}")
    def row(raw: str):
        return research.row(symbol_or_422(raw))

    @app.get("/api/home")
    def home():
        return research.home()

    @app.get("/api/quote/{raw}")
    def quote(raw: str):
        """Price summary only, for indexes, which have no fundamentals."""
        symbol = symbol_or_422(raw)
        snap, meta = research.snapshot(symbol)
        return {**snap, "symbol": symbol, "status": meta["status"], "warning": meta["warning"],
                "fetched_at": meta["fetched_at"], "provider": meta["provider"]}

    @app.get("/api/watchlist")
    def watchlist():
        with db.connect() as con:
            return [dict(r) for r in con.execute("SELECT * FROM watchlist ORDER BY symbol")]

    @app.post("/api/watchlist", status_code=201)
    def watch(item: WatchItem):
        symbol = symbol_or_422(item.symbol)
        data.daily(symbol)  # rejects tickers that do not exist
        with db.connect() as con:
            con.execute("INSERT INTO watchlist VALUES (?,?,?) ON CONFLICT(symbol) DO UPDATE SET note=excluded.note",
                        (symbol, data.now().isoformat(timespec="seconds"), item.note))
        return {"symbol": symbol}

    @app.delete("/api/watchlist/{raw}", status_code=204)
    def unwatch(raw: str):
        with db.connect() as con:
            if not con.execute("DELETE FROM watchlist WHERE symbol=?", (symbol_or_422(raw),)).rowcount:
                raise HTTPException(404, "Not on the watchlist")

    @app.get("/api/screener")
    def screener_options():
        return {"fields": [{"key": k, "label": l, "unit": u, "group": g} for k, l, u, g in research_mod.FIELDS],
                "sectors": sorted({u["sector"] for u in research_mod.UNIVERSE.values()}),
                "lists": [{"key": k, "market": m, "label": l,
                           "count": sum(u["list"] == k for u in research_mod.UNIVERSE.values())}
                          for k, (m, l) in research_mod.LISTS.items()]}

    @app.post("/api/screener")
    def run_screener(q: Screen):
        return research.screen(q)

    @app.get("/api/scan")
    def scan_state():
        return research.scan.state

    @app.post("/api/scan", status_code=202)
    def scan_start(q: ScanRequest):
        if not research.scan.start(q.lists):
            raise HTTPException(409, "A download is already running")
        return research.scan.state

    @app.delete("/api/scan", status_code=202)
    def scan_stop():
        research.scan.stop.set()
        return research.scan.state

    @app.get("/api/sources")
    def sources():
        with db.connect() as con:
            log = {r["source"]: dict(r) for r in con.execute("SELECT * FROM source_log")}
        return {"sources": [{"id": i, "use": u, "note": n, **{k: log.get(i, {}).get(k) for k in
                             ("last_ok", "last_error_at", "last_error")}} for i, u, n in SOURCES],
                "planned": [{"feature": f, "when": w} for f, w in PLANNED]}

    def list_executions(symbol):
        with db.connect() as con:
            return [dict(r) for r in con.execute(
                "SELECT * FROM executions WHERE symbol=? ORDER BY date, id", (symbol,))]

    @app.post("/api/executions", status_code=201)
    def add_execution(e: Execution):
        symbol = symbol_or_422(e.symbol)
        # A day of slack, because the exchange date can lead or trail UTC.
        if e.date > data.now().date() + timedelta(days=1):
            raise HTTPException(422, "Date is in the future")
        with db.connect() as con:
            cur = con.execute("INSERT INTO executions (symbol,date,side,price,shares,note) VALUES (?,?,?,?,?,?)",
                              (symbol, e.date.isoformat(), e.side, e.price, e.shares, e.note))
        return {"id": cur.lastrowid}

    @app.delete("/api/executions/{execution_id}", status_code=204)
    def delete_execution(execution_id: int):
        with db.connect() as con:
            if not con.execute("DELETE FROM executions WHERE id=?", (execution_id,)).rowcount:
                raise HTTPException(404, "No such entry")

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
