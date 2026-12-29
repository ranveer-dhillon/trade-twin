# Decisions

Newest milestone last. Terms were checked 2026-12-29.

## Scope
- The brief says both "build all milestones without waiting" and "build only the next unfinished milestone,
  then stop". The second is more specific and comes last, so each run builds one milestone.
- "Entries and exits" on charts need stored trades, so Milestone 1 has a minimal `executions` table.
  Milestone 3's journal builds on it.

## Stack
- Python, FastAPI, SQLite, and plain HTML/JS with no build step: one language to install, one file to back up.
- Lightweight Charts 5.4.0 is vendored (Apache-2.0, npm checksum verified) so the page loads no remote scripts.
  Its licence requires a visible TradingView credit, so the logo and link stay.
- `requirements.txt` uses ranges, not pins: yfinance has to be upgradable when Yahoo changes something.

## Data
- **Prices: yfinance**, behind a small provider interface (`app/providers/base.py`). A direct Yahoo endpoint is the
  fallback. It covers a library failure, not a Yahoo outage. No free, key-less, official source covering
  both US and TSX was identified, so this remains the weakest link.
- Yahoo publishes no rate limit. Requests are serialised at least 0.5 s apart; a rate-limit reply pauses all price
  requests for 15 minutes; other failures pause that ticker for 2 minutes.
- Yahoo's terms could not be confirmed. Treat the data as personal use only and do not redistribute it.
- **USD/CAD: Bank of Canada Valet.** Official, no key, no cost.
- **Ticker search: SEC EDGAR.** Official, maximum 10 requests/s, wants a User-Agent with contact details
  (a generic one got HTTP 403 on 2026-12-29). The app never
  sends an email address unless you put one in `.env`.
- **FRED** needs a free key for its API. Deferred to Milestone 4, where it is first used.
- Prices are split-adjusted, not dividend-adjusted, to match real trade prices. The fully adjusted
  close is stored too, for the backtester.
- Each refresh replaces a ticker's whole history, because a split rewrites every past price.
- Bad rows are dropped, never filled in.

## Freshness
- Exchange calendars (NYSE and TSX separately) decide what is stale, so weekends and holidays are not false alarms.
- A close counts as final 20 minutes after the bell. An in-progress bar kept past that point is marked stale.
- Failed refreshes show cached data with a warning. With no cache, the app shows an error and no chart.

## Indicators
- RSI and ATR use Wilder smoothing with a 14-day period; averages are simple. RSI is tested against a published example.
- Warm-up periods are N/A.

## Security
- Bound to 127.0.0.1 in code. Host headers are checked (DNS rebinding) and cross-origin writes refused.
- Remote text is inserted as plain text only, under a strict Content Security Policy.

## Settings
- Defaults: CAD, 1% risk, US and TSX, both setups, breakout volume 1.5 × the 20-day average (my choice).
- Account size has no default. Position sizing must not run on an invented balance.

## Milestone 1 verification (2026-12-29)
- Live: AAPL, SHOP.TO, RCI-B.TO, ^GSPTSE and USD/CAD loaded. yfinance and the direct endpoint returned identical
  OHLC and volume on shared dates for AAPL and SHOP.TO.
- yfinance's default host (query2) was blocked in the build sandbox, so its adapter was checked through Yahoo's query1
  host. The running app used the fallback there.
- Not verified live: SEC ticker search, which needs your contact details. It is tested with a fixture only.
