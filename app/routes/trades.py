"""Executions, open positions, portfolio heat, stock splits and broker import."""
import json
from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .. import importers, journal, money, plans as plans_mod, positions, splits
from ..jobs import Job
from ..listings import UNIVERSE
from ..providers import reference
from ..providers.base import NotFound, ProviderError
from ..web import symbol_or_422

SOURCES = [("yahoo_splits", "Stock splits for tickers you have traded",
            "Unofficial Yahoo endpoint, no login. Checked daily so recorded trades can be compared with split-adjusted prices.")]
MAX_NEW_LOOKUPS = 40  # unknown tickers checked over the network in one import


class Execution(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    symbol: str
    date: date
    side: Literal["entry", "exit"]
    price: float
    shares: float
    fees: float = 0.0
    plan_id: int | None = None
    note: str = Field("", max_length=500)


class Mapping(BaseModel):
    model_config = ConfigDict(extra="forbid")
    columns: dict[str, str] = {}
    date_format: Literal["mdy", "dmy"] | None = None
    default_currency: Literal["CAD", "USD"] | None = None
    symbols: dict[str, str] = {}


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv: str | None = None
    csv_base64: str | None = None  # the file's bytes, so the server can tell UTF-8 from cp1252
    mapping: Mapping | None = None
    source: str = Field("CSV file", max_length=200)


class SplitChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    execution_ids: list[int] = Field(min_length=1, max_length=500)


def list_executions(db, symbol):
    with db.connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM executions WHERE symbol=? ORDER BY date, id", (symbol,))]


def sync_plan(con, plan_id, now):
    """A linked plan is open while its trade holds shares and closed once it does not."""
    if plan_id is None:
        return
    built, _, plans = journal.load(con)
    plan = plans.get(plan_id)
    if not plan or plan["status"] == "cancelled":
        return
    linked = [t for t in built["trades"] if t["plan_id"] == plan_id]
    status = "open" if any(t["closed"] is None for t in linked) else "closed" if linked else "planned"
    if status != plan["status"]:
        con.execute("UPDATE trade_plans SET status=?, updated_at=? WHERE id=?", (status, now, plan_id))


def _symbols(con):
    return [r["symbol"] for r in con.execute("SELECT DISTINCT symbol FROM executions ORDER BY symbol")]


def router(ctx):
    api = APIRouter()
    stamp = lambda: ctx.now().isoformat(timespec="seconds")

    # -- splits ----------------------------------------------------------------
    def split_issues(con, symbols=None):
        symbols = symbols or _symbols(con)
        known, done = splits.cached(con, symbols), splits.handled(con)
        today = ctx.now().date().isoformat()
        out = []
        for symbol in symbols:
            rows = [dict(r) for r in con.execute("SELECT * FROM executions WHERE symbol=?", (symbol,))]
            if not rows:
                continue
            cached = ctx.data.cached(symbol)
            bars, meta = cached if cached else (None, None)

            def day_range(day, bars=bars):
                if bars is None:
                    return None
                upto = bars.loc[:day]
                if not len(upto) or (date.fromisoformat(day) - date.fromisoformat(upto.index[-1])).days > 4:
                    return None
                return float(upto.low.iloc[-1]), float(upto.high.iloc[-1])

            out += splits.review(rows, known.get(symbol, []), day_range,
                                 meta["fetched_at"][:10] if meta else None, today, done)
        return out

    def check_splits(symbols):
        errors = []
        for symbol in symbols:
            try:
                splits.refresh(ctx.data, symbol)
            except ProviderError as e:
                errors.append(f"{symbol}: {e}")
        return errors

    def split_state():
        with ctx.db.connect() as con:
            symbols = _symbols(con)
            issues = split_issues(con, symbols)
            unchecked = [s for s in symbols if s not in splits.cached(con, symbols)]
        return {"issues": issues, "unchecked": unchecked}

    @api.get("/api/splits")
    def get_splits():
        return split_state()

    @api.post("/api/splits/check")
    def check_now():
        with ctx.db.connect() as con:
            symbols = _symbols(con)
        errors = check_splits(symbols)
        return split_state() | {"errors": errors}

    @api.post("/api/splits/{raw}/apply")
    def apply_split(raw: str, choice: SplitChoice):
        """Restate the chosen executions, and the plans linked to them, in post-split units."""
        symbol = symbol_or_422(raw)
        with ctx.db.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            issues = {i["execution_id"]: i for i in split_issues(con, [symbol]) if i["status"] != "far_price"}
            if set(choice.execution_ids) - set(issues):
                raise HTTPException(422, "Some of those entries no longer need a split adjustment. Reload and check again.")
            rows = [dict(r) for r in con.execute("SELECT * FROM executions WHERE symbol=?", (symbol,))]
            before = positions.oversold(rows)
            changed_plans, occurrences = {}, {}
            for r in rows:
                if r["id"] not in issues:
                    continue
                if r["id"] not in choice.execution_ids:
                    continue
                issue = issues[r["id"]]
                last = issue["splits"][-1]["date"]
                note = f"Adjusted for a split (was {r['shares']:g} at {r['price']:g}). {r['note']}"[:500].strip()
                key = importers.key_of(r)
                # Keep the as-traded identity, so importing the same file again still finds this fill.
                n = occurrences[key] = occurrences.get(key, -1) + 1
                print_ = r["fingerprint"] or importers.fingerprint(key, n)
                if not r["fingerprint"] and con.execute("SELECT 1 FROM executions WHERE fingerprint=?", (print_,)).fetchone():
                    print_ = None
                con.execute("UPDATE executions SET price=?, shares=?, note=?, fingerprint=? WHERE id=?",
                            (issue["new_price"], issue["new_shares"], note, print_, r["id"]))
                r["price"], r["shares"] = issue["new_price"], issue["new_shares"]
                splits.mark(con, r["id"], split=last)
                if r["plan_id"]:
                    changed_plans[r["plan_id"]] = issue
            if positions.oversold(rows) > before + positions.EPS:
                raise HTTPException(422, "Adjusting only these would leave exits larger than entries. "
                                         "Select every entry and exit from before the split.")
            for plan_id, issue in changed_plans.items():
                _adjust_plan(con, plan_id, issue["splits"], stamp())
        return split_state()

    def _adjust_plan(con, plan_id, applied, now):
        plan = journal.plan_rows(con).get(plan_id)
        if not plan:
            return
        key = f"plan_split:{plan_id}"
        row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        done = json.loads(row["value"]) if row else plan["created_at"][:10]
        new = [s for s in applied if s["date"] > done]  # a plan made after the split is already in new units
        if not new:
            return
        f = 1.0
        for s in new:
            f *= s["ratio"]
        con.execute("UPDATE trade_plans SET entry=?, stop=?, targets=?, shares=?, updated_at=? WHERE id=?",
                    (plan["entry"] / f, plan["stop"] / f, json.dumps([t / f for t in plan["targets"]]),
                     None if plan["shares"] is None else plan["shares"] * f, now, plan_id))
        first = journal.initial_stops(con).get(plan_id)
        if first:
            con.execute("UPDATE settings SET value=? WHERE key=?", (str(first / f), f"initial_stop:{plan_id}"))
        con.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, json.dumps(new[-1]["date"])))

    @api.post("/api/splits/{raw}/dismiss", status_code=204)
    def dismiss_split(raw: str, choice: SplitChoice):
        """The user says these prices are right as recorded."""
        symbol = symbol_or_422(raw)
        with ctx.db.connect() as con:
            for issue in split_issues(con, [symbol]):
                if issue["execution_id"] in choice.execution_ids:
                    values = {"price_ok": True} if issue["status"] == "far_price" else {"split": issue["splits"][-1]["date"]}
                    splits.mark(con, issue["execution_id"], **values)

    # -- executions -------------------------------------------------------------
    def rate_fields(currency, day):
        found = money.on_date(ctx.db, ctx.data, currency, day) if currency else None
        return (found[0], found[1]) if found else (None, None)

    @api.post("/api/executions", status_code=201)
    def add_execution(e: Execution):
        symbol = symbol_or_422(e.symbol)
        new = {"symbol": symbol, "date": e.date.isoformat(), "side": e.side, "price": e.price,
               "shares": e.shares, "fees": e.fees}
        positions.check_symbol(ctx.data, symbol)

        def check(con):
            old = [dict(r) for r in con.execute("SELECT * FROM executions WHERE symbol=?", (symbol,))]
            try:
                positions.validate_execution(new, old, ctx.now().date())
            except ValueError as error:
                message = str(error)
                known = splits.cached(con, [symbol]).get(symbol, [])
                if e.side == "exit" and any(s["date"] <= new["date"] for s in known) and old:
                    message += " If the shares split since you bought, adjust the older entries first (Plans, Portfolio)."
                raise HTTPException(422, message)
            if e.plan_id is not None:
                plan = con.execute("SELECT symbol FROM trade_plans WHERE id=?", (e.plan_id,)).fetchone()
                if not plan or plan["symbol"] != symbol:
                    raise HTTPException(422, "That plan is not for this ticker")

        with ctx.db.connect() as con:
            check(con)  # before any network call for the rate
        currency = plans_mod.currency_of(ctx, symbol)
        rate, rate_date = rate_fields(currency, new["date"])
        with ctx.db.connect() as con:
            con.execute("BEGIN IMMEDIATE")  # two exits at once must not both pass the oversell check
            check(con)
            plan_id = e.plan_id
            if plan_id is None and e.side == "exit":  # an exit belongs to the plan of the trade it closes
                built = journal.load(con)[0]
                plan_id = next((t["plan_id"] for t in built["positions"] if t["symbol"] == symbol), None)
            cur = con.execute("INSERT INTO executions (symbol,date,side,price,shares,note,fees,plan_id,currency,"
                              "fx_to_cad,fx_date) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                              (symbol, new["date"], e.side, e.price, e.shares, e.note, e.fees, plan_id,
                               currency, rate, rate_date))
            splits.forget(con, cur.lastrowid)
            sync_plan(con, plan_id, stamp())
        return {"id": cur.lastrowid}

    @api.get("/api/executions")
    def executions(symbol: str | None = None):
        if symbol:
            return list_executions(ctx.db, symbol_or_422(symbol))
        with ctx.db.connect() as con:
            return [dict(r) for r in con.execute("SELECT * FROM executions ORDER BY date DESC, id DESC LIMIT 500")]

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
            trade = journal.find_trade(journal.load(con)[0]["trades"], execution_id)
            # Notes follow the trade: move them to another of its executions before this one goes.
            other = next((i for i in (trade or {}).get("execution_ids", []) if i != execution_id), None)
            if other and not con.execute("SELECT 1 FROM journal_entries WHERE execution_id=?", (other,)).fetchone():
                con.execute("UPDATE journal_entries SET execution_id=? WHERE execution_id=?", (other, execution_id))
            con.execute("DELETE FROM executions WHERE id=?", (execution_id,))
            splits.forget(con, execution_id)  # SQLite may reuse the id
            sync_plan(con, row["plan_id"], stamp())

    # -- positions and heat ------------------------------------------------------
    def portfolio():
        with ctx.db.connect() as con:
            built, _, plans = journal.load(con)
            issues = split_issues(con)
        open_ = built["positions"]
        flags = {i["symbol"] for i in issues if i["status"] != "far_price"}
        prices = {p["symbol"]: plans_mod.price_info(ctx.data, p["symbol"]) for p in open_}
        settings = ctx.settings()
        currencies = [p["currency"] or (prices[p["symbol"]] or {}).get("currency") for p in open_]
        fx = plans_mod.rates(ctx.data, settings.account_currency, "CAD", *[c for c in currencies if c])
        return built, plans, prices, settings, fx, flags, issues

    @api.get("/api/positions")
    def get_positions():
        built, plans, prices, settings, fx, flags, issues = portfolio()
        by_symbol = {r["symbol"]: r for r in plans_mod.heat(built["positions"], plans, prices, fx, settings, flags)["positions"]}
        open_ = [{k: v for k, v in t.items() if k != "matches"} | by_symbol[t["symbol"]] for t in built["positions"]]
        return {"positions": open_, "warnings": built["warnings"], "split_issues": issues,
                "account_currency": settings.account_currency,
                "trades": [{k: v for k, v in t.items() if k != "matches"} for t in built["trades"]]}

    @api.get("/api/heat")
    def get_heat():
        built, plans, prices, settings, fx, flags, issues = portfolio()
        out = plans_mod.heat(built["positions"], plans, prices, fx, settings, flags)
        series = {p["symbol"]: s for p in built["positions"]
                  if p["symbol"] not in flags and (s := plans_mod.completed_closes(ctx.data, p["symbol"])) is not None}
        pairs = plans_mod.correlation(series)
        out["correlation"] = pairs
        out["warnings"] += plans_mod.correlation_warnings(pairs)
        out["split_issues"] = issues
        out["data_warnings"] = built["warnings"]
        return out

    # -- broker import ------------------------------------------------------------
    def read(request: ImportRequest):
        try:
            text = importers.decode(request.csv, request.csv_base64)
            return importers.parse(text, request.mapping.model_dump() if request.mapping else None)
        except ValueError as e:
            raise HTTPException(422, str(e))

    def resolve_symbols(parsed):
        """Check each new ticker exists and that the file's currency is the listing's."""
        looked_up, result = 0, {}
        with ctx.db.connect() as con:
            metas = {r["symbol"]: r["currency"] for r in con.execute("SELECT symbol, currency FROM series_meta")}
        for row in parsed["rows"]:
            if row["status"] != "new":
                continue
            symbol = row["execution"]["symbol"]
            if symbol not in result:
                problem, currency = None, metas.get(symbol)
                if symbol not in UNIVERSE and symbol not in metas:
                    looked_up += 1
                    if looked_up > MAX_NEW_LOOKUPS:
                        problem = "Too many new tickers at once. Import this file again to check the rest."
                    else:
                        try:
                            currency = ctx.data.daily(symbol, intraday=False)[1]["currency"]
                        except NotFound:
                            problem = f"{symbol} is not a known ticker"
                        except ProviderError:
                            problem = f"{symbol} could not be checked now. Try again later."
                result[symbol] = (problem, currency or plans_mod._market_currency(symbol))
            problem, listing = result[symbol]
            e = row["execution"]
            if not problem and e["currency"] and e["currency"] != listing:
                problem = f"The file says {e['currency']} but {symbol} trades in {listing}"
            if problem:
                row["status"], row["reason"] = "rejected", problem
            else:
                e["currency"] = listing

    def classify(parsed, con):
        """Mark duplicates, then validate the rest in date order against what is already recorded."""
        stored = [dict(r) for r in con.execute("SELECT * FROM executions")]
        prints = {r["fingerprint"] for r in stored if r["fingerprint"]}
        typed, by_symbol, seen = {}, {}, {}
        for r in stored:
            by_symbol.setdefault(r["symbol"], []).append(r)
            if not r["fingerprint"]:
                key = importers.key_of(r)
                typed[key] = typed.get(key, 0) + 1
        fresh = sorted((r for r in parsed["rows"] if r["status"] == "new"),
                       key=lambda r: (r["execution"]["date"], r["execution"]["side"] != "entry", r["line"]))
        today = ctx.now().date()
        for row in fresh:
            e = row["execution"]
            key = importers.key_of(e)
            n = seen[key] = seen.get(key, -1) + 1
            e["fingerprint"] = importers.fingerprint(key, n)
            if e["fingerprint"] in prints or n < typed.get(key, 0):
                row["status"], row["reason"] = "duplicate", "Already recorded"
                continue
            existing = by_symbol.setdefault(e["symbol"], [])
            try:
                positions.validate_execution(e, existing, today)
            except ValueError as error:
                message = str(error)
                if e["side"] == "exit" and "more shares" in message:
                    message = "Sells more shares than you held: an earlier buy is missing from this file, or it is a short sale"
                row["status"], row["reason"] = "rejected", message
                continue
            existing.append(e)

    def summary(parsed):
        counts = {s: sum(r["status"] == s for r in parsed["rows"]) for s in ("new", "duplicate", "rejected", "skipped")}
        return parsed | {"counts": counts}

    @api.post("/api/import/preview")
    def preview(request: ImportRequest):
        parsed = read(request)
        resolve_symbols(parsed)
        with ctx.db.connect() as con:
            classify(parsed, con)
        return summary(parsed)

    @api.post("/api/import")
    def commit(request: ImportRequest):
        parsed = read(request)
        if parsed["needs"]:
            raise HTTPException(422, "Answer the questions in the preview first")
        resolve_symbols(parsed)
        new = [r["execution"] for r in parsed["rows"] if r["status"] == "new"]
        _prefetch_rates({(e["currency"], e["date"]) for e in new})
        rate_of = {k: rate_fields(*k) for k in {(e["currency"], e["date"]) for e in new}}
        source = request.source.strip()[:200] or "CSV file"
        with ctx.db.connect() as con:
            con.execute("BEGIN IMMEDIATE")  # one transaction: all of the accepted rows, or none
            classify(parsed, con)
            accepted = sorted((r["execution"] for r in parsed["rows"] if r["status"] == "new"),
                              key=lambda e: (e["date"], e["side"] != "entry"))
            for e in accepted:
                rate, rate_date = rate_of.get((e["currency"], e["date"]), (None, None))
                cur = con.execute(
                    "INSERT INTO executions (symbol,date,side,price,shares,fees,currency,fx_to_cad,fx_date,"
                    "import_source,fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (e["symbol"], e["date"], e["side"], e["price"], e["shares"], e["fees"], e["currency"],
                     rate, rate_date, source, e["fingerprint"]))
                splits.forget(con, cur.lastrowid)
        result = summary(parsed)
        return {"imported": len(accepted), "duplicates": result["counts"]["duplicate"],
                "rejected": result["counts"]["rejected"], "skipped": result["counts"]["skipped"],
                "symbols": sorted({e["symbol"] for e in accepted})}

    def _prefetch_rates(wanted):
        """One Bank of Canada request per currency for a whole file, not one per trade date."""
        for currency in {c for c, _ in wanted if c != "CAD"}:
            days = sorted(d for c, d in wanted if c == currency)
            start = (date.fromisoformat(days[0]) - timedelta(days=money.MAX_AGE_DAYS)).isoformat()
            try:
                found = reference.boc_history(currency, start, days[-1])
            except ProviderError as e:
                ctx.db.log_source("bank_of_canada", stamp(), e)
                continue
            with ctx.db.connect() as con:
                con.executemany("INSERT OR REPLACE INTO fx_rates VALUES (?,?,?,?)",
                                [(currency, d, v, stamp()) for d, v in found.items()])

    return api


def backfill_rates(ctx):
    """Currency and exchange rate for executions recorded without them."""
    with ctx.db.connect() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT e.id, e.symbol, e.date, e.currency, m.currency AS listed FROM executions e"
            " LEFT JOIN series_meta m ON m.symbol = e.symbol WHERE e.fx_to_cad IS NULL")]
    for r in rows:
        currency = r["currency"] or r["listed"] or plans_mod.currency_of(ctx, r["symbol"])
        found = money.on_date(ctx.db, ctx.data, currency, r["date"])
        with ctx.db.connect() as con:
            con.execute("UPDATE executions SET currency=?, fx_to_cad=?, fx_date=? WHERE id=?",
                        (currency, found and found[0], found and found[1], r["id"]))


def refresh_traded(ctx):
    """Keep splits current for traded tickers, and prices current for held ones."""
    with ctx.db.connect() as con:
        symbols = _symbols(con)
        held = [p["symbol"] for p in journal.load(con)[0]["positions"]]
    for symbol in held:
        try:
            ctx.data.daily(symbol, intraday=False)
        except ProviderError:
            pass  # recorded in the source log; the position shows the old price as stale
    for symbol in symbols:
        try:
            splits.refresh(ctx.data, symbol)
        except ProviderError:
            pass


def jobs(ctx):
    return [Job("trade_fx", 3600, lambda: backfill_rates(ctx), delay=8),
            Job("traded_tickers", 1800, lambda: refresh_traded(ctx), delay=12)]
