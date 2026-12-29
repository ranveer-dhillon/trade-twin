from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from .. import screen as screen_mod
from ..listings import LISTS, UNIVERSE
from .scan import ScanRequest


class Range(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    min: float | None = None
    max: float | None = None


class Screen(ScanRequest):
    sectors: list[str] = []
    setups: list[Literal["pullback", "breakout"]] = []
    uptrend: bool = False
    ranges: dict[Literal[tuple(f[0] for f in screen_mod.FIELDS)], Range] = {}


def router(ctx):
    api = APIRouter()

    @api.get("/api/screener")
    def screener_options():
        return {"fields": [{"key": k, "label": l, "unit": u, "group": g} for k, l, u, g in screen_mod.FIELDS],
                "sectors": sorted({u["sector"] for u in UNIVERSE.values()}),
                "lists": [{"key": k, "market": m, "label": l,
                           "count": sum(u["list"] == k for u in UNIVERSE.values())}
                          for k, (m, l) in LISTS.items()]}

    @api.post("/api/screener")
    def run_screener(q: Screen):
        return screen_mod.screen(ctx.research, q)

    return api
