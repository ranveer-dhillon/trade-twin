"""Headlines from Yahoo's search endpoint. Everything it returns is untrusted text."""
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from .base import ProviderError, RateLimited, Transient
from .sec import plain_name

URL = "https://query1.finance.yahoo.com/v1/finance/search"
US_EXCHANGES = ("NMS", "NGM", "NCM", "NYQ", "ASE", "PCX", "BTS")


def search(query, client=None):
    try:
        r = (client or httpx).get(URL, params={"q": query, "newsCount": 30, "quotesCount": 8},
                                  headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        if r.status_code == 429:
            raise RateLimited("Yahoo rate limit")
        if r.status_code >= 500:
            raise Transient(f"Yahoo answered {r.status_code}")
        r.raise_for_status()
        return r.json()
    except ProviderError:
        raise
    except Exception as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from e


def text(value, limit=300):
    """One line of plain text, or None."""
    if not isinstance(value, str):
        return None
    value = " ".join(re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", " ", value).split())
    return value[:limit] or None


def web_link(url):
    """The link when it is an ordinary web address, else None."""
    if not isinstance(url, str) or len(url) > 2000 or re.search(r"[\s\x00-\x1f\"<>\\]", url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return url if parts.scheme in ("http", "https") and parts.netloc else None


def us_listings(payload, symbol, name):
    """US tickers of the same company, found by identical company name among the search's quotes."""
    ours = plain_name(name)
    return {q["symbol"] for q in payload.get("quotes") or []
            if isinstance(q.get("symbol"), str) and "." not in q["symbol"] and q.get("exchange") in US_EXCHANGES
            and ours and plain_name(q.get("longname") or q.get("shortname")) == ours and q["symbol"] != symbol}


def parse_news(payload, accept, limit=20):
    """Items whose related tickers include one of `accept`, newest first, without repeats."""
    out, seen = [], set()
    for n in payload.get("news") or []:
        if not isinstance(n, dict):
            continue
        related = {t for t in n.get("relatedTickers") or [] if isinstance(t, str)}
        title, url, at = text(n.get("title")), web_link(n.get("link")), n.get("providerPublishTime")
        if not (title and url and related & accept):
            continue
        key = re.sub(r"[^a-z0-9]", "", title.lower())
        if key in seen or url in seen:
            continue
        seen |= {key, url}
        try:
            published = datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds")
        except (TypeError, ValueError, OverflowError, OSError):
            published = None
        out.append({"title": title, "publisher": text(n.get("publisher"), 80), "url": url, "published_at": published})
    return sorted(out, key=lambda i: i["published_at"] or "", reverse=True)[:limit]
