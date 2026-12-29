"""Named watchlists: reading pasted tickers and CSV text, and adding them. Positions run 0..n-1."""
import csv
import io
import re

from .listings import UNIVERSE
from .providers.base import NotFound, ProviderError, RateLimited
from .symbols import normalize

MAX_BATCH = 500   # tickers in one add
MAX_CHECKS = 20   # unknown tickers checked with the data source in one request
MAX_ITEMS = 1000  # tickers on one list
FIRST = "(SELECT id FROM watchlists ORDER BY position, id LIMIT 1)"
_SYMBOL_HEADERS = {"symbol", "symbols", "ticker", "tickers", "ticker symbol", "stock symbol", "security symbol"}
_EXCHANGE_HEADERS = {"exchange", "market", "listing exchange"}
_PREFIX = re.compile(r"(?i)\b(TSXV|TSX|NASDAQ|NYSE|AMEX):\s+")


class ListMissing(LookupError):
    pass


def split_text(texts):
    """Tickers pasted with commas, semicolons, spaces or new lines between them."""
    return [part for text in texts for part in re.split(r"[\s,;]+", _PREFIX.sub(r"\1:", text)) if part]


def _suffixed(symbol, exchange):
    """A broker file may name the exchange in its own column instead of a suffix."""
    if ":" in symbol or symbol.upper().endswith((".TO", ".V")):
        return symbol
    exchange = exchange.strip().upper()
    if exchange in ("TSXV", "TSX-V", "TSX VENTURE"):
        return symbol + ".V"
    return symbol + ".TO" if exchange in ("TSX", "TSE", "TOR", "XTSE", "TORONTO") else symbol


def read_csv(text):
    """The entries of the symbol column. Raises ValueError when there is no such column."""
    text = text.lstrip("\ufeff")
    head = "\n".join(text.splitlines()[:10])
    delimiter = max(",;\t", key=head.count)
    try:
        rows = [row for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, skipinitialspace=True)
                if any(cell.strip() for cell in row)]
    except csv.Error as e:
        raise ValueError(f"This does not read as a CSV file: {e}")
    # Broker files often start with a few lines about the account before the header row.
    for at, row in enumerate(rows[:10]):
        names = [cell.strip().lower() for cell in row]
        column = next((i for i, n in enumerate(names) if n in _SYMBOL_HEADERS), None)
        if column is None:
            continue
        exchange = next((i for i, n in enumerate(names) if n in _EXCHANGE_HEADERS), None)
        out = []
        for line in rows[at + 1:]:
            value = line[column].strip() if column < len(line) else ""
            if value:
                out.append(_suffixed(value, line[exchange]) if exchange is not None and exchange < len(line) else value)
        return out
    if len(rows) == 1:
        return split_text(rows[0])
    if all(len([c for c in row if c.strip()]) == 1 for row in rows):
        first = [next(c.strip() for c in row if c.strip()) for row in rows]
        return first[1:] if first[0].lower() in ("name", "stock", "code", "security", "instrument") else first
    raise ValueError("No column named Symbol or Ticker. Add that heading to the first row and try again.")


def clean(inputs):
    """([(input, symbol)], [rejected]) with repeats dropped. Raises ValueError over MAX_BATCH."""
    good, bad, seen = [], [], set()
    for raw in inputs:
        try:
            symbol = normalize(raw)
        except ValueError:
            if raw not in seen:
                seen.add(raw)
                bad.append({"input": raw[:40], "reason": "Not a ticker format."})
            continue
        if symbol not in seen:
            seen.add(symbol)
            good.append((raw, symbol))
    if len(good) + len(bad) > MAX_BATCH:
        raise ValueError(f"At most {MAX_BATCH} tickers at a time. This has {len(good) + len(bad)}.")
    return good, bad


def add(ctx, list_id, inputs, check=True):
    """Add to the end of a list. Tickers never seen before are looked up one at a time; those not
    looked up (check is False, or past MAX_CHECKS) come back in `unchecked`."""
    good, rejected = clean(inputs)
    with ctx.db.connect() as con:
        if not con.execute("SELECT 1 FROM watchlists WHERE id=?", (list_id,)).fetchone():
            raise ListMissing
        held = {r[0] for r in con.execute("SELECT symbol FROM watchlist_items WHERE watchlist_id=?", (list_id,))}
        known = set(UNIVERSE) | {r[0] for r in con.execute(
            "SELECT symbol FROM series_meta UNION SELECT symbol FROM watchlist_items")}
    added, existing, unchecked, checks, paused = [], [], [], 0, None
    for raw, symbol in good:
        if symbol in held:
            existing.append(symbol)
            continue
        if symbol not in known:
            if paused:
                rejected.append({"input": raw, "reason": paused})
                continue
            if not check or checks >= MAX_CHECKS:
                unchecked.append(symbol)
                continue
            checks += 1
            try:
                ctx.data.daily(symbol, intraday=False)
            except NotFound:
                rejected.append({"input": raw, "reason": "No data for this ticker. TSX tickers end in .TO."})
                continue
            except ProviderError as e:
                reason = f"Could not check it now: {e}"
                if isinstance(e, RateLimited):
                    paused = reason
                rejected.append({"input": raw, "reason": reason})
                continue
        if len(held) + len(added) >= MAX_ITEMS:
            rejected.append({"input": raw, "reason": f"The list is full ({MAX_ITEMS} tickers)."})
            continue
        added.append(symbol)
    if added:
        with ctx.db.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            if not con.execute("SELECT 1 FROM watchlists WHERE id=?", (list_id,)).fetchone():
                raise ListMissing
            for symbol in added:
                append(con, list_id, symbol, "", ctx.now().isoformat(timespec="seconds"))
    return {"added": added, "existing": existing, "rejected": rejected, "unchecked": unchecked}


def append(con, list_id, symbol, note, added_at):
    con.execute("INSERT OR IGNORE INTO watchlist_items (watchlist_id,symbol,position,note,added_at) VALUES"
                " (?,?,(SELECT COALESCE(MAX(position)+1, 0) FROM watchlist_items WHERE watchlist_id=?),?,?)",
                (list_id, symbol, list_id, note, added_at))


def moved(order, item, position):
    """`order` with `item` placed at index `position`."""
    rest = [x for x in order if x != item]
    rest.insert(max(0, min(position, len(rest))), item)
    return rest


def lists(db):
    with db.connect() as con:
        out = [dict(r) | {"items": []} for r in
               con.execute("SELECT id, name, position FROM watchlists ORDER BY position, id")]
        by_id = {w["id"]: w for w in out}
        for r in con.execute("SELECT watchlist_id, symbol, note, position, added_at FROM watchlist_items"
                             " ORDER BY position, symbol"):
            item = dict(r)
            by_id[item.pop("watchlist_id")]["items"].append(item)
    return out
