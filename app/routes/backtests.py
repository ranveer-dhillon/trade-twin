"""Backtest runs: one at a time, in the background, from downloaded data only."""
import csv
import hashlib
import io
import json
import logging
import threading
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from .. import backtest, bars as bars_mod, market_clock as clock, signals
from ..listings import BENCHMARK, LISTS, UNIVERSE, market_of
from ..web import symbol_or_422

log = logging.getLogger(__name__)

QUICK = 2.0  # seconds a request waits before answering that the run is still going
MAX_SYMBOLS = 1000
CSV_COLUMNS = ("symbol", "setup", "signal_date", "entry_date", "entry", "stop", "target", "shares",
               "exit_date", "exit", "exit_reason", "hold", "fees", "pnl", "r")
# named here because the request has a field called `list`
Tickers = list[str]
Setups = list[Literal["pullback", "breakout"]]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)

    list: str | None = None  # "tsx", "sp500" or "watchlist:<id>"
    symbols: Tickers | None = Field(None, max_length=MAX_SYMBOLS)
    market: Literal["US", "TSX"] | None = None  # picks one market out of a mixed list
    setups: Setups = Field(min_length=1)
    start: date | None = Field(None, alias="from")
    end: date | None = Field(None, alias="to")
    stop_atr: float = Field(2.0, ge=0.25, le=10)
    target_r: float = Field(2.0, ge=0.25, le=20)
    max_hold: int = Field(20, ge=1, le=250)
    trend_exit: bool = False
    capital: float = Field(100_000, ge=1000, le=1e9)
    risk_pct: float = Field(1.0, gt=0, le=10)
    max_positions: int = Field(10, ge=1, le=100)
    fee: float = Field(5.0, ge=0, le=1000)
    slippage_pct: float = Field(0.1, ge=0, le=5)
    oos_pct: float = Field(30, ge=0, le=90)
    volume_multiple: float | None = Field(None, ge=1, le=10)


def safe_cell(v):
    """Text that a spreadsheet would run as a formula gets a leading quote."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def trades_csv(trades):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(CSV_COLUMNS)
    w.writerows([safe_cell(t.get(k)) for k in CSV_COLUMNS] for t in trades)
    return out.getvalue()


class Runner:
    def __init__(self, ctx):
        self.ctx, self.lock, self.cancel = ctx, threading.Lock(), threading.Event()
        self.state = {"running": False, "stage": None, "done": 0, "total": 0, "run_id": None, "error": None}
        self.thread = None

    # -- which tickers ----------------------------------------------------------
    def symbols(self, r: Request):
        if r.symbols:
            found, label = [symbol_or_422(s) for s in r.symbols], None
        elif r.list in LISTS:
            found, label = [s for s, u in UNIVERSE.items() if u["list"] == r.list], LISTS[r.list][1]
        elif r.list and r.list.startswith("watchlist:") and r.list[10:].isdigit():
            with self.ctx.db.connect() as con:
                row = con.execute("SELECT name FROM watchlists WHERE id=?", (int(r.list[10:]),)).fetchone()
                found = [x[0] for x in con.execute(
                    "SELECT symbol FROM watchlist_items WHERE watchlist_id=?", (int(r.list[10:]),))]
            if not row:
                raise HTTPException(404, "No such watchlist")
            label = row["name"]
        else:
            raise HTTPException(422, "Choose a list or enter tickers.")
        found = [s for s in dict.fromkeys(found) if not s.startswith("^")]
        if r.market:
            found = [s for s in found if market_of(s) == r.market]
        if not found:
            raise HTTPException(422, "No tickers to test. Indexes cannot be traded.")
        markets = {market_of(s) for s in found}
        if len(markets) > 1:
            raise HTTPException(422, "This mixes US and TSX tickers. A run uses one currency: choose a market.")
        market = markets.pop()
        label = label or (", ".join(found[:3]) + (f" and {len(found) - 3} more" if len(found) > 3 else ""))
        return found, market, label

    def _downloaded(self):
        with self.ctx.db.connect() as con:
            return {r[0] for r in con.execute("SELECT symbol FROM series_meta")}

    # -- the run --------------------------------------------------------------------
    def start(self, r: Request):
        symbols, market, label = self.symbols(r)
        if r.start and r.end and r.start >= r.end:
            raise HTTPException(422, "The start date must be before the end date.")
        have = self._downloaded()
        missing = [s for s in symbols if s not in have]
        if len(missing) == len(symbols):
            raise HTTPException(422, "No prices are downloaded for these tickers. Use Download all lists on "
                                     "the Data page, or open a ticker's chart once, then run again.")
        with self.lock:
            if self.state["running"]:
                raise HTTPException(409, "A backtest is already running. Wait for it or cancel it.")
            self.cancel.clear()
            self.state = {"running": True, "stage": "Reading prices", "done": 0, "total": len(symbols),
                          "run_id": None, "error": None}
            self.thread = threading.Thread(target=self._work, args=(r, symbols, missing, market, label), daemon=True)
            self.thread.start()

    def _work(self, r, symbols, missing, market, label):
        try:
            self.state["run_id"] = self._run(r, symbols, missing, market, label)
        except backtest.Cancelled:
            self.state["error"] = "Cancelled. Nothing was saved."
        except ValueError as e:
            self.state["error"] = str(e)
        except Exception as e:
            log.exception("Backtest failed")
            self.state["error"] = f"The run failed: {type(e).__name__}. The terminal window has the details."
        finally:
            self.state["running"] = False

    def _step(self, stage, done, total):
        if self.cancel.is_set():
            raise backtest.Cancelled
        self.state.update(stage=stage, done=done, total=total)

    def _bars(self, symbol):
        cached = self.ctx.data.cached(symbol)
        if not cached:
            return None
        frame, meta = cached
        return bars_mod.completed(frame, symbol, meta["fetched_at"])

    def _run(self, r, symbols, missing, market, label):
        code = "XTSE" if market == "TSX" else "XNYS"
        multiple = r.volume_multiple or self.ctx.settings().breakout_volume_multiple
        frames, short = {}, []
        for n, symbol in enumerate(s for s in symbols if s not in missing):
            self._step("Reading prices", n, len(symbols) - len(missing))
            frame = self._bars(symbol)
            if frame is not None and len(frame) > signals.WARMUP:
                frames[symbol] = frame
            else:
                short.append(symbol)
        if not frames:
            raise ValueError(f"None of these tickers has more than {signals.WARMUP} days of history, "
                             "which the 200-day average needs.")
        last = max(f.index[-1] for f in frames.values())
        end = min(last, r.end.isoformat()) if r.end else last
        requested = r.start and r.start.isoformat()
        start = backtest.start_date(frames, requested)
        calendar = clock.calendar(code)
        sessions = [d.strftime("%Y-%m-%d") for d in
                    calendar.sessions_in_range(max(start, calendar.first_session.strftime("%Y-%m-%d")), end)] \
            if start <= end else []
        if len(sessions) < 20:
            raise ValueError(f"Fewer than 20 trading days between {start} and {end}. Signals need "
                             f"{signals.WARMUP} days of history first: choose a later end or an earlier start.")

        prepared = {}
        for n, (symbol, frame) in enumerate(frames.items()):
            self._step("Judging setups", n, len(frames))
            prepared[symbol] = backtest.prepare(frame.loc[:end], r.setups, multiple)
        p = r.model_dump(mode="json", include={"capital", "risk_pct", "max_positions", "stop_atr", "target_r",
                                                "max_hold", "trend_exit", "fee", "slippage_pct"})
        result = backtest.simulate(prepared, sessions, p,
                                   lambda done: self._step("Simulating", done, len(sessions)))
        luck = backtest.selection_luck(
            prepared, sessions, p, result, r.oos_pct,
            lambda n: self._step("Checking selection luck", n, backtest.SEEDS))
        self._step("Comparing with buy and hold", 0, 1)
        holds = backtest.buy_hold(backtest.tradable(frames), sessions, r.capital, r.slippage_pct)
        index_symbol, index_name = BENCHMARK[code]
        index = self._bars(index_symbol)
        benchmark = benchmark_reason = None
        if index is None or not len(index) or index.index[0] > sessions[0] or index.index[-1] < sessions[-1]:
            benchmark_reason = (f"{index_name} prices do not cover this period. "
                                f"Open the {index_symbol} chart once to download them, then run again.")
        else:
            benchmark = backtest.buy_hold({index_symbol: index}, sessions, r.capital, 0)
        out = backtest.report(sessions, result, r.capital, r.oos_pct, holds, benchmark)

        currency = "CAD" if market == "TSX" else "USD"
        params = r.model_dump(mode="json", by_alias=True) | {"volume_multiple": multiple, "market": market}
        key = hashlib.sha1(",".join(sorted(symbols)).encode()).hexdigest()
        stats = out["stats"]
        runs = self._count(f"backtest_count:{key}")
        summary = {k: stats["all"][k] for k in ("return_pct", "max_drawdown_pct", "trades", "avg_r", "win_rate")}
        summary |= {"buy_hold_return_pct": stats["all"]["buy_hold"]["return_pct"],
                    "out_of_sample_return_pct": (stats["out_of_sample"] or {}).get("return_pct")}
        # with nothing skipped, every order gives the run's own figure
        for key, name in (("all", "typical_return_pct"), ("out_of_sample", "typical_out_of_sample_return_pct")):
            summary[name] = (luck[key] or {}).get("median") if luck["runs"] else (stats[key] or {}).get("return_pct")
        out |= {"luck": luck, "currency": currency, "market": market, "label": label, "runs_on_same_tickers": runs,
                "benchmark": {"symbol": index_symbol, "name": index_name, "reason": benchmark_reason},
                "symbols": {"tested": len(frames), "asked": len(symbols), "missing": missing, "short": short},
                "data_end": last,
                "warnings": warnings(r, out, frames, sessions, requested, currency, missing, short, runs)}
        record = {"params": params, "label": label, "summary": summary, "tested": len(frames),
                  "from": sessions[0], "to": sessions[-1], "currency": currency}
        with self.ctx.db.connect() as con:
            run_id = con.execute("INSERT INTO backtest_runs (created_at, params, result) VALUES (?,?,?)",
                                 (self._at(), json.dumps(record), json.dumps(out, allow_nan=False))).lastrowid
        return run_id

    def _at(self):
        return self.ctx.now().isoformat(timespec="seconds")

    def _count(self, key):
        """Counted apart from the saved runs, so deleting one does not hide that it was tried."""
        with self.ctx.db.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT value FROM kv_cache WHERE key=?", (key,)).fetchone()
            n = (json.loads(row["value"]) if row else 0) + 1
            con.execute("INSERT OR REPLACE INTO kv_cache VALUES (?,?,?,?)", (key, json.dumps(n), "backtest", self._at()))
        return n

    def load(self, run_id):
        with self.ctx.db.connect() as con:
            row = con.execute("SELECT * FROM backtest_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise HTTPException(404, "No such saved run")
        record = json.loads(row["params"])
        return {"id": row["id"], "created_at": row["created_at"], "params": record["params"],
                **json.loads(row["result"])}


def plural(n, one, many=None):
    return f"{n} {one if n == 1 else many or one + 's'}"


def warnings(r, out, frames, sessions, requested, currency, missing, short, runs):
    stats, found = out["stats"], []
    found.append("Survivorship: the lists hold today's members only. Companies that were removed or delisted "
                 "are absent, so results look better than they would have been.")
    if stats["counts"]["no_slot"] or stats["counts"]["no_cash"]:
        found.append("Ranking by past return combined with today's index members flatters results: strong past "
                     "performers are why many of them are in the index now.")
    found.append(f"One market per run, all amounts in {currency}. No exchange rate is applied, so a change "
                 "in the Canadian dollar is not counted." if currency == "USD" else
                 f"All amounts are in {currency}.")
    found.append("Prices are adjusted for splits but not for dividends. Dividends are not added to the setups "
                 "or to buy and hold, and an ex-dividend drop can set off a stop.")
    found.append("Fill assumptions: a gap through a stop or target fills at the open; if one day touches both, "
                 "the stop is taken first; orders fill completely; slippage applies to every fill.")
    if stats["all"]["trades"] < 30:
        found.append(f"Only {plural(stats['all']['trades'], 'trade')}. That is too few to judge a setup.")
    elif stats["out_of_sample"] and stats["out_of_sample"]["trades"] < 30:
        found.append(f"Only {plural(stats['out_of_sample']['trades'], 'out-of-sample trade')}. Read that column with caution.")
    if len(sessions) < 504:
        found.append(f"Short history: {len(sessions)} trading days, one kind of market at most.")
    if requested and requested < sessions[0]:
        found.append(f"Started on {sessions[0]}, not {requested}: the 200-day average needs "
                     f"{signals.WARMUP} days of history first.")
    c = stats["counts"]
    if c["no_slot"] or c["no_cash"]:
        found.append(f"Only {c['taken']} of {c['signals']} signals were bought: {c['no_slot']} found all "
                     f"{r.max_positions} slots full, {c['no_cash']} lacked cash for at least half the size your "
                     f"risk asks for. Higher {backtest.RANK_BARS}-day return went first, then ticker order. With "
                     "most signals skipped, a small change to the settings can change the result a lot.")
    found.append(f"Fees came to {stats['fees_paid']:,.0f} {currency} and are in the results; spreads beyond the "
                 "slippage setting, borrowing and taxes are not.")
    late = backtest.joined_later(frames, sessions)
    if late:
        named = ", ".join(f"{s} {day}" if day else f"{s} not in this period" for day, s in late[:8])
        found.append(f"Buy and hold buys a ticker only once the setups could have: after {signals.WARMUP} days of "
                     f"its history. Until then its share waits in cash. Joined later ({len(late)}): {named}"
                     f"{f' and {len(late) - 8} more' if len(late) > 8 else ''}.")
    stale = sum(f.index[-1] < sessions[-1] for f in frames.values())
    if stale:
        found.append(f"{plural(stale, 'ticker has', 'tickers have')} prices that end before {sessions[-1]}.")
    if missing:
        found.append(f"{plural(len(missing), 'ticker has', 'tickers have')} no downloaded prices and "
                     f"{'was' if len(missing) == 1 else 'were'} left out. Use Download all lists on the Data page.")
    if short:
        found.append(f"{plural(len(short), 'ticker has', 'tickers have')} too little history and "
                     f"{'was' if len(short) == 1 else 'were'} left out.")
    if runs > 1:
        found.append(f"This is run {runs} on these tickers. Settings chosen after seeing earlier results fit the "
                     "past, out-of-sample figures included.")
    return found


def router(ctx):
    api = APIRouter()
    runner = Runner(ctx)

    @api.get("/api/backtests/options")
    def options():
        have = runner._downloaded()
        lists = [{"value": key, "label": name, "market": market,
                  "symbols": sum(u["list"] == key for u in UNIVERSE.values()),
                  "downloaded": sum(u["list"] == key and s in have for s, u in UNIVERSE.items())}
                 for key, (market, name) in LISTS.items()]
        with ctx.db.connect() as con:
            for w in con.execute("SELECT id, name FROM watchlists ORDER BY position, id"):
                items = [x[0] for x in con.execute("SELECT symbol FROM watchlist_items WHERE watchlist_id=?", (w["id"],))]
                lists.append({"value": f"watchlist:{w['id']}", "label": w["name"], "market": None,
                              "symbols": len(items), "downloaded": sum(s in have for s in items)})
        s = ctx.settings()
        return {"lists": lists, "defaults": Request(setups=["pullback"]).model_dump(mode="json", by_alias=True)
                | {"setups": s.setups, "risk_pct": s.risk_per_trade_pct, "max_hold": s.holding_sessions,
                   "volume_multiple": s.breakout_volume_multiple}}

    @api.post("/api/backtests", status_code=201)
    def run(body: Request):
        runner.start(body)
        runner.thread.join(QUICK)
        if runner.state["running"]:
            return JSONResponse(runner.state, 202)
        if runner.state["error"]:
            raise HTTPException(422, runner.state["error"])
        return runner.load(runner.state["run_id"])

    @api.get("/api/backtests/job")
    def job():
        return runner.state

    @api.delete("/api/backtests/job", status_code=204)
    def cancel():
        runner.cancel.set()

    @api.get("/api/backtests")
    def saved():
        with ctx.db.connect() as con:
            rows = con.execute("SELECT id, created_at, params FROM backtest_runs ORDER BY id DESC LIMIT 200").fetchall()
        return [{"id": r["id"], "created_at": r["created_at"], **json.loads(r["params"])} for r in rows]

    @api.get("/api/backtests/{run_id}")
    def one(run_id: int):
        return runner.load(run_id)

    @api.get("/api/backtests/{run_id}/trades.csv")
    def download(run_id: int):
        return Response(trades_csv(runner.load(run_id)["trades"]), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="backtest-{run_id}-trades.csv"'})

    @api.delete("/api/backtests/{run_id}", status_code=204)
    def delete(run_id: int):
        with ctx.db.connect() as con:
            if not con.execute("DELETE FROM backtest_runs WHERE id=?", (run_id,)).rowcount:
                raise HTTPException(404, "No such saved run")

    return api
