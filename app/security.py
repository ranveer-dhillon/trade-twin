"""Request guards, response headers and home network sign-in.

Default: only this computer is answered and there is no password. Home network mode (config.network_password):
private network addresses only, and everything except the page's own files, the health check and sign-in needs a
session. That includes the computer itself, so a local proxy cannot make a stranger look local.
"""
import hashlib
import hmac
import ipaddress
import secrets
import socket
import threading
from datetime import timedelta
from urllib.parse import urlsplit

from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware
from starlette.requests import Request

from . import config

COOKIE = "swingdesk_session"
SESSION_DAYS, IDLE_DAYS = 30, 7
PUBLIC = {"/", "/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/logout"}
MAX_LOGIN_BYTES = 2048
LOCAL_NAMES = {"127.0.0.1", "localhost"}
HOME_NETWORKS = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "::1/128", "fc00::/7", "fe80::/10")]
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:;"
                               " frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def address(host):
    """The IP address in `host`, or None if it is a name."""
    try:
        ip = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return None
    return getattr(ip, "ipv4_mapped", None) or ip


def machine_names():
    name = socket.gethostname().lower().rstrip(".")
    short = name.split(".")[0]
    return {name, short, short + ".local"}


def host_name(header):
    """The Host header without its port."""
    host = header.lower()
    host = host[1:].split("]")[0] if host.startswith("[") else host.split(":")[0]
    return host.rstrip(".")


class Throttle:
    """Failed sign-ins in a sliding window: per client, and in total for other devices. The computer itself is
    left out of the total, so guessing from the network can never lock it out."""
    WINDOW, PER_CLIENT, TOTAL = 15 * 60, 5, 20

    def __init__(self):
        self.failures = []  # (seconds, client)
        self.lock = threading.Lock()

    def attempt(self, client, now):
        """Seconds to wait, or 0 and the attempt is counted until success() clears it."""
        def local(text):
            ip = address(text)
            return bool(ip and ip.is_loopback)

        with self.lock:
            self.failures = [f for f in self.failures if f[0] > now - self.WINDOW]
            own = [t for t, c in self.failures if c == client]
            others = [] if local(client) else [t for t, c in self.failures if not local(c)]
            waits = [times[-limit] + self.WINDOW - now
                     for times, limit in ((own, self.PER_CLIENT), (others, self.TOTAL)) if len(times) >= limit]
            if waits:
                return max(waits)
            self.failures.append((now, client))
            return 0

    def success(self, client):
        with self.lock:
            self.failures = [f for f in self.failures if f[1] != client]


class Auth:
    """Sessions for one password. Only hashes are stored; the password stays in memory."""

    def __init__(self, db, password, now):
        self.db, self.now, self.throttle = db, now, Throttle()
        self.key = self._derive(password)
        # Marks which password a session belongs to, so changing it signs everyone out.
        self.tag = hmac.new(self.key, b"session", "sha256").hexdigest()[:16]
        with db.connect() as con:
            con.execute("DELETE FROM auth_sessions WHERE client IS NOT ?", (self.tag,))

    @staticmethod
    def _derive(password):
        return hashlib.scrypt(password.encode("utf-8", "surrogatepass"), salt=b"swingdesk-home-network",
                              n=2 ** 14, r=8, p=1, dklen=32)

    @staticmethod
    def _hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def verify(self, password):
        return hmac.compare_digest(self._derive(password), self.key)

    def create(self):
        token, now = secrets.token_urlsafe(32), self.now()
        with self.db.connect() as con:
            con.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (now.isoformat(),))
            con.execute("INSERT INTO auth_sessions (token_hash, created_at, expires_at, last_seen_at, client)"
                        " VALUES (?,?,?,?,?)",
                        (self._hash(token), now.isoformat(), (now + timedelta(days=SESSION_DAYS)).isoformat(),
                         now.isoformat(), self.tag))
        return token

    def signed_in(self, token):
        if not token:
            return False
        now, key = self.now(), self._hash(token)
        with self.db.connect() as con:
            row = con.execute("SELECT last_seen_at FROM auth_sessions WHERE token_hash=? AND client=?"
                              " AND expires_at > ? AND last_seen_at > ?",
                              (key, self.tag, now.isoformat(), (now - timedelta(days=IDLE_DAYS)).isoformat())).fetchone()
            if row and row["last_seen_at"] <= (now - timedelta(minutes=5)).isoformat():
                con.execute("UPDATE auth_sessions SET last_seen_at=? WHERE token_hash=?", (now.isoformat(), key))
        return bool(row)

    def end(self, token):
        with self.db.connect() as con:
            con.execute("DELETE FROM auth_sessions WHERE token_hash=?", (self._hash(token or ""),))


def refusal(request, auth):
    """(status, message) if the request must not be served, else None."""
    ip = address(request.client.host if request.client else "")
    if auth is None:
        if ip and not ip.is_loopback:
            return 403, "Swingdesk only answers on the computer it runs on."
    elif not (ip and any(ip in net for net in HOME_NETWORKS)):
        return 403, "Swingdesk only answers devices on the home network."

    # Only names that are really this computer, which blocks DNS rebinding.
    host = request.headers.get("host", "")
    name = host_name(host)
    allowed = name in LOCAL_NAMES
    if auth is not None and not allowed:
        # An IP address is accepted if it is the one this connection arrived on, so it may change at any time.
        arrived, asked = (request.scope.get("server") or ("",))[0], address(name)
        allowed = name in machine_names() or bool(asked and asked == address(arrived or ""))
    if not allowed:
        return 400, "Invalid host header"

    # Other websites open in the same browser must not be able to start work here or change local data.
    if request.scope["path"].startswith("/api/") and request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        return 403, "Cross-origin request refused"
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc.lower() != host.lower():
        return 403, "Cross-origin request refused"

    if auth is None:
        return None
    path = request.scope["path"]
    if path == "/api/auth/login" and request.method == "POST":
        length = request.headers.get("content-length", "")
        if not (length.isascii() and length.isdigit() and int(length) <= MAX_LOGIN_BYTES):
            return 413, "That sign-in request is too large."
    # Deny by default: a route added later is protected without anyone listing it.
    if path in PUBLIC or path.startswith("/static/"):
        return None
    if not auth.signed_in(request.cookies.get(COOKIE)):
        return 401, "Sign in to use Swingdesk."
    return None


class Guard:
    def __init__(self, app, auth):
        self.app, self.auth = app, auth

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket" and self.auth is not None:  # there are none; refuse rather than leave open
            return await send({"type": "websocket.close", "code": 1008})
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def reply(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(HEADERS)
                if not scope["path"].startswith("/static/vendor"):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        refused = await run_in_threadpool(refusal, Request(scope), self.auth)
        if refused:
            return await JSONResponse({"detail": refused[1]}, refused[0])(scope, receive, reply)
        await self.app(scope, receive, reply)


def install(app, ctx):
    password = config.network_password()
    app.state.auth = Auth(ctx.db, password, ctx.now) if password else None
    app.add_middleware(Guard, auth=app.state.auth)
    # Response bodies hold no secrets (the session token is only ever in a cookie header), so compression cannot
    # leak one. Database downloads are left alone to keep their size known.
    app.add_middleware(GZipMiddleware, compresslevel=5,
                       exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, "application/vnd.sqlite3"))
