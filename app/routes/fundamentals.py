from fastapi import APIRouter

from .. import fundamentals as fundamentals_mod
from ..web import symbol_or_422


def router(ctx):
    api = APIRouter()

    @api.get("/api/fundamentals/{raw}")
    def fundamentals(raw: str):
        return fundamentals_mod.fundamentals(ctx.research, symbol_or_422(raw))

    @api.get("/api/peers/{raw}")
    def peers(raw: str):
        return fundamentals_mod.peers(ctx.research, symbol_or_422(raw))

    return api
