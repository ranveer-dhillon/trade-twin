"""Trades and positions from executions. Long only. Exits are matched to entries first in, first out;
an open position's average cost is that of the shares still unmatched. Not a tax calculation."""
import math
from datetime import date, timedelta

from .listings import UNIVERSE

MIN_DATE = date(1990, 1, 1)
MAX_PRICE = 10_000_000  # above the dearest share traded
MAX_SHARES = 10_000_000
MAX_FEES = 100_000
EPS = 1e-6  # fractional shares: smaller differences are rounding


def check_symbol(data, symbol):
    """Raise NotFound for a ticker that does not exist (ProviderError if that cannot be checked)."""
    if symbol not in UNIVERSE:
        data.daily(symbol, intraday=False)


def _order(e):
    # Same day: entries first, so a day trade is not read as an oversell.
    return e["date"], e["side"] != "entry", e.get("id") or float("inf")


def oversold(executions):
    """Shares exited beyond what was held, summed over one symbol's executions in date order."""
    held = short = 0.0
    for e in sorted(executions, key=_order):
        held += e["shares"] if e["side"] == "entry" else -e["shares"]
        if held < -EPS:
            short, held = short - held, 0.0
    return short


def validate_execution(new, existing, today):
    """new and existing: {date, side, price, shares, fees?}; existing is every stored execution of the
    same symbol. Raises ValueError with a message for the user. Manual entry and CSV import use this."""
    if new["side"] not in ("entry", "exit"):
        raise ValueError("Type must be entry or exit")
    for key, label, low, high in (("price", "Price", 0, MAX_PRICE), ("shares", "Shares", 0, MAX_SHARES),
                                  ("fees", "Fees", None, MAX_FEES)):
        v = new.get(key, 0)
        if not math.isfinite(v) or (v <= low if low is not None else v < 0) or v > high:
            raise ValueError(f"{label} must be {'above 0' if low == 0 else '0 or more'} and at most {high:,}")
    try:
        day = date.fromisoformat(new["date"])
    except (TypeError, ValueError):
        raise ValueError("Date must be YYYY-MM-DD") from None
    if day < MIN_DATE:
        raise ValueError(f"Date is before {MIN_DATE.year}")
    if day > today + timedelta(days=1):  # the exchange date can lead or trail UTC
        raise ValueError("Date is in the future")
    if oversold([*existing, new]) > oversold(existing) + EPS:
        raise ValueError("That exit is more shares than you held on that date. Record the entry first.")


def build(executions, plans=None, currencies=None):
    """executions: rows of the executions table. plans: {id: trade_plans row}. currencies: {symbol: code}
    for rows without one. Returns {trades, positions, warnings}. A trade runs from flat to flat.
    P/L is net of fees, in trade currency and (when every rate is known) in CAD."""
    plans, currencies, trades, warnings, by_symbol = plans or {}, currencies or {}, [], [], {}
    for e in executions:
        by_symbol.setdefault(e["symbol"], []).append(dict(e))
    for symbol, rows in sorted(by_symbol.items()):
        trade, lots = None, []
        for e in sorted(rows, key=_order):
            if e["side"] == "entry":
                if trade is None:
                    trade = {"symbol": symbol, "currency": e.get("currency") or currencies.get(symbol),
                             "opening_execution_id": e["id"], "opened": e["date"], "closed": None,
                             "plan_id": None, "shares_bought": 0.0, "shares_sold": 0.0, "fees": 0.0,
                             "execution_ids": [], "matches": []}
                    trades.append(trade)
                lots.append([e, e["shares"]])
                trade["shares_bought"] += e["shares"]
            else:
                left = e["shares"]
                while left > EPS and lots:
                    entry, open_shares = lots[0]
                    n = min(left, open_shares)
                    trade["matches"].append(_match(entry, e, n))
                    trade["shares_sold"] += n
                    left, lots[0][1] = left - n, open_shares - n
                    if lots[0][1] <= EPS:
                        lots.pop(0)
                if left > EPS:
                    warnings.append(f"{symbol}: {left:g} shares exited on {e['date']} have no matching entry")
                if trade is None:
                    continue
            trade["execution_ids"].append(e["id"])
            trade["fees"] += e.get("fees") or 0.0
            trade["plan_id"] = trade["plan_id"] or e.get("plan_id")
            if not lots:
                trade["closed"], trade = e["date"], None
        if trade is not None:
            _open_part(trade, lots)
    for t in trades:
        _totals(t, plans.get(t["plan_id"]))
    positions = [t for t in trades if t["closed"] is None]
    return {"trades": trades, "positions": positions, "warnings": warnings}


def _match(entry, exit_, shares):
    fee_in = (entry.get("fees") or 0.0) * shares / entry["shares"]
    fee_out = (exit_.get("fees") or 0.0) * shares / exit_["shares"]
    cost, proceeds = entry["price"] * shares + fee_in, exit_["price"] * shares - fee_out
    rate_in, rate_out = entry.get("fx_to_cad"), exit_.get("fx_to_cad")
    return {"entry_id": entry["id"], "exit_id": exit_["id"], "shares": shares, "opened": entry["date"],
            "closed": exit_["date"], "entry_price": entry["price"], "exit_price": exit_["price"],
            "cost": cost, "pnl": proceeds - cost,
            "pnl_cad": proceeds * rate_out - cost * rate_in if rate_in and rate_out else None}


def _open_part(trade, lots):
    shares = sum(n for _, n in lots)
    cost = sum(n * e["price"] + (e.get("fees") or 0.0) * n / e["shares"] for e, n in lots)
    cad = [(n * e["price"] + (e.get("fees") or 0.0) * n / e["shares"]) * e["fx_to_cad"]
           for e, n in lots if e.get("fx_to_cad")]
    trade.update(open_shares=shares, avg_cost=cost / shares, cost=cost,
                 cost_cad=sum(cad) if len(cad) == len(lots) else None)


def _totals(t, plan):
    m, sold = t["matches"], t["shares_sold"]
    if t["closed"] is not None:
        t.update(open_shares=0.0, avg_cost=None, cost=0.0, cost_cad=0.0)
    t["avg_entry"] = sum(x["entry_price"] * x["shares"] for x in m) / sold if sold else None
    t["avg_exit"] = sum(x["exit_price"] * x["shares"] for x in m) / sold if sold else None
    t["realized_pnl"] = sum(x["pnl"] for x in m) if sold else None
    known = sold and all(x["pnl_cad"] is not None for x in m)
    t["realized_pnl_cad"] = sum(x["pnl_cad"] for x in m) if known else None
    t["cad_reason"] = None if known else "Nothing sold yet" if not sold else "Exchange rate missing for a trade date"
    # R: profit on the shares sold, over what the plan risked on those shares.
    risk = (t["avg_entry"] - plan["stop"]) * sold if plan and sold else None
    t["stop"] = plan["stop"] if plan else None
    t["r_multiple"] = t["realized_pnl"] / risk if risk and risk > 0 else None
    t["r_reason"] = None if t["r_multiple"] is not None else "Nothing sold yet" if not sold else \
        "No plan with a stop is linked" if not plan else "Stop is not below the entry price"
