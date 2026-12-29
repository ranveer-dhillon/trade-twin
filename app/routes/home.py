from fastapi import APIRouter

from .. import home as home_mod


def router(ctx):
    api = APIRouter()

    @api.get("/api/home")
    def home():
        return home_mod.summary(ctx.research)

    return api
