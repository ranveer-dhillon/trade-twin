# Audit (2026-12-29)

## Summary

- **The numbers that are shown are mostly right.** SMA, RSI and ATR match an independent recomputation on all 7 tickers checked. Ratios match on the tickers checked, apart from one period-mixing defect (B5).
- **Most serious:** a short price reply silently wipes a ticker's history (B1); all setups vanish after each close until a manual full download (B2); one slow request blocks every uncached ticker (B3).
- **Missing:** most of the upgrade list does not exist yet (section 3).
- **Mobile:** no sideways page scroll at 390 px, but almost every control is under 44 px, the chart traps vertical swipes, and tables are desktop tables.
- 58 existing tests pass.

Method: app run on a copy of the 607-ticker seed database (port 8811); every page loaded in Chromium at 390 and 1440 px, light and dark; API probes; simulations with fake providers in a throwaway database; code read. Not tested: Windows, a real phone, a screen reader, a full 607-ticker download, live yfinance/estimates (refused by the sandbox proxy, not an app bug).

## Recomputation

Recomputed from raw `bars` rows with separate code (simple averages; Wilder RSI/ATR 14). Last bar, app value identical to 4 decimals in every cell.

| Ticker | Bars | Last bar | SMA20 | SMA50 | SMA200 | RSI14 | ATR14 |
|---|---|---|---|---|---|---|---|
| AAPL | 1254 | 12-28 | 342.6770 | 345.7238 | 312.7521 | 50.9811 | 6.5339 |
| SHOP.TO | 1254 | 12-24 | 225.5845 | 219.1054 | 187.7974 | 71.5297 | 11.5468 |
| RY.TO | 1254 | 12-24 | 263.2785 | 274.1370 | 270.7329 | 43.5059 | 4.1222 |
| NVDA | 1254 | 12-28 | 137.1470 | 165.7026 | 197.8621 | 47.4053 | 8.3078 |
| MFC.TO | 1254 | 12-24 | 58.7870 | 60.7900 | 57.5219 | 48.2247 | 0.9757 |
| BRK-B | 1254 | 12-28 | 573.5285 | 567.8034 | 511.8848 | 65.0149 | 7.6852 |
| Q | 294 | 12-28 | 111.3800 | 114.3282 | 130.4465 | 47.4309 | 5.0830 |

Ratios recomputed from the stored statement JSON (app value = mine unless noted):

| Ticker | P/E | P/S | P/B | ROE % | Net margin % | EV/EBITDA | Debt/eq. | Yield % |
|---|---|---|---|---|---|---|---|---|
| AAPL | 38.2806 | 10.4329 | 44.5666 | 117.9155 | 27.6035 | 29.2677 | 0.7147 | 0.3113 |
| SHOP.TO (USD statements, CAD price) | 110.3345 | 16.3302 | 18.1465 | 16.6758 | 15.0067 | 87.6394 | 0.0147 | 0 |
| RY.TO | 16.2169 | 5.0320 | 2.7135 | 16.5721 | 30.7316 (mixed periods, B5) | N/A | 4.1047 | 2.5916 |
| MFC.TO | 16.8567 | N/A | 2.0484 | 12.3277 | N/A | 12.2294 | 0.2807 | 3.2976 |
| BRK-B | 16.4887 | 3.2148 | 1.6694 | 10.1244 | 19.4971 | 8.8868 | 0.1718 | 0 |
| NVDA | 15.2363 | 9.4670 | 14.9585 | 98.8091 | 62.5351 | 13.6344 | 0.1675 | 0.5358 |
| Q | 41.2406 | 4.1795 | 3.0235 | 7.3527 | 10.1639 | 17.6744 | 0.5294 | 0.2917 |

NVDA net margin and ROE use Yahoo's trailing net income to 10-31 because the latest quarter is missing from the quarterly series; this is correct behaviour (summing the four available quarters would cover the wrong year). Market cap matches listing-currency price × shares to within rounding.

## 1. Bugs

| ID | Sev | Finding | Evidence | Fix |
|---|---|---|---|---|
| B1 | high | A refresh replaces all stored history with whatever comes back, even one row. No warning. | `app/data.py:130-135`. Fake provider returning 1 row: MSFT went from 1254 bars to 1. ARX.TO (delisted) has exactly 1 bar. | Reject a reply much shorter than, or ending before, the cached one; keep old data marked stale with the reason. |
| B2 | high | After each session closes, every stock is "stale" and Home and Screener show no setups until the user runs a full download (about 12 minutes). Nothing refreshes automatically. | Same database, clock at 12-29 22:00 UTC: `stale 607 of 607`, pullbacks 52 → 0. `research.py:171-182`. | Refresh in the background after the close; meanwhile show the last session's results, labelled stale. |
| B3 | high | One lock is held across network calls, so a slow ticker blocks every other uncached fetch. With yfinance then fallback, the wait can be about 30 s each. | `data.py:46`. Fake provider sleeping 8 s on one ticker: an unrelated uncached ticker waited 8.0 s. | Lock only the request spacing, or per symbol; shorter total timeout. |
| B4 | high | Trades are accepted with no sanity checks: nonexistent ticker, date 1900-01-01, exit of 1,000,000 shares with no position, price and shares of 1e308. They appear under Recent trades. | POST `/api/executions` returned 201 for all. `main.py:254`. | Validate ticker, date range, finite upper bounds, exit not above open shares. |
| B5 | medium | Net margin mixes periods: trailing net income from one quarter divided by trailing revenue from the next. Affects 61 of 607, mostly Canadian banks. | RY.TO: net income TTM to 07-31 (22,187M) / revenue TTM to 10-31 (72,196M) = 30.73%. `metrics.py:116`. | N/A unless both periods match, or use matching quarters. |
| B6 | medium | A delisted ticker is shown as merely stale, with P/E 13.73 and market cap 19.2B computed from a price nearly four months old. Chart is one giant candle. | ARX.TO on Watchlist and Chart (last bar 2026-09-04). | When the last bar is many sessions old, say it may be delisted and show price-based ratios as N/A. |
| B7 | medium | ^VIX shows "Session in progress" at 04:40 New York time, market closed. Chart indicators then include that partial bar, so they differ from Screener values. | Bar dated 12-29 fetched 08:53 UTC; chart SMA20 20.02, snapshot 20.34. `app.js:118`. | Label as pre-market or incomplete bar; do not claim the session is open. |
| B8 | medium | Half-day and holiday-week volume is compared with normal days, so volume ratios collapse and breakouts are suppressed. The help text admits it; rows carry no flag. | TSX 12-24 half day: median volume ÷ average 0.27; US 12-28: 0.55; breakouts 0. | Flag early-close sessions on the row, or prorate. |
| B9 | medium | Indexes and ETFs from the watchlist are counted and screened as stocks. | Home: "Checked 609 of 610 stocks" with SPY, ^VIX, ARX.TO on the watchlist; ^VIX is in screen results. `research.py:191`. | Exclude non-equities from setups and counts, or label them. |
| B10 | medium | Unknown ticker is "not found" once, then for 2 minutes "Data unavailable ... (next try in about 2 min)", which reads as an outage. | ZZZZQ9 entered twice. `data.py:86,127`. | Keep the error type through the cooldown. |
| B11 | medium, unconfirmed on Windows | `start.py` assumes `Scripts/python.exe` whenever `os.name == "nt"`. A Python whose Windows venv uses `bin/` (MSYS2/MinGW) would create the venv, then fail to launch the missing path. | `start.py:15` (code read). | Pick whichever of `Scripts/python.exe`, `bin/python.exe` exists after creating the venv. |
| B12 | medium | Port in use prints a raw `[Errno 98]` bind error. With a browser launch, the health probe would open whatever already answers on that port (code read). | Second `start.py` on 8811. `start.py:33-56`. | Check the port first; say what holds it and how to change it; open the browser only for this process. |
| B13 | low | A `.env` saved with a byte-order mark (Windows editors) silently loses its first setting. | `load_env` produced key `\ufeffSEC_USER_AGENT`. `config.py:11`. | Read with `utf-8-sig`. |
| B14 | low | Non-numeric `SWINGDESK_PORT` ends in a Python traceback. | `SWINGDESK_PORT=abc`; `config.py:19`. | Plain message. |
| B15 | low | Malformed ticker in the URL throws an uncaught error; page stays on old content. | `#chart/%E0%A4%A` → `URI malformed`. `app.js:257`. | Catch and show the ticker message. |

## 2. Fake, placeholder or misleading values

No invented prices or sample data were found in the app.

| ID | Sev | Finding | Evidence | Fix |
|---|---|---|---|---|
| F1 | medium | Settings "Account size" and "Risk per trade" do nothing; the text refers to "Milestone 3". Screener help and Data sources also show internal milestone numbers. | `index.html:123,134`, `main.py:33`; entered 50000, nothing changes. | Build position sizing; remove milestone wording. |
| F2 | medium | Screener and Home show fundamentals with no statement date or staleness, however old the cached figures are. | `research.py:153` reads statements ignoring age; no column shows it. | Show statement period; flag old. |
| F3 | low | Market cap rounds to "5T" for 4.996T; peers and tables lose meaningful precision. | AAPL chart page. | Two or three significant decimals for T and B. |
| F4 | low | Extreme values from base effects appear without a note (EPS growth 6,980%, P/E 2,659, P/S 772). Figures follow the source data; they were not verified against filings. | Screen of all 607. | Note "small base" or show N/A above a stated limit. |
| F5 | low | Home orders setups by value traded across CAD and USD without conversion. | `research.py:182`. | Convert first. |
| F6 | low | Times have no time zone, so "opens 2:30 p.m." is ambiguous. | Home header. | Show the zone and the exchange time. |

## 3. Shallow or absent features

| ID | Sev | Finding | Evidence | Fix |
|---|---|---|---|---|
| S1 | high | No trade plans (stop, target, reward to risk), position size, portfolio heat, CAD/USD conversion of positions, open positions, or P/L. "Journal" is a bare entry/exit list per ticker. | `index.html` chart page; `executions` table. | Trade plan and position model, journal with notes, snapshots, weekly review, broker CSV import. |
| S2 | high | No alerts or notifications. | No route or page. | Price and setup alerts with browser notifications. |
| S3 | high | No news, filings, earnings or economic calendar. An open position can hit earnings unannounced. | Data sources "Not available yet". | Add, with earnings date on chart, watchlist and scanner. |
| S4 | high | No backtester or replay; setups are untested. | Same. | As listed in the upgrade. |
| S5 | high | One watchlist: no names, groups, bulk add, CSV import, ordering or sorting. A note field exists in the API but not the UI, and re-adding a ticker clears it. | `main.py:41,203`; "aapl" re-add said "added". | Multiple named lists. |
| S6 | high | One chart, daily only: no tabs, grid, weekly, comparison, price levels, indicator toggles. | Chart page; no dialogs or shortcuts. | As listed. |
| S7 | medium | Scanner does not say why a ticker matched, has no ranking score, relative strength, sector heatmap or saved filters. Results and filters are lost on reload. | 609 rows before and 0 after reload. | Per-row rule values, ranking, saved screens. |
| S8 | medium | Fundamentals are a single snapshot: no 5-year trend; peer table only on demand. | Chart page. | Annual series and charts. |
| S9 | medium | No morning brief. | Home shows indexes, setups, watchlist, trades only. | As listed. |
| S10 | medium | No command palette or keyboard shortcuts. Company-name search fails without `.env` although 607 names ship in `app/universe/`. | `/`, Ctrl+K do nothing; `/api/search?q=apple` → 503. | Search local names first. |
| S11 | medium | No backup, export or restore. | No route. | Download the database and CSV export. |
| S12 | medium | No home network mode or password; host is fixed to 127.0.0.1. | `config.py`. | Opt-in mode with password, README steps. |
| S13 | low | Data health page lacks per-ticker freshness, failures and cache size; delisted tickers are not listed. | Data sources page. | As listed. |

## 4. Layout and accessibility

| ID | Sev | Finding | Evidence | Fix |
|---|---|---|---|---|
| L1 | high | Touch targets under 44 px: screener 680 of 681, chart 33 of 33, watchlist 29 of 29, Home 28 of 32. Nav links 42×32, checkboxes 13×13, table links 36×16, Delete 57×23. | Measured at 390 px. | 44 px minimum on touch. |
| L2 | high | On a phone a swipe on the chart does not scroll the page, and the chart is 640 px of an 844 px screen. | Touch emulation: page stayed at 481 on a chart swipe; scrolled 185 px from the header area. | `vertTouchDrag: false`, shorter pane, full-screen mode. |
| L3 | high | Tables on phones are sideways-scrolling desktop tables; the ticker column is not pinned. Watchlist rows grow to about 190 px because off-screen Data text wraps. | 390 px: watchlist 804 px in 350; screener 775; peers 630; table 578; sources 524. | Compact list rows. |
| L4 | medium | No bottom navigation or ticker swiping; header wraps to about 140 px on every page. Chart candles are barely readable at 6M on 390 px and trade labels clip. | 390 px screenshots. | Bottom bar, shorter default range on phones. |
| L5 | medium | Missing loading states: with slow responses Watchlist and Data sources are blank, Settings shows a default-looking form that ignores input, Home sections are empty. No client timeout or retry. | Requests held open. | Loading, error and retry per section. |
| L6 | medium | Errors are the raw browser text "Failed to fetch", once per Home tile. | All requests aborted. | Say the app is not reachable and what to do. |
| L7 | medium | Keyboard focus drops to the page body after sorting a column or removing a watchlist row; no skip link; chart cannot be operated by keyboard. | `activeElement` was BODY. `lists.js:27,97`. | Restore focus; arrow keys on chart. |
| L8 | low | Contrast below target: down/error text on light background 4.08:1; input borders 1.3:1 light, 1.4:1 dark; SMA50 2.88:1 and SMA200 2.54:1 on white. | Computed from `style.css`. | Darker tokens. |
| L9 | low | "Saved." stays on Settings after leaving and returning. Screener's table is a 70vh inner scroller inside a scrolling page. | Observed. | Clear on entry; one scroller. |
| L10 | low, unconfirmed | 15 px inputs will likely make iOS zoom on focus. | Computed font size 15px. | 16 px on touch. |

## 5. Performance

Nothing was slow to read with 607 tickers: `/api/home` 0.64 s first call, then 0.1 s; full screen 0.1–0.2 s; 609 rows rendered in 0.32 s; sort 0.22 s; peers and chart under 0.15 s from cache.

| ID | Sev | Finding | Evidence | Fix |
|---|---|---|---|---|
| P1 | medium | Every update after a close downloads each ticker's full 5 years again, one at a time. | `data.py:130`; README: about 12 minutes. Not re-timed. | Fetch recent bars, full reload only on a split or mismatch; batch where the source allows. |
| P2 | low | No compression: screener reply 619 KB, chart 279 KB. Matters only for home network use. | No `content-encoding`. | GZip middleware. |
| P3 | low | The screener builds about 10,000 DOM nodes at once. | Counted. | Page or virtualise on phones. |
| P4 | low | Home makes its index and watchlist calls one after another; uncached ones stall the page. | `home.js:28,70`. | One summary call from cache. |

## Checked and fine

Invalid tickers and script-like input are refused with a clear message; ETFs (SPY, XIU.TO) and indexes show N/A with a reason; `BRK.B`, `TSX:SHOP`, `CRT.UN.TO` normalise; switching pages during a slow chart load ends on the right ticker; a failed load hides the previous ticker's chart; foreign Host and Origin are refused; no page-level sideways scroll at either width; no console errors in the normal page passes.
