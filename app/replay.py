"""Bar-by-bar practice on past data. Everything sent out is computed from bars up to the cursor,
and practice orders fill with the backtester's rules. Nothing here touches the real journal."""
import math
from datetime import date

from . import backtest, signals

SHOWN = 250  # bars sent to the browser
STAND_IN = date(2001, 1, 1).toordinal()  # axis positions while dates are hidden; never shown


def at(frame, day):
    """Index of the last bar on or before `day`, or -1."""
    return int(frame.index.searchsorted(day, side="right")) - 1


def new_session(frame, symbol, currency, index, *, capital, risk_pct, fee, slippage_pct, hidden):
    day = frame.index[index]
    return {"symbol": symbol, "currency": currency, "start": day, "cursor": day, "hidden": hidden,
            "capital": capital, "cash": capital, "risk_pct": risk_pct, "fee": fee, "slippage_pct": slippage_pct,
            "position": None, "order": None, "exit_order": False, "trades": [], "event": None, "finished": False}


def _close(state, day, raw, reason):
    trade = backtest.closed_trade(state["position"], day, raw, reason, state["slippage_pct"], state["fee"])
    state["cash"] += trade["exit"] * trade["shares"] - state["fee"]
    state["trades"].append(trade)
    state["position"], state["exit_order"] = None, False
    return f"Exit at {trade['exit']:.2f} ({reason.replace('_', ' ')})."


def step(state, frame):
    """Move one bar forward and apply that bar to the orders and the position. False at the end."""
    i = at(frame, state["cursor"]) + 1
    if i >= len(frame) or state["finished"]:
        return False
    # Plain floats: numpy numbers would reach the reply, which cannot be sent with them.
    bar, day = frame.iloc[i][["open", "high", "low"]].map(float).astype(object), frame.index[i]
    state["cursor"], events = day, []
    pos = state["position"]
    if pos:
        gap = backtest.exit_at_open(pos["stop"], pos["target"], bar.open)
        if gap or state["exit_order"]:
            pos["held"] += 1
            events.append(_close(state, day, *(gap or (bar.open, "manual"))))
    order, state["order"] = state["order"], None
    if order and not state["position"]:
        entry = backtest.buy_price(bar.open, state["slippage_pct"])
        stop, target = order["stop"], order["target"]
        if entry <= stop:
            events.append("Order cancelled: the open was at or below your stop.")
        elif target is not None and entry >= target:
            events.append("Order cancelled: the open was at or above your target.")
        else:
            shares = backtest.position_size(state["cash"], state["cash"], state["risk_pct"], entry, stop, state["fee"])
            if shares < 1:
                events.append("Order cancelled: practice cash and risk do not allow this size.")
            else:
                state["cash"] -= shares * entry + state["fee"]
                state["position"] = {"symbol": state["symbol"], "setup": "practice", "signal_date": order["placed"],
                                     "entry_date": day, "entry": entry, "stop": stop, "target": target,
                                     "shares": shares, "fee": state["fee"], "held": 0}
                events.append(f"Bought {shares} at {entry:.2f}, the open plus slippage.")
    pos = state["position"]
    if pos:
        pos["held"] += 1
        hit = backtest.exit_in_bar(pos["stop"], pos["target"], bar.high, bar.low)
        if hit:
            events.append(_close(state, day, *hit))
    state["event"] = " ".join(events) or None
    return True


def finish(state, frame):
    """End the session: an open position is closed at the current close, and names are revealed."""
    if state["finished"]:
        return
    state["order"] = None
    if state["position"]:
        i = at(frame, state["cursor"])
        reason = "end_of_data" if i == len(frame) - 1 else "session_end"
        state["event"] = _close(state, state["cursor"], float(frame.close.iloc[i]), reason)
    state["finished"] = True


def totals(state):
    trades = state["trades"]
    return {"trades": len(trades), "pnl": sum(t["pnl"] for t in trades), "total_r": sum(t["r"] for t in trades),
            "wins": sum(1 for t in trades if t["pnl"] > 0)}


def _plain(v, digits=4):
    return None if v is None or not math.isfinite(v) else round(float(v), digits)


def chart(known, multiple):
    """known: bars up to the current one only. Returns (bars, rules per setup at the last bar, ATR)."""
    d = signals.evaluate(known, multiple)
    keys = ("open", "high", "low", "close", "volume", "sma20", "sma50", "sma200")
    bars = [{"time": day, **{k: _plain(getattr(row, k)) for k in keys}}
            for day, row in zip(d.index[-SHOWN:], d.iloc[-SHOWN:].itertuples())]
    last = d.iloc[-1]
    rules = {s: {"matched": None if last[s] is None or last[s] != last[s] else bool(last[s]),
                 "rules": signals.explain(last, s)} for s in ("pullback", "breakout")}
    return bars, rules, _plain(last.atr14)


def view(state, frame, multiple, name=None):
    """What the browser may see of a session now."""
    i, start = at(frame, state["cursor"]), at(frame, state["start"])
    known = frame.iloc[:i + 1]
    bars, rules, atr = chart(known, multiple)
    hidden = state["hidden"] and not state["finished"]
    day_of = {day: n - start for n, day in enumerate(known.index)}

    def shown(day):
        if day is None:
            return None
        return date.fromordinal(STAND_IN + day_of[day]).isoformat() if hidden else day

    for b in bars:
        b["day"], b["time"] = day_of[b["time"]], shown(b["time"])
    close = float(known.close.iloc[-1])
    pos = state["position"]
    position = None
    if pos:
        risk = (pos["entry"] - pos["stop"]) * pos["shares"]
        open_pnl = (close - pos["entry"]) * pos["shares"] - pos["fee"]
        position = {k: pos[k] for k in ("entry", "stop", "target", "shares", "held")}
        position |= {"entry_date": shown(pos["entry_date"]), "pnl": open_pnl, "r": open_pnl / risk}
    trades = [{k: t[k] for k in ("entry", "exit", "stop", "target", "shares", "exit_reason", "pnl", "r", "hold")}
              | {"entry_date": shown(t["entry_date"]), "exit_date": shown(t["exit_date"])} for t in state["trades"]]
    return {"active": True, "hidden": hidden, "finished": state["finished"],
            "symbol": None if hidden else state["symbol"], "name": None if hidden else name,
            "currency": state["currency"], "day": i - start,
            "date": None if hidden else state["cursor"], "start": None if hidden else state["start"],
            "has_next": i < len(frame) - 1 and not state["finished"],
            "bars": bars, "close": close, "atr": atr, "signals": rules,
            "suggested": None if atr is None else {"stop": _plain(close - 2 * atr, 2), "target": _plain(close + 4 * atr, 2)},
            "order": state["order"] and {"stop": state["order"]["stop"], "target": state["order"]["target"]},
            "exit_order": state["exit_order"], "position": position, "trades": trades, "totals": totals(state),
            "cash": state["cash"], "capital": state["capital"], "risk_pct": state["risk_pct"],
            "fee": state["fee"], "slippage_pct": state["slippage_pct"], "event": state["event"]}
