from datetime import datetime, timedelta

from fastapi import APIRouter

from .. import bars as bars_mod, company, fundamentals as fundamentals_mod, home, plans as plans_mod, positions
from .. import signals, thesis
from ..listings import BENCHMARK
from ..providers.base import NotFound, ProviderError
from ..symbols import calendar_code, tradingview_url
from ..web import symbol_or_422


def research_view(ctx, symbol):
    """Everything on the research page that comes from prices and the user's own records."""
    data, settings = ctx.data, ctx.settings()
    bars, meta = data.daily(symbol)
    done = bars_mod.completed(bars, symbol, meta["fetched_at"])
    if len(done) < 2:
        raise NotFound(f"{symbol} has too few completed sessions to describe.")
    d = signals.evaluate(done, settings.breakout_volume_multiple)
    last = d.iloc[-1]
    today = ctx.now().date()

    index, name = BENCHMARK[calendar_code(symbol)]
    benchmark, benchmark_note = None, None
    try:
        base = data.daily(index, intraday=False)[0]
        base = base.loc[base.index <= d.index[-1], "close"]  # the same window as the stock
        if symbol != index and len(base) > 20 and base.index[-1] == d.index[-1]:
            benchmark = (name, round(100 * (base.iloc[-1] / base.iloc[-21] - 1), 2))
    except ProviderError as e:
        benchmark_note = f"{name} unavailable, so no comparison with the market. {e}"

    doc = company.peek(data.db, f"earnings:{symbol}")
    if not doc or ctx.now() - datetime.fromisoformat(doc["fetched_at"]) > timedelta(days=1):
        try:
            company.refresh_earnings(data, symbol)
        except ProviderError:
            pass
    earnings = company.earnings(data.db, [symbol], today)[symbol]
    holding_end = home._sessions_ahead(symbol, today, settings.holding_sessions)

    with data.db.connect() as con:
        saved = [dict(r) for r in con.execute(
            "SELECT price, kind, label FROM price_levels WHERE symbol=? ORDER BY price DESC", (symbol,))]
        held = [dict(r) for r in con.execute("SELECT * FROM executions WHERE symbol=?", (symbol,))]
    position = next(iter(positions.build(held)["positions"]), None)
    if position:
        split = plans_mod.split_flags(data.db, data, today.isoformat(), [symbol])
        position = {"shares": position["open_shares"], "avg_cost": None if split else position["avg_cost"],
                    "reason": home.SPLIT_REASON if split else None}
    change = lambda back: round(100 * (last.close / d.close.iloc[-1 - back] - 1), 2) if len(d) > back else None
    return {
        "symbol": symbol, "name": company.name_of(data, symbol), "currency": meta["currency"], "kind": meta["kind"],
        "status": meta["status"], "warning": meta["warning"], "fetched_at": meta["fetched_at"],
        "as_of": d.index[-1], "close": round(float(last.close), 4), "change_1d": change(1), "change_20d": change(20),
        "tradingview_url": tradingview_url(symbol, meta["exchange"]),
        "levels": thesis.levels(d), "saved_levels": saved,
        **thesis.points(d, benchmark, earnings, holding_end),
        "setups": thesis.setups(d, settings.breakout_volume_multiple), "benchmark_note": benchmark_note,
        "earnings": earnings, "holding_end": holding_end,
        "position": position,
        "history_days": len(d),
    }


def router(ctx):
    api = APIRouter()

    @api.get("/api/fundamentals/{raw}")
    def fundamentals(raw: str):
        return fundamentals_mod.fundamentals(ctx.research, symbol_or_422(raw))

    @api.get("/api/fundamentals/{raw}/annual")
    def annual(raw: str):
        return company.annual(ctx.data, symbol_or_422(raw))

    @api.get("/api/peers/{raw}")
    def peers(raw: str):
        return fundamentals_mod.peers(ctx.research, symbol_or_422(raw))

    @api.get("/api/research/{raw}")
    def research(raw: str):
        return research_view(ctx, symbol_or_422(raw))

    return api
