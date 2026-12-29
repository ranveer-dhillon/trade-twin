"""Bulk price and statement download."""
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

ListName = Literal["sp500", "tsx", "watchlist"]


class ScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lists: list[ListName] = Field(min_length=1)


def router(ctx):
    api = APIRouter()
    scan = ctx.research.scan

    @api.get("/api/scan")
    def scan_state():
        return scan.state

    @api.post("/api/scan", status_code=202)
    def scan_start(q: ScanRequest):
        if not scan.start(q.lists):
            raise HTTPException(409, "A download is already running")
        return scan.state

    @api.delete("/api/scan", status_code=202)
    def scan_stop():
        scan.stop.set()
        return scan.state

    return api
