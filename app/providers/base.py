"""Price provider contract. To swap data vendors, implement `daily` and register it."""
import unicodedata
from dataclasses import dataclass
from typing import Protocol

import pandas as pd


class ProviderError(Exception):
    """Source failed or returned unusable data."""


class RateLimited(ProviderError):
    """Source asked us to slow down."""


class NotFound(ProviderError):
    """Source answered, and has no data for this symbol."""


class Transient(ProviderError):
    """Network trouble or a server error: worth one retry."""


class Rejected(ProviderError):
    """The reply is unusable as a replacement for what is already stored."""


@dataclass
class DailySeries:
    # index: 'YYYY-MM-DD'; columns: open high low close adj_close volume.
    # OHLC is split-adjusted, NOT dividend-adjusted. adj_close is both.
    bars: pd.DataFrame
    provider: str
    name: str | None = None
    currency: str | None = None
    exchange: str | None = None
    kind: str | None = None
    # Dividends per share over the last 12 months, in the listing's currency. None = unknown.
    dividends_ttm: float | None = None
    # ('YYYY-MM-DD', amount) paid within the bars' range. None = the source does not say.
    dividends: list | None = None


class PriceProvider(Protocol):
    name: str

    def daily(self, symbol: str, years: int) -> DailySeries: ...

    # Optional. Bars from `start` ('YYYY-MM-DD') to now. Without it every refresh is a full download.
    def recent(self, symbol: str, start: str) -> DailySeries: ...


def sum_ttm(dividends, last_bar):
    """dividends: iterable of ('YYYY-MM-DD', amount)."""
    start = (pd.Timestamp(last_bar) - pd.Timedelta(days=365)).strftime("%Y-%m-%d")
    return float(sum(a for d, a in dividends if d > start))


def clean(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """Drop unusable rows; never fill or repair prices."""
    price = ["open", "high", "low", "close"]
    df = df.dropna(subset=price)
    df = df[(df[price] > 0).all(axis=1) & (df.high >= df.low)]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if df.empty:
        raise NotFound(f"No daily prices for {symbol}")
    return df


def plain(text):
    """ASCII version of a header value ("Zoé" becomes "Zoe"): HTTP headers cannot carry anything else."""
    return unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().strip()
