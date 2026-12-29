"""Builds the app. Endpoints live in app/routes/, one module per domain."""
import importlib
import logging
import pkgutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config, routes, security, settings as settings_mod
from .context import Ctx
from .data import DataService
from .db import DB
from .jobs import Scheduler
from .providers.base import NotFound, ProviderError
from .providers.yahoo_chart import YahooChartProvider
from .providers.yahoo_fundamentals import YahooStatements, estimates as yahoo_estimates
from .providers.yfinance_provider import YFinanceProvider
from .research import Research

STATIC = Path(__file__).parent / "static"


def route_modules():
    names = sorted(m.name for m in pkgutil.iter_modules(routes.__path__))
    return [importlib.import_module(f"{routes.__name__}.{n}") for n in names]


def create_app(data_dir=config.DATA_DIR, providers=None, now=None, statements=None, estimates=None):
    """Background jobs start only with the app's lifespan (uvicorn, or `with TestClient(app)`)."""
    db = DB(data_dir / "swingdesk.db")
    if providers is None:
        providers = {p.name: p for p in (YFinanceProvider(data_dir / "yfinance"), YahooChartProvider())}
    data = DataService(db, providers, lambda: settings_mod.load(db), **({"now": now} if now else {}),
                       statements=statements or YahooStatements(), estimates=estimates or yahoo_estimates)
    research = Research(db, data)
    ctx = Ctx(db, data, research, lambda: settings_mod.load(db), data.now)

    @asynccontextmanager
    async def lifespan(app):
        app.state.jobs.start()
        yield
        app.state.jobs.stop()

    app = FastAPI(title="Swingdesk", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.ctx, app.state.data, app.state.research = ctx, data, research
    security.install(app, ctx)

    # One place turns data-source failures into HTTP errors.
    @app.exception_handler(ProviderError)
    def provider_error(_, e: ProviderError):
        if isinstance(e, NotFound):
            return JSONResponse({"detail": str(e)}, 404)
        return JSONResponse({"detail": f"Data unavailable: {e}"}, 503)

    @app.exception_handler(RequestValidationError)
    def invalid(_, e: RequestValidationError):
        # Without the rejected input: it can be private, and text that is not valid Unicode cannot be sent back.
        clean = lambda v: v.encode("utf-8", "replace").decode() if isinstance(v, str) else v
        return JSONResponse({"detail": [{"type": x["type"], "loc": [clean(v) for v in x["loc"]], "msg": clean(x["msg"])}
                                        for x in e.errors()]}, 422)

    @app.exception_handler(OverflowError)
    @app.exception_handler(UnicodeEncodeError)
    def unstorable(_, e):
        return JSONResponse({"detail": "That has a number that is too large or text that cannot be stored."}, 422)

    @app.exception_handler(Exception)
    def unexpected(_, e: Exception):
        logging.getLogger(__name__).error("Unhandled error", exc_info=e)
        return JSONResponse({"detail": "Something went wrong in Swingdesk. The terminal window has the details."}, 500)

    jobs = []
    for module in route_modules():
        app.include_router(module.router(ctx))
        jobs += getattr(module, "jobs", lambda ctx: [])(ctx)
    app.state.jobs = Scheduler(db, jobs, data.now)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
