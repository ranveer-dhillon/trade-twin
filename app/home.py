"""The home page and the morning brief: market overview, what needs attention, and what is missing.
Everything here comes from data already downloaded; nothing is fetched while the page waits."""
import json
from datetime import date, timedelta
from statistics import median

from . import company, market_clock as clock, plans as plans_mod, positions
from .listings import LISTS, UNIVERSE
from .providers.base import ProviderError
from .symbols import calendar_code

INDEXES = [("^GSPC", "S&P 500"), ("^GSPTSE", "S&P/TSX Composite"), ("^IXIC", "Nasdaq Composite"), ("^VIX", "VIX")]
# id, label, unit
MACRO = [("^TNX", "US 10-year yield", "%"), ("^IRX", "US 13-week bill yield", "%"),
         ("CL=F", "Crude oil, WTI (USD)", "price"), ("CAD=X", "USD/CAD", "price")]
ZONES = {"XNYS": "America/New_York", "XTSE": "America/Toronto"}
CALM_VIX = 20
MIN_BREADTH = 100  # downloaded stocks needed before they say anything about the market
SPLIT_REASON = "A stock split needs review before this can be valued"
SHOWN_SETUPS = 6


def markets(now):
    return [{"name": n, "zone": ZONES[c], **clock.session_status(c, now)} for n, c in (("US", "XNYS"), ("TSX", "XTSE"))]


def quote(row, symbol, label, unit="price"):
    if not row:
        return {"symbol": symbol, "label": label, "unit": unit, "value": None, "reason": "Not downloaded yet"}
    return {"symbol": symbol, "label": label, "unit": unit, "value": row["close"], "reason": None, "as_of": row["as_of"],
            "status": row["status"], "change_1d": row["change_1d"], "change_20d": row["change_20d"],
            "sma50": row["sma50"], "sma200": row["sma200"], "currency": row["currency"]}


def fresh_or_all(rows):
    """Current rows when most are current, else everything, flagged stale."""
    if not rows:
        return [], False  # nothing downloaded is missing, not old
    fresh = [r for r in rows if r["status"] != "stale"]
    if rows and len(fresh) >= len(rows) / 2:
        return fresh, False
    return [r for r in rows if not r["inactive"]], True


def breadth(rows):
    """Share of downloaded stocks above their 50 and 200-day averages."""
    used, stale = fresh_or_all(rows)

    def above(key):
        judged = [r for r in used if r[key] is not None]
        return (round(100 * sum(r["close"] > r[key] for r in judged) / len(judged), 1), len(judged)) \
            if judged else (None, 0)

    (a50, n50), (a200, n200) = above("sma50"), above("sma200")
    return {"above_sma50": a50, "count_sma50": n50, "above_sma200": a200, "count_sma200": n200, "stale": stale,
            "as_of": max((r["as_of"] for r in used), default=None)}


def sector_moves(rows):
    """Median 1-day and 20-day change of each sector's downloaded stocks, per market."""
    used, stale = fresh_or_all(rows)
    groups = {}
    for r in used:
        if r["sector"]:
            groups.setdefault((r["market"], r["sector"]), []).append(r)
    out = []
    for (market, sector), members in groups.items():
        moves = {k: [r[k] for r in members if r[k] is not None] for k in ("change_1d", "change_20d")}
        out.append({"market": market, "sector": sector, "count": len(members), "stale": stale,
                    **{k: round(median(v), 2) if v else None for k, v in moves.items()}})
    return sorted(out, key=lambda s: (s["market"] != "US", -(s["change_1d"] or 0)))


def regime(spx, tsx, vix, width):
    """A simple label from fixed rules; each rule is shown with its figures."""
    missing = {}  # what could not be judged, and why

    def rule(label, value, ok, detail, needs, row):
        if value is None:
            missing[needs] = "has too little history" if row else "not downloaded"
        return {"label": label, "ok": ok if value is not None else None,
                "detail": detail if value is not None else "Not checked: " + missing[needs]}

    def index(row, key, label, needs):
        have = row and row.get(key) is not None
        return rule(label, row[key] if have else None, have and row["close"] > row[key],
                    have and f"{row['close']:,.2f} against {row[key]:,.2f}", needs, row)

    cross = spx and spx.get("sma50") is not None and spx.get("sma200") is not None
    enough = bool(width and width["count_sma50"] >= MIN_BREADTH)
    above = width["above_sma50"] if enough else None
    rules = [
        index(spx, "sma200", "S&P 500 above its 200-day average", "S&P 500"),
        rule("S&P 500 50-day average above its 200-day", spx["sma50"] if cross else None,
             cross and spx["sma50"] > spx["sma200"], cross and f"{spx['sma50']:,.2f} against {spx['sma200']:,.2f}",
             "S&P 500", spx),
        index(tsx, "sma200", "S&P/TSX above its 200-day average", "S&P/TSX"),
        rule("Most downloaded stocks above their 50-day average", above, above is not None and above > 50,
             above is not None and f"{above}% of {width['count_sma50']}", "breadth", None),
        rule(f"VIX below {CALM_VIX}", vix and vix["close"], vix and vix["close"] < CALM_VIX,
             vix and f"{vix['close']:.2f}", "VIX", vix),
    ]
    if not enough and width and width["count_sma50"]:
        missing["breadth"] = f"needs {MIN_BREADTH} downloaded stocks, has {width['count_sma50']}"
        rules[3]["detail"] = "Not checked: " + missing["breadth"]
    known = [r for r in rules if r["ok"] is not None]
    passed = sum(bool(r["ok"]) for r in known)
    if len(known) < 4:
        label = "Not enough data"
    else:
        label = "Risk on" if passed >= 0.8 * len(known) else "Defensive" if passed < 0.4 * len(known) else "Mixed"
    for r in rules:
        r["ok"] = None if r["ok"] is None else bool(r["ok"])
    stale = any(r and r.get("status") == "stale" for r in (spx, tsx, vix)) or bool(width and width.get("stale"))
    return {"label": label, "passed": passed, "checked": len(known), "of": len(rules), "stale": stale, "rules": rules,
            "missing": "; ".join(f"{name} {why}" for name, why in missing.items()),
            "how": "Risk on: at least 4 of 5 rules hold. Defensive: fewer than 2 of 5. Otherwise mixed. "
                   "With one rule not checked, the same shares apply to the other four; with fewer than four, no label. "
                   "A description of current conditions, not a forecast."}


class Market:
    """One read of the downloaded data, shared by the home page and the brief."""

    def __init__(self, research):
        self.research, self.db, self.now = research, research.db, research.data.now()
        self.wanted = research.symbols_for([*LISTS, "watchlist"])
        extra = [s for s, *_ in INDEXES + MACRO]
        self.held, self.planned, self.watched = company.followed(research.db)
        symbols = set(self.wanted) | set(extra) | set(self.held) | set(self.planned)
        self.rows = {r["symbol"]: r for r in research.cached_rows(symbols)}
        self.stocks = [self.rows[s] for s in self.wanted if s in self.rows and s in UNIVERSE]

    def data_state(self):
        rows = [self.rows[s] for s in self.wanted if s in self.rows]
        return {"universe": len(self.wanted), "downloaded": len(rows),
                "stale": sum(r["status"] == "stale" for r in rows)}

    def indexes(self):
        return [quote(self.rows.get(s), s, label) for s, label in INDEXES]

    def macro(self):
        """Yields, oil and currency, plus the Bank of Canada's own rates."""
        out = [quote(self.rows.get(s), s, label, unit) for s, label, unit in MACRO]
        rates = company.peek(self.db, "boc_rates_policy")
        for r in rates["value"] if rates else []:
            old = (self.now.date() - date.fromisoformat(r["date"])).days > 7
            out.append({"symbol": r["id"], "label": r["label"], "unit": "%", "value": r["value"], "reason": None,
                        "as_of": r["date"], "status": "stale" if old else "current"})
        fx = company.peek(self.db, "boc_rates")
        usd = fx and fx["value"].get("USD")
        if usd:
            old = (self.now.date() - date.fromisoformat(usd["date"])).days > 7
            out.append({"symbol": "USDCAD_BOC", "label": "USD/CAD (Bank of Canada)", "unit": "price",
                        "value": usd["cad"], "reason": None, "as_of": usd["date"],
                        "status": "stale" if old else "current"})
        return out

    def breadth(self):
        return breadth(self.stocks)

    def regime(self):
        return regime(self.rows.get("^GSPC"), self.rows.get("^GSPTSE"), self.rows.get("^VIX"), self.breadth())

    def setups(self):
        fx = self.research._fx()
        fresh = [r for r in self.rows.values() if r["status"] != "stale" and r["setups"] and r["symbol"] in self.wanted]
        # Most traded first, compared in CAD: the easiest ones to act on. Not a ranking of quality.
        fresh.sort(key=lambda r: -((r["dollar_volume"] or 0) * fx.get(r["currency"], 0)))
        return {s: [r for r in fresh if s in r["setups"]] for s in ("breakout", "pullback")}


def summary(research):
    m = Market(research)
    with research.db.connect() as con:
        trades = [dict(r) for r in con.execute("SELECT * FROM executions ORDER BY date DESC, id DESC LIMIT 5")]
    setups = m.setups()
    watch = [m.rows.get(s) or {"symbol": s} for s in m.watched]
    watch = [r | {"currency": None} if r["symbol"].startswith("^") else r for r in watch]  # indexes are points
    return {"markets": markets(m.now), "data": m.data_state(), "indexes": m.indexes(), "regime": m.regime(),
            "breadth": m.breadth(), "macro": m.macro(), "sectors": sector_moves(m.stocks), "setups": setups, "watchlist": watch[:8], "watchlist_total": len(watch),
            "trades": trades}


def _sessions_ahead(symbol, today, count):
    cal = clock.calendar(calendar_code(symbol))
    day = cal.date_to_session(today.isoformat(), "next")
    return cal.sessions_window(day, count + 1)[-1].strftime("%Y-%m-%d")


def attention(position, row, plan, earnings, holding_end, split=False):
    """Why an open position deserves a look today: a list of plain sentences."""
    out = []
    if not row:
        return ["No price is downloaded for this ticker."]
    if row["status"] == "stale":
        out.append(f"The price is old: last close {row['as_of']}.")
    close, atr = row["close"], row["atr_pct"] and row["atr_pct"] * row["close"] / 100
    # Before a split is reviewed, the recorded cost, stop and targets are in old share units: compare none of them.
    stop = plan and plan.get("stop")
    if split:
        out.append(f"{SPLIT_REASON}. Open Plans, Open positions and heat.")
    elif not stop:
        out.append("No plan with a stop is linked to this position.")
    elif close <= stop:
        out.append(f"The close {close:,.2f} is at or below the stop {stop:,.2f}.")
    elif atr and close - stop <= atr:
        out.append(f"The close {close:,.2f} is within one daily range of the stop {stop:,.2f}.")
    if row["sma50"] is not None and close < row["sma50"]:
        out.append(f"The close is below the 50-day average {row['sma50']:,.2f}.")
    targets = [] if split else [t for t in (plan or {}).get("targets", []) if close >= t]
    if targets:
        out.append(f"The close has reached the target {max(targets):,.2f}.")
    if earnings and earnings["next"] and holding_end and earnings["next"] <= holding_end:
        word = "estimated" if earnings["estimated"] else "announced"
        out.append(f"Results {word} for {earnings['next']}, inside your holding period.")
    return out


def open_positions(m, holding_sessions):
    with m.db.connect() as con:
        executions = [dict(r) for r in con.execute("SELECT * FROM executions")]
        plans = {r["id"]: dict(r) for r in con.execute("SELECT * FROM trade_plans")}
    built = positions.build(executions)["positions"]
    symbols = [p["symbol"] for p in built]
    earnings = company.earnings(m.db, symbols, m.now.date())
    split = plans_mod.split_flags(m.db, m.research.data, m.now.date().isoformat(), symbols)
    out = []
    for p in built:
        symbol = p["symbol"]
        plan = plans.get(p["plan_id"])  # only the linked plan, as on the Plans page
        if plan:
            plan = plan | {"targets": json.loads(plan["targets"])}
        row = m.rows.get(symbol)
        out.append({"symbol": symbol, "shares": p["open_shares"], "avg_cost": p["avg_cost"],
                    "close": row and row["close"], "as_of": row and row["as_of"],
                    "stop": None if symbol in split else plan and plan["stop"],
                    "currency": row["currency"] if row else p["currency"],
                    "change_from_cost": round(100 * (row["close"] / p["avg_cost"] - 1), 2)
                    if row and symbol not in split else None,
                    "change_reason": SPLIT_REASON if symbol in split else None if row else "No price is downloaded",
                    "reasons": attention(p, row, plan, earnings[symbol],
                                         _sessions_ahead(symbol, m.now.date(), holding_sessions), symbol in split)})
    return sorted(out, key=lambda p: -len(p["reasons"]))


def movers(rows, count=5):
    judged = sorted((r for r in rows if r["status"] != "stale" and r["change_1d"] is not None),
                    key=lambda r: r["change_1d"])
    pick = lambda items: [{k: r[k] for k in ("symbol", "name", "change_1d", "close", "currency", "as_of")} for r in items]
    return {"up": pick([r for r in judged[::-1][:count] if r["change_1d"] > 0]),
            "down": pick([r for r in judged[:count] if r["change_1d"] < 0])}


def brief(research, settings):
    m = Market(research)
    db, today = research.db, m.now.date()
    gaps = []
    data = m.data_state()
    if not data["downloaded"]:
        gaps.append("No stock prices are downloaded. Open the Data page and choose Download all lists.")
    elif data["stale"]:
        gaps.append(f"{data['stale']} of {data['downloaded']} downloaded tickers have old prices.")
    if data["downloaded"] < data["universe"]:
        gaps.append(f"{data['universe'] - data['downloaded']} tickers have never been downloaded.")

    indexes = m.indexes()
    macro = m.macro()
    if not company.peek(db, "boc_rates_policy"):
        gaps.append("Bank of Canada rate and yields are not downloaded yet.")
    for q in indexes + macro:
        if q["value"] is None:
            gaps.append(f"{q['label']}: not downloaded yet.")
        elif q.get("status") == "stale":
            gaps.append(f"{q['label']}: last figure is from {q['as_of']}.")

    watchlist = company.followed_symbols(db)
    horizon = (today + timedelta(days=14)).isoformat()
    earnings = company.earnings(db, watchlist, today)
    results = sorted(({"symbol": s, "date": e["next"], "estimated": e["estimated"], "held": s in m.held}
                      for s, e in earnings.items() if e and e["next"] and e["next"] <= horizon),
                     key=lambda e: e["date"])
    unknown = [s for s, e in earnings.items() if not e or not e["next"]]
    if unknown:
        gaps.append(f"No results date for {len(unknown)} of your {len(watchlist)} ticker{'s' if len(watchlist) != 1 else ''}: {', '.join(unknown[:8])}"
                    f"{' and more' if len(unknown) > 8 else ''}.")

    events = company.in_range(company.cached_market_events(db) + company.ticker_events(research.data, watchlist),
                              today.isoformat(), (today + timedelta(days=7)).isoformat())
    if not company.peek(db, "boc_events"):
        gaps.append("The Bank of Canada schedule is not downloaded yet.")
    gaps += [f"{u['title']}: not available here." for u in company.UNAVAILABLE]
    if not company.peek(db, "fred_events"):
        gaps.append("US economic releases: not available without a free FRED_API_KEY.")

    headlines, seen = [], set()
    for symbol in ["^GSPC", "^GSPTSE", *watchlist]:
        doc = company.peek(db, f"news:{symbol}")
        for item in (doc["value"] if doc else [])[:3]:
            if item["url"] in seen or not item["published_at"] \
                    or (today - date.fromisoformat(item["published_at"][:10])).days > 3:
                continue
            seen.add(item["url"])
            headlines.append(item | {"symbol": dict(INDEXES).get(symbol, symbol)})
    headlines.sort(key=lambda h: h["published_at"], reverse=True)
    if not headlines:
        gaps.append("No headlines from the last three days have been downloaded.")

    setups = m.setups()
    pick = lambda r: {k: r[k] for k in ("symbol", "name", "close", "currency", "change_1d", "rsi", "rel_volume", "as_of")}
    followed_rows = [m.rows[s] for s in watchlist if s in m.rows]
    return {
        "as_of": max((q.get("as_of") for q in indexes if q.get("as_of")), default=None),
        "made_at": m.now.isoformat(timespec="seconds"), "markets": markets(m.now), "data": data,
        "regime": m.regime(), "indexes": indexes, "macro": macro, "breadth": m.breadth(),
        "sectors": sector_moves(m.stocks), "movers": {"market": movers(m.stocks), "yours": movers(followed_rows)},
        "setups": {k: {"count": len(v), "rows": [pick(r) for r in v[:SHOWN_SETUPS]]} for k, v in setups.items()},
        "watchlist_earnings": results, "positions": open_positions(m, settings.holding_sessions),
        "events": events, "news": headlines[:10], "gaps": gaps,
    }


def refresh(data):
    """Keeps the index, rate and commodity figures current. Run by a background job."""
    for symbol, *_ in INDEXES + MACRO:
        try:
            data.daily(symbol)
        except ProviderError:
            pass  # recorded in source_log by the data service
    try:
        data.fx()
    except ProviderError:
        pass
    try:
        data.reference("boc_rates_policy", "bank_of_canada", company.events.boc_policy_and_yields, timedelta(hours=3))
    except ProviderError:
        pass
