"""One-line technical summary and setup rules, evaluated on the last COMPLETED session only."""
import math

from . import indicators

VERSION = "1"  # bump when a calculation changes, so cached summaries are rebuilt


def summarize(bars):
    d = indicators.add_all(bars)
    last, prev = d.iloc[-1], d.iloc[-2] if len(d) > 1 else None
    year = d.iloc[-252:]
    prior = d.iloc[:-1]
    high20, high50 = d.high.iloc[-20:].max(), prior.high.iloc[-50:].max()
    base_vol = prior.volume.iloc[-20:].mean()
    pct = lambda a, b: 100 * (a / b - 1) if b else None
    s = {
        "as_of": d.index[-1], "close": last.close,
        "change_1d": pct(last.close, prev.close) if prev is not None else None,
        "change_20d": pct(last.close, d.close.iloc[-21]) if len(d) > 20 else None,
        "sma20": last.sma20, "sma50": last.sma50, "sma200": last.sma200,
        "rsi": last.rsi14, "atr_pct": 100 * last.atr14 / last.close,
        "from_high": pct(last.close, year.high.max()) if len(year) == 252 else None,
        "rel_volume": last.volume / base_vol if len(prior) >= 20 and base_vol > 0 else None,
        "dollar_volume": (d.close * d.volume).iloc[-20:].mean() if len(d) >= 20 else None,
        "uptrend": None, "pullback": None, "breakout_price": None,
    }
    if len(d) >= 220:  # 200-day average, plus 20 sessions to judge the 50-day slope
        s["uptrend"] = bool(last.close > last.sma200 and last.sma50 > last.sma200
                            and last.sma50 > d.sma50.iloc[-21])
        s["pullback"] = bool(s["uptrend"] and last.close >= last.sma50
                             and last.close <= last.sma20 + 0.5 * last.atr14
                             and high20 - last.close >= 1.5 * last.atr14
                             and 35 <= last.rsi14 <= 60)
        s["breakout_price"] = bool(last.close > high50 and last.close > last.sma50
                                   and last.close >= (last.high + last.low) / 2)
    return {k: (None if isinstance(v, float) and not math.isfinite(v) else round(float(v), 4)
                if isinstance(v, float) else v) for k, v in s.items()}


def setups(s, settings):
    out = []
    if "pullback" in settings.setups and s["pullback"]:
        out.append("pullback")
    if "breakout" in settings.setups and s["breakout_price"] and s["rel_volume"] is not None \
            and s["rel_volume"] >= settings.breakout_volume_multiple:
        out.append("breakout")
    return out
