"""Trade plans: saved intentions with their reward to risk and position size. No orders are sent anywhere."""
import json
import math
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from .. import journal, plans as plans_mod, positions
from ..providers.base import ProviderError
from ..web import symbol_or_422

Price = float


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    symbol: str
    setup: str = Field("", max_length=40)
    entry: float = Field(gt=0, le=positions.MAX_PRICE)
    stop: float = Field(gt=0, le=positions.MAX_PRICE)
    targets: list[float] = Field([], max_length=5)
    shares: float | None = Field(None, gt=0, le=positions.MAX_SHARES)
    status: Literal["planned", "open", "closed", "cancelled"] = "planned"
    notes: str = Field("", max_length=4000)


def _check(entry, stop, targets):
    if not stop < entry:
        raise HTTPException(422, "The stop must be below the entry. Plans are for buying only.")
    for t in targets:
        if not (math.isfinite(t) and entry < t <= positions.MAX_PRICE):
            raise HTTPException(422, "Each target must be above the entry")


def _not_an_index(symbol):
    if symbol.startswith("^"):
        raise HTTPException(422, f"{symbol} is an index. It cannot be bought, so it cannot be planned. "
                                 "Plan a stock or a fund that tracks it.")


def router(ctx):
    api = APIRouter()
    stamp = lambda: ctx.now().isoformat(timespec="seconds")

    def views(rows):
        settings = ctx.settings()
        fx = plans_mod.rates(ctx.data, settings.account_currency, *[r["currency"] or "USD" for r in rows])
        return [r | plans_mod.sizing(r["entry"], r["stop"], r["targets"], r["shares"], r["currency"] or "USD",
                                     settings, fx, r["symbol"]) for r in rows]

    def one(plan_id):
        with ctx.db.connect() as con:
            row = journal.plan_rows(con).get(plan_id)
        if not row:
            raise HTTPException(404, "No such plan")
        return row

    @api.get("/api/plans")
    def list_plans(symbol: str | None = None):
        with ctx.db.connect() as con:
            rows = list(journal.plan_rows(con).values())
        if symbol:
            wanted = symbol_or_422(symbol)
            rows = [r for r in rows if r["symbol"] == wanted]
        return views(sorted(rows, key=lambda r: r["id"], reverse=True))

    @api.get("/api/plans/context")
    def context(symbol: str, entry: float | None = Query(None, gt=0, allow_inf_nan=False)):
        """What helps while writing a plan: last price, calculated stop ideas, how long it may be held."""
        symbol = symbol_or_422(symbol)
        _not_an_index(symbol)
        positions.check_symbol(ctx.data, symbol)
        out = {"symbol": symbol, "currency": plans_mod.currency_of(ctx, symbol), "last": None, "as_of": None,
               "status": None, "stops": [], "reason": None, "holding_sessions": ctx.settings().holding_sessions,
               "holding_until": plans_mod.holding_until(symbol, ctx.now(), ctx.settings().holding_sessions)}
        try:
            snap, meta = ctx.research.snapshot(symbol, intraday=False)
        except ProviderError as e:
            return out | {"reason": f"No price available: {e}"}
        with ctx.db.connect() as con:
            supports = [r["price"] for r in con.execute(
                "SELECT price FROM price_levels WHERE symbol=? AND kind='support'", (symbol,))]
        atr = snap["atr_pct"] * snap["close"] / 100 if snap["atr_pct"] is not None else None
        return out | {"last": snap["close"], "as_of": snap["as_of"], "status": meta["status"],
                      "stops": plans_mod.suggested_stops(entry, snap["close"], atr, supports)}

    @api.get("/api/plans/preview")
    def preview(symbol: str, entry: float = Query(allow_inf_nan=False), stop: float = Query(allow_inf_nan=False),
                targets: str = "", shares: float | None = Query(None, gt=0, allow_inf_nan=False)):
        symbol = symbol_or_422(symbol)
        _not_an_index(symbol)
        try:
            goals = sorted(float(t) for t in targets.split(",") if t.strip())
        except ValueError:
            raise HTTPException(422, "Targets must be numbers separated by commas")
        if not (0 < stop and 0 < entry <= positions.MAX_PRICE):
            raise HTTPException(422, "Entry and stop must be above 0")
        _check(entry, stop, goals)
        positions.check_symbol(ctx.data, symbol)
        settings, currency = ctx.settings(), plans_mod.currency_of(ctx, symbol)
        fx = plans_mod.rates(ctx.data, settings.account_currency, currency)
        return {"symbol": symbol, "targets": goals} | plans_mod.sizing(entry, stop, goals, shares, currency, settings, fx,
                                                                       symbol)

    def values(plan: Plan):
        symbol = symbol_or_422(plan.symbol)
        _check(plan.entry, plan.stop, plan.targets)
        positions.check_symbol(ctx.data, symbol)
        return symbol, (plan.setup.strip(), plan.entry, plan.stop, plans_mod.targets_json(plan.targets), plan.shares,
                        plan.status, plan.notes)

    @api.post("/api/plans", status_code=201)
    def create(plan: Plan):
        _not_an_index(symbol_or_422(plan.symbol))
        symbol, v = values(plan)
        currency = plans_mod.currency_of(ctx, symbol)
        with ctx.db.connect() as con:
            cur = con.execute("INSERT INTO trade_plans (symbol,setup,entry,stop,targets,shares,status,notes,currency,"
                              "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                              (symbol, *v, currency, stamp(), stamp()))
            con.execute("DELETE FROM settings WHERE key IN (?,?)",  # SQLite may reuse the id
                        (f"initial_stop:{cur.lastrowid}", f"plan_split:{cur.lastrowid}"))
        return views([one(cur.lastrowid)])[0]

    @api.put("/api/plans/{plan_id}")
    def update(plan_id: int, plan: Plan):
        old = one(plan_id)
        if symbol_or_422(plan.symbol) != old["symbol"]:  # an index plan made earlier can still be cancelled
            _not_an_index(symbol_or_422(plan.symbol))
        symbol, v = values(plan)
        currency = plans_mod.currency_of(ctx, symbol)
        with ctx.db.connect() as con:
            traded = con.execute("SELECT 1 FROM executions WHERE plan_id=?", (plan_id,)).fetchone()
            if traded and symbol != old["symbol"]:
                raise HTTPException(409, "This plan has trades recorded against it, so its ticker cannot change")
            if traded and plan.stop != old["stop"]:  # R keeps measuring against the stop you started with
                con.execute("INSERT OR IGNORE INTO settings VALUES (?,?)",
                            (f"initial_stop:{plan_id}", json.dumps(old["stop"])))
            con.execute("UPDATE trade_plans SET symbol=?, setup=?, entry=?, stop=?, targets=?, shares=?, status=?,"
                        " notes=?, currency=?, updated_at=? WHERE id=?", (symbol, *v, currency, stamp(), plan_id))
        return views([one(plan_id)])[0]

    @api.delete("/api/plans/{plan_id}", status_code=204)
    def delete(plan_id: int):
        one(plan_id)
        with ctx.db.connect() as con:
            con.execute("DELETE FROM trade_plans WHERE id=?", (plan_id,))
            con.execute("DELETE FROM settings WHERE key IN (?,?)", (f"initial_stop:{plan_id}", f"plan_split:{plan_id}"))

    return api
