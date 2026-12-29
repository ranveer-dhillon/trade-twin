"""Position sizing, open-position risk and correlation. Money is computed in the account currency and
also shown in CAD, using the Bank of Canada rate and its date. Long only."""
import json
import math
from datetime import date

import pandas as pd

from . import bars as bars_mod, market_clock as clock, money, splits
from .listings import UNIVERSE, market_of
from .providers.base import ProviderError
from .symbols import calendar_code

CORR_SESSIONS = 60  # returns used
CORR_MIN = 40  # fewer shared returns than this says too little
HIGH_CORR = 0.7
MAX_POSITION_PCT = 25
MAX_SECTOR_PCT = 40
ATR_STOPS = 2


def currency_of(ctx, symbol):
    """The listing currency of a ticker already checked to exist."""
    with ctx.db.connect() as con:
        row = con.execute("SELECT currency FROM series_meta WHERE symbol=?", (symbol,)).fetchone()
    if not (row and row["currency"]):
        try:
            return ctx.data.daily(symbol, intraday=False)[1]["currency"] or _market_currency(symbol)
        except ProviderError:
            return _market_currency(symbol)
    return row["currency"]


def _market_currency(symbol):
    return "USD" if market_of(symbol) == "US" or symbol.split(".")[0].endswith("-U") else "CAD"


def rates(data, *currencies):
    """{currency: (CAD per unit, rate date) or None}."""
    return {c: money.latest(data, c) for c in set(currencies)}


def reward_to_risk(entry, stop, targets):
    return [round((t - entry) / (entry - stop), 4) for t in targets]


def concentration_warning(symbol, value, size):
    """value and size in the account currency. One rule for the plan form and the heat page."""
    if size and value is not None and 100 * value / size > MAX_POSITION_PCT:
        return f"{symbol} is {100 * value / size:.0f}% of the account."
    return None


def sizing(entry, stop, targets, shares, currency, settings, fx, symbol=None):
    """fx: rates() result covering the listing and account currencies. shares: the user's own number, or None.
    Whole shares, rounded down, so the risk budget is never exceeded."""
    account, size = settings.account_currency, settings.account_size
    rps = entry - stop
    out = {"currency": currency, "account_currency": account, "account_size": size,
           "risk_pct_setting": settings.risk_per_trade_pct, "risk_per_share": round(rps, 6),
           "reward_to_risk": reward_to_risk(entry, stop, targets), "suggested_shares": None, "sizing_reason": None,
           "shares_used": shares, "risk_budget_account": None, "risk_account": None, "risk_cad": None,
           "value_account": None, "value_cad": None, "account_pct": None, "risk_pct": None,
           "fx_currency": None, "fx_rate": None, "fx_date": None, "warnings": []}
    listing, home = fx.get(currency), fx.get(account)
    # The one rate that is not 1: the listing's, or the account's when the stock is in CAD.
    foreign = currency if currency != "CAD" else account
    if foreign != "CAD" and fx.get(foreign):
        out["fx_currency"], (out["fx_rate"], out["fx_date"]) = foreign, fx[foreign]
    if not listing or not home:
        out["sizing_reason"] = f"No current exchange rate for {currency if not listing else account}. Sizing needs one."
        return out
    convert = listing[0] / home[0]  # account currency per unit of the listing currency
    per_share = rps * convert
    price = entry * convert
    if size is None:
        out["sizing_reason"] = "Account size is not set. Enter it in Settings to size positions."
    else:
        budget = size * settings.risk_per_trade_pct / 100
        out["risk_budget_account"] = budget
        suggested = math.floor(budget / per_share + 1e-9)
        affordable = math.floor(size / price + 1e-9)
        if suggested > affordable:
            out["warnings"].append(f"Sized to risk, this position would cost more than the account. "
                                   f"Capped from {suggested:,} to {affordable:,} shares.")
            suggested = affordable
        out["suggested_shares"] = suggested
        if not suggested:
            out["sizing_reason"] = ("One share risks more than your risk budget." if per_share > budget
                                    else "One share costs more than the account.")
    used = shares if shares is not None else out["suggested_shares"]
    out["shares_used"] = used
    if used:
        out["risk_account"] = used * per_share
        out["risk_cad"] = used * rps * listing[0]
        out["value_account"] = used * price
        out["value_cad"] = used * entry * listing[0]
        if size:
            out["account_pct"] = 100 * out["value_account"] / size
            out["risk_pct"] = 100 * out["risk_account"] / size
            if out["value_account"] > size + 1e-9:
                out["warnings"].append("This position costs more than the account.")
            if out["risk_account"] > out["risk_budget_account"] + 1e-6:
                out["warnings"].append(f"This risks more than your {settings.risk_per_trade_pct:g}% limit.")
            large = symbol and concentration_warning(symbol, out["value_account"], size)
            if large:
                out["warnings"].append(large)
    return out


def holding_until(symbol, now, sessions):
    """The date of the Nth trading session from now."""
    cal = clock.calendar(calendar_code(symbol))
    day = cal.date_to_session(pd.Timestamp(now).tz_convert(cal.tz).normalize().tz_localize(None), "next")
    return cal.sessions_window(day, sessions + 1)[-1].strftime("%Y-%m-%d")


def suggested_stops(entry, close, atr, supports):
    """Calculations offered as starting points, never advice. supports: saved support prices."""
    base = entry or close
    out = []
    if base and atr and base > ATR_STOPS * atr:
        out.append({"label": "2 ATR below entry", "price": round(base - ATR_STOPS * atr, 2),
                    "formula": f"{base:.2f} - {ATR_STOPS} x ATR(14) {atr:.2f}"})
    below = [p for p in supports if base and p < base]
    if below:
        out.append({"label": "Saved support", "price": round(max(below), 4),
                    "formula": "your nearest saved support below the entry"})
    return out


def price_info(data, symbol):
    """Last cached price with its status. Never touches the network."""
    cached = data.cached(symbol)
    if not cached:
        return None
    bars, meta = cached
    code = calendar_code(symbol)
    complete = bars_mod.completed(bars, symbol, meta["fetched_at"])
    done = complete.index[-1] if len(complete) else ""
    stale = done < clock.last_completed_session(code, data.now())
    partial = len(complete) < len(bars)
    return {"last": float(bars.close.iloc[-1]), "as_of": bars.index[-1], "fetched_at": meta["fetched_at"],
            "status": "stale" if stale else "delayed" if partial else "current",
            "name": meta["name"], "currency": meta["currency"]}


def split_issues(con, data, today, symbols):
    """Recorded trades that need a look after a stock split (splits.review), judged on cached data only.
    today: 'YYYY-MM-DD'."""
    known, done = splits.cached(con, symbols), splits.handled(con)
    out = []
    for symbol in symbols:
        rows = [dict(r) for r in con.execute("SELECT * FROM executions WHERE symbol=?", (symbol,))]
        if not rows:
            continue
        bars, meta = data.cached(symbol) or (None, None)

        def day_range(day, bars=bars):
            upto = None if bars is None else bars.loc[:day]
            if upto is None or not len(upto) or (date.fromisoformat(day) - date.fromisoformat(upto.index[-1])).days > 4:
                return None
            return float(upto.low.iloc[-1]), float(upto.high.iloc[-1])

        out += splits.review(rows, known.get(symbol, []), day_range, meta and meta["fetched_at"][:10], today, done)
    return out


def split_flags(db, data, today, symbols):
    """Tickers with a stock split the recorded trades do not reflect yet, so their cost and stop are in old
    units."""
    with db.connect() as con:
        issues = split_issues(con, data, today, list(splits.cached(con, symbols)))  # no split, no flag
    return {i["symbol"] for i in issues if i["status"] != "far_price"}


def heat(open_positions, plans, prices, fx, settings, split_flags=frozenset()):
    """open_positions: positions.build trades still open. prices: {symbol: price_info or None}.
    A position whose risk cannot be known is listed as unknown and never counted as zero."""
    account, size = settings.account_currency, settings.account_size
    home = fx.get(account)
    rows, unknown = [], []
    for p in open_positions:
        symbol, info, plan = p["symbol"], prices.get(p["symbol"]), plans.get(p["plan_id"])
        currency = p["currency"] or (info or {}).get("currency")
        rate = fx.get(currency)
        stop = plan["stop"] if plan else None
        last = info["last"] if info else None
        flagged = symbol in split_flags
        row = {"symbol": symbol, "name": (info or {}).get("name") or UNIVERSE.get(symbol, {}).get("name"),
               "sector": UNIVERSE.get(symbol, {}).get("sector") or "Unclassified",
               "opening_execution_id": p["opening_execution_id"], "opened": p["opened"], "plan_id": p["plan_id"],
               "currency": currency, "shares": p["open_shares"], "avg_cost": p["avg_cost"], "last": last,
               "last_date": (info or {}).get("as_of"), "status": (info or {}).get("status"),
               "fetched_at": (info or {}).get("fetched_at"), "stop": stop,
               "value_account": None, "value_cad": None, "unrealized_pnl": None, "unrealized_pnl_cad": None,
               "risk_listing": None, "risk_account": None, "risk_cad": None, "risk_pct": None,
               "reason": None, "value_reason": None}
        if flagged:
            row["value_reason"] = "A stock split needs review before this can be valued"
        elif last is None:
            row["value_reason"] = "No prices downloaded yet. Open the chart to load them."
        else:
            row["unrealized_pnl"] = (last - p["avg_cost"]) * p["open_shares"]
            if rate:
                row["value_cad"] = last * p["open_shares"] * rate[0]
                if p["cost_cad"] is not None:
                    row["unrealized_pnl_cad"] = row["value_cad"] - p["cost_cad"]
                else:
                    row["value_reason"] = "No exchange rate for an entry date, so CAD profit is unknown"
                if home:
                    row["value_account"] = row["value_cad"] / home[0]
            else:
                row["value_reason"] = f"No current {currency} exchange rate"
        if flagged:
            row["reason"] = row["value_reason"]
        elif stop is None:
            row["reason"] = "No plan with a stop is linked"
        elif last is None:
            row["reason"] = row["value_reason"]
        elif last <= stop:
            row["reason"] = "Price is at or below the stop. Check whether it should have been sold."
        elif not rate or not home:
            row["reason"] = f"No current {currency if not rate else account} exchange rate"
        else:
            row["risk_listing"] = (last - stop) * p["open_shares"]
            row["risk_cad"] = row["risk_listing"] * rate[0]
            row["risk_account"] = row["risk_cad"] / home[0]
            if size:
                row["risk_pct"] = 100 * row["risk_account"] / size
        if row["risk_account"] is None:
            unknown.append(symbol)
        rows.append(row)
    known = [r["risk_account"] for r in rows if r["risk_account"] is not None]
    total = sum(known) if known else (0.0 if not rows else None)
    values = [r["value_account"] for r in rows if r["value_account"] is not None]
    sectors = {}
    for r in rows:
        if r["value_account"] is not None:
            sectors[r["sector"]] = sectors.get(r["sector"], 0.0) + r["value_account"]
    invested = sum(values)
    sector_rows = [{"sector": s, "value_account": v, "pct_of_invested": 100 * v / invested,
                    "pct_of_account": 100 * v / size if size else None}
                   for s, v in sorted(sectors.items(), key=lambda kv: -kv[1])]
    warnings = []
    if unknown:
        warnings.append(f"Risk is unknown for {', '.join(unknown)}. The total leaves it out, so real risk is higher.")
    warnings += [w for r in rows if (w := concentration_warning(r["symbol"], r["value_account"], size))]
    if len(values) > 1:
        warnings += [f"{s['pct_of_invested']:.0f}% of the money invested is in {s['sector']}." for s in sector_rows
                     if s["pct_of_invested"] > MAX_SECTOR_PCT and s["sector"] != "Unclassified"]
    # Rates that went into the figures: each listing's, and the account's when it is not CAD.
    used = {r["currency"] for r in rows} | ({account} if rows else set())
    used_rates = [{"currency": c, "rate": fx[c][0], "date": fx[c][1]} for c in sorted(c for c in used if c and c != "CAD")
                  if fx.get(c)]
    return {"account_currency": account, "account_size": size, "positions": rows, "unknown": unknown,
            "total_risk_account": total,
            "total_risk_cad": sum(r["risk_cad"] for r in rows if r["risk_cad"] is not None) if total is not None else None,
            "total_risk_pct": 100 * total / size if size and total is not None else None,
            "total_value_account": invested if values else None, "unvalued": len(rows) - len(values),
            "sectors": sector_rows, "warnings": warnings,
            "fx_rates": used_rates, "fx_date": min((r["date"] for r in used_rates), default=None)}


def correlation(series):
    """series: {symbol: adjusted close by exchange date, completed sessions only}. Each pair is compared on
    the dates both traded, so a holiday on one exchange does not misalign the returns."""
    out = []
    names = sorted(series)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            both = pd.concat([series[a], series[b]], axis=1, join="inner").dropna().sort_index()
            returns = both.iloc[-(CORR_SESSIONS + 1):].pct_change().dropna()
            n = len(returns)
            value, reason = None, None
            if n < CORR_MIN:
                reason = f"Only {n} shared sessions; {CORR_MIN} are needed"
            else:
                value = returns.iloc[:, 0].corr(returns.iloc[:, 1])
                value, reason = (None, "A price did not move") if pd.isna(value) else (float(value), None)
            out.append({"a": a, "b": b, "value": value, "sessions": n, "reason": reason,
                        "from": returns.index[0] if n else None, "to": returns.index[-1] if n else None})
    return out


def correlation_warnings(pairs):
    return [f"{p['a']} and {p['b']} have moved closely together (correlation {p['value']:.2f} over "
            f"{p['sessions']} sessions). Treat them as one larger position."
            for p in pairs if p["value"] is not None and p["value"] >= HIGH_CORR]


def completed_closes(data, symbol):
    cached = data.cached(symbol)
    if not cached:
        return None
    bars, meta = cached
    return bars_mod.completed(bars, symbol, meta["fetched_at"]).adj_close


def targets_json(targets):
    return json.dumps(sorted(targets))
