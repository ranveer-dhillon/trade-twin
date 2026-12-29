from datetime import timedelta

from fastapi import APIRouter, HTTPException

from ..providers import reference
from ..providers.base import ProviderError


def router(ctx):
    api = APIRouter()

    @api.get("/api/search")
    def search(q: str):
        q = q.strip().upper()[:40]
        if not q:
            return {"results": []}
        try:
            doc = ctx.data.reference("sec_tickers", "sec_edgar", reference.sec_tickers, timedelta(days=7))
        except ProviderError as e:
            raise HTTPException(503, f"Ticker search unavailable: {e}. You can still type a ticker.")
        hits = [(t != q, not t.startswith(q), i, t, n) for i, (t, n) in enumerate(doc["value"])
                if t.startswith(q) or q in n.upper()]
        return {"results": [{"symbol": t, "name": n} for *_, t, n in sorted(hits)[:10]],
                "source": doc["source"], "fetched_at": doc["fetched_at"], "stale": doc["stale"]}

    return api
