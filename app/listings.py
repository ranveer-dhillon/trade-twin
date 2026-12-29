"""The built-in stock lists."""
import csv
from pathlib import Path

LISTS = {"sp500": ("US", "S&P 500"), "tsx": ("TSX", "TSX large caps")}
BENCHMARK = {"XNYS": ("^GSPC", "S&P 500"), "XTSE": ("^GSPTSE", "S&P/TSX Composite")}


def _load_universe():
    out = {}
    for key, (market, _) in LISTS.items():
        with open(Path(__file__).parent / "universe" / f"{key}.csv", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                out[r["symbol"]] = {**r, "list": key, "market": market}
    return out


UNIVERSE = _load_universe()


def market_of(symbol):
    return "TSX" if symbol.endswith((".TO", ".V")) else "US"
