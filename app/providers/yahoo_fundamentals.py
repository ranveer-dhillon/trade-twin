"""Fundamentals from Yahoo. `statements` needs no login; `estimates` needs Yahoo's session token,
which yfinance obtains and Yahoo often refuses."""
import time

import httpx
import yfinance as yf
from yfinance.exceptions import YFRateLimitError

from .base import NotFound, ProviderError, RateLimited

URL = "https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"
# our field -> Yahoo type. The EQ… codes replace legacy names Yahoo now returns empty
# (same mapping as yfinance's fundamentals_v2_fallback_keys).
TYPES = {
    "revenue_ttm": "EQ2CG_TTM", "revenue_q": "EQ2CG_3M", "eps_ttm": "EQ4P8_TTM", "eps_q": "EQ4P8_3M",
    "gross_profit_ttm": "trailingGrossProfit", "operating_income_ttm": "trailingOperatingIncome",
    "net_income_ttm": "trailingNetIncomeCommonStockholders", "ebit_ttm": "trailingEBIT",
    "depreciation_ttm": "trailingReconciledDepreciation", "tax_rate_ttm": "trailingTaxRateForCalcs",
    "fcf_ttm": "trailingFreeCashFlow",
    "common_equity": "quarterlyCommonStockEquity", "total_equity": "quarterlyStockholdersEquity",
    "minority": "quarterlyMinorityInterest", "preferred": "quarterlyPreferredStock",
    "debt": "quarterlyTotalDebt", "cash_and_investments": "quarterlyCashCashEquivalentsAndShortTermInvestments",
    "cash": "quarterlyCashAndCashEquivalents", "current_assets": "quarterlyCurrentAssets",
    "current_liabilities": "quarterlyCurrentLiabilities", "shares": "quarterlyOrdinarySharesNumber",
    "shares_diluted": "EQAFC_3M", "net_income_q": "quarterlyNetIncomeCommonStockholders",
}


class YahooStatements:
    def __init__(self, client=None):
        self.client = client or httpx.Client(timeout=20, headers={"User-Agent": "Mozilla/5.0"})

    def __call__(self, symbol):
        """{field: [{date, value, currency}, ...]} oldest first; fields with no data are absent."""
        now = int(time.time())
        try:
            r = self.client.get(URL + symbol, params={
                "symbol": symbol, "type": ",".join(TYPES.values()),
                "period1": now - 2 * 365 * 86400, "period2": now + 86400})
            if r.status_code == 429:
                raise RateLimited("Yahoo rate limit")
            if r.status_code == 404:
                raise NotFound(f"Yahoo has no fundamentals for {symbol}")
            r.raise_for_status()
            return self.parse(r.json())
        except ProviderError:
            raise
        except Exception as e:
            raise ProviderError(f"{type(e).__name__}: {e}") from e

    @staticmethod
    def parse(payload):
        fields, out = {v: k for k, v in TYPES.items()}, {}
        for block in payload["timeseries"]["result"] or []:
            kind = block["meta"]["type"][0]
            points = []
            for p in block.get(kind) or []:
                cell = p and (p.get("reportedValue") or p.get("restatedValue"))
                if cell and cell.get("raw") is not None:
                    points.append({"date": p["asOfDate"], "value": cell["raw"], "currency": p.get("currencyCode")})
            if points and kind in fields:
                out[fields[kind]] = sorted(points, key=lambda p: p["date"])
        return out


def _num(v):
    return float(v) if isinstance(v, (int, float)) and v == v and abs(v) != float("inf") else None


def estimates(symbol):
    try:
        t = yf.Ticker(symbol)
        info = t.info or {}
        trend, revisions = t.eps_trend, t.eps_revisions
    except YFRateLimitError as e:
        raise RateLimited("Yahoo refused a session token (rate limit)") from e
    except Exception as e:
        raise ProviderError(f"Could not load estimates from Yahoo ({type(e).__name__})") from e

    def cell(df, period, col):
        try:
            v = df.at[period, col]
        except (KeyError, AttributeError, TypeError):
            return None
        return v if isinstance(v, str) else _num(float(v)) if v is not None else None

    return {
        "sector": info.get("sector"), "industry": info.get("industry"), "peg": _num(info.get("trailingPegRatio")),
        "short_pct_float": _num(info.get("shortPercentOfFloat")), "days_to_cover": _num(info.get("shortRatio")),
        "short_date": _num(info.get("dateShortInterest")),
        "eps_next_year": cell(trend, "+1y", "current"), "eps_currency": cell(trend, "+1y", "currency"),
        "eps_this_year": {k: cell(trend, "0y", c) for k, c in
                          (("now", "current"), ("30d", "30daysAgo"), ("90d", "90daysAgo"))},
        "revisions_30d": {"up": cell(revisions, "0y", "upLast30days"), "down": cell(revisions, "0y", "downLast30days")},
    }
