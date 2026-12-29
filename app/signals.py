"""Setup rules: the only place they are defined. Screener, scanner, alerts, backtester and replay
all call evaluate(), so they cannot disagree. Row t uses only rows up to t; pass completed bars
(bars.completed) so an unfinished session cannot count."""
import pandas as pd

from . import indicators

WARMUP = 220  # bars: the 200-day average, plus 20 sessions to judge the 50-day slope
DEFAULT_VOLUME_MULTIPLE = 1.5

# rule id -> (label, comparison of value against threshold, unit)
RULES = {
    "above_sma200": ("Close above 200-day average", ">", "price"),
    "sma50_over_sma200": ("50-day average above 200-day", ">", "price"),
    "sma50_rising": ("50-day average higher than 20 sessions ago", ">", "price"),
    "holds_sma50": ("Close at or above 50-day average", ">=", "price"),
    "near_sma20": ("Close no more than 0.5 ATR above 20-day average", "<=", "price"),
    "off_high": ("Distance below 20-day high, at least 1.5 ATR", ">=", "price"),
    "rsi_min": ("RSI 14 at least 35", ">=", "n"),
    "rsi_max": ("RSI 14 at most 60", "<=", "n"),
    "above_high50": ("Close above the previous 50-session high", ">", "price"),
    "above_sma50": ("Close above 50-day average", ">", "price"),
    "upper_half": ("Close in the upper half of the day's range", ">=", "price"),
    "volume": ("Volume against previous 20-day average", ">=", "x"),
}
_UPTREND = ["above_sma200", "sma50_over_sma200", "sma50_rising"]
_BREAKOUT_PRICE = ["above_high50", "above_sma50", "upper_half"]
SETUPS = {"uptrend": _UPTREND,
          "pullback": _UPTREND + ["holds_sma50", "near_sma20", "off_high", "rsi_min", "rsi_max"],
          "breakout": _BREAKOUT_PRICE + ["volume"]}
_COMPARE = {">": pd.Series.gt, ">=": pd.Series.ge, "<": pd.Series.lt, "<=": pd.Series.le}


def evaluate(bars: pd.DataFrame, breakout_volume_multiple: float = DEFAULT_VOLUME_MULTIPLE) -> pd.DataFrame:
    """bars plus indicators, then per rule <id>_value, <id>_threshold, <id>_ok, and the flags
    uptrend, pullback, breakout_price (breakout without the volume test) and breakout.
    Flags and _ok are nullable booleans: NA means not enough history to judge."""
    d = indicators.add_all(bars)
    prior_volume = d.volume.shift(1).rolling(20, min_periods=1).mean().where(prior_count(d) >= 20)
    d["rel_volume"] = (d.volume / prior_volume.where(prior_volume > 0)).map(lambda v: round(v, 4))
    pairs = {
        "above_sma200": (d.close, d.sma200),
        "sma50_over_sma200": (d.sma50, d.sma200),
        "sma50_rising": (d.sma50, d.sma50.shift(20)),
        "holds_sma50": (d.close, d.sma50),
        "near_sma20": (d.close, d.sma20 + 0.5 * d.atr14),
        "off_high": (d.high.rolling(20, min_periods=1).max() - d.close, 1.5 * d.atr14),
        "rsi_min": (d.rsi14, 35.0),
        "rsi_max": (d.rsi14, 60.0),
        "above_high50": (d.close, d.high.shift(1).rolling(50, min_periods=1).max()),
        "above_sma50": (d.close, d.sma50),
        "upper_half": (d.close, (d.high + d.low) / 2),
        "volume": (d.rel_volume, float(breakout_volume_multiple)),
    }
    ready = pd.Series(prior_count(d) >= WARMUP - 1, index=d.index)
    out = {}
    for rule, (value, threshold) in pairs.items():
        threshold = threshold if isinstance(threshold, pd.Series) else pd.Series(threshold, index=d.index)
        ok = _COMPARE[RULES[rule][1]](value, threshold).astype("boolean")
        out[f"{rule}_value"], out[f"{rule}_threshold"] = value, threshold
        out[f"{rule}_ok"] = ok.mask(value.isna() | threshold.isna())
    d = d.assign(**out)

    def every(rules):
        # A missing volume fails the test rather than leaving the setup unknown.
        hit = pd.concat([d[f"{r}_ok"].fillna(False) for r in rules], axis=1).all(axis=1)
        return hit.astype("boolean").mask(~ready)

    d["uptrend"], d["pullback"] = every(SETUPS["uptrend"]), every(SETUPS["pullback"])
    d["breakout_price"], d["breakout"] = every(_BREAKOUT_PRICE), every(SETUPS["breakout"])
    return d


def prior_count(d):
    """For each row, how many rows come before it."""
    return pd.Series(range(len(d)), index=d.index)


def explain(row: pd.Series, setup: str) -> list[dict]:
    """One evaluated row's rules for a setup: why it did or did not match."""
    def plain(v):
        return None if pd.isna(v) else round(float(v), 4)
    return [{"id": r, "label": RULES[r][0], "op": RULES[r][1], "unit": RULES[r][2],
             "value": plain(row[f"{r}_value"]), "threshold": plain(row[f"{r}_threshold"]),
             "ok": None if pd.isna(row[f"{r}_ok"]) else bool(row[f"{r}_ok"])} for r in SETUPS[setup]]


def enabled_matches(pullback, breakout_price, rel_volume, settings) -> list[str]:
    """Which of the user's enabled setups match, from one bar's stored flags."""
    out = []
    if "pullback" in settings.setups and pullback:
        out.append("pullback")
    if "breakout" in settings.setups and breakout_price and rel_volume is not None \
            and rel_volume >= settings.breakout_volume_multiple:
        out.append("breakout")
    return out
