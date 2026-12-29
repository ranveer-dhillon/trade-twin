"""Home page summary, from data already downloaded."""
from . import market_clock as clock
from .listings import LISTS


def summary(research):
    wanted = research.symbols_for([*LISTS, "watchlist"])
    rows = research.cached_rows(set(wanted))
    fresh = [r for r in rows if r["status"] != "stale"]
    # Most heavily traded first: the easiest ones to act on. Not a ranking of quality.
    found = sorted((r for r in fresh if r["setups"]), key=lambda r: -(r["dollar_volume"] or 0))
    with research.db.connect() as con:
        trades = [dict(r) for r in con.execute("SELECT * FROM executions ORDER BY date DESC, id DESC LIMIT 5")]
    now = research.data.now()
    return {"markets": [{"name": n, **clock.session_status(c, now)} for n, c in (("US", "XNYS"), ("TSX", "XTSE"))],
            "data": {"universe": len(wanted), "downloaded": len(rows), "stale": len(rows) - len(fresh)},
            "setups": {s: [r for r in found if s in r["setups"]] for s in ("breakout", "pullback")},
            "trades": trades}
