from typing import Literal

from fastapi import APIRouter

from .. import bars as bars_mod, indicators
from ..symbols import tradingview_url
from ..web import symbol_or_422
from .trades import list_executions


def router(ctx):
    api = APIRouter()

    @api.get("/api/chart/{raw}")
    def chart(raw: str, tf: Literal["1d", "1w"] = "1d"):
        symbol = symbol_or_422(raw)
        bars, meta = ctx.data.daily(symbol)
        if tf == "1w":
            bars = bars_mod.weekly(bars, symbol, meta["fetched_at"])
        full = indicators.add_all(bars).round(4)
        full = full.astype(object).where(full.notna(), None)
        if symbol.startswith("^"):
            meta = {**meta, "currency": None}  # an index is points, not money
        return {"meta": {**meta, "timeframe": tf, "tradingview_url": tradingview_url(symbol, meta["exchange"])},
                "bars": [{"time": t, **row} for t, row in zip(full.index, full.to_dict("records"))],
                "executions": list_executions(ctx.db, symbol)}

    return api
