"""Conversion to CAD with Bank of Canada rates. A rate more than MAX_AGE_DAYS older than the day
it is used for is refused: the result is then None with a reason, never a guess."""
from datetime import date, timedelta

from .providers import reference
from .providers.base import ProviderError

MAX_AGE_DAYS = 5  # covers a long weekend


def pick_rate(rates: dict, on: str):
    """rates: {date: CAD per unit}. The latest rate on or before `on`, as (rate, date), or None."""
    oldest = (date.fromisoformat(on) - timedelta(days=MAX_AGE_DAYS)).isoformat()
    days = [d for d in rates if oldest <= d <= on]
    return (rates[max(days)], max(days)) if days else None


def to_cad(amount, currency, rate=None):
    """rate: (CAD per unit, rate date) from latest() or on_date(); not needed for CAD.
    Returns {value, rate, rate_date, reason}."""
    if currency == "CAD":
        rate = (1.0, None)
    reason = "Amount unknown" if amount is None else "Currency unknown" if not currency else \
        f"No current {currency} to CAD rate" if not rate else None
    if reason:
        return {"value": None, "rate": None, "rate_date": None, "reason": reason}
    return {"value": amount * rate[0], "rate": rate[0], "rate_date": rate[1], "reason": None}


def latest(data, currency):
    """Today's usable rate, as (rate, date), or None."""
    if currency == "CAD":
        return 1.0, data.now().date().isoformat()
    try:
        doc = data.fx()[1]
    except ProviderError:
        return None
    r = doc["value"].get(currency)
    return pick_rate({r["date"]: r["cad"]}, data.now().date().isoformat()) if r else None


def on_date(db, data, currency, day: str):
    """The rate for a past trade date, as (rate, date), or None. Fetched once, then kept in fx_rates.
    The Bank of Canada series starts in 2017, so older dates have no rate."""
    if currency == "CAD":
        return 1.0, day
    start = (date.fromisoformat(day) - timedelta(days=MAX_AGE_DAYS)).isoformat()

    def stored():
        with db.connect() as con:
            return {r["date"]: r["cad"] for r in con.execute(
                "SELECT date, cad FROM fx_rates WHERE currency=? AND date BETWEEN ? AND ?", (currency, start, day))}

    rates = stored()
    if day not in rates:  # an earlier rate may only be the newest we happen to hold
        at = data.now().isoformat(timespec="seconds")
        try:
            fetched = reference.boc_history(currency, start, day)
        except ProviderError as e:
            db.log_source("bank_of_canada", at, e)
            return None
        db.log_source("bank_of_canada", at)
        with db.connect() as con:
            con.executemany("INSERT OR REPLACE INTO fx_rates VALUES (?,?,?,?)",
                            [(currency, d, v, at) for d, v in fetched.items()])
        rates = stored()
    return pick_rate(rates, day)
