# Swingdesk

A personal swing trading research app for US and TSX stocks. It runs on your computer, costs nothing,
and only analyses: it has no broker connection and cannot place trades.

**Status: Milestone 1 of 6 (data and charts).** See the milestone table below.

## Start

Needs Python 3.12 or newer and an internet connection. The first run installs dependencies into `.venv`.

```bash
python3 start.py
```

On Windows use `py start.py`. The app opens at http://127.0.0.1:8765 and is reachable only from your computer.

## Optional setup

No API key is needed. Company-name search uses SEC EDGAR, which refuses clients that do not give contact details:

1. Copy `.env.example` to `.env`.
2. Set `SEC_USER_AGENT` to your name and email address. It is sent only to sec.gov.
3. Restart the app.

Without this, everything else works and you type tickers directly. `.env` is ignored by git.

## Tickers

| You type | Meaning |
|---|---|
| `AAPL`, `BRK.B` | US stock |
| `SHOP.TO`, `TSX:SHOP`, `RCI.B.TO` | TSX |
| `ABC.V` | TSX Venture |
| `^GSPC`, `^GSPTSE`, `^VIX` | Index |

## Milestones

| # | Scope | Status |
|---|---|---|
| 1 | Data and charts | Built |
| 2 | Watchlist, fundamentals, screener | Not started |
| 3 | Alerts, risk, journal | Not started |
| 4 | News, calendar, market overview | Not started |
| 5 | Backtester | Not started |
| 6 | AI summaries, morning brief | Not started |

## Known limits

- Yahoo data is unofficial, may be delayed (assume 15+ minutes) and can stop working without notice. If prices
  fail, first run `.venv/bin/python -m pip install -U yfinance`.
- Both price providers use Yahoo, so a Yahoo block stops both. Cached data stays viewable and is marked stale.
- Company-name search covers SEC registrants only. TSX-only companies must be entered by ticker.
- Prices are split-adjusted but your recorded trades are not. Re-enter older trades after a split.
- US class shares ending in `.V` must be typed with a dash (`XYZ-V`), because `.V` means TSX Venture.

## Tests

```bash
.venv/bin/python -m pytest -q
```

Tests use synthetic prices and never touch the network. Your data is in `data/swingdesk.db`; back up that file.
