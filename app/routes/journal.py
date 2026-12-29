"""One journal entry per trade, with its chart snapshot, and statistics over closed trades."""
import json

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .. import journal
from ..web import symbol_or_422
from .trades import sync_plan

MAX_SNAPSHOT = 2 * 1024 * 1024
PNG = b"\x89PNG\r\n\x1a\n"


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: int | None = None
    setup: str | None = Field(None, max_length=40)
    thesis: str | None = Field(None, max_length=4000)
    review: str | None = Field(None, max_length=4000)
    tags: list[str] | None = Field(None, max_length=20)


def router(ctx):
    api = APIRouter()
    stamp = lambda: ctx.now().isoformat(timespec="seconds")

    def load(con):
        built, executions, plans = journal.load(con)
        trades, loose = journal.attach(built["trades"], journal.entries(con), plans)
        return trades, loose, executions, plans

    def trade_or_404(trades, execution_id):
        trade = journal.find_trade(trades, execution_id)
        if not trade:
            raise HTTPException(404, "No trade with that entry")
        return trade

    @api.get("/api/journal")
    def listing(tag: str | None = None, symbol: str | None = None):
        with ctx.db.connect() as con:
            trades = load(con)[0]
        if symbol:
            wanted = symbol_or_422(symbol)
            trades = [t for t in trades if t["symbol"] == wanted]
        if tag:
            trades = [t for t in trades if t["entry"] and tag.lower() in [x.lower() for x in t["entry"]["tags"]]]
        return sorted(trades, key=lambda t: (t["opened"], t["id"]), reverse=True)

    @api.get("/api/journal/stats")
    def statistics():
        with ctx.db.connect() as con:
            trades, loose = load(con)[:2]
        return {"overall": journal.stats(trades), "by_setup": journal.stats_by_setup(trades),
                "notes_without_trade": [e for e in loose if e["thesis"] or e["review"] or e["has_snapshot"]]}

    @api.get("/api/journal/{execution_id}")
    def detail(execution_id: int):
        with ctx.db.connect() as con:
            trades, _, executions, plans = load(con)
        trade = trade_or_404(trades, execution_id)
        return {"trade": trade, "plan": plans.get(trade["plan_id"] or (trade["entry"] or {}).get("plan_id")),
                "executions": [executions[i] for i in trade["execution_ids"]],
                "plans": [p for p in plans.values() if p["symbol"] == trade["symbol"]]}

    def upsert(con, trade):
        """The entry's row id, creating it on the trade's opening execution."""
        if trade["entry"]:
            return trade["entry"]["id"]
        return con.execute("INSERT INTO journal_entries (execution_id,symbol,plan_id,created_at,updated_at)"
                           " VALUES (?,?,?,?,?)",
                           (trade["id"], trade["symbol"], trade["plan_id"], stamp(), stamp())).lastrowid

    @api.put("/api/journal/{execution_id}")
    def save(execution_id: int, entry: Entry):
        sent = entry.model_dump(exclude_unset=True)
        with ctx.db.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            trades, _, _, plans = load(con)
            trade = trade_or_404(trades, execution_id)
            if sent.get("plan_id") is not None and (plans.get(sent["plan_id"]) or {}).get("symbol") != trade["symbol"]:
                raise HTTPException(422, "That plan is not for this ticker")
            row_id = upsert(con, trade)
            if "tags" in sent:
                sent["tags"] = json.dumps(list(dict.fromkeys(t.strip()[:30] for t in sent["tags"] or [] if t.strip())))
            for column, value in sent.items():  # column names come from the Entry model
                if value is None and column != "plan_id":
                    continue
                con.execute(f"UPDATE journal_entries SET {column}=?, updated_at=? WHERE id=?", (value, stamp(), row_id))
            if "plan_id" in sent:
                old = trade["plan_id"]
                marks = ",".join("?" * len(trade["execution_ids"]))
                con.execute(f"UPDATE executions SET plan_id=? WHERE id IN ({marks})",
                            (sent["plan_id"], *trade["execution_ids"]))
                sync_plan(con, old, stamp())
                sync_plan(con, sent["plan_id"], stamp())
            row = con.execute("SELECT * FROM journal_entries WHERE id=?", (row_id,)).fetchone()
            return journal.entry_dict(row)

    @api.get("/api/journal/{execution_id}/snapshot")
    def get_snapshot(execution_id: int):
        with ctx.db.connect() as con:
            trade = trade_or_404(load(con)[0], execution_id)
            row = trade["entry"] and con.execute("SELECT snapshot FROM journal_entries WHERE id=?",
                                                 (trade["entry"]["id"],)).fetchone()
        if not row or row["snapshot"] is None:
            raise HTTPException(404, "No chart snapshot saved for this trade")
        return Response(row["snapshot"], media_type="image/png")

    @api.put("/api/journal/{execution_id}/snapshot", status_code=204)
    async def put_snapshot(execution_id: int, request: Request):
        if request.headers.get("content-type", "").split(";")[0].strip() != "image/png":
            raise HTTPException(415, "A snapshot must be a PNG image")
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_SNAPSHOT:
                raise HTTPException(413, "The snapshot is larger than 2 MB")
        if not bytes(data).startswith(PNG):
            raise HTTPException(415, "A snapshot must be a PNG image")
        with ctx.db.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row_id = upsert(con, trade_or_404(load(con)[0], execution_id))
            con.execute("UPDATE journal_entries SET snapshot=?, snapshot_type='image/png', updated_at=? WHERE id=?",
                        (bytes(data), stamp(), row_id))

    return api
