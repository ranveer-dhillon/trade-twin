"""Daily-bar backtest of the setups in signals.py, long only, one market and one currency per run.

A decision uses bars up to the close of day t and fills at the open of t+1. The fill rules below
are also used by replay practice. No network: the caller passes completed bars."""
import hashlib
import math
from datetime import date

import numpy as np
import pandas as pd

from . import signals

RANK_BARS = 63  # when signals outnumber slots: highest return over this many bars first, then ticker
SEEDS = 30  # random picking orders tried by the selection check


class Cancelled(Exception):
    pass


# -- fill rules ---------------------------------------------------------------
def buy_price(raw, slippage_pct):
    return raw * (1 + slippage_pct / 100)


def sell_price(raw, slippage_pct):
    return raw * (1 - slippage_pct / 100)


def exit_at_open(stop, target, o):
    """(raw price, reason) if the open is already beyond the stop or target, else None."""
    if o <= stop:
        return o, "stop_gap"
    if target is not None and o >= target:
        return o, "target_gap"


def exit_in_bar(stop, target, high, low):
    """The order of prices inside a bar is unknown: when both were touched, the stop is assumed."""
    if low <= stop:
        return stop, "stop"
    if target is not None and high >= target:
        return target, "target"


def position_size(budget_equity, cash, risk_pct, entry, stop, fee):
    """Whole shares so that entry minus stop loses risk_pct of equity, never more than cash buys.
    0 when cash buys less than half of that: a leftover-sized position would be mostly fees."""
    if entry <= stop:
        return 0
    wanted = math.floor(budget_equity * risk_pct / 100 / (entry - stop) + 1e-9)
    affordable = math.floor((cash - fee) / entry + 1e-9)
    return max(0, min(wanted, affordable)) if affordable * 2 >= wanted else 0


def closed_trade(pos, day, raw, reason, slippage_pct, fee):
    price = sell_price(raw, slippage_pct)
    pnl = (price - pos["entry"]) * pos["shares"] - pos["fee"] - fee
    return {"symbol": pos["symbol"], "setup": pos["setup"], "signal_date": pos["signal_date"],
            "entry_date": pos["entry_date"], "entry": pos["entry"], "stop": pos["stop"], "target": pos["target"],
            "shares": pos["shares"], "exit_date": day, "exit": price, "exit_reason": reason,
            "fees": pos["fee"] + fee, "pnl": pnl, "r": pnl / ((pos["entry"] - pos["stop"]) * pos["shares"]),
            "hold": pos["held"]}


# -- signals ------------------------------------------------------------------
def prepare(frame, setups, volume_multiple):
    """Arrays for one symbol, and {bar date: (setup, atr, rank return)} for its signal days."""
    d = signals.evaluate(frame, volume_multiple)
    dates = list(d.index)
    arrays = {k: d[k].to_numpy(float) for k in ("open", "high", "low", "close", "sma50")}
    arrays["index"] = {day: i for i, day in enumerate(dates)}
    ret = (d.close / d.close.shift(RANK_BARS) - 1).to_numpy(float)
    atr = d.atr14.to_numpy(float)
    found = {}
    for setup in ("pullback", "breakout"):
        if setup not in setups:
            continue
        for i in np.flatnonzero(d[setup].fillna(False).to_numpy(bool)):
            if atr[i] > 0 and dates[i] not in found:
                found[dates[i]] = (setup, float(atr[i]), float(ret[i]) if np.isfinite(ret[i]) else -math.inf)
    return arrays, found


# -- the simulation -------------------------------------------------------------
def random_rank(seed, symbol, day):
    """Stands in for the rank value. Depends only on its arguments, so it cannot see later data."""
    return int.from_bytes(hashlib.blake2b(f"{seed}|{symbol}|{day}".encode(), digest_size=8).digest())


def simulate(prepared, sessions, p, check=lambda done: None, seed=None):
    """prepared: {symbol: (arrays, signals by date)}. sessions: the market's trading dates, in order.
    p: capital, risk_pct, max_positions, stop_atr, target_r, max_hold, trend_exit, fee, slippage_pct.
    seed: take competing signals in a random order instead of by past return."""
    fee, slip, capital = p["fee"], p["slippage_pct"], p["capital"]
    by_day = {}
    for symbol, (_, found) in prepared.items():
        for day, (setup, atr, ret) in found.items():
            key = -ret if seed is None else random_rank(seed, symbol, day)
            by_day.setdefault(day, []).append((key, symbol, setup, atr))
    cash, held, pending = capital, {}, []
    trades, equity, invested = [], [], []
    count = dict.fromkeys(("signals", "taken", "no_slot", "no_cash", "no_bar"), 0)

    def close(symbol, day, raw, reason, extra=0):
        nonlocal cash
        pos = held.pop(symbol)
        pos["held"] += extra
        trade = closed_trade(pos, day, raw, reason, slip, fee)
        cash += trade["exit"] * pos["shares"] - fee
        trades.append(trade)

    for n, day in enumerate(sessions):
        if n % 25 == 0:
            check(n)
        bar = {}
        for symbol in {*held, *(o[1] for o in pending)}:
            i = prepared[symbol][0]["index"].get(day)
            if i is not None:
                bar[symbol] = i

        # at the open: exits first, so their cash and slots are free for new entries
        for symbol in sorted(held):
            if symbol not in bar:
                continue
            pos, o = held[symbol], prepared[symbol][0]["open"][bar[symbol]]
            gap = exit_at_open(pos["stop"], pos["target"], o)
            if gap:
                close(symbol, day, *gap, extra=1)
            elif pos["exit_next"]:
                close(symbol, day, o, "trend", extra=1)
        for _, symbol, setup, atr, signal_day in pending:
            if len(held) >= p["max_positions"]:
                count["no_slot"] += 1
                continue
            if symbol not in bar:  # halted or missing: the order lapses
                count["no_bar"] += 1
                continue
            entry = buy_price(prepared[symbol][0]["open"][bar[symbol]], slip)
            stop = entry - p["stop_atr"] * atr
            shares = position_size(equity[-1], cash, p["risk_pct"], entry, stop, fee) if stop > 0 else 0
            if shares < 1:
                count["no_cash"] += 1
                continue
            cash -= shares * entry + fee
            count["taken"] += 1
            held[symbol] = {"symbol": symbol, "setup": setup, "signal_date": signal_day, "entry_date": day,
                            "entry": entry, "stop": stop, "target": entry + p["target_r"] * (entry - stop),
                            "shares": shares, "fee": fee, "held": 0, "exit_next": False, "mark": entry}
        pending = []

        # inside the bar, then at the close
        for symbol in sorted(held):
            if symbol not in bar:
                continue
            a, i, pos = prepared[symbol][0], bar[symbol], held[symbol]
            pos["held"] += 1
            pos["mark"] = a["close"][i]
            hit = exit_in_bar(pos["stop"], pos["target"], a["high"][i], a["low"][i])
            if hit:
                close(symbol, day, *hit)
            elif pos["held"] >= p["max_hold"]:
                close(symbol, day, a["close"][i], "max_hold")
            elif p["trend_exit"] and a["close"][i] < a["sma50"][i]:
                pos["exit_next"] = True

        last = n == len(sessions) - 1
        if last:  # still open: closed at the last close seen, and marked as such
            for symbol in sorted(held):
                close(symbol, day, held[symbol]["mark"], "end_of_data")
        value = sum(pos["shares"] * pos["mark"] for pos in held.values())
        equity.append(cash + value)
        invested.append(value / (cash + value) if cash + value > 0 else 0)
        if not last:
            ranked = sorted(c for c in by_day.get(day, []) if c[1] not in held)
            count["signals"] += len(ranked)
            pending = [(*c, day) for c in ranked]
    return {"trades": trades, "equity": equity, "invested": invested, "counts": count}


# -- selection luck ---------------------------------------------------------------
def split_index(n, oos_pct):
    """First out-of-sample session, or None when there is no split."""
    cut = n - round(n * oos_pct / 100)
    return cut if 0 < cut < n else None


def period_returns(equity, capital, cut):
    """Percent return of the whole run and of the parts before and after the split."""
    out = {"all": (equity[-1] / capital - 1) * 100, "in_sample": None, "out_of_sample": None}
    if cut:
        out["in_sample"] = (equity[cut - 1] / capital - 1) * 100
        out["out_of_sample"] = (equity[-1] / equity[cut - 1] - 1) * 100
    return out


def spread(values, actual):
    """Where the actual figure sits among the random-order ones."""
    v = np.array(values)
    below, same = int((v < actual - 1e-9).sum()), int((np.abs(v - actual) <= 1e-9).sum())
    return {"median": float(np.median(v)), "p10": float(np.percentile(v, 10)), "p90": float(np.percentile(v, 90)),
            "min": float(v.min()), "max": float(v.max()), "actual": actual, "below": below,
            "percentile": (below + same / 2) / len(v) * 100}


def verdict(s, runs):
    """One sentence on how much the picking order decided. First match wins:
    all random orders within 10 points; actual above 90% of them; below 90% of them;
    random orders 20 points or more apart; otherwise little."""
    own = f"This run's {s['actual']:.0f}%"
    if s["max"] - s["min"] < 10:
        return "Which signals are picked made little difference."
    if s["below"] >= 0.9 * runs:
        return f"{own} beats {s['below']} of {runs} of them: it depends heavily on which signals were picked."
    if s["below"] <= 0.1 * runs:
        return (f"{own} beats only {s['below']} of {runs} of them: the ranking happened to pick worse than "
                "chance usually does.")
    if s["max"] - s["min"] >= 20:
        return f"{own} is inside that range, but the range is wide: which signals are picked matters a lot."
    return f"{own} is inside that range: picking made a modest difference."


def selection_luck(prepared, sessions, p, result, oos_pct, check=lambda run: None):
    """Repeat the run with competing signals taken in random order. check(n) may raise Cancelled."""
    counts = result["counts"]
    if not counts["no_slot"] and not counts["no_cash"]:
        return {"runs": 0, "reason": "No signal was skipped for slots or cash, so the picking order did not "
                                     "decide what was bought."}
    cut, capital = split_index(len(sessions), oos_pct), p["capital"]
    tried = []
    for seed in range(SEEDS):
        check(seed)
        other = simulate(prepared, sessions, p, lambda _: check(seed), seed=seed)
        tried.append(period_returns(other["equity"], capital, cut))
    actual = period_returns(result["equity"], capital, cut)
    out = {"runs": SEEDS, "reason": None}
    for key, value in actual.items():
        out[key] = None if value is None else spread([t[key] for t in tried], value)
    a, oos = out["all"], out["out_of_sample"]
    out["text"] = (f"Same signals picked in random order: typically {a['median']:.0f}%, from {a['min']:.0f}% "
                   f"to {a['max']:.0f}%. {verdict(a, SEEDS)}")
    out["out_of_sample_text"] = oos and (f"Out of sample: typically {oos['median']:.0f}%, from {oos['min']:.0f}% "
                                         f"to {oos['max']:.0f}%; this run {oos['actual']:.0f}%.")
    return out


def tradable(frames):
    """Each symbol from the first open at which the strategy could have bought it: a signal needs WARMUP bars."""
    return {symbol: frame.iloc[signals.WARMUP:] for symbol, frame in frames.items()}


def joined_later(frames, sessions):
    """[(date, symbol)] for symbols the strategy could only buy after the second session, or never."""
    out = []
    for symbol, frame in tradable(frames).items():
        first = frame.index[0] if len(frame) else None
        if first is None or first > sessions[1]:  # the first fill of a run is at the second session
            out.append((first if first and first <= sessions[-1] else None, symbol))
    return sorted(out, key=lambda x: (x[0] is None, x[0] or "", x[1]))


def buy_hold(frames, sessions, capital, slippage_pct):
    """Equal money in each symbol, bought at its first open in the period and kept. Fractional
    shares, no fees; a symbol waits in cash until its first bar."""
    if not frames or not sessions:
        return None
    share = capital / len(frames)
    total = np.zeros(len(sessions))
    for frame in frames.values():
        f = frame[~frame.index.duplicated()].reindex(sessions)
        opens = f.open.dropna()
        if opens.empty:
            total += share
            continue
        units = share / buy_price(opens.iloc[0], slippage_pct)
        value = (f.close.ffill() * units).to_numpy(float)
        total += np.where(np.isnan(value), share, value)
    return [float(v) for v in total]


# -- statistics -----------------------------------------------------------------
def drawdown(values, base):
    """Percent below the highest value so far (the starting value counts as a peak)."""
    peak, out = base, []
    for v in values:
        peak = max(peak, v)
        out.append((v / peak - 1) * 100)
    return out


def curve_stats(values, dates, base):
    dd = drawdown(values, base)
    longest = run = 0
    for d in dd:
        run = run + 1 if d < -1e-9 else 0
        longest = max(longest, run)
    days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
    return {"return_pct": (values[-1] / base - 1) * 100,
            "cagr_pct": ((values[-1] / base) ** (365.25 / days) - 1) * 100 if days >= 365 and values[-1] > 0 else None,
            "max_drawdown_pct": min(dd), "max_drawdown_sessions": longest}


def trade_stats(trades):
    n = len(trades)
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [t["pnl"] for t in trades if t["pnl"] <= 0]
    rs = [t["r"] for t in trades]
    lost = -sum(losses)
    return {"trades": n,
            "win_rate": len(wins) / n * 100 if n else None,
            "avg_r": float(np.mean(rs)) if n else None,
            "median_r": float(np.median(rs)) if n else None,
            "expectancy": sum(t["pnl"] for t in trades) / n if n else None,
            "profit_factor": sum(wins) / lost if lost > 0 else None,
            "avg_hold": float(np.mean([t["hold"] for t in trades])) if n else None}


def segment(sessions, result, start, end, capital, holds, benchmark):
    """Statistics for sessions[start:end]. Trades belong to the part in which they were entered."""
    if end - start < 2:
        return None
    dates = sessions[start:end]
    base = lambda values: values[start - 1] if start else capital
    trades = [t for t in result["trades"] if dates[0] <= t["entry_date"] <= dates[-1]]
    out = {"from": dates[0], "to": dates[-1], **curve_stats(result["equity"][start:end], dates, base(result["equity"])),
           **trade_stats(trades), "exposure_pct": float(np.mean(result["invested"][start:end])) * 100}
    for name, values in (("buy_hold", holds), ("benchmark", benchmark)):
        out[name] = curve_stats(values[start:end], dates, base(values)) if values else None
    return out


def report(sessions, result, capital, oos_pct, holds, benchmark):
    n = len(sessions)
    cut = split_index(n, oos_pct)
    split = cut is not None
    stats = {"all": segment(sessions, result, 0, n, capital, holds, benchmark),
             "in_sample": segment(sessions, result, 0, cut, capital, holds, benchmark) if split else None,
             "out_of_sample": segment(sessions, result, cut, n, capital, holds, benchmark) if split else None,
             "split_date": sessions[cut] if split else None, "counts": result["counts"],
             "fees_paid": sum(t["fees"] for t in result["trades"])}
    equity = [{"date": d, "value": round(result["equity"][i], 2),
               "buy_hold": holds and round(holds[i], 2), "benchmark": benchmark and round(benchmark[i], 2)}
              for i, d in enumerate(sessions)]
    dd = [{"date": d, "pct": round(v, 4)} for d, v in zip(sessions, drawdown(result["equity"], capital))]
    trades = [{k: round(v, 4) if isinstance(v, float) else v for k, v in t.items()} for t in result["trades"]]
    return {"stats": stats, "equity": equity, "drawdown": dd, "trades": trades}


def start_date(frames, requested):
    """The later of the requested date and the date by which half the symbols have enough history."""
    ready = sorted(f.index[signals.WARMUP - 1] for f in frames.values() if len(f) >= signals.WARMUP)
    if not ready:
        return None
    warm = ready[(len(ready) - 1) // 2]
    return max(requested, warm) if requested else warm
