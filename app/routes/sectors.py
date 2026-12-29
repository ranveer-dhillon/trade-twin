from typing import Literal

from fastapi import APIRouter

from .. import scanner


def router(ctx):
    api = APIRouter()

    @api.get("/api/sectors")
    def sectors(market: Literal["US", "TSX"] = "US"):
        return scanner.sectors(ctx.research, market)

    return api
