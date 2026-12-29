import threading

from fastapi import APIRouter
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from .. import settings as settings_mod


def router(ctx):
    api = APIRouter()
    lock = threading.Lock()

    @api.get("/api/settings")
    def get_settings():
        return ctx.settings()

    @api.put("/api/settings")
    def put_settings(new: settings_mod.Settings):
        settings_mod.save(ctx.db, new)
        return new

    @api.patch("/api/settings")
    def change_settings(changes: dict):
        """Only the fields sent are changed, so an old Settings tab does not undo another tab's changes."""
        with lock:
            try:
                new = settings_mod.Settings.model_validate(ctx.settings().model_dump() | changes)
            except ValidationError as e:
                raise RequestValidationError(e.errors())
            settings_mod.save(ctx.db, new)
        return new

    return api
