"""Stock splits against recorded trades. Prices are split-adjusted by the source, recorded executions are
as traded. This module only detects and proposes; a record changes only when the user confirms it."""
import json
import math
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from .providers.base import NotFound, ProviderError, RateLimited

URL = "https://query1.finance.yahoo.com/v8/finance/chart/"
TTL = timedelta(days=1)
TOLERANCE = 0.02  # an execution may sit just outside the reported day range
FAR = 0.35  # without a known split, only a price this far outside the range is worth a question


def parse_splits(payload):
    """[{date, ratio}] oldest first; ratio is new shares per old share (10 for 10:1, 0.1 for 1:10)."""
    try:
        res = payload["chart"]["result"][0]
        zone = ZoneInfo(res["meta"]["exchangeTimezoneName"])
        out = []
        for event in (res.get("events") or {}).get("splits", {}).values():
            ratio = float(event["numerator"]) / float(event["denominator"])
            if ratio > 0 and ratio != 1:
                day = datetime.fromtimestamp(event["date"], timezone.utc).astimezone(zone).date()
                out.append({"date": day.isoformat(), "ratio": ratio})
    except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError) as e:
        raise ProviderError("Unexpected Yahoo split reply") from e
    return sorted(out, key=lambda s: s["date"])


def fetch_splits(symbol):
    try:
        now = int(datetime.now(timezone.utc).timestamp())
        r = httpx.get(URL + symbol.replace("^", "%5E"), timeout=15, headers={"User-Agent": "Mozilla/5.0"},
                      params={"period1": 631152000, "period2": now + 86400, "interval": "3mo", "events": "split"})
        if r.status_code == 429:
            raise RateLimited("Yahoo rate limit")
        if r.status_code == 404:
            raise NotFound(f"Yahoo has no data for {symbol}")
        r.raise_for_status()
        return parse_splits(r.json())
    except ProviderError:
        raise
    except Exception as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from e


def refresh(data, symbol):
    return data.reference(f"splits:{symbol}", "yahoo_splits", lambda: data.yahoo(lambda: fetch_splits(symbol)), TTL)


def cached(con, symbols):
    """{symbol: [splits]} for the symbols that have been checked. Never fetches."""
    out = {}
    for symbol in symbols:
        row = con.execute("SELECT value FROM kv_cache WHERE key=?", (f"splits:{symbol}",)).fetchone()
        if row:
            out[symbol] = json.loads(row["value"])
    return out


def handled(con):
    """{execution_id: {"split": date of the last split dealt with, "price_ok": bool}}."""
    return {int(r["key"][6:]): json.loads(r["value"])
            for r in con.execute("SELECT key, value FROM settings WHERE key LIKE 'split:%'")}


def mark(con, execution_id, **values):
    row = con.execute("SELECT value FROM settings WHERE key=?", (f"split:{execution_id}",)).fetchone()
    value = (json.loads(row["value"]) if row else {}) | values
    con.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (f"split:{execution_id}", json.dumps(value)))


def forget(con, execution_id):
    con.execute("DELETE FROM settings WHERE key=?", (f"split:{execution_id}",))


def factor_after(splits, since, today):
    return math.prod(s["ratio"] for s in splits if since < s["date"] <= today)


def _inside(price, bar, slack):
    low, high = bar
    return low * (1 - slack) <= price <= high * (1 + slack)


def review(executions, splits, day_range, fetched_on, today, done):
    """Executions that need the user's attention. day_range(date) -> (low, high) from split-adjusted bars,
    or None. fetched_on: the date the bars were downloaded, or None.
    status: as_traded (recorded before a split, in old units), unclear, far_price (no known split explains it)."""
    out = []
    for e in executions:
        state = done.get(e["id"], {})
        since = max(e["date"], state.get("split", ""))
        applicable = [s for s in splits if since < s["date"] <= today]
        factor = math.prod(s["ratio"] for s in applicable)
        bar = day_range(e["date"])
        item = {"execution_id": e["id"], "symbol": e["symbol"], "date": e["date"], "side": e["side"],
                "price": e["price"], "shares": e["shares"]}
        if applicable:
            current = bar is not None and fetched_on is not None and fetched_on >= applicable[-1]["date"]
            old = current and _inside(e["price"] / factor, bar, TOLERANCE)
            new = current and _inside(e["price"], bar, TOLERANCE)
            if new and not old:
                continue
            out.append(item | {"status": "as_traded" if old and not new else "unclear", "factor": factor,
                               "splits": applicable, "new_price": round(e["price"] / factor, 6),
                               "new_shares": round(e["shares"] * factor, 6)})
        elif bar and not state.get("price_ok") and not _inside(e["price"], bar, FAR):
            out.append(item | {"status": "far_price", "low": bar[0], "high": bar[1]})
    return out
