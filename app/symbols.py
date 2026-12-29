"""One internal symbol format: Yahoo style (AAPL, BRK-B, SHOP.TO, RCI-B.TO, ^GSPC)."""
import re

_VALID = re.compile(r"^(\^[A-Z0-9]{1,10}|[A-Z0-9]{1,8}(-[A-Z0-9]{1,3}){0,2}(\.(TO|V))?)$")
HINT = "Use a ticker such as AAPL, BRK.B, SHOP.TO or ^GSPC"
_TV_INDEX = {"^GSPC": "SP:SPX", "^IXIC": "NASDAQ:IXIC", "^DJI": "DJ:DJI",
             "^GSPTSE": "TSX:TSX", "^VIX": "TVC:VIX", "^RUT": "TVC:RUT"}
_TV_EXCHANGE = {"NMS": "NASDAQ", "NGM": "NASDAQ", "NCM": "NASDAQ",
                "NYQ": "NYSE", "ASE": "AMEX", "PCX": "AMEX", "BTS": "CBOE"}


def normalize(raw: str) -> str:
    s = raw.strip().upper()
    if not re.fullmatch(r"[!-~]+", s):  # one word of plain ASCII
        raise ValueError(HINT)
    for prefix, suffix in (("TSX:", ".TO"), ("TSXV:", ".V"), ("NASDAQ:", ""), ("NYSE:", ""), ("AMEX:", "")):
        if s.startswith(prefix):
            s = s[len(prefix):] + suffix
            break
    m = re.match(r"^(.*?)(\.(?:TO|V))?$", s)
    # "BRK.V"-style US class shares are indistinguishable from TSXV; TSXV wins.
    s = m.group(1).replace(".", "-").replace("/", "-") + (m.group(2) or "")
    if not _VALID.fullmatch(s):
        raise ValueError(HINT)
    return s


def calendar_code(symbol: str) -> str:
    return "XTSE" if symbol.endswith((".TO", ".V")) or symbol == "^GSPTSE" else "XNYS"


def tradingview_url(symbol: str, exchange: str | None = None) -> str | None:
    if symbol.startswith("^"):
        tv = _TV_INDEX.get(symbol)
        if not tv:
            return None
    elif symbol.endswith(".TO"):
        tv = "TSX:" + symbol[:-3].replace("-", ".")
    elif symbol.endswith(".V"):
        tv = "TSXV:" + symbol[:-2].replace("-", ".")
    else:
        prefix = _TV_EXCHANGE.get(exchange or "")
        tv = (prefix + ":" if prefix else "") + symbol.replace("-", ".")
    return "https://www.tradingview.com/chart/?symbol=" + tv.replace(":", "%3A")
