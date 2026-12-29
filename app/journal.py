"""Trades with their journal entries, statistics and weekly reviews. R uses the plan's stop as it was
when the trade was recorded, so moving a stop later does not rewrite past results."""
import json
from datetime import date, timedelta

from . import positions

SMALL_SAMPLE = 20
ENTRY_FIELDS = ("setup", "thesis", "review", "tags", "plan_id")


def plan_rows(con):
    rows = {r["id"]: dict(r) for r in con.execute("SELECT * FROM trade_plans")}
    for p in rows.values():
        p["targets"] = json.loads(p["targets"])
    return rows


def initial_stops(con):
    return {int(r["key"][13:]): float(r["value"])
            for r in con.execute("SELECT key, value FROM settings WHERE key LIKE 'initial_stop:%'")}


def load(con):
    """(build result, executions by id, plans by id)."""
    executions = [dict(r) for r in con.execute("SELECT * FROM executions ORDER BY date, id")]
    plans = plan_rows(con)
    first = initial_stops(con)
    for_r = {i: p | {"stop": first.get(i, p["stop"])} for i, p in plans.items()}
    currencies = {r["symbol"]: r["currency"] for r in con.execute("SELECT symbol, currency FROM series_meta")}
    return positions.build(executions, for_r, currencies), {e["id"]: e for e in executions}, plans


def entry_dict(row):
    d = {k: row[k] for k in row.keys() if k != "snapshot"}
    d["tags"] = json.loads(d["tags"])
    d["has_snapshot"] = row["snapshot"] is not None
    return d


def entries(con):
    """Journal entries by execution id (None for notes whose trade was deleted)."""
    return [entry_dict(r) for r in con.execute("SELECT * FROM journal_entries ORDER BY id")]


def _exits(matches):
    """What each day's exits realised, matched first in, first out. pnl_cad is None if any rate is missing."""
    days = {}
    for m in matches:
        days.setdefault(m["closed"], []).append(m)
    return [{"date": day, "shares": sum(m["shares"] for m in ms), "pnl": sum(m["pnl"] for m in ms),
             "pnl_cad": sum(m["pnl_cad"] for m in ms) if all(m["pnl_cad"] is not None for m in ms) else None}
            for day, ms in sorted(days.items())]


def _entry_cost(trade):
    """Average entry per share with entry fees, open or closed (open: the shares still held)."""
    if trade["closed"] is None:
        return trade["avg_cost"]
    m = trade["matches"]
    return sum(x["cost"] for x in m) / trade["shares_sold"] if trade["shares_sold"] else None


def attach(trades, rows, plans):
    """Give each trade its entry: the one on its opening execution, else on any of its executions.
    Returns (trades, entries that belong to no trade shown)."""
    by_execution = {r["execution_id"]: r for r in rows if r["execution_id"] is not None}
    used, out = set(), []
    for t in trades:
        entry = next((by_execution[i] for i in t["execution_ids"] if i in by_execution), None)
        if entry:
            used.add(entry["id"])
        plan = plans.get(t["plan_id"] or (entry or {}).get("plan_id"))
        setup = (entry or {}).get("setup") or (plan or {}).get("setup") or ""
        out.append({k: v for k, v in t.items() if k != "matches"} | {
            "id": t["opening_execution_id"], "entry": entry, "setup": setup,
            "exits": _exits(t["matches"]), "entry_cost": _entry_cost(t)})
    return out, [r for r in rows if r["id"] not in used]


def find_trade(trades, execution_id):
    return next((t for t in trades if execution_id in t["execution_ids"]), None)


# -- statistics, over closed trades only --------------------------------------
def drawdown(dated_pnl):
    """dated_pnl: [(date, amount)]. Returns (curve [{time, value}], largest fall from a running peak).
    The curve starts at zero, so an opening loss counts."""
    by_day = {}
    for day, amount in sorted(dated_pnl):
        by_day[day] = by_day.get(day, 0.0) + amount
    total = peak = worst = 0.0
    curve = []
    for day, amount in by_day.items():
        total += amount
        peak = max(peak, total)
        worst = max(worst, peak - total)
        curve.append({"time": day, "value": round(total, 2)})
    return curve, worst


def _mean(values):
    return sum(values) / len(values) if values else None


def stats(trades):
    """Win rate and R use each trade's own currency; money figures use CAD at each execution date's rate."""
    closed = sorted((t for t in trades if t["closed"] is not None and t["realized_pnl"] is not None),
                    key=lambda t: (t["closed"], t["id"]))
    n = len(closed)
    wins = [t for t in closed if t["realized_pnl"] > 0]
    losses = [t for t in closed if t["realized_pnl"] < 0]
    rs = [t["r_multiple"] for t in closed if t["r_multiple"] is not None]
    cad = [t["realized_pnl_cad"] for t in closed if t["realized_pnl_cad"] is not None]
    gross_win, gross_loss = sum(v for v in cad if v > 0), -sum(v for v in cad if v < 0)
    curve, worst = drawdown([(t["closed"], t["realized_pnl_cad"]) for t in closed if t["realized_pnl_cad"] is not None])
    part_sold = [t for t in trades if t["closed"] is None and t.get("realized_pnl") is not None]
    part_cad = [t["realized_pnl_cad"] for t in part_sold]
    reasons = {}
    if not n:
        reasons["all"] = "No closed trades yet"
    else:
        if len(rs) < n:
            without = n - len(rs)
            reasons["r"] = (f"{without} of {n} {'trade' if n == 1 else 'trades'} {'has' if without == 1 else 'have'}"
                            " no R: link a plan with a stop below the entry price")
        if len(cad) < n:
            left = n - len(cad)
            reasons["cad"] = (f"{left} of {n} {'trade' if n == 1 else 'trades'} {'is' if left == 1 else 'are'}"
                              " left out of CAD figures: an exchange rate is missing")
        if cad and not gross_loss:
            reasons["profit_factor"] = "No losing trades yet, so the ratio has no value"
    return {
        "trades": n, "wins": len(wins), "losses": len(losses), "breakeven": n - len(wins) - len(losses),
        "open_excluded": sum(1 for t in trades if t["closed"] is None),
        # Already realised by partial exits of open trades, so in none of the figures here.
        "open_realized_count": len(part_sold),
        "open_realized_cad": sum(part_cad) if part_cad and None not in part_cad else None,
        "win_rate": 100 * len(wins) / n if n else None,
        "r_trades": len(rs), "avg_r": _mean(rs), "expectancy_r": _mean(rs),
        "avg_win_r": _mean([r for r in rs if r > 0]), "avg_loss_r": _mean([r for r in rs if r < 0]),
        "cad_trades": len(cad), "pnl_cad": sum(cad) if cad else None,
        "avg_win_cad": _mean([v for v in cad if v > 0]), "avg_loss_cad": _mean([v for v in cad if v < 0]),
        "profit_factor": gross_win / gross_loss if gross_loss else None,
        "max_drawdown_cad": worst if cad else None, "curve": curve, "reasons": reasons,
        "small_sample": 0 < n < SMALL_SAMPLE,
    }


def stats_by_setup(trades):
    groups = {}
    for t in trades:  # "Pullback" typed in the journal is the plan's "pullback"
        setup = t["setup"] or "Not set"
        groups.setdefault(setup.casefold(), (setup, []))[1].append(t)
    return [{"setup": name, **stats(group)} for _, (name, group) in sorted(groups.items())
            if any(t["closed"] is not None for t in group)]


# -- weekly review ------------------------------------------------------------
def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def week(trades, monday: date):
    start, end = monday.isoformat(), (monday + timedelta(days=6)).isoformat()
    closed = [t for t in trades if t["closed"] and start <= t["closed"] <= end]
    opened = [t for t in trades if start <= t["opened"] <= end]
    s = stats(closed)
    reason = s["reasons"].get("all") or s["reasons"].get("cad") or s["reasons"].get("r")
    # Money goes by the date of each exit; win rate and R only count trades that closed in the week.
    exits = [{"id": t["id"], "symbol": t["symbol"], "currency": t["currency"], **x, "partial": t["closed"] is None or t["closed"] > end}
             for t in trades for x in t["exits"] if start <= x["date"] <= end]
    cad = [x["pnl_cad"] for x in exits if x["pnl_cad"] is not None]
    pnl_reason = "Nothing sold this week" if not exits else None
    if len(cad) < len(exits):
        left = len(exits) - len(cad)
        pnl_reason = (f"{left} of {len(exits)} {'exit' if len(exits) == 1 else 'exits'} {'is' if left == 1 else 'are'}"
                      " left out: an exchange rate is missing")
    return {"week_start": start, "week_end": end, "closed": closed, "opened": opened,
            "partial_exits": sorted((x for x in exits if x["partial"]), key=lambda x: (x["date"], x["symbol"])),
            "stats": {"trades_closed": s["trades"], "wins": s["wins"], "losses": s["losses"],
                      "pnl_cad": sum(cad) if cad else None, "pnl_reason": pnl_reason,
                      "avg_r": s["avg_r"], "reason": "No trades closed this week" if not closed else reason}}
