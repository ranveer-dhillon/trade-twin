"""Sign-in for home network mode. The rules and the session store are in security.py."""
import math
import time

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request, Response

from ..security import COOKIE, SESSION_DAYS


def router(ctx):
    api = APIRouter()

    @api.get("/api/auth/status")
    def status(request: Request):
        auth = request.app.state.auth
        return {"required": auth is not None,
                "signed_in": auth is None or auth.signed_in(request.cookies.get(COOKIE))}

    @api.post("/api/auth/login")
    def login(request: Request, response: Response, body: Any = Body(None)):
        # Checked by hand: the standard validation error repeats the input, which here is the password.
        auth = request.app.state.auth
        if auth is None:
            raise HTTPException(404, "Sign-in is off: Swingdesk only answers on this computer.")
        password = body.get("password") if isinstance(body, dict) else None
        if not isinstance(password, str) or not 0 < len(password) <= 200:
            raise HTTPException(422, "Enter the password.")
        client = request.client.host
        wait = auth.throttle.attempt(client, time.monotonic())
        if wait:
            minutes = math.ceil(wait / 60)
            raise HTTPException(429, f"Too many wrong passwords. Try again in {minutes} minute{'s' * (minutes > 1)}.",
                                {"Retry-After": str(math.ceil(wait))})
        if not auth.verify(password):
            raise HTTPException(401, "Wrong password.")
        auth.throttle.success(client)
        # No Secure flag: home network mode is plain http.
        response.set_cookie(COOKIE, auth.create(), max_age=SESSION_DAYS * 86400, httponly=True, samesite="strict")
        return {"signed_in": True}

    @api.post("/api/auth/logout", status_code=204)
    def logout(request: Request, response: Response):
        if request.app.state.auth is not None:
            request.app.state.auth.end(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, httponly=True, samesite="strict")

    return api
