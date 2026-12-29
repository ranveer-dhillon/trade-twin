"""Home network mode, the request guards and the launcher. No test touches the network."""
import json
import re
import sys
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import start
from app import config, security
from app.main import create_app

PASSWORD = "copper lantern orbit meadow"
PC, PHONE, LAN = "127.0.0.1", "192.168.1.50", "192.168.1.10"  # LAN: this computer's address


class Clock:
    t = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)

    def __call__(self):
        return self.t


def build(tmp_path, monkeypatch, password=PASSWORD):
    monkeypatch.setenv("SWINGDESK_NETWORK", "1" if password else "0")
    monkeypatch.setenv("SWINGDESK_PASSWORD", password or "")
    clock = Clock()
    return create_app(tmp_path, {}, now=clock), clock


def client(app, who=PHONE, url=f"http://{LAN}:8765"):
    return TestClient(app, base_url=url, client=(who, 5000), raise_server_exceptions=False)


def login(http, password=PASSWORD, **kwargs):
    return http.post("/api/auth/login", json={"password": password}, **kwargs)


def all_routes(routes):
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from all_routes(inner.routes)
        else:
            yield route


@pytest.fixture
def net(tmp_path, monkeypatch):
    return build(tmp_path, monkeypatch)


@pytest.mark.parametrize("who", [PHONE, PC])
def test_every_route_needs_a_session(net, who):
    app, _ = net
    http, checked = client(app, who), 0
    for route in all_routes(app.routes):
        path = re.sub(r"\{[^}]+\}", "1", getattr(route, "path", ""))
        for method in getattr(route, "methods", None) or []:
            if not path.startswith("/api") or path in security.PUBLIC:
                continue
            r = http.request(method, path)
            assert r.status_code == 401, (method, path, r.status_code)
            checked += 1
    assert checked > 50
    for path in ("/api/backup", "/api/export/executions.csv", "/api/nothing", "/docs", "/openapi.json",
                 "/api/health/data", "/api/auth/status/x", "/static/../api/backup"):
        assert http.get(path).status_code in (401, 404), path
        if path.startswith("/api"):
            assert http.get(path).status_code == 401, path
    assert http.get("/api/health").json() == {"app": "swingdesk", "ok": True}
    assert http.get("/api/auth/status").json() == {"required": True, "signed_in": False}
    assert http.get("/").status_code == 200 and http.get("/static/js/main.js").status_code == 200


def test_a_route_added_later_is_protected(net):
    app, _ = net
    app.add_api_route("/api/added-later", lambda: {"secret": 1})
    app.add_api_route("/elsewhere", lambda: {"secret": 1})
    for path in ("/api/added-later", "/elsewhere"):
        assert client(app).get(path).status_code == 401


def test_sign_in_use_and_sign_out(net):
    app, _ = net
    http = client(app)
    assert login(http, "wrong password here").status_code == 401
    r = login(http)
    assert r.status_code == 200 and PASSWORD not in r.text
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "max-age=2592000" in cookie
    token = http.cookies[security.COOKIE]
    with app.state.ctx.db.connect() as con:
        stored = [tuple(row) for row in con.execute("SELECT * FROM auth_sessions")]
    assert len(stored) == 1 and token not in str(stored) and PASSWORD not in str(stored)
    assert http.get("/api/settings").status_code == 200
    assert http.get("/api/auth/status").json()["signed_in"]
    assert http.post("/api/auth/logout").status_code == 204
    other = client(app)
    other.cookies.set(security.COOKIE, token)
    assert other.get("/api/settings").status_code == 401  # the token is dead, not just forgotten by the browser
    other.cookies.set(security.COOKIE, "made-up")
    assert other.get("/api/settings").status_code == 401


def test_sessions_expire(net):
    app, clock = net
    http = client(app)
    start_at = clock.t
    login(http)
    clock.t = start_at + timedelta(days=6)
    assert http.get("/api/settings").status_code == 200
    clock.t = start_at + timedelta(days=14)  # 8 days without use
    assert http.get("/api/settings").status_code == 401
    clock.t = start_at
    login(http)
    for day in range(1, 30):
        clock.t = start_at + timedelta(days=day)
        assert http.get("/api/settings").status_code == 200, day
    clock.t = start_at + timedelta(days=30)
    assert http.get("/api/settings").status_code == 401


def test_changing_the_password_signs_everyone_out(tmp_path, monkeypatch):
    app, _ = build(tmp_path, monkeypatch)
    http = client(app)
    login(http)
    token = http.cookies[security.COOKIE]
    for password, expected in ((PASSWORD, 200), ("another long phrase here", 401), (PASSWORD, 401)):
        again = client(build(tmp_path, monkeypatch, password)[0])  # a restart
        again.cookies.set(security.COOKIE, token)
        assert again.get("/api/settings").status_code == expected, password


def test_guessing_is_limited_but_the_computer_stays_usable(net):
    app, _ = net
    phone = client(app)
    for _ in range(5):
        assert login(phone, "no").status_code == 401
    r = login(phone)  # even the right password waits now
    assert r.status_code == 429 and "Try again in 15 minutes" in r.json()["detail"] and r.headers["retry-after"]
    # spoofed proxy headers change nothing
    assert login(phone, headers={"X-Forwarded-For": "127.0.0.1", "X-Real-IP": "10.0.0.9"}).status_code == 429
    for n in range(3):
        for _ in range(5):
            assert login(client(app, f"192.168.1.{60 + n}"), "no").status_code == 401
    assert login(client(app, "192.168.1.99")).status_code == 429  # 20 failures in all
    assert login(client(app, PC, "http://127.0.0.1:8765")).status_code == 200


def test_throttle_window():
    t = security.Throttle()
    assert [t.attempt(PC, 0) for _ in range(5)] == [0] * 5
    assert t.attempt(PC, 60) == 840 and t.attempt(PC, 899) == 1
    assert t.attempt(PC, 901) == 0  # nothing is permanent
    t.success(PC)
    assert t.failures == []


@pytest.mark.parametrize("host,status", [
    (f"{LAN}:8765", 200), ("localhost:8765", 200), ("127.0.0.1", 200), ("desk:8765", 200), ("Desk.local:8765", 200),
    ("desk.local.:8765", 200), ("192.168.1.11:8765", 400), ("8.8.8.8", 400), ("evil.example", 400),
    ("desk.evil.example", 400), ("desk.localdomain.evil", 400), ("", 400)])
def test_only_this_computers_names(net, monkeypatch, host, status):
    monkeypatch.setattr(security.socket, "gethostname", lambda: "Desk")
    app, _ = net
    assert client(app).get("/api/health", headers={"Host": host}).status_code == status


def test_the_address_may_change(net):
    app, _ = net
    assert client(app, "10.0.0.7", "http://10.0.0.5:8765").get("/api/health").status_code == 200


def test_cross_origin_writes_are_refused(net):
    app, _ = net
    http = client(app)
    for origin in ("http://evil.example", "null", f"http://{LAN}:9000", "http://localhost:8765"):
        assert login(http, headers={"Origin": origin}).status_code == 403, origin
    assert login(http, headers={"Origin": f"http://{LAN}:8765"}).status_code == 200
    assert http.post("/api/auth/logout", headers={"Origin": "http://evil.example"}).status_code == 403


@pytest.mark.parametrize("who", ["8.8.8.8", "203.0.113.5", "100.64.0.1", "172.32.0.1", "2001:db8::1", "testclient"])
def test_only_home_network_clients(net, who):
    app, _ = net
    assert client(app, who).get("/api/health").status_code == 403


def test_oversized_and_malformed_sign_in(net):
    app, _ = net
    http = client(app)
    assert login(http, "x" * 5000).status_code == 413
    assert login(http, "x" * 500).status_code == 422
    r = http.post("/api/auth/login", content=b'{"password": "\\ud800 not text"}', headers={"Content-Type": "application/json"})
    assert r.status_code in (400, 401, 422)
    assert http.post("/api/auth/login", content=iter([b"{}"])).status_code == 413  # no length given


def test_localhost_mode_is_unchanged(tmp_path, monkeypatch):
    app, _ = build(tmp_path, monkeypatch, password=None)
    http = client(app, PC, "http://127.0.0.1:8765")
    assert http.get("/api/settings").status_code == 200
    assert http.get("/api/auth/status").json() == {"required": False, "signed_in": True}
    assert login(http).status_code == 404 and http.post("/api/auth/logout").status_code == 204
    assert http.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
    assert http.get("/api/health", headers={"Host": f"{LAN}:8765"}).status_code == 400
    assert http.put("/api/settings", json={}, headers={"Origin": "http://evil.example"}).status_code == 403
    # reachable only from this computer even if something else made the server listen wider
    assert client(app, PHONE, "http://127.0.0.1:8765").get("/api/health").status_code == 403


def test_network_mode_needs_a_strong_password():
    on = {"SWINGDESK_NETWORK": "1"}
    assert config.network_password({}) is None and config.network_password({"SWINGDESK_PASSWORD": PASSWORD}) is None
    assert config.network_password({"SWINGDESK_NETWORK": "0"}) is None
    assert config.network_password(on | {"SWINGDESK_PASSWORD": PASSWORD}) == PASSWORD
    for bad in (None, "", "short", "aaaaaaaaaaaa", "48151623421", "password1234", "Swingdesk123", "qwerty123456"):
        env = on if bad is None else on | {"SWINGDESK_PASSWORD": bad}
        with pytest.raises(SystemExit, match="SWINGDESK_PASSWORD"):
            config.network_password(env)
    with pytest.raises(SystemExit, match="SWINGDESK_NETWORK"):
        config.network_password({"SWINGDESK_NETWORK": "maybe"})


def test_weak_password_stops_the_app(tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="stronger password"):
        build(tmp_path, monkeypatch, "letmein123")


def test_replies_are_compressed_but_downloads_are_not(tmp_path, monkeypatch):
    app, _ = build(tmp_path, monkeypatch, password=None)
    http = client(app, PC, "http://127.0.0.1:8765")
    r = http.get("/static/js/core/ui.js", headers={"Accept-Encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and r.headers["x-content-type-options"] == "nosniff"
    r = http.get("/api/backup", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and "content-encoding" not in r.headers and r.content[:15] == b"SQLite format 3"
    assert int(r.headers["content-length"]) == len(r.content)


# -- launcher
def test_venv_python_path(tmp_path):
    assert start.venv_python(tmp_path, windows=True) == tmp_path / "Scripts/python.exe"
    assert start.venv_python(tmp_path, windows=False) == tmp_path / "bin/python"
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/python.exe").write_text("")
    assert start.venv_python(tmp_path, windows=True) == tmp_path / "bin/python.exe"  # MSYS2 layout
    (tmp_path / "Scripts").mkdir()
    (tmp_path / "Scripts/python.exe").write_text("")
    assert start.venv_python(tmp_path, windows=True) == tmp_path / "Scripts/python.exe"


def test_port_state():
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    def serve(body):
        class Reply(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        server = HTTPServer(("127.0.0.1", 0), Reply)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    for body, expected in ((json.dumps({"app": "swingdesk"}).encode(), "swingdesk"), (b"<html>", "other"),
                           (b"[1]", "other"), (b'{"app": "x"}', "other")):
        server = serve(body)
        try:
            assert start.port_state("127.0.0.1", server.server_port) == expected, body
        finally:
            server.shutdown()
            server.server_close()
    with socket.socket() as s:  # taken, but not answering
        s.bind(("127.0.0.1", 0))
        assert start.port_state("127.0.0.1", s.getsockname()[1]) == "other"
        port = s.getsockname()[1]
    assert start.port_state("127.0.0.1", port) is None


def test_network_notes():
    text = "\n".join(start.network_notes(8765, ["192.168.1.10"], "Desk.home", windows=True))
    assert "http://192.168.1.10:8765" in text and "http://Desk.local:8765" in text
    assert "not encrypted" in text and "Private networks only" in text
    assert "No home network address" in "\n".join(start.network_notes(1, [], "desk", windows=False))


def test_old_python_is_refused_plainly(monkeypatch):
    monkeypatch.setattr(sys, "version_info", (3, 10, 1))
    with pytest.raises(SystemExit, match="needs Python 3.12 or newer; this is 3.10"):
        start.main()


def test_failed_install_explains(tmp_path, monkeypatch):
    (tmp_path / "requirements.txt").write_text("nothing\n")
    monkeypatch.setattr(start, "ROOT", tmp_path)
    monkeypatch.setattr(start, "VENV", tmp_path / ".venv")
    monkeypatch.setattr(start.subprocess, "call", lambda *a, **k: 0)

    def fail(args, **kwargs):
        if "install" in args:
            raise start.subprocess.CalledProcessError(1, args)
    monkeypatch.setattr(start.subprocess, "check_call", fail)
    with pytest.raises(SystemExit, match="internet connection"):
        start.bootstrap()
    assert not (tmp_path / ".venv/.installed").exists()
