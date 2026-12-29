from fastapi import APIRouter

from .. import settings as settings_mod


def router(ctx):
    api = APIRouter()

    @api.get("/api/settings")
    def get_settings():
        return ctx.settings()

    @api.put("/api/settings")
    def put_settings(new: settings_mod.Settings):
        settings_mod.save(ctx.db, new)
        return new

    return api
