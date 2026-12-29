"""The research page: what speaks for and against a long swing trade, and what would end the case.
Fixed rules over computed figures; no language model. Each point quotes the numbers behind it."""
import pandas as pd

from . import signals


def _n(v):
    return f"{v:,.4f}" if abs(v) < 1 else f"{v:,.2f}"


def _pct(a, b):
    return 100 * (a / b - 1)


def levels(d: pd.DataFrame):
    """Price levels worked out from completed bars: [{label, value, distance_pct}] highest first."""
    last = d.iloc[-1]
    found = [("52-week high", d.high.iloc[-252:].max() if len(d) >= 252 else None),
             ("52-week low", d.low.iloc[-252:].min() if len(d) >= 252 else None),
             ("20-day high", d.high.iloc[-20:].max() if len(d) >= 20 else None),
             ("20-day low", d.low.iloc[-20:].min() if len(d) >= 20 else None),
             ("20-day average", last.sma20), ("50-day average", last.sma50), ("200-day average", last.sma200)]
    out = [{"label": label, "value": round(float(v), 4), "distance_pct": round(_pct(float(v), last.close), 2)}
           for label, v in found if v is not None and not pd.isna(v)]
    return sorted(out, key=lambda level: -level["value"])


def points(d: pd.DataFrame, benchmark=None, earnings=None, holding_end=None):
    """d: signals.evaluate over completed bars. benchmark: (name, 20-day % change).
    Returns {bull, bear, invalidation} as lists of sentences."""
    last = d.iloc[-1]
    bull, bear, stop = [], [], []
    close = float(last.close)

    def side(good, yes, no):
        (bull if good else bear).append(yes if good else no)

    have = lambda *names: all(not pd.isna(last[n]) for n in names)
    if have("sma200"):
        gap = _pct(close, last.sma200)
        side(close > last.sma200,
             f"Close {_n(close)} is {gap:.1f}% above the 200-day average {_n(last.sma200)}.",
             f"Close {_n(close)} is {-gap:.1f}% below the 200-day average {_n(last.sma200)}.")
    if have("sma50", "sma200"):
        side(last.sma50 > last.sma200,
             f"The 50-day average {_n(last.sma50)} is above the 200-day {_n(last.sma200)}.",
             f"The 50-day average {_n(last.sma50)} is below the 200-day {_n(last.sma200)}.")
    if have("sma50") and len(d) > 20 and not pd.isna(d.sma50.iloc[-21]):
        before = d.sma50.iloc[-21]
        side(last.sma50 > before,
             f"The 50-day average rose from {_n(before)} to {_n(last.sma50)} over 20 sessions.",
             f"The 50-day average fell from {_n(before)} to {_n(last.sma50)} over 20 sessions.")
    if len(d) > 20:
        move = _pct(close, d.close.iloc[-21])
        if benchmark and benchmark[1] is not None:
            name, base = benchmark
            if abs(move - base) >= 0.5:  # closer than that is the same as the market
                side(move > base,
                     f"Up {move - base:.1f} points on the {name} over 20 sessions ({move:+.1f}% against {base:+.1f}%).",
                     f"Behind the {name} by {base - move:.1f} points over 20 sessions ({move:+.1f}% against {base:+.1f}%).")
        else:
            side(move > 0, f"Price rose {move:.1f}% over 20 sessions.", f"Price fell {-move:.1f}% over 20 sessions.")
    if have("rsi14"):
        rsi = float(last.rsi14)
        if rsi > 70:
            bear.append(f"RSI 14 is {rsi:.1f}, above 70: the recent rise is stretched.")
        elif rsi < 35:
            bear.append(f"RSI 14 is {rsi:.1f}, below 35: selling has been heavy.")
    if len(d) >= 252:
        high = d.high.iloc[-252:].max()
        off = _pct(close, high)
        if off >= -5:
            bull.append(f"Close is within {-off:.1f}% of the 52-week high {_n(high)}.")
        elif off <= -20:
            bear.append(f"Close is {-off:.1f}% below the 52-week high {_n(high)}; holders may sell into a rise.")
    if have("rel_volume") and len(d) > 1 and last.rel_volume >= 1.5:
        side(close > d.close.iloc[-2],
             f"Volume was {last.rel_volume:.1f} times the 20-day average on an up day.",
             f"Volume was {last.rel_volume:.1f} times the 20-day average on a down day.")
    if have("atr14") and 100 * last.atr14 / close > 5:
        bear.append(f"Daily range (ATR 14) is {_n(last.atr14)}, {100 * last.atr14 / close:.1f}% of the price: "
                    "a normal day can hit a close stop.")
    if earnings and earnings["next"] and holding_end and earnings["next"] <= holding_end:
        word = "estimated for" if earnings["estimated"] else "due"
        bear.append(f"Results are {word} {earnings['next']}, inside the usual holding period. "
                    "The price can gap past a stop.")

    # What would end the case: levels below the price, nearest first.
    below = []
    if len(d) >= 20:
        below.append((float(d.low.iloc[-20:].min()), "the 20-day low", "the recent range has broken"))
    if have("sma50"):
        below.append((float(last.sma50), "the 50-day average", "the medium trend is in doubt"))
    if have("sma200"):
        below.append((float(last.sma200), "the 200-day average", "the long trend is broken"))
    if len(d) > 50:
        high = float(d.high.iloc[-51:-1].max())
        if close > high:
            below.append((high, "the previous 50-session high", "the breakout has failed"))
    for value, what, meaning in sorted(below, reverse=True):
        if value < close:
            stop.append(f"A close below {what} {_n(value)} ({-_pct(value, close):.1f}% lower): {meaning}.")
    if have("atr14"):
        stop.append(f"A fall of two daily ranges, to {_n(close - 2 * last.atr14)}, "
                    "is more than ordinary day-to-day noise.")
    return {"bull": bull, "bear": bear, "invalidation": stop}


def setups(d: pd.DataFrame, multiple):
    last = d.iloc[-1]
    out = []
    for name in ("pullback", "breakout"):
        rules = signals.explain(last, name)
        for r in rules:
            if r["id"] == "volume":
                r["threshold"] = multiple
        flag = last[name]
        out.append({"setup": name, "matched": None if pd.isna(flag) else bool(flag), "rules": rules})
    return out
