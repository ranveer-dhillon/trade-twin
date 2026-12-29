# Swingdesk

A personal swing trading research app for US and TSX stocks. It runs on your computer, costs nothing,
and only analyses: it has no broker connection and cannot place trades.

**Status: Milestones 1 and 2 of 6.** See the milestone table below.

## Get it and keep it up to date

```bash
git clone https://github.com/ranveer-dhillon/trade-twin
```

Later, run `git pull` in that folder to update. Your data stays in `data/`, which git ignores.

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

## Home

The app opens on **Home**: market hours, index closes, setups found at the last close, your watchlist and your latest
recorded trades. Setups come from data downloaded on the Screener page, so refresh there first.

## Charts and watchlists

- **Watchlist:** several named lists. Paste tickers, or import a CSV with a Symbol or Ticker column. TSX tickers can be
  written `SHOP.TO` or `TSX:SHOP`, or have an Exchange column.
- **Chart, Grid, Compare:** daily and weekly, saved price levels, 2 or 4 synced charts, up to 6 tickers compared.

## Plans, risk and journal

1. Enter your account size in Settings. Nothing is sized without it.
2. Write a plan on the Plans page, or from "Plan a trade" on a chart. Record your fills below the chart.
3. Plans, Open positions and heat, shows what you could lose if every stop were hit.
4. The Journal keeps notes, chart snapshots, statistics and a weekly review.

Journal, Import reads a broker CSV: check the preview, then import. The formats are not checked against real exports, so
compare the preview with your statement. After a stock split, confirm the adjustment under Open positions.

## Keeping prices current

While the app runs, downloaded tickers refresh by themselves after each close, about 5 minutes for the full list.
The Data page shows progress, failures and inactive tickers.

## Scanner and sectors

- **Scanner:** ranked setups with the reason for each match. Open a row to see every rule and its numbers. "Nearly"
  lists stocks one rule short. Save filters you use often. The Relative strength tab ranks stocks within each market.
- **Sectors:** moves over 1, 5, 20 and 63 sessions. Select a sector to scan it.

## Research, calendar and morning brief

- **Research:** one page per ticker with the case for and against, what would invalidate it, five years of figures, peers,
  news and filings. Every point quotes its numbers, and no language model is used.
- **Calendar:** results dates for tickers you hold, plan or watch, and Bank of Canada announcements. Dates marked
  "Estimated" come from past releases, so check the company's own announcement.
- **Morning brief:** the button on Home. It can be printed, and ends with a list of what was missing.

## Using the screener

1. Open **Screener**, pick your lists and select **Download latest data**. The first run takes roughly 15 minutes for
   both lists, because requests are spaced out to avoid being blocked. You can keep using the app, or stop and resume.
2. Set filters and select **Run screen**. This only reads downloaded data, so it is quick and works offline.

Stocks with out-of-date prices are skipped, and stocks missing a value you filter on are left out. Both are counted
above the results. To change which stocks are covered, edit the files in `app/universe/`.

## Milestones

| # | Scope | Status |
|---|---|---|
| 1 | Data and charts | Built |
| 2 | Watchlist, fundamentals, screener | Built |
| 3 | Alerts, risk, journal | Not started |
| 4 | News, calendar, market overview | Not started |
| 5 | Backtester | Not started |
| 6 | AI summaries, morning brief | Not started |

## Known limits

- Yahoo data is unofficial, may be delayed (assume 15+ minutes) and can stop working without notice. If prices
  fail, first run `.venv/bin/python -m pip install -U yfinance`.
- Both price providers use Yahoo, so a Yahoo block stops both. Cached data stays viewable and is marked stale.
- Forward P/E, PEG, estimate revisions and short interest need a Yahoo session token that is often refused. They show
  N/A when that happens, and cannot be used as screener filters.
- Ratios depend on Yahoo's reported figures. Some are wrong at the source; obvious contradictions show N/A, but
  check the company's filings before relying on a number.
- Bank and insurer free cash flow and debt/equity are reported but not meaningful.
- The S&P 500 list is a snapshot from 2026-12-29, and the TSX list is hand-made, not an index.
- Company-name search covers SEC registrants only. TSX-only companies must be entered by ticker.
- Prices are split-adjusted but your recorded trades are not. Re-enter older trades after a split.
- US class shares ending in `.V` must be typed with a dash (`XYZ-V`), because `.V` means TSX Venture.

## Tests

```bash
.venv/bin/python -m pytest -q
```

Tests use synthetic prices and never touch the network. Your data is in `data/swingdesk.db`; back up that file.
