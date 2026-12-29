# Architecture (binding contract)

FastAPI + SQLite + plain ES modules, no build step. All numbers are computed in Python; the browser only draws.
Change a contract here only through the lead. **Planned** means not built: no stub may pretend it works.

## Module map

| Path | What it is |
|---|---|
| `app/main.py` | `create_app`: middleware via `security.install`, error handlers, static files, auto-registration of `routes/`, job scheduler |
| `app/context.py` | `Ctx(db, data, research, settings(), now())` handed to every route module |
| `app/routes/<name>.py` | `router(ctx) -> APIRouter`, optional `jobs(ctx) -> list[Job]`. Found by `pkgutil`, sorted by name. Every module here must have `router` |
| `app/web.py` | `symbol_or_422` |
| `app/jobs.py` | `Job(name, every, run, delay=5)`; one thread each; errors go to `source_log` as `job:<name>`. Jobs start only with the app lifespan |
| `app/db.py` | `DB.connect()` (commits on success, foreign keys on) and numbered migrations (`PRAGMA user_version`) |
| `app/data.py` | `DataService`: `daily(symbol, intraday) -> (bars, meta)`, `cached(symbol)` (no network), `statements`, `estimates`, `fx()`, `reference(key, source, loader, ttl)`, `yahoo(loader)` |
| `app/research.py` | `Research`: `snapshot`, `row`, `cached_rows(symbols)`, `symbols_for(lists)`; holds `scan` |
| `app/listings.py` | `LISTS`, `UNIVERSE`, `BENCHMARK`, `market_of` |
| `app/bars.py` | `completed(bars, symbol, fetched_at)`, `weekly(...)`, `completed_weeks(...)` |
| `app/signals.py` | `evaluate(bars, multiple)`, `explain(row, setup)`, `enabled_matches`, `RULES`, `SETUPS`: the only setup rules |
| `app/positions.py` | `build(executions, plans, currencies)`, `validate_execution`, `check_symbol`, `oversold` |
| `app/money.py` | `latest(data, ccy)`, `on_date(db, data, ccy, day)`, `to_cad(amount, ccy, rate)`, `pick_rate` |
| `app/technicals.py`, `indicators.py`, `market_clock.py`, `symbols.py` | Summary of the last bar; indicators; sessions; ticker format |
| `app/fundamentals.py`, `metrics.py`, `screen.py`, `home.py`, `scan.py` | Feature logic behind the routes of the same subject |

A route module may also define `SOURCES = [(id, use, note)]` for sources it adds; `routes/data_health.py` collects them for the
Data page. The id is the name used in `source_log`.

Feature logic goes in `app/<feature>.py`; route modules stay thin. Two imports cross owners and must keep working:
`routes/chart.py` uses `routes.trades.list_executions(db, symbol)`; `routes/screener.py` uses `routes.scan.ScanRequest`.
`Research` relies on `scan.Scan(research)` having `start(lists)`, `stop` and `state`.

### Frontend (`app/static/`)

| Path | What it is |
|---|---|
| `index.html`, `js/main.js` | Shell: `#nav`, `#fx`, `#view`; loads registered modules |
| `js/core/registry.js` | `PAGES`, `PANELS`, `EXTENSIONS` name lists. **Only the lead adds entries** |
| `js/core/router.js` | `parse`, `href(page, arg, query)`, `navigate`, `startRouter` |
| `js/core/api.js` | `api(path, {method, body, timeout, signal})` (path without `/api`), `send(method, data)`, `ApiError{message,status}` |
| `js/core/dom.js`, `format.js`, `bus.js` | `el, build, say, link, tickerLink, css, loadStyle`; `num, compact, price, fmt, when, SETUP`; `bus.on/emit` |
| `js/core/ui.js` | All shared components: see `docs/DESIGN.md` |
| `css/tokens.css`, `base.css`, `components.css` | Variables, element defaults, shared pieces (design owner) |
| `css/pages/<name>.css`, `css/panels/<name>.css` | Loaded when the module exports `styles = true` |

**Page** `js/pages/<name>.js`: `export const title, nav` (label, or `null` to stay out of the menu), `styles?`;
`export function mount(root, {arg, query}, ctx)`, `unmount?()`. `root` is a new `div#page-<name>` on every navigation;
query elements inside it, never through `document`. `ctx`: `api` (GETs are cancelled on leaving; the error message is
then empty), `signal`, `bus`, `navigate`, `href`, `panels`, `pages` (loaded pages by name: check `ctx.pages.has("plans")` before linking). Clear timers and global listeners in `unmount`.

**Panel** `js/panels/<name>.js` (under the chart): `export const slot` (`"side"`|`"below"`), `styles?`,
`create(box, {ctx, reload, snapshot}) -> {update({meta, bars, executions})}`. `update` runs after each chart load;
`reload()` reloads it; `snapshot()` resolves to a PNG Blob or null.

**Extension** `js/ext/<name>.js`: `export function start({api, bus, navigate, href, pages})`, once, for palette,
shortcuts and notifications. Its CSS: `loadStyle("ext/<name>")`.

Every planned module is already in the registry; one that is not built yet is left out with a console error.

Page names: `home chart watchlist screener settings sources` (present); planned `grid compare sectors plans journal
research calendar backtest replay alerts backup login`.

Bus events: `watchlist:changed {symbol}`, `trades:changed {symbol}`, `theme:changed`, `unauthorized` (any 401;
the shell goes to `#login`).

## Conventions

- **Errors:** `{"detail": "plain sentence"}`. 422 bad input (FastAPI field errors are a list), 404 unknown, 409 busy or
  duplicate, 401 not signed in, 403 cross-origin, 503 source failed with nothing cached. Raise `ProviderError` /
  `NotFound` for source failures; `main.py` maps them. 201 on create, 204 on delete.
- **Status:** `status` is `current` | `delayed` | `stale`; `warning` says why when known (null otherwise). Old data is
  served marked, never dropped or invented.
- **Missing values:** `null` plus a reason (`x_reason`, or metric objects `{value, reason, as_of, note}`).
- **Time:** timestamps UTC ISO 8601 with offset (`*_at`); dates `YYYY-MM-DD` exchange dates. The UI uses `when()`,
  which names the zone.
- **Money:** prices are in the listing `currency`, sent with the value. Converted fields end in `_cad`
  (or `_account`) with `fx_rate`, `fx_date`. Percentages are percent units (5 = 5%).
- **Symbols:** always through `symbols.normalize` (`AAPL`, `BRK-B`, `SHOP.TO`, `^GSPC`).
- **Pagination:** `?limit=` (default 50, max 500) `&before=<id>` newest first; reply `{items, next}` (`next` null at the end).
- **Look-ahead:** setups and statistics use `bars.completed` (weekly: `completed_weeks`) and `signals.evaluate`.
  A backtest decision on bar t fills no earlier than bar t+1.
- **Cross-feature links** are route queries, never imports: `#chart/SYM?tf=1w`, `#compare?symbols=A,B`,
  `#plans?new=SYM&entry=&stop=&setup=`, `#journal/<execution_id>`, `#alerts?new=SYM&price=`,
  `#backtest?symbol=SYM&setup=`, `#replay/SYM?from=DATE`, `#research/SYM`. A feature may call another feature's
  planned API at runtime and must cope with 404.
- Remote and imported text goes into the page with `textContent` only; links only `http(s)`, `rel="noopener noreferrer"`.

## Data model

Columns and meanings are in `app/db.py`; all tables below already exist. No Phase 2 agent edits `db.py`.

| Tables | For |
|---|---|
| `bars`, `series_meta`, `snapshots`, `kv_cache`, `source_log`, `ticker_health` | Prices, summaries, cached documents (including annual figures), source and per-ticker health |
| `watchlists`, `watchlist_items`, `ui_state`, `price_levels` | Lists (old `watchlist` rows copied into "Watchlist", original kept as `watchlist_v1`), tabs/layout/toggles, levels |
| `saved_filters` | Scanner |
| `trade_plans`, `executions`, `journal_entries`, `weekly_reviews`, `fx_rates`, `settings` | Trading |
| `news_items`, `calendar_events` | Research |
| `alerts`, `alert_events`, `backtest_runs`, `auth_sessions` | Usability, backtester, network mode |

A **trade** is flat to flat per symbol, identified by its opening execution id. Exits match entries first in, first
out; open average cost is that of the unmatched shares; fees are pro-rated; CAD P/L uses each execution's
`fx_to_cad`; R = realised P/L / ((average entry − plan stop) × shares sold). Trading fills `currency`, `fx_to_cad`,
`fx_date` (via `money.on_date`) on every new execution and backfills nulls.

## API

Types: `sym` ticker, `num` float, `?` nullable. `Row` = `symbol, name?, sector?, market, kind? (EQUITY, ETF, INDEX), currency, status, inactive, fetched_at,
warning?, tradingview_url?, setups[], as_of, close, change_1d?%, change_20d?%, sma20?, sma50?, sma200?, rsi?,
atr_pct?%, from_high?%, rel_volume?x, dollar_volume?, uptrend?, pullback?, breakout_price?` plus every metric key.

### Present

| Method, path | Request | Response; errors |
|---|---|---|
| GET `/api/health` | | `{app, ok}` |
| GET/PUT `/api/settings` | `Settings` | `Settings`; 422 |
| GET `/api/fx/usdcad` | | `{value:{rate,date}, source, fetched_at, stale, warning?}`; 503 |
| GET `/api/search` | `q` | `{results:[{symbol,name}], source, fetched_at, stale}`; 503 |
| GET `/api/chart/{sym}` | | `{meta:{symbol,name?,currency,exchange?,kind?,provider,fetched_at,last_bar,partial_last_bar,status,expected_session,warning?,dividends_ttm?,tradingview_url?}, bars:[{time,open,high,low,close,adj_close,volume?,sma20?,sma50?,sma200?,rsi14?,atr14?,vol_avg20?}], executions:[row]}`; 404, 422, 503 |
| GET `/api/row/{sym}` | | `Row`; 404, 503 |
| GET `/api/quote/{sym}` | | snapshot fields + `symbol,status,warning?,fetched_at,provider`; 404, 503 |
| GET `/api/fundamentals/{sym}` | | `{symbol,currency,sector?,industry?,metrics:[{key,label,unit,group,value?,reason?,as_of?,note?}], revisions_30d?, statements:{period?,source,fetched_at?,stale,warning?}, estimates:{available,error?}}` |
| GET `/api/peers/{sym}` | | `{reason?, basis, rows:[Row], failed:[sym]}` |
| GET `/api/home` | | `{markets:[{name,open,changes_at}], data:{universe,downloaded,stale}, setups:{breakout:[Row],pullback:[Row]}, trades:[execution]}` |
| GET/POST `/api/watchlist` | `{symbol, note?}` | first list only: `[{symbol,added_at,note}]` / `{symbol}`; 404, 422 |
| DELETE `/api/watchlist/{sym}` | | 204; 404 |
| GET/POST `/api/screener` | `{lists, sectors?, setups?, uptrend?, ranges?:{field:{min?,max?}}}` | options `{fields,sectors,lists}` / `{rows:[Row], universe, downloaded, stale, excluded_na, missing_fundamentals, as_of[]}` |
| GET/POST/DELETE `/api/scan` | `{lists}` | `{running,done,total,current?,failed:[{symbol,error}],message?}`; 409 |
| GET `/api/sources` | | `{sources:[{id,use,note,last_ok?,last_error_at?,last_error?}], planned}` |
| POST `/api/executions` | `{symbol,date,side:entry\|exit,price,shares,note?}` | `{id}`; 404 unknown ticker, 422 bad value or oversell |
| DELETE `/api/executions/{id}` | | 204; 404; 422 if a later exit depends on it |

### Planned

Data health

| Method, path | Request | Response |
|---|---|---|
| GET `/api/health/data` | `status?, limit, before` | `{summary:{tickers,current,delayed,stale,failing,db_bytes,bars}, jobs:[{name,last_ok?,last_error_at?,last_error?}], items:[{symbol,status,last_bar?,fetched_at?,last_success_at?,last_error_at?,last_error?,failure_count}], next}` |
| POST `/api/health/refresh` | `{symbols:[sym]}` (max 50) | 202 `{queued}` |

Watchlists, tabs, compare, levels, chart

| Method, path | Request | Response |
|---|---|---|
| GET `/api/watchlists` | | `[{id,name,position,items:[{symbol,note,position,added_at}]}]` |
| POST `/api/watchlists`; PATCH/DELETE `/api/watchlists/{id}` | `{name?, position?}` | `{id}` / 204; 409 duplicate name |
| POST `/api/watchlists/{id}/items` | `{symbols:[sym]}` or `{csv}` (max 500) | `{added:[sym], existing:[sym], rejected:[{input,reason}], unchecked:[sym]}`; request takes `check?`, at most 20 lookups each |
| PATCH/DELETE `/api/watchlists/{id}/items/{sym}` | `{note?, position?, move_to?, copy_to?}` | 204 |
| GET `/api/watchlists/{id}/rows` | | `[Row]`, cached only |
| GET/PUT `/api/ui/{key}` | `{value: json}` (≤64 KB) | `{key, value?, updated_at?}` |
| GET `/api/chart/{sym}` | `tf=1d\|1w` (default 1d) | as present; weekly bars add `sessions, complete`; indicators computed on the weekly series |
| GET `/api/compare` | `symbols` (1-6), `range=3M\|6M\|1Y\|2Y\|All`, `tf` | `{base_date, series:[{symbol,currency,status,warning?,points:[{time,pct}]}], failed:[{symbol,reason}]}`; pct from the first date common to all, listing currency |
| GET/POST `/api/levels/{sym}`; DELETE `/api/levels/{sym}/{id}` | `{price, kind:support\|resistance\|note, label?}` | `[{id,price,kind,label,created_at}]` / `{id}` |

Scanner, sectors, relative strength, saved filters

| Method, path | Request | Response |
|---|---|---|
| POST `/api/scanner` | screener body + `sort?: score\|rs\|symbol, nearly?, hide_stale?` | `{rows:[Row + {score, rs_rank?, rs_reason?, components, rs, matches:[{setup, rules:signals.explain(...)}], near:[{setup, rule, rules}], half_session, short_week}], universe,downloaded,stale,excluded_na, excluded_non_equity, as_of[], score_note}` |
| GET `/api/sectors` | `market=US\|TSX` | `{as_of, sectors:[{sector,count,change_1d?,change_20d?,pct_above_sma50?}]}` |
| GET `/api/relative-strength` | `market, window=20\|63\|126, limit` | `{benchmark, as_of, items:[{symbol,name?,sector?,return_pct,excess_pct,rank}], missing}` |
| GET/POST `/api/filters`; PUT/DELETE `/api/filters/{id}` | `{name, query}` | `[{id,name,query,updated_at}]` / `{id}`; 409 |

Plans, heat, import, journal, reviews

| Method, path | Request | Response |
|---|---|---|
| GET/POST `/api/plans`; PUT/DELETE `/api/plans/{id}` | `{symbol,setup?,entry,stop,targets:[num],shares?,status?,notes?}`; long only, stop < entry | `{id,…same, currency, reward_to_risk:[num], risk_per_share, risk_cad?, suggested_shares?, sizing_reason?, fx_rate?, fx_date?, created_at, updated_at}` |
| GET `/api/positions` | | `positions.build` result plus per open position `last?, status, unrealized_pnl?, unrealized_pnl_cad?, reason?` |
| GET `/api/heat` | | `{account_currency, account_size?, positions:[{symbol,shares,last?,stop?,risk_account?,value_account?,reason?}], total_risk_account?, total_risk_pct?, unknown:[sym], fx_date?}` |
| POST `/api/import/preview`, `/api/import` | `{csv (≤2 MB), mapping?, source}` | `{columns, mapping, rows:[{line,execution?,status:new\|duplicate\|rejected,reason?}]}` / `{imported, duplicates, rejected}`. Uses `positions.validate_execution`; `fingerprint` de-duplicates |
| POST `/api/executions` | adds `fees?, plan_id?` | as present |
| GET `/api/journal`; GET/PUT `/api/journal/{execution_id}` | `tag?, symbol?` ; `{plan_id?,setup?,thesis?,review?,tags?}` | `[trade + entry]` / entry `{…, has_snapshot}` |
| GET/PUT `/api/journal/{execution_id}/snapshot` | body `image/png` ≤2 MB | PNG / 204; 413, 415 |
| GET `/api/reviews`; GET/PUT `/api/reviews/{monday}` | `{went_well?,went_wrong?,next_week?}` | `{week_start,…, stats:{trades_closed,wins,losses,pnl_cad?,avg_r?,reason?}}` |

Fundamentals trends, news, filings, calendar, brief

| Method, path | Request | Response |
|---|---|---|
| GET `/api/fundamentals/{sym}/annual` | | `{symbol,currency,source,fetched_at,stale,years:[{end,revenue?,net_income?,eps?,gross_margin?,operating_margin?,net_margin?,roe?,fcf?,debt?}], note?}` (up to 5) |
| GET `/api/news/{sym}` | | `{items:[{title,publisher?,url,published_at}], source, fetched_at, stale, warning?}` |
| GET `/api/filings/{sym}` | | `{items:[{title,form,url,published_at,items?}], source, fetched_at, stale, reason?}` |
| GET `/api/calendar` | `from, to, kinds?, symbols?` | `{events:[{kind,symbol?,date,time_utc?,title,url?,estimated,source,fetched_at}], stale, warnings[]}` |
| GET `/api/earnings` | `symbols` (≤500), cached only | `{SYM: {next?, estimated, last?} \| null}` (used by chart, watchlist, scanner) |
| GET `/api/research/{sym}` | | trend, levels, bull, bear, invalidation, setup rules |
| POST `/api/calendar/refresh` | | `{done, failed, remaining}` |
| GET `/api/brief/model`; POST `/api/brief/summary` | | optional local model state / text |
| GET `/api/brief` | | `{as_of, markets, indexes, macro, movers, setups, watchlist_earnings, positions, events, news, gaps:[reason]}` |

Alerts, backtests, replay, search, backup

| Method, path | Request | Response |
|---|---|---|
| GET/POST `/api/alerts`; PATCH/DELETE `/api/alerts/{id}` | `{kind:price\|setup, symbol, condition:{op:above\|below,price}\|{setup}, repeat?}`; `{status}` | `[{id,…,status,last_triggered?,last_checked_at?}]` / `{id}` |
| GET `/api/alerts/events`; POST `/api/alerts/events/seen` | `unseen?`; `{ids}` | `[{id,alert_id,symbol,at,bar_date,message,value?,seen_at?}]` |
| POST `/api/backtests` | `{symbols(≤50)\|list, setups, from?, to?, stop_atr, target_r, max_hold, capital, risk_pct, fee, slippage_pct}` | `{id, params, equity:[{date,value,buy_hold?}], drawdown:[{date,pct}], trades:[{symbol,setup,entry_date,entry,exit_date,exit,shares,pnl,r,exit_reason}], stats:{return_pct,buy_hold_pct?,max_drawdown_pct,win_rate?,avg_r?,trades}, warnings:[survivorship, currency…]}` |
| GET `/api/backtests`, `/api/backtests/{id}`; DELETE | | list / result; `luck` holds the 30 random orders |
| GET `/api/backtests/{options,job}`, `/api/backtests/{id}/trades.csv` | | form choices, progress (POST returns 202 when slow), trade list |
| POST `/api/replay/session`, `/api/replay/session/{step,order,exit,finish}`; GET `/api/replay/results` | | server-held practice session; later bars are never sent |
| POST `/api/alerts/check` | | checks now. Kind `indicator`: `{metric: rsi\|sma\|volume, op, level\|period\|multiple}` |
| GET `/api/backups`, `/api/backups/{name}`; POST `/api/backups/{name}/restore` | | kept copies; `/api/restore` takes `application/octet-stream` |
| GET `/api/replay/{sym}` | `end=DATE, count` | `{bars[] up to end only, signals:{setup:{matched, rules}}, next?, currency}`; never returns later bars |
| GET `/api/search` | `q` | adds local lists and held tickers first; works without SEC; `sec_error?` |
| GET `/api/backup`; POST `/api/restore` | ; database file | download (SQLite backup API, `auth_sessions` omitted) / `{restored_at}`; 422 |
| GET `/api/export/{executions,plans,journal,watchlists}.csv` | | CSV; prefix cells starting `= + - @` with `'` |

Network mode: `POST /api/auth/login {password}` sets an HttpOnly SameSite=Strict cookie (token hash in
`auth_sessions`, attempts rate limited); `POST /api/auth/logout`; `GET /api/auth/status -> {required, signed_in}`.
Off by default; password from an environment variable; refuses to start on the network without one. Lives in
`security.py`: every `/api` route except health and auth needs a session, and the host check must admit this machine's
LAN names.
Open without a session: `/`, `/static`, `/api/health`, `/api/auth/*`. Everything else is refused by default.

## File ownership (Phase 2)

One owner per file. Add tests in `tests/test_<area>.py`; do not edit existing test files (report to the lead).
Lead only: `main.py, context.py, jobs.py, db.py, web.py, research.py, listings.py, bars.py, money.py, positions.py,
signals.py, technicals.py, indicators.py, symbols.py, routes/{__init__,system,rows}.py, providers/reference.py,
js/core/*`, registry entries. New CSS for a page or panel belongs to its owner.

| Agent | Files | Audit IDs |
|---|---|---|
| Design (Phase 1) | `css/{tokens,base,components}.css`, `index.html`, `js/main.js`, `docs/DESIGN.md`; may restyle page CSS while alone | L1 L3 L4 (bottom nav) L5 (components) L8 L10 |
| Data | `data.py`, `market_clock.py`, `scan.py`, `providers/{base,yahoo_chart,yfinance_provider}.py`, `routes/{data_health,scan}.py`, `pages/sources` | B1 B2 B3 B6 B7 B10 P1 S13 |
| Charts | `routes/{chart,watchlists,compare,levels,ui_state}.py`, `watchlists.py`, `pages/{chart,watchlist,grid,compare}` | S5 S6 L2 L4 (ranges, swipe) |
| Scanner | `screen.py`, `scanner.py`, `routes/{screener,sectors,filters}.py`, `pages/{screener,sectors}` | S7 B8 B9 P3 L9 (inner scroller) |
| Trading | `settings.py`, `plans.py`, `journal.py`, `importers.py`, `splits.py`, `routes/{trades,plans,journal,reviews,settings}.py`, `pages/{plans,journal,settings}`, `panels/trades` | S1 F1 |
| Research | `company.py`, `thesis.py`, `fundamentals.py`, `metrics.py`, `home.py`, `providers/yahoo_fundamentals.py` and new `providers/{sec,news,events}.py`, `routes/{fundamentals,home,news,calendar,brief}.py`, `pages/{home,research,calendar}`, `panels/{fundamentals,news}` | B5 S3 S8 S9 F2 F3 F4 F5 F6 (exchange time) P4 |
| Backtester | `backtest.py`, `replay.py`, `routes/{backtests,replay}.py`, `pages/{backtest,replay}` (draw with `LightweightCharts` and CSS variables) | S4 |
| Usability | `alerts.py`, `backup.py`, `routes/{search,alerts,backup}.py`, `pages/{alerts,backup}`, `js/ext/{palette,shortcuts,notify}.js`, `css/ext/*` | S2 S10 S11 |
| Network | `security.py`, `config.py`, `start.py`, `routes/auth.py`, `pages/login`, `README.md`, `.env.example` | S12 B11 B12 P2 |

L7 (keyboard focus) belongs to the owner of each page. Fixed in this restructure: B4 B13 B14 B15 L6, and the zone part of F6.
