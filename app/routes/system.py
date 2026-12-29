from datetime import date

from fastapi import APIRouter, HTTPException

from ..data import FX_MAX_AGE_DAYS
from ..providers.base import ProviderError


def router(ctx):
    api = APIRouter()

    @api.get("/api/health")
    def health():
        return {"app": "swingdesk", "ok": True}

    @api.get("/api/fx/usdcad")
    def fx():
        try:
            doc = ctx.data.fx()[1]
        except ProviderError as e:
            raise HTTPException(503, f"USD/CAD unavailable: {e}")
        usd = doc["value"]["USD"]
        age = (ctx.now().date() - date.fromisoformat(usd["date"])).days
        return {**doc, "value": {"rate": usd["cad"], "date": usd["date"]}, "stale": doc["stale"] or age > FX_MAX_AGE_DAYS}

    return api
