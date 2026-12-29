from fastapi import APIRouter

from .. import indicators
from ..symbols import tradingview_url
from ..web import symbol_or_422
from .trades import list_executions


def router(ctx):
    api = APIRouter()

    @api.get("/api/chart/{raw}")
    def chart(raw: str):
        symbol = symbol_or_422(raw)
        bars, meta = ctx.data.daily(symbol)
        full = indicators.add_all(bars).round(4)
        full = full.astype(object).where(full.notna(), None)
        return {"meta": {**meta, "tradingview_url": tradingview_url(symbol, meta["exchange"])},
                "bars": [{"time": t, **row} for t, row in zip(full.index, full.to_dict("records"))],
                "executions": list_executions(ctx.db, symbol)}

    return api
