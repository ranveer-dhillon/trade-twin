from fastapi import APIRouter

from .. import company
from ..web import symbol_or_422

SOURCES = [
    ("yahoo_news", "Headlines", "Unofficial Yahoo search. Headlines and links only; TSX companies are searched by name."),
    ("sec_filings", "Filings, multi-year figures, past results dates",
     "Official SEC EDGAR. Free. Companies that file only in Canada are not there."),
]


def router(ctx):
    api = APIRouter()

    @api.get("/api/news/{raw}")
    def news(raw: str):
        return company.news(ctx.data, symbol_or_422(raw))

    @api.get("/api/filings/{raw}")
    def filings(raw: str):
        return company.filings(ctx.data, symbol_or_422(raw))

    return api
