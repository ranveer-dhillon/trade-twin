"""Alerts. A price alert compares the latest downloaded price, which can be delayed. Indicator and setup alerts
use completed sessions only. Both fire on a change from false to true, at most once per bar, and only while
the app runs. The alerts table's condition column holds {"rule": what was asked, "state": what was last seen},
so a restart neither forgets nor repeats a firing."""
import json
import math
import threading

import pandas as pd

from . import bars as bars_mod, signals
from .positions import MAX_PRICE
from .providers.base import ProviderError

LOCK = threading.RLock()  # held while alert rows are read and rewritten; also taken by a restore
CATCH_UP = 5  # completed sessions looked at again after the app was closed
PER_RUN = 40  # tickers asked for in one run of the background job
MAX_ALERTS = 200
SMA_PERIODS = (20, 50, 200)
WAITING = "Already true when set. It fires after it stops being true and then becomes true again."


def _number(value, label, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not low < value <= high:
        raise ValueError(f"{label} must be above {low:g} and at most {high:,}.")
    return float(value)


def rule(kind, condition):
    """The condition as stored. Raises ValueError with a message for the user."""
    c = condition if isinstance(condition, dict) else {}

    def only(*keys):
        if set(c) != set(keys):
            raise ValueError(f"This alert needs exactly: {', '.join(keys)}.")

    def op():
        if c["op"] not in ("above", "below"):
            raise ValueError("Choose above or below.")
        return c["op"]

    if kind == "price":
        only("op", "price")
        return {"op": op(), "price": _number(c["price"], "The price", 0, MAX_PRICE)}
    if kind == "indicator":
        metric = c.get("metric")
        if metric == "rsi":
            only("metric", "op", "level")
            level = _number(c["level"], "The RSI level", 0, 100)
            return {"metric": metric, "op": op(), "level": level}
        if metric == "sma":
            only("metric", "op", "period")
            if c["period"] not in SMA_PERIODS:
                raise ValueError("Choose the 20, 50 or 200 day average.")
            return {"metric": metric, "op": op(), "period": c["period"]}
        if metric == "volume":
            only("metric", "multiple")
            return {"metric": metric, "multiple": _number(c["multiple"], "The volume multiple", 0, 100)}
        raise ValueError("Choose RSI, a moving average or volume.")
    if kind == "setup":
        only("setup")
        if c["setup"] not in ("pullback", "breakout"):
            raise ValueError("Choose pullback or breakout.")
        return {"setup": c["setup"]}
    raise ValueError("Unknown kind of alert.")


def money(v):
    return f"{v:,.4f}" if v < 1 else f"{v:,.2f}"


def describe(kind, r, currency=None):
    if kind == "price":
        unit = f" {currency}" if currency else ""
        return f"Price at or {r['op']} {money(r['price'])}{unit}"
    if kind == "setup":
        return f"{r['setup'].title()} setup matches"
    if r["metric"] == "rsi":
        return f"RSI 14 at or {r['op']} {r['level']:g}"
    if r["metric"] == "sma":
        return f"Close crosses {r['op']} the {r['period']}-day average"
    return f"Volume at least {r['multiple']:g} times the previous 20-day average"


def price_hit(r, price):
    return price >= r["price"] if r["op"] == "above" else price <= r["price"]


def session_values(kind, r, d):
    """(truth, value) over evaluated completed bars d. truth is a nullable boolean: NA = cannot be judged."""
    if kind == "setup":
        return d[r["setup"]], d.close
    if r["metric"] == "rsi":
        value = d.rsi14
        truth = value >= r["level"] if r["op"] == "above" else value <= r["level"]
        missing = value.isna()
    elif r["metric"] == "sma":
        value = d[f"sma{r['period']}"]
        truth = d.close > value if r["op"] == "above" else d.close < value
        missing = value.isna()
    else:
        value = d.rel_volume
        truth, missing = value >= r["multiple"], value.isna()
    return truth.astype("boolean").mask(missing), value


def _message(symbol, kind, r, day, close, value, currency):
    unit = f" {currency}" if currency else ""
    if kind == "price":
        return (f"{symbol}: price at or {r['op']} {money(r['price'])}{unit}. "
                f"Latest downloaded price {money(close)}{unit} ({day}).")
    if kind == "setup":
        return f"{symbol}: {r['setup']} setup matched on {day}, close {money(close)}{unit}."
    if r["metric"] == "rsi":
        return f"{symbol}: RSI 14 was {value:.1f} on {day}, at or {r['op']} {r['level']:g}."
    if r["metric"] == "sma":
        return (f"{symbol}: close {money(close)}{unit} crossed {r['op']} the {r['period']}-day average "
                f"{money(value)} on {day}.")
    return f"{symbol}: volume was {value:.2f} times the previous 20-day average on {day}."


def judge(kind, r, state, symbol, bars, meta, multiple, repeat):
    """One look at downloaded data. Returns (new state, [(bar_date, close, value)] to fire).
    state None or without a previous answer only records where things stand: nothing fires."""
    state = dict(state or {})
    state.pop("reason", None)
    was, fired = state.get("was"), []

    def step(truth, day, close, value):
        nonlocal was
        if was is None:
            state["waiting"] = truth
        elif truth and was is False:
            fired.append((day, close, value))
        if not truth:
            state["waiting"] = False
        was = truth
        state["bar"] = day

    if kind == "price":
        close = float(bars.close.iloc[-1])
        state["value"], state["as_of"] = close, bars.index[-1]
        if meta["status"] == "stale":
            state["reason"] = "The price data is stale, so it was not checked."
        else:
            step(price_hit(r, close), bars.index[-1], close, close)
    else:
        done = bars_mod.completed(bars, symbol, meta["fetched_at"])
        if not len(done):
            state["reason"] = "No completed session downloaded yet."
        else:
            d = signals.evaluate(done, multiple)
            truth, value = session_values(kind, r, d)
            last = done.index[-1]
            state["as_of"] = last
            state["value"] = None if pd.isna(value.iloc[-1]) else float(value.iloc[-1])
            if pd.isna(truth.iloc[-1]):
                state["reason"] = "Not enough history to judge this yet."
            days = [last] if was is None else [day for day in done.index[-CATCH_UP:] if day > (state.get("bar") or "")]
            for day in days:
                if pd.isna(truth[day]):
                    continue
                step(bool(truth[day]), day, float(d.close[day]), None if pd.isna(value[day]) else float(value[day]))
                if fired and not repeat:
                    break
    state["was"] = was
    return state, fired


class Engine:
    def __init__(self, ctx):
        self.ctx = ctx

    def _now(self):
        return self.ctx.now().isoformat(timespec="seconds")

    def rows(self, ids=None, active=False):
        with self.ctx.db.connect() as con:
            found = [dict(r) for r in con.execute("SELECT * FROM alerts ORDER BY id DESC")]
        for a in found:
            doc = json.loads(a.pop("condition"))
            a["condition"], a["state"] = doc["rule"], doc.get("state") or {}
        return [a for a in found if (ids is None or a["id"] in ids) and (not active or a["status"] == "active")]

    def fetch(self, symbol, intraday):
        """(bars, meta) or (None, reason). DataService decides whether the source needs asking."""
        try:
            return self.ctx.data.daily(symbol, intraday)
        except ProviderError as e:
            return None, f"No price data: {e}"

    def apply(self, alert_id, bars, meta, reset=False):
        """Judge one alert against (bars, meta) and save what was seen. reset starts over, without firing."""
        multiple = self.ctx.settings().breakout_volume_multiple
        with LOCK:
            found = self.rows(ids={alert_id})
            if not found:
                return 0
            a = found[0]
            if a["status"] != "active" and not reset:
                return 0
            old = {} if reset else a["state"]
            if bars is None:
                state, fired = old | {"reason": meta}, []
            else:
                state, fired = judge(a["kind"], a["condition"], old, a["symbol"], bars, meta, multiple, a["repeat"])
            state["checked_at"] = self._now()
            currency = None if bars is None else meta.get("currency")
            count = 0
            with self.ctx.db.connect() as con:
                status, last = a["status"], a["last_triggered"]
                for day, close, value in fired:
                    text = _message(a["symbol"], a["kind"], a["condition"], day, close, value, currency)
                    added = con.execute(
                        "INSERT OR IGNORE INTO alert_events (alert_id, at, bar_date, message, value) VALUES (?,?,?,?,?)",
                        (alert_id, self._now(), day, text, value)).rowcount
                    if added:
                        count, last = count + 1, self._now()
                        if not a["repeat"]:
                            status = "triggered"
                            break
                con.execute("UPDATE alerts SET condition=?, status=?, last_triggered=? WHERE id=?",
                            (json.dumps({"rule": a["condition"], "state": state}), status, last, alert_id))
            return count

    def check(self):
        """Every active alert, asking the source only for tickers that have one. Returns what happened."""
        active = self.rows(active=True)
        symbols = {}
        for a in sorted(active, key=lambda a: a["state"].get("checked_at") or ""):
            symbols.setdefault(a["symbol"], []).append(a)
        fired = checked = 0
        for symbol, alerts in list(symbols.items())[:PER_RUN]:
            # Only price alerts care about a session still in progress.
            bars, meta = self.fetch(symbol, intraday=any(a["kind"] == "price" for a in alerts))
            for a in alerts:
                fired += self.apply(a["id"], bars, meta)
                checked += 1
        return {"checked": checked, "fired": fired, "waiting": len(active) - checked}
