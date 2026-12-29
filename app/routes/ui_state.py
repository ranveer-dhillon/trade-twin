"""Small remembered interface state: open tabs, grid layout, indicator toggles."""
import json
import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, JsonValue

MAX_BYTES = 64 * 1024
MAX_KEYS = 100
_KEY = re.compile(r"[a-z0-9_.-]{1,40}")


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: JsonValue


def _key(key):
    if not _KEY.fullmatch(key):
        raise HTTPException(422, "Keys use lower-case letters, digits, dot, dash and underscore.")
    return key


def router(ctx):
    api = APIRouter()

    @api.get("/api/ui/{key}")
    def read(key: str):
        with ctx.db.connect() as con:
            row = con.execute("SELECT value, updated_at FROM ui_state WHERE key=?", (_key(key),)).fetchone()
        return {"key": key, "value": row and json.loads(row["value"]), "updated_at": row and row["updated_at"]}

    @api.put("/api/ui/{key}")
    def write(key: str, body: Body):
        try:
            text = json.dumps(body.value, allow_nan=False)
        except ValueError:
            raise HTTPException(422, "Numbers must be finite.")
        if len(text.encode()) > MAX_BYTES:
            raise HTTPException(422, "That is more than 64 KB.")
        at = ctx.now().isoformat(timespec="seconds")
        with ctx.db.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            if (not con.execute("SELECT 1 FROM ui_state WHERE key=?", (_key(key),)).fetchone()
                    and con.execute("SELECT COUNT(*) FROM ui_state").fetchone()[0] >= MAX_KEYS):
                raise HTTPException(422, "Too many saved settings.")
            con.execute("INSERT OR REPLACE INTO ui_state VALUES (?,?,?)", (key, text, at))
        return {"key": key, "value": body.value, "updated_at": at}

    return api
