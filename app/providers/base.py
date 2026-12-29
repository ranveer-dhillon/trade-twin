"""Price provider contract. To swap data vendors, implement `daily` and register it."""
from dataclasses import dataclass
from typing import Protocol

import pandas as pd


class ProviderError(Exception):
    """Source failed or returned unusable data."""


class RateLimited(ProviderError):
    """Source asked us to slow down."""


class NotFound(ProviderError):
    """Source answered, and has no data for this symbol."""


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


class PriceProvider(Protocol):
    name: str

    def daily(self, symbol: str, years: int) -> DailySeries: ...


def clean(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """Drop unusable rows; never fill or repair prices."""
    price = ["open", "high", "low", "close"]
    df = df.dropna(subset=price)
    df = df[(df[price] > 0).all(axis=1) & (df.high >= df.low)]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if df.empty:
        raise NotFound(f"No daily prices for {symbol}")
    return df
