"""Exchange sessions, so 'stale' means a missed session and not just a weekend."""
from functools import lru_cache

import exchange_calendars as xcals
import pandas as pd

# Free Yahoo quotes can lag, and closing prices settle after the bell.
SETTLE = pd.Timedelta(minutes=20)


@lru_cache
def calendar(code):
    return xcals.get_calendar(code)


def _ts(dt):
    return pd.Timestamp(dt).tz_convert("UTC")


def is_open(code, now) -> bool:
    """True from the open until closing prices have settled."""
    cal, now = calendar(code), _ts(now)
    day = now.tz_convert(cal.tz).normalize().tz_localize(None)
    return cal.is_session(day) and cal.session_open(day) <= now < cal.session_close(day) + SETTLE


def last_completed_session(code, now) -> str:
    cal, now = calendar(code), _ts(now)
    day = cal.date_to_session(now.tz_convert(cal.tz).normalize().tz_localize(None), "previous")
    if now < cal.session_close(day) + SETTLE:
        day = cal.previous_session(day)
    return day.strftime("%Y-%m-%d")


def bar_is_complete(code, bar_date, fetched_at) -> bool:
    cal, day = calendar(code), pd.Timestamp(bar_date)
    if not cal.is_session(day):
        return True
    return _ts(fetched_at) >= cal.session_close(day) + SETTLE


def session_status(code, now) -> dict:
    """Whether the exchange is trading right now, and when that next changes (UTC)."""
    cal, now = calendar(code), _ts(now)
    day = cal.date_to_session(now.tz_convert(cal.tz).normalize().tz_localize(None), "next")
    if now >= cal.session_close(day):
        day = cal.next_session(day)
    is_trading = now >= cal.session_open(day)
    return {"open": is_trading, "changes_at": (cal.session_close(day) if is_trading else cal.session_open(day)).isoformat()}


def session_state(code, now) -> str:
    """"open", "pre" (a session day before the bell) or "closed"."""
    if is_open(code, now):
        return "open"
    cal, now = calendar(code), _ts(now)
    day = now.tz_convert(cal.tz).normalize().tz_localize(None)
    return "pre" if cal.is_session(day) and now < cal.session_open(day) else "closed"


def sessions_behind(code, bar_date, at) -> int:
    """Completed sessions after bar_date as of time `at`."""
    cal, done = calendar(code), pd.Timestamp(last_completed_session(code, at))
    start = max(pd.Timestamp(bar_date) + pd.Timedelta(days=1), cal.first_session)
    return 0 if start > done else len(cal.sessions_in_range(start, done))
