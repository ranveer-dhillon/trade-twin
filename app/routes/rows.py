"""One ticker's summary, used by several pages."""
from fastapi import APIRouter

from ..web import symbol_or_422


def router(ctx):
    api = APIRouter()

    @api.get("/api/row/{raw}")
    def row(raw: str):
        return ctx.research.row(symbol_or_422(raw))

    @api.get("/api/quote/{raw}")
    def quote(raw: str):
        """Price summary only, for indexes, which have no fundamentals."""
        symbol = symbol_or_422(raw)
        snap, meta = ctx.research.snapshot(symbol)
        return {**snap, "symbol": symbol, "status": meta["status"], "warning": meta["warning"],
                "fetched_at": meta["fetched_at"], "provider": meta["provider"]}

    return api
