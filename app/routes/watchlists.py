"""Named watchlists. The single-list /api/watchlist endpoints act on the first one."""
import sqlite3

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .. import watchlists as wl
from ..web import symbol_or_422


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WatchItem(Strict):
    symbol: str
    note: str = Field("", max_length=200)


class ListBody(Strict):
    name: str | None = Field(None, max_length=200)
    position: int | None = Field(None, ge=0)


class AddBody(Strict):
    symbols: list[str] | None = Field(None, max_length=1000)
    csv: str | None = Field(None, max_length=2_000_000)
    check: bool = True


class ItemBody(Strict):
    note: str | None = Field(None, max_length=200)
    position: int | None = Field(None, ge=0)
    move_to: int | None = None
    copy_to: int | None = None


def _name(raw):
    name = " ".join((raw or "").split())
    if not 1 <= len(name) <= 40:
        raise HTTPException(422, "Give the list a name of 1 to 40 characters.")
    return name


def _need_list(con, list_id):
    if not con.execute("SELECT 1 FROM watchlists WHERE id=?", (list_id,)).fetchone():
        raise HTTPException(404, "No such watchlist")


def _place(con, list_id, position):
    order = [r[0] for r in con.execute("SELECT id FROM watchlists ORDER BY position, id")]
    con.executemany("UPDATE watchlists SET position=? WHERE id=?",
                    [(i, x) for i, x in enumerate(wl.moved(order, list_id, position))])


def router(ctx):
    api = APIRouter()
    now = lambda: ctx.now().isoformat(timespec="seconds")

    @api.get("/api/watchlists")
    def all_lists():
        return wl.lists(ctx.db)

    @api.post("/api/watchlists", status_code=201)
    def create(body: ListBody):
        name = _name(body.name)
        try:
            with ctx.db.connect() as con:
                if con.execute("SELECT COUNT(*) FROM watchlists").fetchone()[0] >= 50:
                    raise HTTPException(422, "There are already 50 watchlists. Delete one first.")
                list_id = con.execute(
                    "INSERT INTO watchlists (name, position, created_at)"
                    " VALUES (?, (SELECT COALESCE(MAX(position)+1, 0) FROM watchlists), ?)", (name, now())).lastrowid
                if body.position is not None:
                    _place(con, list_id, body.position)
        except sqlite3.IntegrityError:
            raise HTTPException(409, f"There is already a list called {name}.")
        return {"id": list_id}

    @api.patch("/api/watchlists/{list_id}", status_code=204)
    def change(list_id: int, body: ListBody):
        name = None if body.name is None else _name(body.name)
        try:
            with ctx.db.connect() as con:
                _need_list(con, list_id)
                if name:
                    con.execute("UPDATE watchlists SET name=? WHERE id=?", (name, list_id))
                if body.position is not None:
                    _place(con, list_id, body.position)
        except sqlite3.IntegrityError:
            raise HTTPException(409, f"There is already a list called {name}.")

    @api.delete("/api/watchlists/{list_id}", status_code=204)
    def delete(list_id: int):
        with ctx.db.connect() as con:
            _need_list(con, list_id)
            con.execute("DELETE FROM watchlists WHERE id=?", (list_id,))

    @api.get("/api/watchlists/{list_id}/rows")
    def rows(list_id: int):
        """Rows from downloaded data only, in list order; never waits for the data source."""
        with ctx.db.connect() as con:
            _need_list(con, list_id)
            symbols = [r[0] for r in con.execute(
                "SELECT symbol FROM watchlist_items WHERE watchlist_id=? ORDER BY position, symbol", (list_id,))]
        found = {r["symbol"]: r for r in ctx.research.cached_rows(set(symbols))} if symbols else {}
        return {"rows": [found[s] for s in symbols if s in found], "missing": [s for s in symbols if s not in found]}

    @api.post("/api/watchlists/{list_id}/items")
    def add_items(list_id: int, body: AddBody):
        if (body.symbols is None) == (body.csv is None):
            raise HTTPException(422, "Send either tickers or CSV text.")
        try:
            inputs = wl.read_csv(body.csv) if body.csv is not None else wl.split_text(body.symbols)
            if not inputs:
                raise ValueError("No tickers found.")
            return wl.add(ctx, list_id, inputs, body.check)
        except wl.ListMissing:
            raise HTTPException(404, "No such watchlist")
        except ValueError as e:
            raise HTTPException(422, str(e))

    def item(con, list_id, symbol):
        row = con.execute("SELECT * FROM watchlist_items WHERE watchlist_id=? AND symbol=?",
                          (list_id, symbol)).fetchone()
        if not row:
            raise HTTPException(404, "Not on that watchlist")
        return row

    @api.patch("/api/watchlists/{list_id}/items/{raw}", status_code=204)
    def change_item(list_id: int, raw: str, body: ItemBody):
        symbol = symbol_or_422(raw)
        if body.move_to is not None and body.copy_to is not None:
            raise HTTPException(422, "Move or copy, not both.")
        with ctx.db.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row = item(con, list_id, symbol)
            note = row["note"] if body.note is None else body.note.strip()
            if body.note is not None:
                con.execute("UPDATE watchlist_items SET note=? WHERE watchlist_id=? AND symbol=?",
                            (note, list_id, symbol))
            if body.position is not None:
                order = [r[0] for r in con.execute(
                    "SELECT symbol FROM watchlist_items WHERE watchlist_id=? ORDER BY position, symbol", (list_id,))]
                con.executemany("UPDATE watchlist_items SET position=? WHERE watchlist_id=? AND symbol=?",
                                [(i, list_id, s) for i, s in enumerate(wl.moved(order, symbol, body.position))])
            target = body.move_to if body.move_to is not None else body.copy_to
            if target is None or target == list_id:
                return
            _need_list(con, target)
            there = con.execute("SELECT 1 FROM watchlist_items WHERE watchlist_id=? AND symbol=?",
                                (target, symbol)).fetchone()
            if there and body.copy_to is not None:
                raise HTTPException(409, f"{symbol} is already on that list.")
            wl.append(con, target, symbol, note, row["added_at"])
            if body.move_to is not None:
                con.execute("DELETE FROM watchlist_items WHERE watchlist_id=? AND symbol=?", (list_id, symbol))

    @api.delete("/api/watchlists/{list_id}/items/{raw}", status_code=204)
    def remove_item(list_id: int, raw: str):
        symbol = symbol_or_422(raw)
        with ctx.db.connect() as con:
            item(con, list_id, symbol)
            con.execute("DELETE FROM watchlist_items WHERE watchlist_id=? AND symbol=?", (list_id, symbol))

    # -- the first list ------------------------------------------------------------
    @api.get("/api/watchlist")
    def watchlist():
        with ctx.db.connect() as con:
            return [dict(r) for r in con.execute(
                f"SELECT symbol, added_at, note FROM watchlist_items WHERE watchlist_id={wl.FIRST}"
                " ORDER BY position, symbol")]

    @api.post("/api/watchlist", status_code=201)
    def watch(item: WatchItem):
        symbol = symbol_or_422(item.symbol)
        ctx.data.daily(symbol)  # rejects tickers that do not exist
        with ctx.db.connect() as con:
            con.execute("INSERT OR IGNORE INTO watchlists (name, position, created_at)"
                        " SELECT 'Watchlist', 0, ? WHERE NOT EXISTS (SELECT 1 FROM watchlists)", (now(),))
            list_id = con.execute(f"SELECT {wl.FIRST}").fetchone()[0]
            wl.append(con, list_id, symbol, item.note, now())
            if item.note:  # adding again without a note keeps the old one
                con.execute("UPDATE watchlist_items SET note=? WHERE watchlist_id=? AND symbol=?",
                            (item.note, list_id, symbol))
        return {"symbol": symbol}

    @api.delete("/api/watchlist/{raw}", status_code=204)
    def unwatch(raw: str):
        with ctx.db.connect() as con:
            if not con.execute(f"DELETE FROM watchlist_items WHERE watchlist_id={wl.FIRST} AND symbol=?",
                               (symbol_or_422(raw),)).rowcount:
                raise HTTPException(404, "Not on the watchlist")

    return api
