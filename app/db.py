import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS bars (
  symbol TEXT NOT NULL, date TEXT NOT NULL,
  open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
  adj_close REAL, volume INTEGER, PRIMARY KEY (symbol, date)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS series_meta (
  symbol TEXT PRIMARY KEY, provider TEXT NOT NULL, fetched_at TEXT NOT NULL,
  name TEXT, currency TEXT, exchange TEXT, kind TEXT);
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


class DB:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        with self.connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        """One short-lived connection per use: commits on success, always closes."""
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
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
