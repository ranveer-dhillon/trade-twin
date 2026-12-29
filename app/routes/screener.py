from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from .. import scanner, screen as screen_mod
from ..jobs import Job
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


class ScannerQuery(Screen):
    nearly: bool = False
    hide_stale: bool = False
    sort: Literal["score", "rs", "symbol"] = "score"


def check_ranges(q):
    for key, r in q.ranges.items():
        if r.min is not None and r.max is not None and r.min > r.max:
            label = next(f[1] for f in screen_mod.FIELDS if f[0] == key)
            raise HTTPException(422, f"{label}: the minimum is above the maximum, so nothing can match.")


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
        check_ranges(q)
        return screen_mod.screen(ctx.research, q)

    @api.post("/api/scanner")
    def run_scanner(q: ScannerQuery):
        check_ranges(q)
        return scanner.scan(ctx.research, q, ctx.settings())

    @api.get("/api/relative-strength")
    def relative_strength(market: Literal["US", "TSX"] = "US", window: Literal["20", "63", "126"] = "63",
                          limit: int = Query(50, ge=1, le=1000), sector: str | None = None):
        return scanner.relative_strength(ctx.research, market, int(window), limit, sector)

    return api


def jobs(ctx):
    return [Job("scanner_summaries", every=60, run=lambda: scanner.warm(ctx), delay=3)]
