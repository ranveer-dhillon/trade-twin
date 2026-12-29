"""Broker CSV exports into executions. Column layouts are built from publicly known header names; none
has been checked against a real export from the broker, so the user previews every row before saving.
The file is untrusted data: it is only ever parsed."""
import base64
import binascii
import csv
import hashlib
import io
import math
import re
from datetime import date

from .symbols import normalize

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000
NOT_CSV = ("That is not a CSV file. If it is a spreadsheet, such as an .xlsx file, export it as CSV "
           "and choose that file.")
# The first bytes of files people pick by mistake: xlsx and zip, old xls, PDF, PNG, JPEG.
_BINARY = (b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"%PDF-", b"\x89PNG", b"\xff\xd8\xff")

# field: header names, after lower-casing and removing everything but letters and digits; first match wins
ALIASES = {
    "date": ["transactiondate", "tradedate", "datetime", "date", "tradedatetime", "filleddate", "activitydate"],
    "symbol": ["symbol", "ticker", "securitysymbol"],
    "side": ["action", "buysell", "activitysubtype", "side", "transactiontype", "activity", "transaction", "type"],
    "quantity": ["quantity", "qty", "shares", "units", "filledquantity"],
    "price": ["price", "tradeprice", "unitprice", "tprice", "fillprice", "executionprice", "averageprice"],
    "fees": ["commission", "ibcommission", "commfee", "commissions", "feescomm", "commissionsfees", "fees", "fee"],
    "currency": ["currency", "currencyprimary", "pricecurrency", "tradecurrency"],
    "exchange": ["exchange", "listingexchange", "market"],
    "category": ["assetclass", "assetcategory", "securitytype", "activitytype", "instrumenttype", "category"],
    "description": ["description", "symboldescription", "securitydescription", "name"],
}
FIELDS = tuple(ALIASES)
REQUIRED = ("date", "symbol", "quantity", "price")
BUY, SELL = {"buy", "bought", "bot", "b", "purchase"}, {"sell", "sold", "sld", "s", "sale"}
_TSX = re.compile(r"TSX|TSE|TOR|TORONTO|VENTURE|XTSE|XTSX|TSXV|CVE")
_VENTURE = re.compile(r"VENTURE|TSXV|XTSX|CVE|^V$")
_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), start=1)}


def decode(text=None, data_base64=None) -> str:
    """The file as text. Bytes are read as UTF-8 (with or without a byte-order mark), UTF-16 or cp1252."""
    if data_base64 is None:
        if text is None:
            raise ValueError("No file was sent")
        if len(text.encode("utf-8", "replace")) > MAX_BYTES:
            raise ValueError("The file is larger than 2 MB")
        if "\0" in text:
            raise ValueError(NOT_CSV)
        return text.lstrip("\ufeff")
    if len(data_base64) > MAX_BYTES * 4 // 3 + 4:
        raise ValueError("The file is larger than 2 MB")
    try:
        raw = base64.b64decode(data_base64, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("The file could not be read") from None
    if len(raw) > MAX_BYTES:
        raise ValueError("The file is larger than 2 MB")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    if raw.startswith(_BINARY) or b"\0" in raw:  # text in these encodings has no NUL bytes
        raise ValueError(NOT_CSV)
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _key(header):
    return re.sub(r"[^a-z0-9]", "", header.lower())


def _rows(text):
    """[(line number, cells)] without blank lines, and the delimiter."""
    lines = [line for line in text.splitlines() if line.strip()][:20]
    delimiter = max(",;\t", key=lambda d: max((line.count(d) for line in lines), default=0))
    reader = csv.reader(io.StringIO(text), delimiter=delimiter, skipinitialspace=True)
    out = []
    try:
        for cells in reader:
            cells = [c.strip() for c in cells]
            if any(cells):
                out.append((reader.line_num, cells))
            if len(out) > MAX_ROWS:
                raise ValueError(f"The file has more than {MAX_ROWS:,} rows. Split it and import each part.")
    except csv.Error:
        raise ValueError("This does not look like a CSV file") from None
    return out, delimiter


def _table(rows):
    """(headers, [(line, cells)], layout). Skips the preamble some brokers put above the header row, and
    takes only the Trades section of an IBKR activity statement."""
    trades = [(n, c) for n, c in rows if len(c) > 2 and c[0] == "Trades" and c[1] in ("Header", "Data")]
    if trades and trades[0][1][1] == "Header":
        headers = trades[0][1][2:]
        body = [(n, c[2:]) for n, c in trades[1:] if c[1] == "Data"]
        return headers, body, "IBKR activity statement"
    known = {name for names in ALIASES.values() for name in names}
    for i, (_, cells) in enumerate(rows[:30]):
        if sum(_key(c) in known for c in cells) >= 3:
            return cells, rows[i + 1:], None
    if not rows:
        raise ValueError("The file is empty")
    return rows[0][1], rows[1:], None


def _layout(headers):
    keys = {_key(h) for h in headers}
    if {"transactiondate", "settlementdate", "grossamount", "netamount", "activitytype"} <= keys:
        return "Questrade"
    if {"transactiondate", "activitytype", "activitysubtype", "unitprice"} <= keys:
        return "Wealthsimple"
    if {"tradeprice", "ibcommission"} <= keys or {"tradeprice", "currencyprimary"} <= keys:
        return "IBKR Flex query"
    if {"tradedate", "settledate", "action", "securitytype"} <= keys:
        return "TD"
    if {"symboldescription", "activity", "value"} <= keys:
        return "RBC Direct Investing"
    if "feescomm" in keys:
        return "Schwab"
    return "Unrecognised layout"


def detect_columns(headers, chosen=None):
    """{field: header}. chosen (the user's mapping) wins; "" means the file has no such column."""
    by_key = {}
    for h in headers:
        by_key.setdefault(_key(h), h)
    found = {}
    for field, names in ALIASES.items():
        header = next((by_key[n] for n in names if n in by_key and by_key[n] not in found.values()), None)
        if header is not None:
            found[field] = header
    for field, header in (chosen or {}).items():
        if field in FIELDS:
            if header in headers:
                found[field] = header
            elif header == "":
                found.pop(field, None)
    return found


def number(text, decimal_comma=False):
    """A number as brokers write it: $1,234.50, (12.00), -5, 1 234,56. None for blank or "--"."""
    s = re.sub(r"(?i)CAD|USD|C\$|US\$|\$|\s|\u00a0|\u202f", "", text or "")
    if s in ("", "-", "--", "N/A"):
        return None
    negative = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    if "," in s and "." not in s and s.count(",") == 1 and (decimal_comma or len(s.split(",")[1]) != 3):
        s = s.replace(",", ".")
    elif "," in s:
        if "." in s and s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    value = float(s)
    if not math.isfinite(value):
        raise ValueError
    return -value if negative else value


def _date_parts(text):
    """('iso', y, m, d), ('slash', a, b, y) for day/month order still to be decided, or None."""
    s = text.strip()
    if m := re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", s):
        return "iso", int(m[1]), int(m[2]), int(m[3])
    if m := re.match(r"^(\d{4})(\d{2})(\d{2})(?!\d)", s):
        return "iso", int(m[1]), int(m[2]), int(m[3])
    if m := re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?!\d)", s):
        year = int(m[3])
        return "slash", int(m[1]), int(m[2]), year + 2000 if year < 100 else year
    if m := re.match(r"^(\d{1,2})[- ]([A-Za-z]{3,9})[-, ]+(\d{4})", s):
        month = _MONTHS.get(m[2][:3].lower())
        return month and ("iso", int(m[3]), month, int(m[1]))
    if m := re.match(r"^([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})", s):
        month = _MONTHS.get(m[1][:3].lower())
        return month and ("iso", int(m[3]), month, int(m[2]))
    return None


def date_order(values, chosen=None):
    """'mdy' or 'dmy' for a file's numeric dates, decided from the whole column; None if it cannot be told."""
    if chosen in ("mdy", "dmy"):
        return chosen
    parts = [p for p in map(_date_parts, values) if p and p[0] == "slash"]
    first_big, second_big = any(p[1] > 12 for p in parts), any(p[2] > 12 for p in parts)
    if first_big != second_big:
        return "dmy" if first_big else "mdy"
    if not first_big and all(p[1] == p[2] for p in parts):
        return "mdy"  # both readings give the same day
    return None


def to_date(text, order):
    p = _date_parts(text or "")
    if not p:
        raise ValueError(f"Date not understood: {text[:30]!r}" if text else "No date")
    if p[0] == "iso":
        y, m, d = p[1:]
    else:
        a, b, y = p[1:]
        if order is None:
            raise ValueError("Choose whether dates are day/month or month/day")
        m, d = (a, b) if order == "mdy" else (b, a)
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        raise ValueError(f"Not a real date: {text[:30]!r}") from None


def to_symbol(raw, currency, exchange, overrides):
    """The app ticker for a broker's symbol. A CAD row, or one listed on a Toronto exchange, is a TSX ticker."""
    chosen = overrides.get(raw)
    if chosen:
        return normalize(chosen)
    s = raw.strip().upper()
    s = re.sub(r"\.(TSX|TO)$|:(TSX|TO|CA)$|-T$", ".TO", s)
    s = re.sub(r"\.(TSXV|VN)$|:TSXV$", ".V", s)
    venue = (exchange or "").upper()
    has_suffix = s.endswith((".TO", ".V"))
    if not has_suffix and (currency == "CAD" or _TSX.search(venue)):
        base = normalize(s)  # class shares: RCI.B is RCI-B before the suffix
        if base.endswith(".V"):  # "XYZ.V" already reads as a venture listing
            return base
        return base + (".V" if _VENTURE.search(venue) else ".TO")
    return normalize(s)


def _skip_reason(action, category, symbol, description):
    words = f"{action} {category}".lower()
    text = (description or "").lower()
    if re.search(r"\b(opt|option|options)\b", words) or re.match(r"^(call|put)\b", text) \
            or re.search(r"\d{6}[CP]\d{5,}|\s\d[\d.]*\s?[CP]$", symbol.upper()):
        return "Options are not supported"
    if re.search(r"forex|\bfx\b|cash conversion|currency exchange|\bfxt\b", words) or re.match(r"^[A-Z]{3}\.[A-Z]{3}$", symbol.upper()):
        return "Currency conversion, not a share trade"
    if re.search(r"short|cover|\bbto\b|\bstc\b|\bsto\b|\bbtc\b", words):
        return "Short sales and option actions are not supported"
    if re.search(r"reinvest|\brei\b|drip", words):
        return "Dividend reinvestment: add it by hand if you want those shares tracked"
    return None


def parse(text, mapping=None):
    """Read a file into candidate executions. Returns {layout, headers, columns, needs, rows}, each row
    {line, status: "new"|"rejected"|"skipped", reason?, execution?}. needs lists questions for the user."""
    mapping = mapping or {}
    rows, delimiter = _rows(text)
    headers, body, layout = _table(rows)
    columns = detect_columns(headers, mapping.get("columns"))
    out = {"layout": layout or _layout(headers), "headers": headers, "columns": columns, "needs": [], "rows": []}
    missing = [f for f in REQUIRED if f not in columns]
    if missing:
        out["needs"] = ["columns"]
        out["missing_columns"] = missing
        return out
    index = {field: headers.index(header) for field, header in columns.items()}

    def cell(cells, field):
        i = index.get(field)
        return cells[i] if i is not None and i < len(cells) else ""

    order = date_order([cell(c, "date") for _, c in body], mapping.get("date_format"))
    if order is None and any((_date_parts(cell(c, "date")) or ("",))[0] == "slash" for _, c in body):
        out["needs"].append("date_format")
    overrides = mapping.get("symbols") or {}
    default = mapping.get("default_currency")
    for line, cells in body:
        row = {"line": line, "status": "rejected", "reason": None, "execution": None,
               "raw": " | ".join(c for c in cells if c)[:160]}
        out["rows"].append(row)
        action = cell(cells, "side").strip()
        raw_symbol = cell(cells, "symbol")
        word = action.lower().split()[0] if action else ""
        skip = _skip_reason(action, cell(cells, "category"), raw_symbol, cell(cells, "description"))
        if not skip and "side" in columns and word not in BUY | SELL:
            label = action or cell(cells, "category") or "no action"
            skip = f"Not a buy or a sell ({label[:40]})"
        if skip:
            row["status"], row["reason"] = "skipped", skip
            continue
        try:
            quantity = number(cell(cells, "quantity"), delimiter == ";")
            price = number(cell(cells, "price"), delimiter == ";")
            fees = abs(number(cell(cells, "fees"), delimiter == ";") or 0.0)
        except ValueError:
            row["reason"] = "A number could not be read"
            continue
        if not raw_symbol:
            row["status"], row["reason"] = "skipped", "No ticker on this row"
            continue
        if not quantity or price is None or price <= 0:
            row["reason"] = "Quantity or price is missing or zero"
            continue
        if "side" in columns:
            side = "entry" if word in BUY else "exit"
            if side == "entry" and quantity < 0:
                row["reason"] = "Negative quantity on a buy, possibly a cancelled trade"
                continue
        else:
            side = "entry" if quantity > 0 else "exit"
        currency = cell(cells, "currency").upper() or None
        if currency and currency not in ("CAD", "USD"):
            row["status"], row["reason"] = "skipped", f"Only CAD and USD are supported, not {currency[:10]}"
            continue
        currency = currency or default
        suffixed = re.search(r"\.(TO|V|TSX|TSXV)$", raw_symbol.upper())
        if not currency and not suffixed and not _TSX.search(cell(cells, "exchange").upper()) \
                and raw_symbol not in overrides:
            if "default_currency" not in out["needs"]:
                out["needs"].append("default_currency")
            row["reason"] = "Choose the currency of rows that do not say"
            continue
        try:
            day = to_date(cell(cells, "date"), order)
        except ValueError as e:
            row["reason"] = str(e)
            continue
        try:
            symbol = to_symbol(raw_symbol, currency, cell(cells, "exchange"), overrides)
        except ValueError:
            row["reason"] = f"Not a ticker: {raw_symbol[:20]!r}"
            continue
        row["status"] = "new"
        row["execution"] = {"symbol": symbol, "raw_symbol": raw_symbol[:30], "date": day, "side": side,
                            "price": round(price, 6), "shares": round(abs(quantity), 6), "fees": round(fees, 4),
                            "currency": currency}
    return out


def key_of(e):
    return f"{e['symbol']}|{e['date']}|{e['side']}|{e['price']:.6f}|{e['shares']:.6f}"


def fingerprint(key, occurrence):
    """Identifies the nth identical fill, so two real fills in one file are both kept and a second import of
    the same file adds nothing."""
    return hashlib.sha256(f"{key}|{occurrence}".encode()).hexdigest()
