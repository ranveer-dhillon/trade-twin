"""Indicators. Every value uses only that bar and earlier ones; warm-up is NaN."""
import numpy as np
import pandas as pd


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def _wilder(s: pd.Series, n: int) -> pd.Series:
    """Wilder smoothing: seeded with the simple mean of the first n values."""
    x = s.to_numpy(float)
    out = np.full(len(x), np.nan)
    valid = np.flatnonzero(~np.isnan(x))
    if len(valid) >= n:
        i = valid[0] + n - 1
        out[i] = x[valid[0]:i + 1].mean()
        for j in range(i + 1, len(x)):
            out[j] = (out[j - 1] * (n - 1) + x[j]) / n
    return pd.Series(out, index=s.index)


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    gain, loss = _wilder(d.clip(lower=0), n), _wilder((-d).clip(lower=0), n)
    total = gain + loss
    # A completely flat window has no direction: 50 by convention.
    return (100 * gain / total.where(total > 0)).where(total != 0, 50.0)


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    prev = close.shift()
    tr = pd.concat([high - low, (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1)
    return _wilder(tr, n)


def add_all(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for n in (20, 50, 200):
        out[f"sma{n}"] = sma(df.close, n)
    out["rsi14"] = rsi(df.close)
    out["atr14"] = atr(df.high, df.low, df.close)
    out["vol_avg20"] = sma(df.volume.astype(float), 20)
    return out
