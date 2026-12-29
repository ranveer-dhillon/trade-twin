from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .. import positions
from ..web import symbol_or_422


class Execution(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    symbol: str
    date: date
    side: Literal["entry", "exit"]
    price: float
    shares: float
    note: str = Field("", max_length=500)


def list_executions(db, symbol):
    with db.connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM executions WHERE symbol=? ORDER BY date, id", (symbol,))]


def router(ctx):
    api = APIRouter()

    @api.post("/api/executions", status_code=201)
    def add_execution(e: Execution):
        symbol = symbol_or_422(e.symbol)
        new = {"symbol": symbol, "date": e.date.isoformat(), "side": e.side, "price": e.price, "shares": e.shares}
        positions.check_symbol(ctx.data, symbol)
        with ctx.db.connect() as con:
            con.execute("BEGIN IMMEDIATE")  # two exits at once must not both pass the oversell check
            old = [dict(r) for r in con.execute("SELECT * FROM executions WHERE symbol=?", (symbol,))]
            try:
                positions.validate_execution(new, old, ctx.now().date())
            except ValueError as error:
                raise HTTPException(422, str(error))
            meta = con.execute("SELECT currency FROM series_meta WHERE symbol=?", (symbol,)).fetchone()
            currency = meta and meta["currency"]
            cur = con.execute("INSERT INTO executions (symbol,date,side,price,shares,note,currency,fx_to_cad,fx_date)"
                              " VALUES (?,?,?,?,?,?,?,?,?)",
                              (*new.values(), e.note, currency, 1.0 if currency == "CAD" else None,
                               new["date"] if currency == "CAD" else None))
        return {"id": cur.lastrowid}

    @api.delete("/api/executions/{execution_id}", status_code=204)
    def delete_execution(execution_id: int):
        with ctx.db.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT * FROM executions WHERE id=?", (execution_id,)).fetchone()
            if not row:
                raise HTTPException(404, "No such entry")
            rest = [dict(r) for r in con.execute("SELECT * FROM executions WHERE symbol=?", (row["symbol"],))]
            if positions.oversold([r for r in rest if r["id"] != execution_id]) > positions.oversold(rest) + positions.EPS:
                raise HTTPException(422, "A later exit depends on this entry. Delete the exit first.")
            con.execute("DELETE FROM executions WHERE id=?", (execution_id,))

    return api
