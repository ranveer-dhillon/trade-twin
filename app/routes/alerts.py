"""Price, indicator and setup alerts, their history, and the job that checks them."""
import json

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from .. import alerts, positions
from ..jobs import Job
from ..providers.base import NotFound
from ..web import symbol_or_422


class NewAlert(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    symbol: str
    condition: dict
    repeat: bool = False


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str | None = Field(None, pattern="^(active|paused)$")
    repeat: bool | None = None


class Seen(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[int] = Field(max_length=1000)


def jobs(ctx):
    return [Job("check_alerts", every=300, run=alerts.Engine(ctx).check, delay=30)]


def router(ctx):
    api = APIRouter()
    engine = alerts.Engine(ctx)

    def views(ids=None):
        rows = engine.rows(ids=ids)
        with ctx.db.connect() as con:
            meta = {r["symbol"]: r for r in con.execute("SELECT symbol, name, currency FROM series_meta")}
        out = []
        for a in rows:
            state, info = a.pop("state"), meta.get(a["symbol"])
            waiting = a["status"] == "active" and bool(state.get("waiting"))
            out.append(a | {
                "repeat": bool(a["repeat"]), "name": info and info["name"],
                "description": alerts.describe(a["kind"], a["condition"], info and info["currency"]),
                "already_true": waiting, "note": alerts.WAITING if waiting else state.get("reason"),
                "value": state.get("value"), "as_of": state.get("as_of"), "last_checked_at": state.get("checked_at")})
        return out

    def one(alert_id):
        found = views({alert_id})
        if not found:
            raise HTTPException(404, "No such alert")
        return found[0]

    @api.get("/api/alerts")
    def listing():
        return views()

    @api.post("/api/alerts", status_code=201)
    def create(body: NewAlert):
        symbol = symbol_or_422(body.symbol)
        try:
            rule = alerts.rule(body.kind, body.condition)
        except ValueError as e:
            raise HTTPException(422, str(e))
        try:
            positions.check_symbol(ctx.data, symbol)
        except NotFound:
            raise HTTPException(404, f"No ticker {symbol} was found.")
        bars, meta = engine.fetch(symbol, intraday=body.kind == "price")
        doc = json.dumps({"rule": rule, "state": {}}, sort_keys=True)
        with alerts.LOCK, ctx.db.connect() as con:
            if con.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] >= alerts.MAX_ALERTS:
                raise HTTPException(422, f"There are already {alerts.MAX_ALERTS} alerts. Delete some first.")
            for r in con.execute("SELECT condition FROM alerts WHERE symbol=? AND kind=? AND status='active'",
                                 (symbol, body.kind)):
                if json.loads(r["condition"])["rule"] == rule:
                    raise HTTPException(409, "That alert is already set.")
            alert_id = con.execute(
                "INSERT INTO alerts (kind, symbol, condition, repeat, created_at) VALUES (?,?,?,?,?)",
                (body.kind, symbol, doc, int(body.repeat), ctx.now().isoformat(timespec="seconds"))).lastrowid
        engine.apply(alert_id, bars, meta, reset=True)
        return one(alert_id)

    @api.patch("/api/alerts/{alert_id}")
    def change(alert_id: int, body: Change):
        old = one(alert_id)
        resume = body.status == "active" and old["status"] != "active"
        if resume:
            bars, meta = engine.fetch(old["symbol"], intraday=old["kind"] == "price")
        with alerts.LOCK:
            with ctx.db.connect() as con:
                if body.status:
                    con.execute("UPDATE alerts SET status=? WHERE id=?", (body.status, alert_id))
                if body.repeat is not None:
                    con.execute("UPDATE alerts SET repeat=? WHERE id=?", (int(body.repeat), alert_id))
            if resume:  # start from now: what happened while it was off does not fire
                engine.apply(alert_id, bars, meta, reset=True)
        return one(alert_id)

    @api.delete("/api/alerts/{alert_id}", status_code=204)
    def delete(alert_id: int):
        with alerts.LOCK, ctx.db.connect() as con:
            if not con.execute("DELETE FROM alerts WHERE id=?", (alert_id,)).rowcount:
                raise HTTPException(404, "No such alert")

    @api.post("/api/alerts/check")
    def check_now():
        return engine.check()

    @api.get("/api/alerts/events")
    def events(unseen: bool = False, limit: int = Query(50, ge=1, le=500), before: int | None = None):
        where, args = [], []
        if unseen:
            where.append("e.seen_at IS NULL")
        if before is not None:
            where.append("e.id < ?")
            args.append(before)
        sql = ("SELECT e.*, a.symbol FROM alert_events e JOIN alerts a ON a.id = e.alert_id"
               + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY e.id DESC LIMIT ?")
        with ctx.db.connect() as con:
            return [dict(r) for r in con.execute(sql, (*args, limit))]

    @api.post("/api/alerts/events/seen", status_code=204)
    def seen(body: Seen):
        at = ctx.now().isoformat(timespec="seconds")
        with ctx.db.connect() as con:
            con.executemany("UPDATE alert_events SET seen_at=? WHERE id=? AND seen_at IS NULL",
                            [(at, i) for i in body.ids])

    return api
