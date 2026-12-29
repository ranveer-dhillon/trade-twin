"""Fundamental ratios, computed here from reported figures. Pure functions, no I/O.

Every metric is {value, reason, as_of, note}. value None means N/A, and reason says why.
Percentages are in percent units."""
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd

# key, label, unit, group
METRICS = [
    ("market_cap", "Market cap", "money", "Valuation"), ("pe", "P/E (TTM)", "x", "Valuation"),
    ("forward_pe", "Forward P/E (next FY)", "x", "Valuation"), ("peg", "PEG", "x", "Valuation"),
    ("ps", "P/S", "x", "Valuation"), ("pb", "P/B", "x", "Valuation"), ("ev_ebitda", "EV/EBITDA", "x", "Valuation"),
    ("gross_margin", "Gross margin", "%", "Profitability"), ("operating_margin", "Operating margin", "%", "Profitability"),
    ("net_margin", "Net margin", "%", "Profitability"), ("roe", "ROE", "%", "Profitability"),
    ("roic", "ROIC", "%", "Profitability"), ("fcf", "Free cash flow (TTM)", "money", "Profitability"),
    ("revenue_growth", "Revenue growth, latest quarter YoY", "%", "Growth"),
    ("eps_growth", "EPS growth, latest quarter YoY", "%", "Growth"),
    ("eps_revision_30d", "This-year EPS estimate, 30-day change", "%", "Growth"),
    ("eps_revision_90d", "This-year EPS estimate, 90-day change", "%", "Growth"),
    ("debt_equity", "Debt/equity", "x", "Balance sheet"), ("current_ratio", "Current ratio", "x", "Balance sheet"),
    ("dividend_yield", "Dividend yield (TTM)", "%", "Shareholder"), ("beta", "Beta (5y monthly)", "x", "Shareholder"),
    ("short_pct_float", "Short interest, % of float", "%", "Shareholder"),
    ("days_to_cover", "Short interest, days to cover", "x", "Shareholder"),
]
STATEMENT_MAX_AGE = 200  # days; longer than a half-yearly reporter's gap
PRICE_BASED = ("market_cap", "pe", "forward_pe", "peg", "ps", "pb", "ev_ebitda", "dividend_yield")
# Above these a ratio usually says more about a tiny denominator than about the company.
EXTREME = {"pe": 100, "forward_pe": 100, "peg": 10, "ps": 100, "pb": 50, "ev_ebitda": 100}
BIG_CHANGE = 200  # percent; growth and revisions beyond this get the small-base note


def ok(value, as_of=None, note=None):
    return {"value": round(float(value), 4), "reason": None, "as_of": as_of, "note": note}


def na(reason):
    return {"value": None, "reason": reason, "as_of": None, "note": None}


def compute(st, price, currency, price_date, fx, today, dividends_ttm=None, beta=None, est=None, est_error=None,
            inactive=False):
    """st: statements; fx: {currency: CAD per unit}; est: estimates or None.
    inactive: the ticker no longer trades, so nothing is worked out from its last price."""
    out = {}
    newest = max((p[-1]["date"] for p in st.values()), default=None)
    old = newest and (today - date.fromisoformat(newest)).days > STATEMENT_MAX_AGE
    missing = "Not reported by the source" if st else "No financial statements (normal for funds and indexes)"

    def get(field):
        """Latest value, only if it belongs to the newest reporting period."""
        p = st.get(field)
        if p and (date.fromisoformat(newest) - date.fromisoformat(p[-1]["date"])).days <= 100:
            return p[-1]["value"]

    def on(*fields):
        """Period of the oldest figure used: TTM and balance sheet can be a quarter apart."""
        return min((st[f][-1]["date"] for f in fields if f in st), default=newest)

    statement_ccy = next((p[-1]["currency"] for p in st.values() if p[-1]["currency"]), None)

    def convert(amount, src, dst):
        if src == dst:
            return amount
        return amount * fx[src] / fx[dst] if fx.get(src) and fx.get(dst) else None

    local_price = convert(price, currency, statement_ccy) if statement_ccy else None  # in statement currency
    no_fx = f"No current exchange rate from {currency} to {statement_ccy}"

    def ratio(num, den, as_of, scale=1.0, bad="Negative or zero denominator"):
        if num is None or den is None:
            return na(missing)
        return ok(scale * num / den, as_of) if den > 0 else na(bad)

    # Share count. Reported ordinary shares do not match the listed unit for ADRs and some dual-class
    # stocks. The diluted average is per listed unit (the basis for EPS), so it acts as the check.
    eps, shares, diluted, note = get("eps_ttm"), get("shares"), get("shares_diluted"), None
    # The wide band leaves alone companies whose second share class is outside the average (CVNA, CRT-UN.TO).
    if diluted and (not shares or not 0.6 < shares / diluted < 1.6):
        shares, note = diluted, "Uses the diluted average share count (ADR, dual-class or recent split)"
    elif shares and not diluted:
        note = "Share count could not be cross-checked"
    ni = _net_income(st, get("net_income_ttm"))
    if ni and eps and diluted and abs(eps) >= 0.1 and on("eps_ttm") == on("net_income_ttm") \
            and not 0.67 < ni / (eps * diluted) < 1.5:
        ni = None
        ni_reason = "Source figures contradict each other"
    else:
        ni_reason = missing
    cap = shares * local_price if shares and local_price else None
    why = missing if not st or not shares else no_fx

    def priced(num, den, as_of, bad):
        if num is None and den is not None:
            return na(why)
        m = ratio(num, den, as_of, bad=bad)
        return {**m, "note": note} if m["value"] is not None else m

    out["market_cap"] = {**ok(shares * price, price_date), "note": note} if shares else na(missing)
    if eps is None or local_price is None:
        out["pe"] = na(missing if eps is None else no_fx)
    else:
        out["pe"] = ratio(local_price, eps, on("eps_ttm"), bad="Loss over the last 12 months")
    revenue = get("revenue_ttm")
    out["ps"] = priced(cap, revenue, on("revenue_ttm"), "No revenue")
    out["pb"] = priced(cap, get("common_equity"), on("common_equity"), "Negative book value")

    ebit, dep, debt = get("ebit_ttm"), get("depreciation_ttm"), get("debt")
    cash = get("cash_and_investments") if get("cash_and_investments") is not None else get("cash")
    ebitda = ebit + dep if ebit is not None and dep is not None else None
    ev = cap + (debt or 0) + (get("minority") or 0) + (get("preferred") or 0) - cash if cap and cash is not None else None
    if ebitda is None:
        out["ev_ebitda"] = na(missing)
    elif not _same_period(st, "ebit_ttm", "depreciation_ttm"):
        out["ev_ebitda"] = na("Trailing earnings and depreciation cover different periods")
    elif ev is not None and ev <= 0:  # would otherwise look "cheap" to a screener
        out["ev_ebitda"] = na("Cash exceeds market value plus debt")
    else:
        out["ev_ebitda"] = priced(ev, ebitda, on("ebit_ttm", "debt", "cash_and_investments"), "Negative EBITDA")

    for key, field, label in (("gross_margin", "gross_profit_ttm", "gross profit"),
                              ("operating_margin", "operating_income_ttm", "operating profit")):
        out[key] = _margin(st, field, None, get(field), revenue, ratio, on, label)
    out["net_margin"] = _margin(st, "net_income_ttm", "net_income_q", ni, revenue, ratio, on, "profit")
    out["roe"] = ratio(ni, get("common_equity"), on("net_income_ttm", "common_equity"), 100, "Negative book value")
    if ni is None:
        out["net_margin"] = out["roe"] = na(ni_reason)
    tax, equity = get("tax_rate_ttm"), get("total_equity")
    nopat = ebit * (1 - tax) if ebit is not None and tax is not None else None
    out["roic"] = ratio(nopat, equity + (debt or 0) if equity is not None else None,
                        on("ebit_ttm", "total_equity", "debt"), 100, "Negative invested capital")
    if nopat is not None and not _same_period(st, "ebit_ttm", "tax_rate_ttm"):
        out["roic"] = na("Trailing earnings and tax rate cover different periods")
    fcf = get("fcf_ttm")
    out["fcf"] = ok(fcf, on("fcf_ttm"), f"In {statement_ccy}") if fcf is not None else na(missing)
    out["debt_equity"] = ratio(debt, equity, on("debt", "total_equity"), bad="Negative equity")
    out["current_ratio"] = ratio(get("current_assets"), get("current_liabilities"), on("current_assets", "current_liabilities"))
    for key, a, b in (("debt_equity", "debt", "total_equity"), ("current_ratio", "current_assets", "current_liabilities")):
        if out[key]["value"] is not None and not _same_period(st, a, b):
            out[key] = na("Balance sheet figures are from different dates")
    out["revenue_growth"] = _yoy(st.get("revenue_q"), newest, missing)
    out["eps_growth"] = _yoy(st.get("eps_q"), newest, missing)

    if old:
        for m in out.values():
            if m["value"] is not None:
                m["note"] = f"Old statements (period ending {newest})"

    out["dividend_yield"] = na("Not loaded yet; fills in at the next price refresh") if dividends_ttm is None \
        else ok(100 * dividends_ttm / price, price_date)
    out["beta"] = beta or na("Not calculated")
    out.update(_from_estimates(est, est_error, price, currency, price_date, convert))
    for key, m in out.items():
        if m["value"] is None:
            continue
        if key in EXTREME and m["value"] > EXTREME[key]:
            _add_note(m, "Extreme value: the figure it is divided by is small")
        elif (key.endswith("_growth") or key.startswith("eps_revision")) and abs(m["value"]) >= BIG_CHANGE:
            _add_note(m, "Large change from a small base")
    if inactive:
        for key in PRICE_BASED:
            out[key] = na("No recent trading, so ratios that use the price are not shown")
    result = {key: out[key] for key, *_ in METRICS}
    # For sorting and comparing across listing currencies. Not shown among the ratios.
    cap, rate = out["market_cap"], fx.get(currency)
    result["market_cap_cad"] = ok(cap["value"] * rate, cap["as_of"]) if cap["value"] is not None and rate \
        else na(cap["reason"] or f"No current {currency} exchange rate")
    return result


def _add_note(metric, text):
    metric["note"] = f"{metric['note']}. {text}" if metric["note"] else text


def _four_quarters(points, end):
    """Sum of four consecutive quarters ending on `end`, or None."""
    q = [p for p in points or [] if p["date"] <= end][-4:]
    if len(q) != 4 or q[-1]["date"] != end:
        return None
    if not 260 <= (date.fromisoformat(end) - date.fromisoformat(q[0]["date"])).days <= 290:
        return None
    return sum(p["value"] for p in q)


def _same_period(st, a, b):
    return st[a][-1]["date"] == st[b][-1]["date"]


def _margin(st, field, quarters, profit, revenue, ratio, on, label):
    """Profit and revenue must cover the same twelve months: sources often update one before the other.
    Four quarters stand in for whichever trailing figure ends elsewhere, where quarters are known."""
    a, b = st.get(field), st.get("revenue_ttm")
    if profit is None or revenue is None or _same_period(st, field, "revenue_ttm"):
        return ratio(profit, revenue, on(field, "revenue_ttm"), 100, "No revenue")
    for end in sorted((a[-1]["date"], b[-1]["date"]), reverse=True):
        earned = profit if a[-1]["date"] == end else _four_quarters(st.get(quarters), end)
        sales = revenue if b[-1]["date"] == end else _four_quarters(st.get("revenue_q"), end)
        if earned is not None and sales is not None:
            return ratio(earned, sales, end, 100, "No revenue")
    return na(f"Trailing {label} and revenue cover different periods")


def _net_income(st, trailing):
    """Yahoo's trailing figure is occasionally wrong; four matching quarters are more reliable."""
    q = (st.get("net_income_q") or [])[-4:]
    if trailing is not None and len(q) == 4 and q[-1]["date"] == st["net_income_ttm"][-1]["date"] \
            and 260 <= (date.fromisoformat(q[-1]["date"]) - date.fromisoformat(q[0]["date"])).days <= 290:
        return sum(p["value"] for p in q)
    return trailing


def _yoy(points, newest, missing):
    if not points or points[-1]["date"] != newest:
        return na(missing)
    last = points[-1]
    for p in points[:-1]:
        if 350 <= (date.fromisoformat(last["date"]) - date.fromisoformat(p["date"])).days <= 380:
            if p["value"] <= 0:
                return na("Year-ago figure was zero or negative")
            return ok(100 * (last["value"] / p["value"] - 1), last["date"])
    return na("No matching quarter a year earlier")


def _from_estimates(est, error, price, currency, price_date, convert):
    keys = ("forward_pe", "peg", "eps_revision_30d", "eps_revision_90d", "short_pct_float", "days_to_cover")
    if est is None:
        return {k: na(error or "Not loaded") for k in keys}
    out, none = {k: na("Not provided by the source") for k in keys}, "Forecast is a loss"
    eps = est.get("eps_next_year")
    if eps is not None:
        # An estimate with an unknown currency cannot safely be compared with the price.
        p = convert(price, currency, est["eps_currency"]) if est.get("eps_currency") else None
        out["forward_pe"] = na("Estimate currency unknown or no exchange rate") if p is None \
            else ok(p / eps, price_date) if eps > 0 else na(none)
    if est.get("peg") is not None:
        out["peg"] = ok(est["peg"], None, "Calculated by Yahoo")
    trend = est.get("eps_this_year") or {}
    for days in ("30d", "90d"):
        now, then = trend.get("now"), trend.get(days)
        if now is not None and then:
            out[f"eps_revision_{days}"] = ok(100 * (now - then) / abs(then))
    when = est.get("short_date") and datetime.fromtimestamp(est["short_date"], timezone.utc).date().isoformat()
    if est.get("short_pct_float") is not None:
        out["short_pct_float"] = ok(100 * est["short_pct_float"], when)
    if est.get("days_to_cover") is not None:
        out["days_to_cover"] = ok(est["days_to_cover"], when)
    return out


def beta(stock: pd.Series, index: pd.Series, name):
    """Monthly total-return beta over up to 60 months. Series are adjusted closes by date string."""
    def monthly(s):
        s = pd.Series(s.to_numpy(float), index=pd.to_datetime(s.index)).dropna()
        return s.groupby(s.index.to_period("M")).last().iloc[:-1].pct_change().dropna()  # drop the unfinished month
    both = pd.concat([monthly(stock), monthly(index)], axis=1, join="inner").iloc[-60:]
    if len(both) < 36:
        return na("Needs at least 3 years of prices")
    cov = np.cov(both.iloc[:, 0], both.iloc[:, 1])
    return ok(cov[0, 1] / cov[1, 1], stock.index[-1], f"{len(both)} months against {name}")
