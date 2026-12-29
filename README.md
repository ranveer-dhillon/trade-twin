# Swingdesk

A personal swing trading research app for US and TSX stocks, for a CAD account. It runs on your computer, costs
nothing, and only analyses: it has no broker connection and cannot place trades.

## Get it

You need Git, Python 3.12 or newer (3.13 is what it was built on) and an internet connection.

```bash
git clone https://github.com/ranveer-dhillon/trade-twin
```

```bash
cd trade-twin
```

## Start

Windows:

```bash
py start.py
```

If Windows says `py` is not recognized, use this instead:

```bash
python start.py
```

If neither is found, close the terminal (and VS Code) and open it again: a new Python is only seen by new windows.

macOS and Linux:

```bash
python3 start.py
```

The first run installs dependencies into `.venv`, which takes a few minutes. The app then opens at
http://127.0.0.1:8765 and answers only your computer. Press Ctrl+C in the terminal to stop it. Alerts, price
updates and daily backups only happen while it runs.

## Update

Stop the app, get the new version, then start it again as above. Your data stays in `data/`.

```bash
git pull
```

## First steps

1. Open **Data** and select **Download all lists**. The first run takes about 15 minutes. You can keep working.
2. Open **Settings** and enter your account size. Nothing is sized without it.
3. Open **Watchlist** and add tickers.
4. Open **Scanner** to see which stocks match a setup at the last completed session.

After that, downloaded prices update by themselves after each close. **Data** shows progress and failures.

## Tickers

| You type | Meaning |
|---|---|
| `AAPL`, `BRK.B` | US stock |
| `SHOP.TO`, `TSX:SHOP`, `RCI.B.TO` | TSX |
| `ABC.V` | TSX Venture |
| `^GSPC`, `^GSPTSE`, `^VIX` | Index |

A US class share ending in V must be typed with a dash (`XYZ-V`), because `.V` means TSX Venture.

## What is in it

| Page | What it does |
|---|---|
| Home | Market hours, indexes, market regime, setups, your watchlist, recent trades and a printable morning brief. |
| Chart | Daily or weekly, indicators you can switch off, saved price levels, ticker tabs and full screen. |
| Grid, Compare | 2 or 4 charts with a shared crosshair. Up to 6 tickers compared as percent change. |
| Watchlist | Several named lists. Paste many tickers or import a CSV with a Symbol or Ticker column. |
| Scanner, Sectors | Ranked setups with every rule and its numbers, saved filters, relative strength and sector moves. |
| Research | The case for and against, what would invalidate it, five years of figures, peers, news and filings. |
| Calendar | Results dates for tickers you hold, plan or watch, and Bank of Canada announcements. |
| Plans | Entry, stop and targets, reward to risk, position size, open positions and portfolio heat in your currency. |
| Journal | Notes and chart pictures per trade, statistics, weekly review and broker CSV import. |
| Backtest | Tests the setups on downloaded prices: equity, drawdown, trade list and buy and hold. |
| Replay | One bar at a time for practising entries. Right arrow is the next bar, Space plays or pauses. |
| Alerts | Price, indicator and setup alerts, with browser notifications on this computer. |
| Backup | Download a copy of your data, restore one, export CSV files. |

Press Ctrl+K (Command+K on a Mac) or `/` to search tickers and pages, and `?` to list keyboard shortcuts.
On a phone the main pages are in the bar at the bottom and the rest under **More**.

Record fills on the chart page or import them in the Journal. Check an import preview against your broker
statement: the formats were not tested with real exports.

## Use it from your phone (home network mode)

Off unless you turn it on. Your computer must be on, running Swingdesk, and on the same Wi-Fi as the phone.

1. Stop Swingdesk. Make your settings file.

Windows:

```bash
copy .env.example .env
```

macOS and Linux:

```bash
cp .env.example .env
```

2. Open `.env` in a text editor (on Windows, `notepad .env`). Set these two lines, with your own password of at
   least 10 characters. Three or four unrelated words work well.

```bash
SWINGDESK_NETWORK=1
SWINGDESK_PASSWORD=choose-your-own-words-here
```

3. Start Swingdesk. It refuses to start with a weak password, and otherwise prints an address such as
   `http://192.168.1.20:8765`.
4. If Windows Firewall asks about Python, allow **Private networks** only. If it never asked and the phone cannot
   connect, allow Python for private networks in Windows Security, and check the Wi-Fi is marked Private.
5. Open the printed address on the phone and sign in. The `.local` address also printed keeps working when the
   computer's address changes, on phones and routers that support it.

Every device signs in, including this computer. A sign-in lasts 30 days, or 7 days without use. **Sign out** is in
the menu. Changing the password and restarting signs everyone out. Five wrong passwords make that device wait 15
minutes, and 20 from all phones and other computers together make them all wait. This computer is never affected. To turn the mode off, set `SWINGDESK_NETWORK=0` and restart.

On macOS and Linux, run `chmod 600 .env` if other people have accounts on the computer.

**Know the risk.** The connection is plain http, so the password and everything on screen travel unencrypted. Use
it only on a home network you trust, never on public or guest Wi-Fi, and never forward the port on your router.
There is no built-in certificate: a home-made one makes every phone show warnings or needs installing by hand on
each, and breaks when the address changes. Only private network addresses are answered, so VPN addresses in the
`100.x` range are refused.

## Optional settings

All are free and go in `.env`. Restart after changing it.

| Setting | What it adds | Where to get it |
|---|---|---|
| `SEC_USER_AGENT` | The SEC company list in ticker search and better company matching. | Your name and email, sent only to sec.gov. |
| `FRED_API_KEY` | US economic release dates in the calendar. | https://fred.stlouisfed.org/docs/api/api_key.html |
| `OLLAMA_URL`, `OLLAMA_MODEL` | A summary of the morning brief by a model on this computer. | https://ollama.com |
| `SWINGDESK_PORT` | A different port, if 8765 is taken. | Any number up to 65535. |

## Backup and restore

On **Backup**, download **Everything** or **Without downloaded prices**. Restore from the same page. A copy without
prices is also saved in `data/backups` each day, the last 7 are kept, and a full copy is saved before each restore.
Backup files are not encrypted, and do not include `.env`.

## If something goes wrong

- **Dependencies will not install:** check the connection and start again. Use 64-bit Python 3.13 if pip says no
  matching version was found, after deleting the `.venv` folder.
- **Port already used:** add `SWINGDESK_PORT=8766` to `.env`. If Swingdesk is already running, starting it again
  just opens it.
- **Prices stop updating:** Yahoo may have changed something. Update the library, then restart.

Windows:

```bash
.venv\Scripts\python -m pip install -U yfinance
```

macOS and Linux:

```bash
.venv/bin/python -m pip install -U yfinance
```

## Known limits

- **The setups have no proven edge.** In test runs over late 2022 to December 2026, all four setup and market
  combinations typically trailed buy and hold by a wide margin (about 4% to 38% against 109% to 125%).
- Backtests use only downloaded prices, ignore dividends and delisted companies, and the lists hold today's members,
  so results are flattered. A signal fills at the next open.
- Yahoo data is unofficial, may be delayed (assume 15 minutes or more) and can stop working without notice. Both
  price sources use Yahoo. Saved data stays viewable and is marked stale.
- Forward P/E, PEG, estimate revisions and short interest are often refused by Yahoo and then show N/A.
- Some reported company figures are wrong at the source. Check filings before relying on one.
- TSX-only companies file on SEDAR+, which has no free feed. Results dates marked "Estimated" are worked out from
  past releases. Some central bank dates are only linked, not listed.
- Position results match exits to entries first in, first out. This is not the Canadian adjusted cost base, so do
  not use it for tax.
- Stock splits are proposed for your confirmation. Spin-offs and symbol changes are not handled.
- Browser notifications need this computer's own address. On a phone over the home network, alerts appear only
  inside the app while it is open.
- The S&P 500 list is a snapshot from 2026-12-29, and the TSX list is hand-made, not an index.
- Windows start-up was written for but not tested on a Windows machine.

## Tests

Windows:

```bash
.venv\Scripts\python -m pytest -q
```

macOS and Linux:

```bash
.venv/bin/python -m pytest -q
```

Tests use made-up prices and never touch the network.

## Jarvis
`jarvis/` holds a separate program that shows what your Claude Code agents are doing. See `jarvis/README.md`.
