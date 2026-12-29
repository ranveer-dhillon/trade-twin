"""Official, free, key-less reference sources."""
import os

import httpx

from .base import ProviderError


def _get(url, headers=None):
    try:
        r = httpx.get(url, timeout=20, headers=headers)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from e


def boc_rates():
    """Bank of Canada daily averages (once per business day, ~16:30 ET): {currency: {cad, date}}."""
    data = _get("https://www.bankofcanada.ca/valet/observations/group/FX_RATES_DAILY/json?recent=1")
    try:
        # Discontinued currencies come back in the same list under old dates; keep each one's own date.
        rates = {key[2:5]: {"cad": float(cell["v"]), "date": obs["d"]}
                 for obs in data["observations"] for key, cell in obs.items()
                 if key.startswith("FX") and key.endswith("CAD")}
        rates["USD"]
    except (KeyError, TypeError, ValueError) as e:
        raise ProviderError("Unexpected Bank of Canada response") from e
    return rates


def sec_tickers():
    """SEC's ticker directory: US-registered companies only, so no TSX-only names."""
    ua = os.environ.get("SEC_USER_AGENT")
    try:
        data = _get("https://www.sec.gov/files/company_tickers.json",
                    {"User-Agent": ua or "swingdesk personal research tool"})
    except ProviderError as e:
        if ua or "403" not in str(e):
            raise
        raise ProviderError("SEC refused an unidentified client. Set SEC_USER_AGENT in .env (see README)") from e
    try:
        return [[r["ticker"], r["title"]] for r in data.values()]
    except (KeyError, AttributeError) as e:
        raise ProviderError("Unexpected SEC response") from e
