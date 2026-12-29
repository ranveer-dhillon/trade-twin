"""Where data comes from and whether each source is answering."""
from fastapi import APIRouter

# Shown in the app so nothing missing looks like a bug, and nothing is faked.
SOURCES = [
    ("yfinance", "Daily prices (primary)", "Unofficial Yahoo client. Free, no key, no published limit, can break without notice."),
    ("yahoo_chart", "Daily prices (fallback)", "Direct Yahoo endpoint. Helps if the library breaks, not if Yahoo blocks you."),
    ("yahoo_fundamentals", "Financial statements", "Unofficial Yahoo endpoint, no login. Ratios are calculated by this app. Refreshed weekly."),
    ("yahoo_estimates", "Forward P/E, PEG, estimate revisions, short interest", "Unofficial, and needs a Yahoo session token that is often refused. Shown as N/A when it is."),
    ("bank_of_canada", "Exchange rates", "Official Valet API. Free, no key."),
    ("sec_edgar", "US ticker search", "Official. Free, max 10 requests/s. Needs SEC_USER_AGENT in .env. No TSX-only companies."),
]
PLANNED = [
    ("Alerts, risk, trade journal", "Milestone 3"),
    ("News, calendar, market overview (FRED, RSS, GDELT)", "Milestone 4"),
    ("Backtester", "Milestone 5"),
    ("AI summaries (Ollama) and morning brief", "Milestone 6"),
]


def router(ctx):
    api = APIRouter()

    @api.get("/api/sources")
    def sources():
        with ctx.db.connect() as con:
            log = {r["source"]: dict(r) for r in con.execute("SELECT * FROM source_log")}
        return {"sources": [{"id": i, "use": u, "note": n, **{k: log.get(i, {}).get(k) for k in
                             ("last_ok", "last_error_at", "last_error")}} for i, u, n in SOURCES],
                "planned": [{"feature": f, "when": w} for f, w in PLANNED]}

    return api
