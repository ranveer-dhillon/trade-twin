"""One ticker's summary, used by several pages."""
from fastapi import APIRouter

from ..web import symbol_or_422


def router(ctx):
    api = APIRouter()

    @api.get("/api/row/{raw}")
    def row(raw: str):
        return ctx.research.row(symbol_or_422(raw))

    return api
