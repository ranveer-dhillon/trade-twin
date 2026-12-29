"""Replay sessions and practice orders. The server holds the cursor and sends nothing later than it."""
import json
import random
import threading
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from .. import bars as bars_mod, replay, signals
from ..listings import UNIVERSE
from ..web import symbol_or_422

SESSION, RESULTS = "replay.session", "replay.results"
KEPT = 100  # finished practice sessions remembered
LEAD = 60  # a random start leaves at least this many bars to play


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)


class NewSession(Strict):
    symbol: str | None = None
    market: Literal["US", "TSX"] = "US"  # for a random ticker
    start: date | None = Field(None, alias="from")
    hidden: bool = False
    capital: float = Field(100_000, ge=1000, le=1e9)
    risk_pct: float = Field(1.0, gt=0, le=10)
    fee: float = Field(5.0, ge=0, le=1000)
    slippage_pct: float = Field(0.1, ge=0, le=5)


class Step(Strict):
    bars: int = Field(1, ge=1, le=20)


class Order(Strict):
    stop: float = Field(gt=0, le=1e7)
    target: float | None = Field(None, gt=0, le=1e7)


def router(ctx):
    api = APIRouter()
    lock = threading.RLock()

    def read(key):
        with ctx.db.connect() as con:
            row = con.execute("SELECT value FROM ui_state WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else None

    def write(key, value):
        with ctx.db.connect() as con:
            con.execute("INSERT OR REPLACE INTO ui_state VALUES (?,?,?)",
                        (key, json.dumps(value, allow_nan=False), ctx.now().isoformat(timespec="seconds")))

    def history(symbol):
        """(completed downloaded bars, meta); never fetches."""
        cached = ctx.data.cached(symbol)
        if not cached:
            raise HTTPException(404, f"No prices are downloaded for {symbol}. Use Download all lists "
                                     "on the Data page, or open its chart once.")
        frame, meta = cached
        frame = bars_mod.completed(frame, symbol, meta["fetched_at"])
        if len(frame) < 2:
            raise HTTPException(404, f"{symbol} has too little history to replay.")
        return frame, meta

    def multiple():
        return ctx.settings().breakout_volume_multiple

    def seen(state, frame, meta):
        return replay.view(state, frame, multiple(), meta["name"] or UNIVERSE.get(state["symbol"], {}).get("name"))

    def current():
        state = read(SESSION)
        if not state:
            raise HTTPException(404, "No replay is running. Start one first.")
        return state, *history(state["symbol"])

    def remember(state):
        """A session's practice trades go to the results list once, when it ends."""
        if not state["trades"]:
            return
        done = read(RESULTS) or []
        done.insert(0, {"at": ctx.now().isoformat(timespec="seconds"), "symbol": state["symbol"],
                        "from": state["start"], "to": state["cursor"], "currency": state["currency"],
                        **replay.totals(state)})
        write(RESULTS, done[:KEPT])

    def change(act):
        with lock:
            state, frame, meta = current()
            was_finished = state["finished"]
            act(state, frame)
            if state["finished"] and not was_finished:
                remember(state)
            write(SESSION, state)
            return seen(state, frame, meta)

    def running(state):
        if state["finished"]:
            raise HTTPException(409, "This replay has ended. Start a new one.")

    def pick(body):
        if body.symbol:
            symbol = symbol_or_422(body.symbol)
            return symbol, *history(symbol)
        with ctx.db.connect() as con:
            have = [r[0] for r in con.execute(
                "SELECT symbol FROM bars GROUP BY symbol HAVING COUNT(*) >= ?", (signals.WARMUP + LEAD,))]
        have = [s for s in have if UNIVERSE.get(s, {}).get("market") == body.market]
        if not have:
            raise HTTPException(404, f"No {body.market} ticker has enough downloaded history. "
                                     "Use Download all lists on the Data page.")
        symbol = random.choice(have)
        return symbol, *history(symbol)

    @api.get("/api/replay/session")
    def session():
        with lock:
            if not read(SESSION):
                return {"active": False}
            state, frame, meta = current()
            return seen(state, frame, meta)

    @api.post("/api/replay/session", status_code=201)
    def start(body: NewSession):
        with lock:
            symbol, frame, meta = pick(body)
            if body.start:
                index = replay.at(frame, body.start.isoformat())
                if index < 20:
                    raise HTTPException(422, f"{symbol} prices start on {frame.index[0]}. Choose a later date.")
                if index >= len(frame) - 1:
                    raise HTTPException(422, f"There is nothing to play after that date. "
                                             f"The last bar is {frame.index[-1]}.")
            else:
                low = min(signals.WARMUP, len(frame) - 2)
                index = random.randint(low, max(low, len(frame) - 1 - LEAD))
            old = read(SESSION)
            if old and not old["finished"]:
                try:
                    replay.finish(old, history(old["symbol"])[0])
                    remember(old)
                except HTTPException:
                    pass  # its prices are gone: nothing left to close against
            state = replay.new_session(frame, symbol, meta["currency"], index,
                                       **body.model_dump(include={"capital", "risk_pct", "fee",
                                                                  "slippage_pct", "hidden"}))
            write(SESSION, state)
            return seen(state, frame, meta)

    @api.post("/api/replay/session/step")
    def advance(body: Step):
        def act(state, frame):
            running(state)
            for _ in range(body.bars):
                if not replay.step(state, frame):
                    break
                if state["event"]:
                    break
        return change(act)

    @api.post("/api/replay/session/order")
    def order(body: Order):
        def act(state, frame):
            running(state)
            i = replay.at(frame, state["cursor"])
            close = float(frame.close.iloc[i])
            if state["position"]:
                raise HTTPException(409, "A practice position is already open.")
            if i >= len(frame) - 1:
                raise HTTPException(409, "This is the last bar, so an order cannot fill.")
            if body.stop >= close:
                raise HTTPException(422, f"The stop must be below the current close of {close:.2f}.")
            if body.target is not None and body.target <= close:
                raise HTTPException(422, f"The target must be above the current close of {close:.2f}.")
            state["order"] = {"stop": body.stop, "target": body.target, "placed": state["cursor"]}
            state["event"] = None
        return change(act)

    @api.delete("/api/replay/session/order")
    def withdraw():
        def act(state, frame):
            running(state)
            state["order"], state["exit_order"], state["event"] = None, False, None
        return change(act)

    @api.post("/api/replay/session/exit")
    def sell():
        def act(state, frame):
            running(state)
            if not state["position"]:
                raise HTTPException(409, "No practice position is open.")
            state["exit_order"], state["event"] = True, None
        return change(act)

    @api.post("/api/replay/session/finish")
    def end():
        return change(replay.finish)

    @api.get("/api/replay/results")
    def results():
        return read(RESULTS) or []

    @api.delete("/api/replay/results", status_code=204)
    def clear():
        with lock:
            write(RESULTS, [])

    @api.get("/api/replay/{sym}")
    def bars_to(sym: str, end: date, count: int = Query(replay.SHOWN, ge=1, le=replay.SHOWN)):
        symbol = symbol_or_422(sym)
        frame, meta = history(symbol)
        i = replay.at(frame, end.isoformat())
        if i < 0:
            raise HTTPException(422, f"{symbol} prices start on {frame.index[0]}.")
        bars, rules, _ = replay.chart(frame.iloc[:i + 1], multiple())
        return {"symbol": symbol, "currency": meta["currency"], "bars": bars[-count:], "signals": rules,
                "next": i < len(frame) - 1}

    return api
