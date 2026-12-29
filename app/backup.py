"""Database copies, restore and CSV export.

A restore never swaps files under the running app. The uploaded file is checked, its rows are copied into a
freshly built database (so only Swingdesk's own schema and constraints survive), and that is written over the
live database with SQLite's backup API, which is one transaction: it happens completely or not at all."""
import csv
import io
import json
import os
import re
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

from . import alerts, db as db_mod, journal
from .settings import Settings

# Downloaded again when needed. kv_cache rows from the backtester are the user's own tally, not a cache.
CACHE_TABLES = ("bars", "series_meta", "snapshots", "news_items", "calendar_events", "source_log",
                "ticker_health", "fx_rates", "kv_cache")
OWN_KV = "source = 'backtest'"
JSON_COLUMNS = (("trade_plans", "targets", "array"), ("journal_entries", "tags", "array"),
                ("alerts", "condition", "object"), ("ui_state", "value", None), ("saved_filters", "query", "object"),
                ("backtest_runs", "params", "object"), ("backtest_runs", "result", "object"),
                ("settings", "value", None))
JSON_ITEMS = (("trade_plans", "targets", "'integer','real'"), ("journal_entries", "tags", "'text'"))
KEEP_AUTO, KEEP_SAFETY = 7, 3
NAME = re.compile(r"(auto-\d{4}-\d{2}-\d{2}|before-restore-\d{8}-\d{6})\.db")
MAX_UPLOAD = 1024 * 1024 * 1024


class Refused(ValueError):
    """The file cannot be restored; the message says why. Nothing was changed."""


def folder(db_path):
    path = Path(db_path).parent / "backups"
    path.mkdir(exist_ok=True)
    return path


def temp_path(directory):
    handle, path = tempfile.mkstemp(prefix="tmp-", suffix=".db", dir=directory)
    os.close(handle)
    return Path(path)


def remove(*paths):
    for path in paths:
        for extra in ("", "-wal", "-shm", "-journal"):
            Path(str(path) + extra).unlink(missing_ok=True)


def export(db_path, dest, prices=True):
    """A consistent copy of the live database in one file, without sign-in sessions."""
    with closing(sqlite3.connect(db_path, timeout=30)) as src, closing(sqlite3.connect(dest)) as dst:
        src.backup(dst)
        with dst:
            dst.execute("DELETE FROM auth_sessions")
            if not prices:
                for table in CACHE_TABLES:
                    dst.execute(f"DELETE FROM {table}" + (f" WHERE NOT {OWN_KV}" if table == "kv_cache" else ""))
        dst.execute("PRAGMA journal_mode=DELETE")
        dst.execute("VACUUM")  # deleted rows must not linger in the file


# -- automatic copies --------------------------------------------------------------
def files(db_path):
    """Kept copies, newest first."""
    found = [p for p in folder(db_path).glob("*.db") if NAME.fullmatch(p.name)]
    return sorted(found, key=lambda p: (p.stat().st_mtime, p.name), reverse=True)


def _prune(directory, prefix, keep):
    old = sorted((p for p in directory.glob(f"{prefix}-*.db") if NAME.fullmatch(p.name)), key=lambda p: p.name)
    for path in old[:-keep]:
        path.unlink(missing_ok=True)


def daily(db_path, day):
    """One copy of the user's data (no downloaded prices) per day; the last seven are kept."""
    directory = folder(db_path)
    for left in directory.glob("tmp-*"):  # from a run that was killed part way
        if time.time() - left.stat().st_mtime > 86400:
            left.unlink(missing_ok=True)
    target = directory / f"auto-{day}.db"
    if target.exists():
        return None
    temp = temp_path(directory)
    try:
        export(db_path, temp, prices=False)
        os.replace(temp, target)
    finally:
        remove(temp)
    _prune(directory, "auto", KEEP_AUTO)
    return target


# -- restore -----------------------------------------------------------------------
def _schema(con):
    """{table: [columns]}"""
    names = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return {n: [r[1] for r in con.execute(f'PRAGMA table_info("{n}")')] for n in names}


def _expected(version):
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as con:
        for step in db_mod.MIGRATIONS[:version]:
            step(con)
        return _schema(con)


def _check_complete(path):
    """Refuse a file cut short. SQLite reads the missing end as zeros, which its integrity check can miss."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(100)
    if head[:16] != b"SQLite format 3\x00":
        return  # _check explains this one
    page = int.from_bytes(head[16:18], "big")
    page = 65536 if page == 1 else page
    pages = int.from_bytes(head[28:32], "big")
    if len(head) < 100 or not page or size % page or size < page * pages:
        raise Refused("The file is incomplete, as if a download or copy stopped early. Use another copy.")


def _check(path):
    """Refuse anything that is not an intact Swingdesk database of this version or older."""
    with open(path, "rb") as f:
        if f.read(16) != b"SQLite format 3\x00":
            raise Refused("That is not a database file. Choose a Swingdesk backup (.db).")
    try:
        with closing(sqlite3.connect(path)) as con:
            con.execute("PRAGMA trusted_schema=OFF")
            if [r[0] for r in con.execute("PRAGMA integrity_check")] != ["ok"]:
                raise Refused("The file is damaged: SQLite's integrity check failed.")
            version = con.execute("PRAGMA user_version").fetchone()[0]
            if version > len(db_mod.MIGRATIONS):
                raise Refused("The backup was made by a newer version of Swingdesk. Update Swingdesk, then restore.")
            if con.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view')"
                           " OR sql LIKE 'CREATE VIRTUAL%'").fetchone():
                raise Refused("The file contains database objects Swingdesk never creates, so it is not a backup.")
            have = _schema(con)
            # version 0: a database from before versions were recorded
            want = _expected(version) if version else {
                k: v for k, v in _expected(1).items() if k in ("bars", "series_meta", "watchlist", "executions")}
            if any(t not in have or set(cols) - set(have[t]) - {"dividends_ttm"} for t, cols in want.items()):
                raise Refused("That database is not a Swingdesk backup: tables or columns are missing.")
    except sqlite3.DatabaseError:
        raise Refused("The file is damaged and cannot be read.") from None


def _check_values(con):
    """Column types, sizes, dates and JSON shapes: SQLite stores anything anywhere, and a bad value would
    break pages after the restore."""
    def refuse(table, column):
        raise Refused(f"The backup has unreadable saved data ({table}, {column}), so it was not restored.")

    for table in _schema(con):
        if table == "auth_sessions":  # copied from the running app, not from the file
            continue
        for _, column, kind, required, *_ in con.execute(f"PRAGMA main.table_info({table})").fetchall():
            if kind in ("REAL", "INTEGER"):
                bad = f"typeof({column}) NOT IN ('integer','real') OR abs({column}) > 1e15"
            elif kind == "BLOB":
                bad = f"typeof({column}) <> 'blob'"
            else:
                bad = f"typeof({column}) <> 'text'"
                if column == "date" or column.endswith("_date"):
                    bad += f" OR ({column} <> '' AND date({column}) IS NOT {column})"
                elif column.endswith("_at"):
                    bad += f" OR ({column} <> '' AND datetime({column}) IS NULL)"
            if con.execute(f"SELECT 1 FROM main.{table} WHERE {column} IS NOT NULL AND ({bad}) LIMIT 1").fetchone():
                refuse(table, column)
    for table, column, shape in JSON_COLUMNS:
        wrong = f" OR json_type({column}) <> '{shape}'" if shape else ""
        if con.execute(f"SELECT 1 FROM main.{table} WHERE NOT json_valid({column}){wrong} LIMIT 1").fetchone():
            refuse(table, column)
    for table, column, kinds in JSON_ITEMS:
        if con.execute(f"SELECT 1 FROM main.{table} t, json_each(t.{column}) j WHERE j.type NOT IN ({kinds}) LIMIT 1").fetchone():
            refuse(table, column)


def _check_readable(staged):
    """The app's own readers must get through everything before it replaces the live data."""
    with closing(sqlite3.connect(staged)) as con:
        con.row_factory = sqlite3.Row
        try:
            for what in ("executions", "plans", "journal", "watchlists"):
                to_csv(*csv_export(con, what))
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError):
            raise Refused(f"The backup's {what} cannot be read, so it was not restored.") from None


def _build(upload, live, staged):
    """Fill the fresh database `staged` from `upload`. Returns True if the current prices were kept."""
    db_mod.migrate(str(staged))
    with closing(sqlite3.connect(staged, isolation_level=None)) as con:
        tables = _schema(con)
        con.execute("PRAGMA foreign_keys=OFF")
        con.execute("PRAGMA trusted_schema=OFF")
        con.execute("ATTACH ? AS up", (str(upload),))
        con.execute("ATTACH ? AS live", (str(live),))
        con.execute("BEGIN")

        def copy(source, table, where="", verb="INSERT"):
            cols = ",".join(tables[table])
            con.execute(f"{verb} INTO main.{table} ({cols}) SELECT {cols} FROM {source}.{table} {where}")

        for table in tables:
            con.execute(f"DELETE FROM main.{table}")
            if table != "auth_sessions":
                copy("up", table)
        copy("live", "auth_sessions")  # restoring must not sign anyone in or out
        keep_prices = not con.execute("SELECT 1 FROM main.bars LIMIT 1").fetchone()
        if keep_prices:  # a data-only backup: what has been downloaded stays
            for table in CACHE_TABLES:
                if table == "kv_cache":
                    copy("live", table, f"WHERE NOT {OWN_KV}", "INSERT OR IGNORE")
                else:
                    con.execute(f"DELETE FROM main.{table}")
                    copy("live", table)
        if con.execute("PRAGMA main.foreign_key_check").fetchone():
            raise Refused("The backup has records that point to missing ones, so it was not restored.")
        _check_values(con)
        try:
            for kind, rule in con.execute("SELECT kind, json_extract(condition, '$.rule') FROM main.alerts"):
                alerts.rule(kind, json.loads(rule or "null"))
        except (ValueError, TypeError, KeyError):
            raise Refused("The backup has an alert this version cannot read, so it was not restored.") from None
        row = con.execute("SELECT value FROM main.settings WHERE key='settings'").fetchone()
        if row:
            try:
                Settings(**json.loads(row[0]))
            except (ValueError, TypeError):
                raise Refused("The backup has settings this version cannot read, so it was not restored.") from None
        con.execute("COMMIT")
    return keep_prices


def _swap(staged, live):
    with closing(sqlite3.connect(staged)) as src, closing(sqlite3.connect(live, timeout=30)) as dst:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=WAL")


def restore(db_path, upload, stamp):
    """Replace the live data with the file at `upload` (a private temporary copy, which may be rewritten).
    Raises Refused, leaving the present data untouched. stamp: 'YYYYMMDD-HHMMSS' for the safety copy."""
    directory = folder(db_path)
    staged = temp_path(directory)
    remove(staged)
    try:
        _check_complete(upload)
        _check(upload)
        try:
            db_mod.migrate(str(upload))  # an older backup gains the newer tables
            _check(upload)
            kept = _build(upload, db_path, staged)
            _check_readable(staged)
        except sqlite3.Error:
            raise Refused("The backup holds values Swingdesk cannot accept, so it was not restored.") from None
        safety = directory / f"before-restore-{stamp}.db"
        try:
            export(db_path, safety)
            os.chmod(safety, 0o600)
        except (sqlite3.Error, OSError) as e:
            remove(safety)
            raise Refused(f"Could not save a copy of the current data first, so nothing was restored: {e}") from None
        _prune(directory, "before-restore", KEEP_SAFETY)
        try:
            _swap(staged, db_path)
        except (sqlite3.Error, OSError) as e:
            raise Refused(f"The restore could not be written, and the current data is unchanged: {e}") from None
    finally:
        remove(staged)
    return {"kept_prices": kept, "safety_copy": safety.name}


# -- CSV -----------------------------------------------------------------------------
def cell(value):
    """A spreadsheet runs text starting with these as a formula."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return "" if value is None else value


def rounded(value, digits):
    """Without the float noise (280.72900000000027). Recorded prices and quantities keep six decimals, as
    imported; money is given two, R three."""
    return round(value, digits) if isinstance(value, float) else value


def to_csv(header, rows):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows([cell(v) for v in row] for row in rows)
    return "\ufeff" + out.getvalue()  # the mark makes Excel read UTF-8


def csv_export(con, what):
    """(header, rows) for executions, plans, journal or watchlists."""
    if what == "executions":
        rows = con.execute("SELECT * FROM executions ORDER BY date, id")
        return (("Date", "Symbol", "Action", "Quantity", "Price", "Commission", "Currency", "FX to CAD",
                 "FX date", "Note", "Plan id"),
                [(r["date"], r["symbol"], "Buy" if r["side"] == "entry" else "Sell", rounded(r["shares"], 6),
                  rounded(r["price"], 6), rounded(r["fees"], 4), r["currency"], rounded(r["fx_to_cad"], 6),
                  r["fx_date"], r["note"], r["plan_id"]) for r in rows])
    if what == "plans":
        rows = journal.plan_rows(con).values()
        return (("Id", "Symbol", "Setup", "Status", "Entry", "Stop", "Targets", "Shares", "Currency", "Notes",
                 "Created", "Updated"),
                [(p["id"], p["symbol"], p["setup"], p["status"], rounded(p["entry"], 4), rounded(p["stop"], 4),
                  " ".join(f"{rounded(t, 4):.12g}" for t in p["targets"]), rounded(p["shares"], 6), p["currency"],
                  p["notes"],
                  p["created_at"], p["updated_at"]) for p in rows])
    if what == "watchlists":
        rows = con.execute("SELECT w.name, i.symbol, i.note, i.added_at FROM watchlists w"
                           " JOIN watchlist_items i ON i.watchlist_id = w.id ORDER BY w.position, w.id, i.position")
        return ("List", "Symbol", "Note", "Added"), [tuple(r) for r in rows]
    built, _, plans = journal.load(con)
    trades, loose = journal.attach(built["trades"], journal.entries(con), plans)
    header = ("Symbol", "Opened", "Closed", "Currency", "Shares bought", "Shares sold", "P/L", "P/L CAD", "R",
              "Setup", "Tags", "Thesis", "Review")

    def notes(e):
        return (", ".join(e["tags"]), e["thesis"], e["review"])

    rows = [(t["symbol"], t["opened"], t["closed"], t["currency"], rounded(t["shares_bought"], 6),
             rounded(t["shares_sold"], 6), rounded(t.get("realized_pnl"), 2), rounded(t.get("realized_pnl_cad"), 2),
             rounded(t.get("r_multiple"), 3), t["setup"],
             *(notes(t["entry"]) if t["entry"] else ("", "", ""))) for t in trades]
    # Notes whose trade was deleted are still the user's writing.
    rows += [(e["symbol"], "", "", "", "", "", "", "", "", e["setup"], *notes(e)) for e in loose]
    return header, rows
