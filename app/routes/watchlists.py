"""The single-list endpoints act on the first watchlist."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..web import symbol_or_422

FIRST = "(SELECT id FROM watchlists ORDER BY position, id LIMIT 1)"


class WatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str
    note: str = Field("", max_length=200)


def router(ctx):
    api = APIRouter()

    @api.get("/api/watchlist")
    def watchlist():
        with ctx.db.connect() as con:
            return [dict(r) for r in con.execute(
                f"SELECT symbol, added_at, note FROM watchlist_items WHERE watchlist_id={FIRST} ORDER BY symbol")]

    @api.post("/api/watchlist", status_code=201)
    def watch(item: WatchItem):
        symbol = symbol_or_422(item.symbol)
        ctx.data.daily(symbol)  # rejects tickers that do not exist
        with ctx.db.connect() as con:
            con.execute("INSERT OR IGNORE INTO watchlists (name, position, created_at)"
                        " SELECT 'Watchlist', 0, ? WHERE NOT EXISTS (SELECT 1 FROM watchlists)",
                        (ctx.now().isoformat(timespec="seconds"),))
            con.execute(f"INSERT INTO watchlist_items (watchlist_id,symbol,position,note,added_at)"
                        f" VALUES ({FIRST}, ?, (SELECT COALESCE(MAX(position)+1, 0) FROM watchlist_items"
                        f" WHERE watchlist_id={FIRST}), ?, ?)"
                        " ON CONFLICT(watchlist_id, symbol) DO UPDATE SET note=excluded.note",
                        (symbol, item.note, ctx.now().isoformat(timespec="seconds")))
        return {"symbol": symbol}

    @api.delete("/api/watchlist/{raw}", status_code=204)
    def unwatch(raw: str):
        with ctx.db.connect() as con:
            if not con.execute(f"DELETE FROM watchlist_items WHERE watchlist_id={FIRST} AND symbol=?",
                               (symbol_or_422(raw),)).rowcount:
                raise HTTPException(404, "Not on the watchlist")

    return api
