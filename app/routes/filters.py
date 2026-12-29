"""Saved scanner filters."""
import json
import sqlite3

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .screener import ScannerQuery

MAX_FILTERS = 100


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(None, max_length=200)
    query: dict | None = None


def _name(raw):
    name = " ".join((raw or "").split())
    if not 1 <= len(name) <= 60:
        raise HTTPException(422, "Give the filter a name of 1 to 60 characters.")
    return name


def _query(raw):
    try:
        return ScannerQuery.model_validate(raw).model_dump_json(exclude_defaults=True)
    except ValidationError as e:
        first = e.errors()[0]
        raise HTTPException(422, f"Filter not saved. {'.'.join(map(str, first['loc'])) or 'query'}: {first['msg']}")


def router(ctx):
    api = APIRouter()
    now = lambda: ctx.now().isoformat(timespec="seconds")

    @api.get("/api/filters")
    def all_filters():
        with ctx.db.connect() as con:
            return [{"id": r["id"], "name": r["name"], "query": json.loads(r["query"]), "updated_at": r["updated_at"]}
                    for r in con.execute("SELECT * FROM saved_filters ORDER BY name COLLATE NOCASE")]

    @api.post("/api/filters", status_code=201)
    def create(body: Body):
        name, query = _name(body.name), _query(body.query)
        try:
            with ctx.db.connect() as con:
                if con.execute("SELECT COUNT(*) FROM saved_filters").fetchone()[0] >= MAX_FILTERS:
                    raise HTTPException(422, f"There are already {MAX_FILTERS} saved filters. Delete one first.")
                new = con.execute("INSERT INTO saved_filters (name, query, created_at, updated_at) VALUES (?,?,?,?)",
                                  (name, query, now(), now())).lastrowid
        except sqlite3.IntegrityError:
            raise HTTPException(409, f"There is already a filter called {name}.")
        return {"id": new}

    @api.put("/api/filters/{filter_id}", status_code=204)
    def change(filter_id: int, body: Body):
        """Rename, overwrite the saved query, or both."""
        name = None if body.name is None else _name(body.name)
        query = None if body.query is None else _query(body.query)
        try:
            with ctx.db.connect() as con:
                if not con.execute("UPDATE saved_filters SET name=COALESCE(?, name), query=COALESCE(?, query),"
                                   " updated_at=? WHERE id=?", (name, query, now(), filter_id)).rowcount:
                    raise HTTPException(404, "No such saved filter")
        except sqlite3.IntegrityError:
            raise HTTPException(409, f"There is already a filter called {name}.")

    @api.delete("/api/filters/{filter_id}", status_code=204)
    def delete(filter_id: int):
        with ctx.db.connect() as con:
            if not con.execute("DELETE FROM saved_filters WHERE id=?", (filter_id,)).rowcount:
                raise HTTPException(404, "No such saved filter")

    return api
