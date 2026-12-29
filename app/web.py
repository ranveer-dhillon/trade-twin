"""Small helpers shared by route modules."""
from fastapi import HTTPException

from .symbols import normalize


def symbol_or_422(raw):
    try:
        return normalize(raw)
    except ValueError as e:
        raise HTTPException(422, str(e))
