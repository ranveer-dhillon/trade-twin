"""One-line technical summary, evaluated on the last COMPLETED session only. Setup rules are in signals.py."""
import math

import pandas as pd

from . import signals

VERSION = "1"  # bump when a calculation changes, so cached summaries are rebuilt


def summarize(bars):
    d = signals.evaluate(bars)
    last, prev = d.iloc[-1], d.iloc[-2] if len(d) > 1 else None
    year = d.iloc[-252:]
    pct = lambda a, b: 100 * (a / b - 1) if b else None
    flag = lambda v: None if pd.isna(v) else bool(v)
    s = {
        "as_of": d.index[-1], "close": last.close,
        "change_1d": pct(last.close, prev.close) if prev is not None else None,
        "change_20d": pct(last.close, d.close.iloc[-21]) if len(d) > 20 else None,
        "sma20": last.sma20, "sma50": last.sma50, "sma200": last.sma200,
        "rsi": last.rsi14, "atr_pct": 100 * last.atr14 / last.close,
        "from_high": pct(last.close, year.high.max()) if len(year) == 252 else None,
        "rel_volume": last.rel_volume,
        "dollar_volume": (d.close * d.volume).iloc[-20:].mean() if len(d) >= 20 else None,
        "uptrend": flag(last.uptrend), "pullback": flag(last.pullback),
        "breakout_price": flag(last.breakout_price),
    }
    return {k: (None if isinstance(v, float) and not math.isfinite(v) else round(float(v), 4)
                if isinstance(v, float) else v) for k, v in s.items()}


def setups(s, settings):
    return signals.enabled_matches(s["pullback"], s["breakout_price"], s["rel_volume"], settings)
