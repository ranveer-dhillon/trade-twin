"""Dated events: Bank of Canada announcements and rates, US releases from FRED, and the earnings estimate."""
import os
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

import httpx

from .base import ProviderError, RateLimited
from .news import text, web_link

BOC_FEEDS = ("https://www.bankofcanada.ca/content_type/upcoming-events/feed/", "https://www.bankofcanada.ca/feed/")
BOC_WANTED = ("interest rate announcement", "monetary policy report", "summary of deliberations")
VALET = "https://www.bankofcanada.ca/valet/observations/"
FRED = "https://api.stlouisfed.org/fred/releases/dates"
# FRED release names worth knowing about.
FRED_WANTED = ("Consumer Price Index", "Employment Situation", "Gross Domestic Product", "Producer Price Index",
               "Personal Income and Outlays", "Advance Monthly Sales for Retail and Food Services")
MAX_XML = 2_000_000
_RSS = "{http://purl.org/rss/1.0/}"
_CB = "{http://www.cbwiki.net/wiki/index.php/Specification_1.2/}"


def _get(url, params=None):
    try:
        r = httpx.get(url, params=params, timeout=20, headers={"User-Agent": "Mozilla/5.0 (swingdesk)"})
        if r.status_code == 429:
            raise RateLimited("Too many requests")
        r.raise_for_status()
        return r
    except ProviderError:
        raise
    except Exception as e:
        # The message must not carry the URL: it can hold an API key.
        raise ProviderError(f"{type(e).__name__} from {httpx.URL(url).host}") from None


def parse_boc_feed(xml):
    """Rate decisions, policy reports and deliberation summaries in the feed."""
    if len(xml) > MAX_XML or re.search(r"<!(DOCTYPE|ENTITY)", xml, re.I):
        raise ProviderError("Unexpected Bank of Canada feed")  # no entity tricks
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise ProviderError("Unreadable Bank of Canada feed") from e
    out = []
    for item in root.iter(f"{_RSS}item"):
        title = text(item.findtext(f"{_RSS}title"), 200)
        day = (item.findtext(f"{_CB}news/{_CB}occurrenceDate") or "").strip()
        if not title or not any(w in title.lower() for w in BOC_WANTED):
            continue
        try:
            date.fromisoformat(day)
        except ValueError:
            continue
        clock = re.match(r"\s*(\d{1,2}):(\d{2})\s*\(ET\)", item.findtext(f"{_RSS}description") or "")
        at = None
        if clock and int(clock[1]) < 24 and int(clock[2]) < 60:
            local = datetime.fromisoformat(day).replace(hour=int(clock[1]), minute=int(clock[2]),
                                                        tzinfo=ZoneInfo("America/Toronto"))
            at = local.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds")
        out.append({"kind": "central_bank", "symbol": None, "date": day, "time_utc": at,
                    "title": f"Bank of Canada: {title}", "url": web_link((item.findtext(f"{_RSS}link") or "").strip()),
                    "estimated": False, "source": "Bank of Canada"})
    return out


def boc_events():
    found, errors = {}, []
    for url in BOC_FEEDS:
        try:
            for e in parse_boc_feed(_get(url).text):
                found[(e["date"], e["title"])] = e
        except ProviderError as e:
            errors.append(e)
    if len(errors) == len(BOC_FEEDS):
        raise errors[0]
    return sorted(found.values(), key=lambda e: e["date"])


def parse_rates(policy, yields):
    """Latest policy rate and 2 and 10 year Government of Canada yields: [{id, label, value, date}]."""
    out = []
    wanted = ((policy, "V39079", "Bank of Canada policy rate"), (yields, "BD.CDN.2YR.DQ.YLD", "Canada 2-year yield"),
              (yields, "BD.CDN.10YR.DQ.YLD", "Canada 10-year yield"))
    try:
        for doc, series, label in wanted:
            seen = [(o["d"], float(o[series]["v"])) for o in doc["observations"] if series in o]
            if seen:
                day, value = max(seen)
                out.append({"id": series, "label": label, "value": value, "date": day})
    except (KeyError, TypeError, ValueError) as e:
        raise ProviderError("Unexpected Bank of Canada response") from e
    return out


def boc_policy_and_yields():
    try:
        return parse_rates(_get(f"{VALET}V39079/json", {"recent": 5}).json(),
                           _get(f"{VALET}group/bond_yields_benchmark/json", {"recent": 5}).json())
    except ValueError as e:
        raise ProviderError("Unexpected Bank of Canada response") from e


def parse_fred(payload):
    try:
        rows = payload["release_dates"]
        return [{"kind": "economic", "symbol": None, "date": r["date"], "time_utc": None,
                 "title": f"US: {r['release_name']}", "url": "https://fred.stlouisfed.org/releases/calendar",
                 "estimated": False, "source": "FRED"}
                for r in rows if r["release_name"] in FRED_WANTED and date.fromisoformat(r["date"])]
    except (KeyError, TypeError, ValueError) as e:
        raise ProviderError("Unexpected FRED response") from e


def fred_events(today):
    key = os.environ.get("FRED_API_KEY")
    if not key:
        raise ProviderError("FRED_API_KEY is not set")
    params = {"api_key": key, "file_type": "json", "include_release_dates_with_no_data": "true",
              "realtime_start": today.isoformat(), "realtime_end": "9999-12-31", "sort_order": "asc", "limit": 1000}
    try:
        return parse_fred(_get(FRED, params).json())
    except ValueError as e:
        raise ProviderError("Unexpected FRED response") from e


# -- next earnings date ---------------------------------------------------------
YEAR = timedelta(days=364)  # 52 weeks: keeps the weekday
OVERDUE_DAYS = 10
MIN_PAST = 3


def estimate_next(releases, today):
    """(date or None, basis or reason) from past release dates ('YYYY-MM-DD', any order)."""
    past = sorted({date.fromisoformat(d) for d in releases if d <= today.isoformat()})
    if len(past) < MIN_PAST:
        return None, "Too few past release dates to estimate from"
    last = past[-1]
    if (today - last).days > 220:
        return None, "The last known release is too old to estimate from"
    # The release in the same quarter a year earlier is the one that followed last year's counterpart of `last`.
    matching = [d for d in past if last + timedelta(days=45) - YEAR <= d <= last + timedelta(days=135) - YEAR]
    if matching:
        guess, how = matching[0] + YEAR, f"52 weeks after the {matching[0].isoformat()} release"
    else:
        recent = past[-7:]
        gaps = [(b - a).days for a, b in zip(recent, recent[1:]) if 60 <= (b - a).days <= 200]
        if not gaps:
            return None, "Past releases follow no regular pattern"
        guess, how = last + timedelta(days=round(median(gaps))), "the usual gap after the last release"
    if (today - guess).days > OVERDUE_DAYS:
        return None, f"Expected around {guess.isoformat()}, but no release has been seen"
    return guess.isoformat(), how
