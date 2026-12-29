"""Fallback: Yahoo's chart endpoint directly, for when the yfinance library breaks.
Same upstream company, so it does not help if Yahoo itself is down or rate limiting."""
import httpx
import pandas as pd

from .base import DailySeries, NotFound, ProviderError, RateLimited, Transient, clean, sum_ttm

URL = "https://query1.finance.yahoo.com/v8/finance/chart/"


class YahooChartProvider:
    name = "yahoo_chart"

    def __init__(self, client=None):
        self.client = client or httpx.Client(timeout=httpx.Timeout(8, connect=4), headers={"User-Agent": "Mozilla/5.0"})

    def daily(self, symbol, years):
        return self._get(symbol, pd.Timestamp.now("UTC") - pd.DateOffset(years=years))

    def recent(self, symbol, start):
        return self._get(symbol, pd.Timestamp(start, tz="UTC"))

    def _get(self, symbol, start):
        now = pd.Timestamp.now("UTC")
        params = {"period1": int(start.timestamp()),
                  "period2": int(now.timestamp()) + 86400, "interval": "1d", "events": "div"}
        try:
            r = self.client.get(URL + symbol.replace("^", "%5E"), params=params)
            if r.status_code == 429:
                raise RateLimited("Yahoo rate limit")
            if r.status_code == 404:
                raise NotFound(f"Yahoo has no data for {symbol}")
            if r.status_code >= 500:
                raise Transient(f"Yahoo server error {r.status_code}")
            r.raise_for_status()
            return self.parse(r.json(), symbol)
        except ProviderError:
            raise
        except httpx.TransportError as e:
            raise Transient(f"Could not reach Yahoo ({type(e).__name__})") from e
        except Exception as e:
            raise ProviderError(f"{type(e).__name__}: {e}") from e

    def parse(self, payload, symbol):
        res = payload["chart"]["result"][0]
        meta, quote = res["meta"], res["indicators"]["quote"][0]
        if not res.get("timestamp"):
            raise NotFound(f"Yahoo has no daily prices for {symbol}")
        idx = pd.to_datetime(res["timestamp"], unit="s", utc=True).tz_convert(meta["exchangeTimezoneName"])
        adj = res["indicators"].get("adjclose", [{}])[0].get("adjclose") or quote["close"]
        df = pd.DataFrame({k: quote[k] for k in ("open", "high", "low", "close")}
                          | {"adj_close": adj, "volume": quote["volume"]},
                          index=idx.strftime("%Y-%m-%d"), dtype=float)
        df = clean(df, symbol)
        paid = [(pd.Timestamp(d["date"], unit="s", tz="UTC").tz_convert(meta["exchangeTimezoneName"]).strftime("%Y-%m-%d"),
                 d["amount"]) for d in res.get("events", {}).get("dividends", {}).values()]
        return DailySeries(df, self.name, meta.get("longName") or meta.get("shortName"),
                           meta.get("currency"), meta.get("exchangeName"), meta.get("instrumentType"),
                           sum_ttm(paid, df.index[-1]), paid)
