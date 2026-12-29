import yfinance as yf
from yfinance.exceptions import YFRateLimitError, YFTickerMissingError

from .base import DailySeries, NotFound, ProviderError, RateLimited, Transient, clean, sum_ttm


class YFinanceProvider:
    name = "yfinance"

    def __init__(self, cache_dir):
        cache_dir.mkdir(parents=True, exist_ok=True)
        yf.set_tz_cache_location(str(cache_dir))
        yf.config.debug.hide_exceptions = False

    def daily(self, symbol, years):
        return self._history(symbol, period=f"{years}y")

    def recent(self, symbol, start):
        return self._history(symbol, start=start)

    def _history(self, symbol, **span):
        try:
            ticker = yf.Ticker(symbol)
            raw = ticker.history(interval="1d", auto_adjust=False, actions=True, timeout=8, **span)
            meta = ticker.get_history_metadata() or {}
        except YFRateLimitError as e:
            raise RateLimited("Yahoo rate limit") from e
        except YFTickerMissingError as e:
            raise NotFound(f"Yahoo has no data for {symbol}") from e
        except OSError as e:  # curl_cffi and socket errors, timeouts included
            raise Transient(f"Could not reach Yahoo ({type(e).__name__})") from e
        except Exception as e:  # unofficial API: any failure shape is possible
            raise ProviderError(f"{type(e).__name__}: {e}") from e
        if raw is None or raw.empty:
            raise NotFound(f"Yahoo has no data for {symbol}")
        df = raw.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close",
                                 "Adj Close": "adj_close", "Volume": "volume"})
        df.index = df.index.strftime("%Y-%m-%d")
        paid = df["Dividends"][df["Dividends"] > 0] if "Dividends" in df else None
        df = df[["open", "high", "low", "close", "adj_close", "volume"]]
        df = clean(df, symbol)
        return DailySeries(df, self.name, meta.get("longName") or meta.get("shortName"),
                           meta.get("currency"), meta.get("exchangeName"), meta.get("instrumentType"),
                           None if paid is None else sum_ttm(paid.items(), df.index[-1]),
                           None if paid is None else [(d, float(a)) for d, a in paid.items()])
