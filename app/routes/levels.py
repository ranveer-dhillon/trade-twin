"""Saved price levels, in the ticker's listing currency."""
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .. import positions
from ..web import symbol_or_422

MAX_LEVELS = 50  # per ticker


class Level(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    price: float = Field(gt=0, le=10_000_000)
    kind: Literal["support", "resistance", "note"] = "note"
    label: str = Field("", max_length=40)


def router(ctx):
    api = APIRouter()

    @api.get("/api/levels/{raw}")
    def levels(raw: str):
        with ctx.db.connect() as con:
            return [dict(r) for r in con.execute(
                "SELECT id, price, kind, label, created_at FROM price_levels WHERE symbol=? ORDER BY price DESC, id",
                (symbol_or_422(raw),))]

    @api.post("/api/levels/{raw}", status_code=201)
    def add_level(raw: str, level: Level):
        symbol = symbol_or_422(raw)
        positions.check_symbol(ctx.data, symbol)
        with ctx.db.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("SELECT COUNT(*) FROM price_levels WHERE symbol=?", (symbol,)).fetchone()[0] >= MAX_LEVELS:
                raise HTTPException(422, f"{symbol} already has {MAX_LEVELS} levels. Delete one first.")
            cur = con.execute("INSERT INTO price_levels (symbol,price,kind,label,created_at) VALUES (?,?,?,?,?)",
                              (symbol, level.price, level.kind, level.label.strip(),
                               ctx.now().isoformat(timespec="seconds")))
        return {"id": cur.lastrowid}

    @api.delete("/api/levels/{raw}/{level_id}", status_code=204)
    def delete_level(raw: str, level_id: int):
        with ctx.db.connect() as con:
            if not con.execute("DELETE FROM price_levels WHERE id=? AND symbol=?",
                               (level_id, symbol_or_422(raw))).rowcount:
                raise HTTPException(404, "No such level")

    return api
