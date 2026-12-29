"""SQLite storage. The schema changes only through the numbered MIGRATIONS below (PRAGMA user_version).
Never edit a released migration; append a new one. Timestamps are UTC ISO 8601 text, dates YYYY-MM-DD."""
import os
import sqlite3
from contextlib import contextmanager

# 1: the tables that existed before versioning. IF NOT EXISTS adopts an existing database as it is.
_V1 = """
CREATE TABLE IF NOT EXISTS bars (
  symbol TEXT NOT NULL, date TEXT NOT NULL,
  open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
  adj_close REAL, volume INTEGER, PRIMARY KEY (symbol, date)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS series_meta (
  symbol TEXT PRIMARY KEY, provider TEXT NOT NULL, fetched_at TEXT NOT NULL,
  name TEXT, currency TEXT, exchange TEXT, kind TEXT, dividends_ttm REAL);
CREATE TABLE IF NOT EXISTS snapshots (
  symbol TEXT PRIMARY KEY, version TEXT NOT NULL, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS watchlist (
  symbol TEXT PRIMARY KEY, added_at TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS kv_cache (
  key TEXT PRIMARY KEY, value TEXT NOT NULL, source TEXT NOT NULL, fetched_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS executions (
  id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, date TEXT NOT NULL,
  side TEXT NOT NULL CHECK (side IN ('entry','exit')),
  price REAL NOT NULL CHECK (price > 0), shares REAL NOT NULL CHECK (shares > 0),
  note TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS executions_symbol ON executions (symbol, date);
CREATE TABLE IF NOT EXISTS source_log (
  source TEXT PRIMARY KEY, last_ok TEXT, last_error_at TEXT, last_error TEXT);
"""

# 2: everything the upgrade features store.
_V2 = """
-- watchlists. position: display order, lowest first.
CREATE TABLE watchlists (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, position INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE watchlist_items (
  watchlist_id INTEGER NOT NULL REFERENCES watchlists(id) ON DELETE CASCADE, symbol TEXT NOT NULL,
  position INTEGER NOT NULL, note TEXT NOT NULL DEFAULT '', added_at TEXT NOT NULL,
  PRIMARY KEY (watchlist_id, symbol));
INSERT INTO watchlists (name, position, created_at) VALUES ('Watchlist', 0, strftime('%Y-%m-%dT%H:%M:%S+00:00','now'));
INSERT INTO watchlist_items (watchlist_id, symbol, position, note, added_at)
  SELECT (SELECT id FROM watchlists), symbol, ROW_NUMBER() OVER (ORDER BY symbol) - 1, note, added_at FROM watchlist;
-- The original rows are kept, unused.
ALTER TABLE watchlist RENAME TO watchlist_v1;

-- Small UI state (open ticker tabs, chart layout, indicator toggles, replay position). value: JSON.
CREATE TABLE ui_state (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
-- price is in the symbol's listing currency.
CREATE TABLE price_levels (
  id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, price REAL NOT NULL CHECK (price > 0),
  kind TEXT NOT NULL DEFAULT 'note' CHECK (kind IN ('support','resistance','note')),
  label TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE INDEX price_levels_symbol ON price_levels (symbol);
-- query: the screener request body as JSON.
CREATE TABLE saved_filters (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, query TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

-- entry, stop, targets and currency: listing currency. targets: JSON array of prices, nearest first.
CREATE TABLE trade_plans (
  id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, setup TEXT NOT NULL DEFAULT '',
  direction TEXT NOT NULL DEFAULT 'long' CHECK (direction = 'long'),
  entry REAL NOT NULL CHECK (entry > 0), stop REAL NOT NULL CHECK (stop > 0),
  targets TEXT NOT NULL DEFAULT '[]', shares REAL CHECK (shares >= 0),
  status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned','open','closed','cancelled')),
  notes TEXT NOT NULL DEFAULT '', currency TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

-- executions. fees: in the trade currency. fx_to_cad: CAD per 1 unit of currency on fx_date (NULL = unknown).
-- import_source: NULL for typed entries. fingerprint: de-duplicates imports.
ALTER TABLE executions ADD COLUMN fees REAL NOT NULL DEFAULT 0 CHECK (fees >= 0);
ALTER TABLE executions ADD COLUMN currency TEXT;
ALTER TABLE executions ADD COLUMN fx_to_cad REAL;
ALTER TABLE executions ADD COLUMN fx_date TEXT;
ALTER TABLE executions ADD COLUMN plan_id INTEGER REFERENCES trade_plans(id) ON DELETE SET NULL;
ALTER TABLE executions ADD COLUMN import_source TEXT;
ALTER TABLE executions ADD COLUMN fingerprint TEXT;
CREATE UNIQUE INDEX executions_fingerprint ON executions (fingerprint) WHERE fingerprint IS NOT NULL;
UPDATE executions SET currency = (SELECT currency FROM series_meta m WHERE m.symbol = executions.symbol);
UPDATE executions SET fx_to_cad = 1, fx_date = date WHERE currency = 'CAD';

-- One per trade; execution_id is the entry that opened it. tags: JSON array of strings.
CREATE TABLE journal_entries (
  id INTEGER PRIMARY KEY, execution_id INTEGER UNIQUE REFERENCES executions(id) ON DELETE SET NULL,
  plan_id INTEGER REFERENCES trade_plans(id) ON DELETE SET NULL, symbol TEXT NOT NULL,
  setup TEXT NOT NULL DEFAULT '', thesis TEXT NOT NULL DEFAULT '', review TEXT NOT NULL DEFAULT '',
  tags TEXT NOT NULL DEFAULT '[]',
  snapshot BLOB CHECK (snapshot IS NULL OR length(snapshot) <= 2097152),
  snapshot_type TEXT CHECK (snapshot_type = 'image/png'),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
-- week_start: the Monday.
CREATE TABLE weekly_reviews (
  week_start TEXT PRIMARY KEY, went_well TEXT NOT NULL DEFAULT '', went_wrong TEXT NOT NULL DEFAULT '',
  next_week TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

-- kind: 'price' or 'setup'. condition: JSON, shape per kind. repeat: 1 = stays active after triggering.
CREATE TABLE alerts (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, symbol TEXT NOT NULL, condition TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','triggered','paused')),
  repeat INTEGER NOT NULL DEFAULT 0 CHECK (repeat IN (0,1)), last_triggered TEXT, created_at TEXT NOT NULL);
-- bar_date: the bar that triggered it; unique so one bar never fires twice. seen_at: NULL until shown.
CREATE TABLE alert_events (
  id INTEGER PRIMARY KEY, alert_id INTEGER NOT NULL REFERENCES alerts(id) ON DELETE CASCADE,
  at TEXT NOT NULL, bar_date TEXT NOT NULL, message TEXT NOT NULL, value REAL, seen_at TEXT,
  UNIQUE (alert_id, bar_date));

-- News headlines and regulatory filings. uid: the source's id or the URL. meta: JSON (form type, items...).
CREATE TABLE news_items (
  id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('news','filing')),
  uid TEXT NOT NULL, title TEXT NOT NULL, publisher TEXT, url TEXT, published_at TEXT,
  source TEXT NOT NULL, fetched_at TEXT NOT NULL, meta TEXT NOT NULL DEFAULT '{}',
  UNIQUE (symbol, kind, uid));
-- kind: earnings, dividend, economic, central_bank... symbol: '' for market-wide events.
-- time_utc: NULL when only the day is known. estimated: 1 = worked out from past pattern, not announced.
CREATE TABLE calendar_events (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, symbol TEXT NOT NULL DEFAULT '', date TEXT NOT NULL,
  time_utc TEXT, title TEXT NOT NULL, url TEXT, estimated INTEGER NOT NULL DEFAULT 0 CHECK (estimated IN (0,1)),
  source TEXT NOT NULL, fetched_at TEXT NOT NULL, UNIQUE (kind, symbol, date, title));
CREATE INDEX calendar_events_date ON calendar_events (date);

-- params, result: JSON.
CREATE TABLE backtest_runs (
  id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, params TEXT NOT NULL, result TEXT NOT NULL);
-- Price downloads per ticker. failure_count: consecutive failures, reset to 0 on success.
CREATE TABLE ticker_health (
  symbol TEXT PRIMARY KEY, last_success_at TEXT, last_error_at TEXT, last_error TEXT,
  failure_count INTEGER NOT NULL DEFAULT 0);
-- Historical exchange rates: cad = CAD per 1 unit of currency on date.
CREATE TABLE fx_rates (
  currency TEXT NOT NULL, date TEXT NOT NULL, cad REAL NOT NULL CHECK (cad > 0), fetched_at TEXT NOT NULL,
  PRIMARY KEY (currency, date));
-- Home network mode logins. token_hash: SHA-256 of the cookie token; the token itself is never stored.
CREATE TABLE auth_sessions (
  token_hash TEXT PRIMARY KEY, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, last_seen_at TEXT,
  client TEXT);
"""


def _v1(con):
    _run(con, _V1)
    # Databases made by Milestone 1 lack this column.
    if "dividends_ttm" not in [r[1] for r in con.execute("PRAGMA table_info(series_meta)")]:
        con.execute("ALTER TABLE series_meta ADD COLUMN dividends_ttm REAL")


MIGRATIONS = [_v1, lambda con: _run(con, _V2)]


def _run(con, script):
    """Run statements one by one: executescript() would commit halfway through a migration."""
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            con.execute(statement)
            statement = ""


def migrate(path):
    con = sqlite3.connect(path, timeout=30, isolation_level=None)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        for number, step in enumerate(MIGRATIONS, start=1):
            con.execute("BEGIN IMMEDIATE")  # a second process waits here, then sees the new version
            try:
                if con.execute("PRAGMA user_version").fetchone()[0] < number:
                    step(con)
                    con.execute(f"PRAGMA user_version = {number}")
                con.execute("COMMIT")
            except BaseException:
                con.execute("ROLLBACK")
                raise
    finally:
        con.close()


class DB:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        migrate(self.path)
        os.chmod(self.path, 0o600)  # other accounts on this computer (no effect on Windows)

    @contextmanager
    def connect(self):
        """One short-lived connection per use: commits on success, always closes."""
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            with con:
                yield con
        finally:
            con.close()

    def log_source(self, source, now, error=None):
        with self.connect() as con:
            con.execute("INSERT OR IGNORE INTO source_log (source) VALUES (?)", (source,))
            if error is None:
                con.execute("UPDATE source_log SET last_ok=? WHERE source=?", (now, source))
            else:
                con.execute("UPDATE source_log SET last_error_at=?, last_error=? WHERE source=?",
                            (now, str(error)[:300], source))
