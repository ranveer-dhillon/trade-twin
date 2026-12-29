"""Bar helpers. A daily bars frame is indexed by 'YYYY-MM-DD' with columns
open high low close adj_close volume, oldest first."""
import pandas as pd

from . import market_clock as clock
from .symbols import calendar_code


def completed(bars: pd.DataFrame, symbol: str, fetched_at: str) -> pd.DataFrame:
    """Drop the last bar if its session had not finished when it was fetched. Can return no rows."""
    if len(bars) and not clock.bar_is_complete(calendar_code(symbol), bars.index[-1], fetched_at):
        return bars.iloc[:-1]
    return bars


def weekly(bars: pd.DataFrame, symbol: str, fetched_at: str) -> pd.DataFrame:
    """Monday-to-Sunday weeks, indexed by the week's last trading date present.
    Extra columns: sessions (daily bars in the week) and complete (False only for a last week that
    is still trading or missing its final session). An unfinished day is included in that week."""
    columns = ["open", "high", "low", "close", "adj_close", "volume", "sessions", "complete"]
    if not len(bars):
        return pd.DataFrame(columns=columns)
    days = pd.to_datetime(bars.index)
    groups = bars.assign(date=bars.index).groupby(days.to_period("W-SUN"))
    out = groups.agg(date=("date", "last"), open=("open", "first"), high=("high", "max"), low=("low", "min"),
                     close=("close", "last"), adj_close=("adj_close", "last"),
                     volume=("volume", lambda v: v.sum(min_count=1)), sessions=("date", "size"))
    out["complete"] = True
    # Only the newest week can still be open, so only it needs the exchange calendar.
    week = out.index[-1]
    code, last = calendar_code(symbol), bars.index[-1]
    scheduled = clock.calendar(code).sessions_in_range(week.start_time.normalize(), week.end_time.normalize())
    final = scheduled[-1].strftime("%Y-%m-%d") if len(scheduled) else last
    out.loc[week, "complete"] = last >= final and clock.bar_is_complete(code, last, fetched_at)
    return out.set_index("date")[columns]


def completed_weeks(bars: pd.DataFrame, symbol: str, fetched_at: str) -> pd.DataFrame:
    w = weekly(bars, symbol, fetched_at)
    return w[w.complete.astype(bool)]
