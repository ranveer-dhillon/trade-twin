"""Ranked setup scanner, relative strength and sector averages, all from downloaded bars.

Per ticker, facts() evaluates the completed bars with signals.evaluate and keeps the last row's
rules plus a short run of closes. That is cached per price download, so a scan of the whole
universe only reads it back."""
import json
import threading
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import date, timedelta
from functools import lru_cache

import pandas as pd

from . import bars as bars_mod, market_clock as clock, screen, signals
from .listings import BENCHMARK, LISTS, UNIVERSE, market_of
from .research import parsed
from .symbols import calendar_code

VERSION = "1"  # bump when the stored facts change
KEPT = 140  # sessions of closes: 126 for relative strength, plus room for a market that lags
WINDOWS = (20, 63, 126)
HORIZONS = (1, 5, 20, 63)
EXCHANGE = {"US": "XNYS", "TSX": "XTSE"}
# component -> weight. Published in SCORE_NOTE; change both together.
WEIGHTS = {"rs": 0.40, "distance": 0.25, "trend": 0.20, "volume": 0.15}
SCORE_NOTE = (
    "Score 0 to 100 = 40% relative strength (63-session percentile within its market) + 25% distance "
    "(100 at the level, 0 at 3 ATR or more away; the level is the 50-day average for a pullback and the "
    "previous 50-session high for a breakout) + 20% trend (half: share of the three uptrend rules passed; "
    "half: 50-day above 200-day average, full marks at 10%) + 15% volume (breakout: full marks at twice "
    "the average; pullback: full marks at average volume or less, 0 at twice). A part that cannot be "
    "computed counts as 0. The ranking only orders the list. It has not been tested as an edge and is not "
    "a recommendation.")
_lock = threading.Lock()


# -- facts per ticker -------------------------------------------------------------
def compute(bars):
    """bars: completed daily bars. The last bar's rules, flags and recent closes."""
    d = signals.evaluate(bars)
    last = d.iloc[-1]
    number = lambda v: None if v != v else float(v)
    tail = d.iloc[-KEPT:]
    return {"as_of": d.index[-1], "close": float(last.close), "atr": number(last.atr14),
            "rel_volume": number(last.rel_volume),
            "uptrend": _flag(last.uptrend), "pullback": _flag(last.pullback),
            "breakout_price": _flag(last.breakout_price),
            "rules": {s: signals.explain(last, s) for s in ("pullback", "breakout")},
            "dates": list(tail.index), "closes": [float(v) for v in tail.close]}


def _flag(v):
    return None if pd.isna(v) else bool(v)


def facts(ctx_data, db, symbols):
    """{symbol: facts} for every downloaded symbol asked for, rebuilt only after a new download."""
    with _lock:
        with db.connect() as con:
            versions = {r["symbol"]: f"{VERSION}|{r['fetched_at']}" for r in
                        con.execute("SELECT symbol, fetched_at FROM series_meta")}
            stored = {r["key"][5:]: (r["source"], r["value"]) for r in
                      con.execute("SELECT key, source, value FROM kv_cache WHERE key LIKE 'scan:%'")}
        out, fresh = {}, []
        for symbol in symbols:
            version = versions.get(symbol)
            if version is None:
                continue
            if symbol in stored and stored[symbol][0] == version:
                out[symbol] = parsed(stored[symbol][1])
                continue
            bars, meta = ctx_data.cached(symbol)
            done = bars_mod.completed(bars, symbol, meta["fetched_at"])
            if not len(done):
                continue
            out[symbol] = compute(done)
            fresh.append((f"scan:{symbol}", json.dumps(out[symbol]), version,
                          meta["fetched_at"]))
        if fresh:
            with db.connect() as con:
                con.executemany("INSERT OR REPLACE INTO kv_cache VALUES (?,?,?,?)", fresh)
        return out


# -- calendar ---------------------------------------------------------------------
@lru_cache(maxsize=4096)
def sessions_before(code, day, n):
    """The exchange session n sessions before `day` (itself a session)."""
    cal = clock.calendar(code)
    day = cal.date_to_session(day, "previous")  # a source can date a bar on an exchange holiday
    return cal.sessions_window(day, -(n + 1))[0].strftime("%Y-%m-%d")


@lru_cache(maxsize=4096)
def short_session(code, day):
    """(early close that day, fewer than five sessions that week): both thin out volume."""
    cal = clock.calendar(code)
    monday = date.fromisoformat(day) - timedelta(days=date.fromisoformat(day).weekday())
    week = cal.sessions_in_range(monday.isoformat(), (monday + timedelta(days=4)).isoformat())
    return pd.Timestamp(day) in cal.early_closes, len(week) < 5


# -- returns ------------------------------------------------------------------------
def close_on(f, day):
    i = bisect_left(f["dates"], day)
    return f["closes"][i] if i < len(f["dates"]) and f["dates"][i] == day else None


def change_over(f, code, end, n):
    """Price change in percent over the n sessions ending at `end`, or None without both closes."""
    last, first = close_on(f, end), close_on(f, sessions_before(code, end, n))
    return None if last is None or not first else 100 * (last / first - 1)


def market_dates(all_facts, symbols):
    """Per market, the last session most stocks have: the date everything is compared on."""
    counts = {}
    for s in symbols:
        if s in all_facts:
            counts.setdefault(market_of(s), Counter())[all_facts[s]["as_of"]] += 1
    return {m: max(c, key=lambda d: (c[d], d)) for m, c in counts.items()}


def percentiles(values):
    """{key: 0..100}: share of the others each value beats, ties counting half. Needs two values."""
    ordered = sorted(values.values())
    n = len(ordered)
    if n < 2:
        return {}
    out = {}
    for key, v in values.items():
        below = bisect_left(ordered, v)
        equal = bisect_right(ordered, v) - below
        out[key] = round(100 * (below + (equal - 1) / 2) / (n - 1), 1)
    return out


def strength(all_facts, symbols, dates, window):
    """({symbol: return%}, {symbol: percentile within its market}) on each market's date."""
    returns, ranks = {}, {}
    for market, end in dates.items():
        own = {}
        for s in symbols:
            if market_of(s) != market or s not in all_facts:
                continue
            r = change_over(all_facts[s], EXCHANGE[market], end, window)
            if r is not None:
                own[s] = round(r, 4)
        returns |= own
        ranks |= percentiles(own)
    return returns, ranks


# -- universe ---------------------------------------------------------------------
def eligible(research):
    """Every downloaded, active stock in the built-in lists or on a watchlist, so that a rank does
    not depend on which lists are being scanned."""
    rows, _ = screen.load(research, ["sp500", "tsx", "watchlist"])
    return rows


# -- score ------------------------------------------------------------------------
def matches(f, setup, multiple):
    if setup == "pullback":
        return f["pullback"] is True
    return f["breakout_price"] is True and f["rel_volume"] is not None and f["rel_volume"] >= multiple


def rules_for(f, setup, multiple):
    """signals.explain output for the stored bar, with the volume rule at the user's multiple."""
    rules = [dict(r) for r in f["rules"][setup]]
    for r in rules:
        if r["id"] == "volume":
            r["threshold"] = float(multiple)
            r["ok"] = None if r["value"] is None else r["value"] >= multiple
    return rules


def failing(f, setup, multiple):
    """The rules not passed, or None when there is not enough history to judge the setup."""
    if f["pullback" if setup == "pullback" else "breakout_price"] is None:
        return None
    return [r for r in rules_for(f, setup, multiple) if r["ok"] is not True]


def _level_distance(f, setup):
    rules = {r["id"]: r for r in f["rules"][setup]}
    level = rules["holds_sma50" if setup == "pullback" else "above_high50"]["threshold"]
    if level is None or not f["atr"]:
        return None
    return (f["close"] - level) / f["atr"]


def components(f, setup, rs_rank):
    """Each part 0..100, or None when it cannot be computed. Also the distance in ATR."""
    clip = lambda v: max(0.0, min(1.0, v))
    distance = _level_distance(f, setup)
    rules = {r["id"]: r for r in f["rules"]["pullback"]}
    trend_rules = [rules[k] for k in signals.SETUPS["uptrend"]]
    spread = rules["sma50_over_sma200"]
    trend = None
    if all(r["ok"] is not None for r in trend_rules) and spread["threshold"]:
        passed = sum(r["ok"] for r in trend_rules) / len(trend_rules)
        trend = 50 * passed + 50 * clip((spread["value"] / spread["threshold"] - 1) / 0.10)
    rv = f["rel_volume"]
    volume = None if rv is None else 100 * clip(rv / 2 if setup == "breakout" else 2 - rv)
    parts = {"rs": rs_rank, "distance": None if distance is None else 100 * clip(1 - abs(distance) / 3),
             "trend": trend, "volume": volume}
    return {k: None if v is None else round(v, 1) for k, v in parts.items()}, \
        None if distance is None else round(distance, 2)


def score(parts):
    return round(sum(WEIGHTS[k] * (parts[k] or 0) for k in WEIGHTS), 1)


def judge(f, wanted, multiple, rs_rank):
    """Matches, near misses (one rule short) and the score for one ticker."""
    failed = {s: failing(f, s, multiple) for s in wanted}
    hits = [s for s in wanted if matches(f, s, multiple)]
    near = [s for s in wanted if s not in hits and failed[s] is not None and len(failed[s]) == 1]
    closest = min(wanted, key=lambda s: len(failed[s]) if failed[s] is not None else 99)
    basis = (hits or near or [closest])[0]
    parts, distance = components(f, basis, rs_rank)
    return {"matches": [{"setup": s, "rules": rules_for(f, s, multiple)} for s in hits],
            "near": [{"setup": s, "rule": failed[s][0], "rules": rules_for(f, s, multiple)} for s in near],
            "score": score(parts), "components": parts, "score_setup": basis, "distance_atr": distance}


def scan(research, q, settings):
    """q: the screener query plus nearly, hide_stale, sort."""
    rows, counts = screen.load(research, q.lists)
    ranked = rows if set(q.lists) >= {*LISTS, "watchlist"} else eligible(research)
    all_facts = facts(research.data, research.db, [r["symbol"] for r in ranked])
    dates = market_dates(all_facts, list(all_facts))
    by_window = {w: strength(all_facts, list(all_facts), dates, w) for w in WINDOWS}
    stale = sum(r["status"] == "stale" for r in rows)
    pool = [r for r in rows if not (q.hide_stale and r["status"] == "stale")]
    hits, unknown = screen.filtered(pool, q)
    wanted = list(dict.fromkeys(q.setups or settings.setups or signals.SETUPS.keys() - {"uptrend"}))
    out = []
    for r in hits:
        f = all_facts.get(r["symbol"])
        if f is None:
            continue
        market = market_of(r["symbol"])
        rank = by_window[63][1].get(r["symbol"])
        judged = judge(f, wanted, settings.breakout_volume_multiple, rank)
        if q.setups and not judged["matches"] and not (q.nearly and judged["near"]):
            continue
        if not q.nearly:
            judged["near"] = []
        early, short_week = short_session(EXCHANGE[market], f["as_of"])
        reason = None if rank is not None else (
            f"No close for {dates[market]}, the date ranks are compared on" if close_on(f, dates[market]) is None
            else "Not enough history")
        out.append(r | judged | {
            "rs_rank": rank, "rs_reason": reason, "rs": {str(w): _round(by_window[w][0].get(r["symbol"])) for w in WINDOWS},
            "early_close": early, "short_week": short_week, "half_session": early})
    tier = lambda r: 0 if r["matches"] else 1 if r["near"] else 2
    keys = {"score": lambda r: (tier(r), -r["score"], r["symbol"]),
            "rs": lambda r: (r["rs_rank"] is None, -(r["rs_rank"] or 0), r["symbol"]),
            "symbol": lambda r: r["symbol"]}
    out.sort(key=keys[q.sort])
    expected = {m: clock.last_completed_session(c, research.data.now()) for m, c in EXCHANGE.items()}
    return {"rows": out, **counts, "stale": stale, "excluded_na": unknown,
            "missing_fundamentals": screen.missing_fundamentals(pool, q), "statements": screen.statement_periods(pool),
            "as_of": sorted({r["as_of"] for r in pool}), "rs_dates": dates, "expected": expected,
            "matched": sum(bool(r["matches"]) for r in out),
            "nearly": sum(not r["matches"] and bool(r["near"]) for r in out),
            "setups": wanted, "score_note": SCORE_NOTE}


def _round(v, digits=2):
    return None if v is None else round(v, digits)


# -- rankings and sectors ----------------------------------------------------------
def relative_strength(research, market, window, limit, sector=None):
    rows = {r["symbol"]: r for r in eligible(research)}
    code = EXCHANGE[market]
    bench_symbol, bench_name = BENCHMARK[code]
    all_facts = facts(research.data, research.db, [*rows, bench_symbol])
    own = [s for s in all_facts if s in rows and market_of(s) == market]
    dates = market_dates(all_facts, own)
    end = dates.get(market)
    returns, ranks = strength(all_facts, own, dates, window)
    bench = all_facts.get(bench_symbol)
    bench_return = change_over(bench, code, end, window) if bench and end else None
    reason = None if bench_return is not None else \
        "not downloaded" if bench is None else f"no closes for the {window} sessions to {end}"
    items = [{"symbol": s, "name": rows[s]["name"], "sector": rows[s]["sector"], "close": close_on(all_facts[s], end),
              "currency": rows[s]["currency"], "status": rows[s]["status"], "return_pct": _round(returns[s]),
              "excess_pct": None if bench_return is None else _round(returns[s] - bench_return),
              "rank": ranks.get(s)} for s in returns if not sector or rows[s]["sector"] == sector]
    items.sort(key=lambda i: (-i["return_pct"], i["symbol"]))
    return {"benchmark": {"symbol": bench_symbol, "name": bench_name, "return_pct": _round(bench_return),
                          "reason": reason},
            "as_of": end, "expected_session": clock.last_completed_session(code, research.data.now()),
            "market": market, "window": window, "ranked": len(returns), "missing": len(own) - len(returns),
            "total": len(items), "items": items[:limit]}


def mean(values):
    known = [v for v in values if v is not None]
    return round(sum(known) / len(known), 2) if known else None


def sectors(research, market):
    """Equal-weighted: every stock counts the same, whatever its size."""
    rows = {r["symbol"]: r for r in eligible(research)}
    code = EXCHANGE[market]
    members = {}
    for symbol, u in UNIVERSE.items():
        if u["market"] == market:
            members.setdefault(u["sector"], []).append(symbol)
    all_facts = facts(research.data, research.db, list(rows))
    end = market_dates(all_facts, [s for s in all_facts if market_of(s) == market]).get(market)
    out = []
    for sector, symbols in sorted(members.items()):
        have = [s for s in symbols if s in all_facts and end and close_on(all_facts[s], end) is not None]
        above = []
        for s in have:
            f = all_facts[s]
            i = bisect_left(f["dates"], end)
            if i >= 49:
                above.append(f["closes"][i] > sum(f["closes"][i - 49:i + 1]) / 50)
        item = {"sector": sector, "count": len(symbols), "data": len(have),
                "pct_above_sma50": round(100 * sum(above) / len(above), 1) if above else None,
                "sma50_data": len(above)}
        for n in HORIZONS:
            item[f"change_{n}d"] = mean(change_over(all_facts[s], code, end, n) for s in have)
        out.append(item)
    return {"market": market, "as_of": end,
            "expected_session": clock.last_completed_session(code, research.data.now()), "sectors": out}


def warm(ctx):
    """Build missing summaries ahead of the first scan after a download."""
    symbols = ctx.research.symbols_for(["sp500", "tsx", "watchlist"])
    ctx.research.cached_rows(set(symbols))
    facts(ctx.data, ctx.db, symbols + [b for b, _ in BENCHMARK.values()])
