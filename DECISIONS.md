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
- Refreshes fetch recent bars only. The whole history is reloaded when they disagree with the stored ones (split,
  restatement, new dividend) or after a 90-day gap.
- A reply that ends before, or is much shorter than, the stored history is rejected and the old data shown as stale.
- No new bar for more than 10 sessions marks a ticker inactive. It is then retried weekly.
- Stale downloaded tickers refresh in the background while the app runs, held and watched tickers first.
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

# Milestone 2

## Fundamentals
- **Statements: Yahoo's fundamentals endpoint**, which needs no login and covers US and TSX. Ratios are calculated in
  `app/metrics.py`, not copied from Yahoo, so each has a date and, when N/A, a reason.
- SEC EDGAR was considered as the statement source. It is official but excludes most TSX companies and needs
  per-company tag mapping, so it was not used.
- **Forward P/E, PEG, estimate revisions, short interest:** only free through Yahoo endpoints that need a session
  token (via yfinance). A refusal shows N/A and does not pause price requests. PEG is Yahoo's own figure.
- **Share counts** are checked against the diluted average per listed unit. Raw counts are wrong for ADRs and
  dual-class stocks (BP about 6 times too high, BRK-B far too low). A first version derived the count from net
  income ÷ EPS; it was dropped because Yahoo's trailing net income for MFC.TO was itself wrong.
- **Net income** uses the sum of four matching quarters when available, and N/A if it contradicts EPS.
- Prices are converted to the statement currency with Bank of Canada rates no older than 5 days, otherwise N/A.
- P/E is N/A for losses, and P/B and ROE for negative equity. Growth is the latest quarter against the same quarter a year earlier.
- ROIC = EBIT × (1 − tax rate) ÷ (debt + equity). Beta is calculated: 60 months of total returns against the
  S&P 500 or S&P/TSX Composite.
- Statements refresh weekly, estimates daily.

## Stock lists
- US: S&P 500 from the `datasets/s-and-p-500-companies` project (Wikipedia data, CC BY-SA 4.0).
- TSX: no free, licensed index list was found, so it is a hand-made list of 104 large companies, all with current prices.
- Peers share a GICS sub-industry within the same list, or the sector if there are fewer than two.

## Setups (my definitions, not backtested until Milestone 5)
- Uptrend, pullback and breakout rules are in `app/technicals.py` and explained on the Screener page.
- Only completed sessions count, so today's partial volume cannot trigger or hide a breakout.
- The breakout's average volume excludes the breakout day.

## Screener
- Reads downloaded data only. The download spaces requests 0.5 s apart, resumes where it stopped, and gives up on a rate limit or
  five failures in a row.
- Out-of-date prices never produce matches. A missing value never passes a filter.
- Beta and free cash flow are not filters: beta is slow to calculate for every stock, and raw cash flow mixes currencies.
- EV/EBITDA is N/A when enterprise value is negative, so cash-rich insurers do not pass a "cheap" filter.
- The reported share count is replaced only when it is under 0.6 or over 1.6 times the diluted average.

## Milestone 2 verification (2026-12-29)
- Live: all 607 stocks in both lists downloaded with no failures or rate limit. S&P 500 took 10 minutes and TSX about 2.
  A full screen takes 0.3 seconds. Outliers were traced to raw figures, which led to the share count and net income rules above.
- yfinance and the direct endpoint returned the same prices and 12-month dividends for AAPL, SHOP.TO and RY.TO.
- **Not verified live:** forward P/E, PEG, estimate revisions and short interest. Yahoo refused this machine a session
  token, so only the N/A path was seen live. Their calculations are tested with made-up inputs.

# Home page (added on request after Milestone 2)
- Uses only what Milestones 1 and 2 provide. Breadth, sector rotation, rates and market regime stay in Milestone 4,
  and the morning brief in Milestone 6.
- Setups are ordered by average value traded. That is a liquidity order, not a quality ranking.
- Index moves are not coloured good or bad, because a rising VIX is not good news.

# Upgrade: architecture (2026-12-29)

- One route module per domain, registered automatically; one page module per screen; `docs/ARCHITECTURE.md` is the
  contract, so features can be built in parallel. No new dependencies.
- The schema is versioned with `PRAGMA user_version`; a migration runs in one transaction or not at all. The old
  watchlist is copied into a list called "Watchlist" and its original table kept as `watchlist_v1`.
- Setup rules moved to `app/signals.py` and give the same results as before (checked on all downloaded tickers).
- Positions: exits match entries first in, first out, and the open average cost is that of the unmatched shares.
  This is not the Canadian adjusted cost base, so it must not be used for tax.
- CAD results use the Bank of Canada rate of each trade date (at most 5 days earlier), otherwise N/A.
- Trades are now checked: the ticker must exist, price, shares, fees and date must be plausible, and an exit cannot
  exceed the shares held on its date. Record the entry before the exit.

# Platform upgrade
## Charts and watchlists
- Compare shows price change in each listing currency from the first shared date (weekly: matched by week). Dividends
  and exchange rates are left out.
- Stepping through a watchlist reuses the open tab. Opening a ticker adds one, up to 8.
- Unknown tickers in a bulk add are looked up one at a time, with progress.
- Phones keep their own chart range, 3 months by default.

## Trading workflow
- Position size rounds down to whole shares, is capped at the account size and leaves fees out. Without an account size
  nothing is sized.
- Risk is counted from the last price down to the stop. A missing stop, or a price at or below it, is unknown risk, never zero.
- R uses the stop as it was when the trade was recorded, so moving a stop later does not rewrite results.
- Exits are matched to entries first in, first out. This is not the Canadian adjusted cost base, so it is not for tax.
- Stock splits are detected and proposed, never applied without confirmation. Spin-offs, symbol changes and cash in lieu
  are not handled.
- Correlation uses 60 shared sessions (at least 40). Warnings: 0.7 correlation, 25% in one position, 40% in one sector.
- The usual holding period is 20 sessions, used for the earnings warning.
- Broker formats were built from publicly known headers and are not checked against real exports.

## Scanner and sectors
- Score: 40% relative strength (63-session percentile in its market), 25% distance to the level in ATR, 20% trend, 15%
  volume (pullbacks favour quiet volume). A missing part counts as 0. It orders the list and is not a tested edge.
- Relative strength is price change without dividends, ranked within each market on the date most of its stocks have.
- Scans skip indexes, ETFs and inactive tickers. Value-traded filters are in CAD.
- Sector moves are equal-weighted over the built-in lists.

## Research, calendar and brief
- Company matching for SEC data uses the SEC ticker file when `SEC_USER_AGENT` is set, otherwise a checked cross-listing
  table or the company name in the filing data. It is always confirmed against the filing index.
- A results date is "estimated" unless the source marks a single date as announced. The estimate is the same quarter last
  year plus 52 weeks, from 8-K item 2.02 or the first report filed for each quarter.
- No event dates are typed in by hand. Fed meetings and Canadian releases show as unavailable, with official links.
- Banks and insurers show no operating margin, free cash flow or debt in the five-year trend.
- Net margin needs profit and revenue for the same twelve months, otherwise it is N/A.
- Market regime is five fixed rules, shown with their figures. It describes conditions and does not forecast.
- News and events are kept in `kv_cache`. The `news_items` and `calendar_events` tables are unused.

## Backtester and replay
- One market and currency per run. A signal at the close fills at the next open. Stop = fill minus an ATR multiple. If a
  day touches both stop and target, the stop is taken first.
- Competing signals are ranked by 63-day return, then ticker. With today's index members, this flatters results.
- When signals are skipped, 30 seeded random orders are run and their median is the headline figure. The single ranked
  run is shown beside it.
- A trade is skipped if cash buys under half the risk size. This rule was chosen after seeing the first results (tiny
  positions dominated by fees), not before. It raised three of the four actual-order returns and lowered one.
- A trade at its longest hold exits at that close. Trades still open at the end close at the last close, marked.
- Buy and hold: equal weight, fractional shares, slippage, no fees. The start waits until half the tickers have 220 bars.
- Practice trades in Replay never enter the journal.

## Alerts, search and backup
- Alerts fire only when a condition goes from false to true, once per bar. Price alerts use the latest download and are
  never judged on stale data. Indicator and setup alerts use completed sessions. After downtime, five sessions are rechecked.
- A split does not adjust the level of a price alert.
- Restore checks the file, keeps a full copy of the current data, then writes everything in one transaction. A file cut
  short is refused, because SQLite's own check can miss it. A backup without prices keeps the downloaded prices.
- A daily copy without prices is kept in `data/backups`, last seven. Backups are not encrypted.
- Search asks Yahoo only when the typed text is not a full ticker in the local lists.

## Home network mode
- Off unless SWINGDESK_NETWORK=1 with a password of 10 or more characters that is not obviously weak.
- Every device signs in, including the computer itself, so a local proxy cannot make a stranger look local.
- Sessions: random token, only its SHA-256 stored; 30 days, 7 idle; a password change ends them.
- Plain http, no certificate. Private address ranges only; X-Forwarded-For is ignored.
- Validation errors never repeat what was sent.

## After the security review (2026-12-29)
- The optional summary never uses Ollama's cloud models, which would send positions off this computer. A misspelled
  OLLAMA_MODEL turns the summary off instead of picking another model.
- Restore also checks every value's type, size and date, and runs the app's own exports on the file, before replacing data.
- API requests started by another website are refused, reads included.
- The database and safety copies are readable only by the user's own account (macOS and Linux).
- Accepted: on home Wi-Fi, a hostile device can hold connections open or use up the shared limit of wrong passwords.

## After the calculation review (2026-12-29)
- Two trailing figures must end on the same date, with revenue rebuilt from quarters if needed, otherwise the ratio is N/A.
  A balance-sheet figure may be up to one quarter from the trailing period. A ratio of two balance figures needs the same
  balance sheet.
- Realised P/L by week counts every exit on its date. Win rate and R count closed trades only.
- A results estimate that has passed is not shown as the next date.
- Buy and hold buys a ticker only after 220 bars of its history, when the setups could first trade it. Until then its share
  waits in cash. Runs saved earlier keep their old figure.
- Average entry includes entry fees. Average exit is before fees.
- A position with an unreviewed share split shows no gain, stop or target claims.

## After QA (2026-12-29)
- CSV exports round computed money to 2 and R to 3 decimals. Recorded prices and quantities keep 6, so importing an export
  again still recognises the same trades.
- An index cannot be planned. The warning for a position over 25% of the account is one rule for plans and heat.
- Market breadth needs 100 downloaded stocks before it counts towards the market regime. With one rule not checked the
  label uses the other four; with fewer than four there is no label.
- Chart history: one Back entry per ticker picked by search or tab. Stepping through a list replaces it.
- On a phone, swiping the heading or the figures line changes ticker. Dragging the chart itself pans it.
- Downloads start on the Data page only. The Scanner reports progress and links there.
- Settings sends only the fields that changed, so an old tab cannot undo another tab's changes.
- Milo, the agent monitor, lives in `milo/` in this repository but shares no code with Swingdesk. It reads Claude
  Code's activity files, never writes, and shows an agent as "quiet" when the files cannot say what it is doing.
- The monitor was renamed Milo and restyled in near-black, grey and purple at the user's request. Motion only decorates or
  reflects real activity, can be turned off, and starts off when the computer asks for less motion.
