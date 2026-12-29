"""Several tickers as percent change from the first date they all have."""
from typing import Literal

import pandas as pd
from fastapi import APIRouter, HTTPException

from .. import bars as bars_mod
from ..providers.base import ProviderError
from ..symbols import normalize

MONTHS = {"3M": 3, "6M": 6, "1Y": 12, "2Y": 24, "All": None}
MAX_SYMBOLS = 6


def week_of(day):
    """The Monday of a date's week. Exchanges have different holidays, so weeks are matched by this."""
    d = pd.Timestamp(day)
    return (d - pd.Timedelta(days=d.weekday())).strftime("%Y-%m-%d")


def normalise(closes, months):
    """closes: {symbol: {date: close}}. Returns (base_date, {symbol: [{time, pct}]}). The base is the
    first date in range that every ticker has; (None, {}) when there is none."""
    if not closes:
        return None, {}
    common = set.intersection(*(set(c) for c in closes.values()))
    if months:
        end = max(max(c) for c in closes.values())
        cutoff = (pd.Timestamp(end) - pd.DateOffset(months=months)).strftime("%Y-%m-%d")
        common = {d for d in common if d >= cutoff}
    if not common:
        return None, {}
    base = min(common)
    return base, {s: [{"time": d, "pct": round((v / c[base] - 1) * 100, 4)} for d, v in sorted(c.items()) if d >= base]
                  for s, c in closes.items()}


def router(ctx):
    api = APIRouter()

    @api.get("/api/compare")
    def compare(symbols: str, range: Literal["3M", "6M", "1Y", "2Y", "All"] = "6M", tf: Literal["1d", "1w"] = "1d"):
        asked = list(dict.fromkeys(s.strip() for s in symbols.split(",") if s.strip()))
        if not 1 <= len(asked) <= MAX_SYMBOLS:
            raise HTTPException(422, f"Choose 1 to {MAX_SYMBOLS} tickers.")
        closes, info, failed = {}, {}, []
        for raw in asked:
            try:
                symbol = normalize(raw)
                if symbol in closes:
                    continue
                bars, meta = ctx.data.daily(symbol)
            except (ValueError, ProviderError) as e:
                failed.append({"symbol": raw.upper()[:20], "reason": str(e)})
                continue
            if tf == "1w":
                bars = bars_mod.weekly(bars, symbol, meta["fetched_at"])
            closes[symbol] = {week_of(d) if tf == "1w" else d: float(c) for d, c in zip(bars.index, bars.close)}
            info[symbol] = {"symbol": symbol, "name": meta["name"], 
                            "currency": None if symbol.startswith("^") else meta["currency"],
                            "status": meta["status"], "warning": meta["warning"], "last_bar": meta["last_bar"],
                            "fetched_at": meta["fetched_at"], "provider": meta["provider"]}
        base, points = normalise(closes, MONTHS[range])
        series = [{**info[s], "points": p, "base_close": round(closes[s][base], 4),
                   "last_close": round(closes[s][p[-1]["time"]], 4), "return_pct": p[-1]["pct"]}
                  for s, p in points.items()]
        return {"base_date": base, "series": series, "failed": failed,
                "reason": "These tickers have no date in common in this range." if closes and not base else None}

    return api
