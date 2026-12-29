"""Jarvis: shows what each Claude Code agent and subagent on this computer is doing.

Reads the activity files Claude Code writes under ~/.claude/projects and never changes them.
Standard library only. Serves http://127.0.0.1:8790 on this computer only.
"""
import argparse
import json
import os
import re
import secrets
import sys
import threading
import time
import webbrowser
from collections import OrderedDict, deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
ACTIVE_SECONDS = 120   # no sign of life for this long: shown as quiet, not as working
PAUSE_SECONDS = 600    # a longer gap than this counts as paused, not as time worked
KEEP_ACTIONS = 200     # newest actions kept per agent
KEEP_SESSIONS = 30
ID = re.compile(r"[A-Za-z0-9_.-]{1,200}\Z")

# Repeats are bounded, so a long unbroken string cannot make these slow.
SECRET = re.compile(
    r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----.*?(?:-----END [A-Z ]{0,30}PRIVATE KEY-----|\Z)"
    r"|\b(?:sk|pk|rk)[-_][\w-]{16,300}|\bgh[pousr]_\w{20,300}|\bgithub_pat_\w{20,300}|\bglpat-[\w-]{16,300}"
    r"|\b(?:npm|hf)_\w{16,300}|\bxox[abeprs]-[\w-]{10,300}|\bA[KS]IA[0-9A-Z]{16}\b|\bAIza[\w-]{30,60}"
    r"|\beyJ[\w-]{10,2000}\.[\w-]{10,4000}\.[\w-]{0,2000}|(?<=hooks\.slack\.com/services/)[\w/]{10,200}", re.S)
VALUE = r"""(?:"[^"\n]{1,500}"|'[^'\n]{1,500}'|[^\s"'&,;)}\]]{6,500})"""
NAMED = re.compile(
    r"""(?i)((?<![\w-])[\w-]{0,40}(?:password|passwd|passphrase|pwd|_pass|secret|token|api[_-]?key|account_?key|access[_-]?key|authorization)"""
    r"""[\w-]{0,40}["']?\s{0,5}[=:]\s{0,5}(?:(?:bearer|basic|token)\s{1,5})?)""" + VALUE)
FLAG = re.compile(r"(?i)((?<!\S)--?[\w-]{0,40}(?:password|passwd|passphrase|token|secret|api-?key)\s{1,5})" + VALUE)
BEARER = re.compile(r"(?i)\b(bearer\s{1,5})[\w.~+/=-]{8,2000}")
COOKIE = re.compile(r"""(?i)\b((?:set-)?cookie\s{0,5}[:=]\s{0,5})[^"'\n]{4,4000}""")
LOGIN = re.compile(r"""((?<!\S)(?:-u|--user)[ =]{0,3}["']?[^\s:"']{1,100}:)[^\s"']{1,300}""")
IN_URL = re.compile(r"(\b[a-z][a-z0-9+.-]{1,20}://[^\s:/@]{0,100}:)[^\s/@]{1,300}(?=@)", re.I)


def clean(text, limit=400):
    """One safe, short string: likely keys and passwords hidden, length capped."""
    text = SECRET.sub("[hidden]", str(text or "")[:limit * 2 + 4000])
    for pattern in (COOKIE, NAMED, FLAG, BEARER, LOGIN, IN_URL):
        text = pattern.sub(r"\1[hidden]", text)
    text = text.strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def text_or_none(value):
    return value if isinstance(value, str) else None


def seconds(stamp):
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError):
        return None


def blocks(message):
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def git_steps(command):
    """The commits and pushes a command runs, not ones it only mentions in a file it writes or in quotes."""
    kept, end = [], None
    for text in command.split("\n"):
        if end is not None:
            end = None if text.strip() == end else end
            continue
        kept.append(text)
        found = re.search(r"<<-?\s*[\"']?(\w+)", text)
        end = found.group(1) if found else None
    bare = re.sub(r"\"(?:\\.|[^\"\\])*\"|'[^']*'", "''", "\n".join(kept))
    run = re.findall(r"(?:^|[\n;&|({]|\b(?:then|do|else)\s)\s*git(?:\s+-[cC]\s+\S+|\s+--?\S+)*\s+(commit|push)\b", bare)
    return list(dict.fromkeys(run))


def describe(name, data):
    """What a tool call does, in a few words, from the call itself."""
    path = str(data.get("file_path") or data.get("notebook_path") or "")
    short = re.split(r"[\\/]", path)[-1]
    if name in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
        return ("Writing " if name == "Write" else "Editing ") + short
    if name == "Read":
        return "Reading " + short
    if name in ("Bash", "PowerShell"):
        return data.get("description") or "Running a command"
    if name in ("Agent", "Task"):
        return "Starting agent: " + str(data.get("description") or "")
    if name in ("Grep", "Glob"):
        return "Searching for " + str(data.get("pattern") or "")
    if name == "WebSearch":
        return "Searching the web for " + str(data.get("query") or "")
    if name == "WebFetch":
        return "Reading " + str(data.get("url") or "")
    if name == "AskUserQuestion":
        asked = data.get("questions")
        return "Asking you: " + "; ".join(str(q.get("question")) for q in asked if isinstance(q, dict)) \
            if isinstance(asked, list) else "Asking you a question"
    if name == "SubagentHandback":
        return "Handing back its report"
    return name.split("__")[-1].replace("_", " ").replace("-", " ")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows this would let two programs share the port


class Transcript:
    """One activity file, read forward as it grows."""

    def __init__(self, path):
        self.path = Path(path)
        self.reset()

    def reset(self):
        self.offset, self.inode = 0, None
        self.actions = deque(maxlen=KEEP_ACTIONS)
        self.pending = OrderedDict()   # tool calls without a result yet
        self.files, self.usage, self.events = OrderedDict(), {}, deque(maxlen=KEEP_ACTIONS)
        self.calls = self.errors = self.worked = 0
        self.first = self.last = self.model = self.cwd = self.said = self.report = self.brief = self.asked = None
        self.asked_at = self.report_at = self.ended_at = self.stopped = None

    def update(self):
        try:
            stat = self.path.stat()
        except OSError:
            return self
        if stat.st_size < self.offset or (self.inode is not None and stat.st_ino != self.inode):
            self.reset()  # replaced or cut short: start again
        self.inode = stat.st_ino
        if stat.st_size > self.offset:
            with self.path.open("rb") as f:
                f.seek(self.offset)
                for line in f:
                    if not line.endswith(b"\n"):
                        break  # still being written
                    self.offset += len(line)
                    self.read(line)
        return self

    def read(self, line):
        """One line. The format is not documented, so a line that is not as expected is left out."""
        try:
            entry = json.loads(line)
            if isinstance(entry, dict):
                self.add(entry)
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
            pass

    def add(self, e):
        kind, at = e.get("type"), seconds(e.get("timestamp"))
        if kind not in ("user", "assistant"):
            return
        if at:
            self.first = self.first or at
            if self.last and 0 < at - self.last <= PAUSE_SECONDS:
                self.worked += at - self.last
            self.last = at
        self.cwd = text_or_none(e.get("cwd")) or self.cwd
        message = e.get("message") if isinstance(e.get("message"), dict) else {}
        if kind == "assistant":
            self.assistant(e, message, at)
        else:
            self.user(e, message, at)

    def assistant(self, e, message, at):
        if e.get("isApiErrorMessage") is True:
            self.drop()
            self.stopped = clean(" ".join(str(b.get("text") or "") for b in blocks(message)), 300) or "Unknown error"
            self.events.append({"at": at, "kind": "failed", "text": "Stopped: " + self.stopped})
            return
        self.stopped = None
        self.ended_at = at if message.get("stop_reason") in ("end_turn", "stop_sequence") else None
        if text_or_none(message.get("model")) and not message["model"].startswith("<"):
            self.model = message["model"]
        usage = message.get("usage")
        if text_or_none(message.get("id")) and isinstance(usage, dict) and type(usage.get("output_tokens")) is int:
            self.usage[message["id"]] = usage["output_tokens"]  # one reply spans several lines
        for b in blocks(message):
            if b.get("type") == "text" and str(b.get("text") or "").strip():
                self.said = clean(b["text"], 6000)
            elif b.get("type") == "tool_use":
                self.call(b, at)

    def call(self, b, at):
        name, data = str(b.get("name") or "tool"), b.get("input") if isinstance(b.get("input"), dict) else {}
        action = {"id": text_or_none(b.get("id")), "tool": name.split("__")[-1], "text": clean(describe(name, data), 220),
                  "at": at, "done_at": None, "state": "running"}
        if name in ("Bash", "PowerShell") and not data.get("description"):
            action["command"] = clean(data.get("command"), 220)
        self.calls += 1
        self.actions.append(action)
        self.pending[action["id"]] = action
        if name in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
            path = str(data.get("file_path") or data.get("notebook_path") or "")
            self.files[path] = self.files.pop(path, 0) + 1
        elif name == "SubagentHandback":
            words = [v for v in data.values() if isinstance(v, str)]
            self.report, self.report_at = clean(max(words, key=len, default=""), 12000), at
        elif name in ("Bash", "PowerShell"):
            action["git"] = git_steps(str(data.get("command") or ""))

    def drop(self):
        """Steps whose result will not come, because the turn was stopped or a new one began."""
        for action in self.pending.values():
            action["state"] = "no result"
        self.pending.clear()

    def user(self, e, message, at):
        texts = []
        for b in blocks(message):
            if b.get("type") == "tool_result":
                action = self.pending.pop(text_or_none(b.get("tool_use_id")), None)
                if action:
                    action["state"], action["done_at"] = "done", at
                    if b.get("is_error") is True:
                        detail = " ".join(str(x.get("text") or "") for x in blocks(b))
                        refused = detail.startswith("The user doesn't want to")  # your choice, not a failure
                        action["state"], action["detail"] = "refused" if refused else "failed", clean(detail, 600)
                        self.errors += not refused
                        continue
                    if action["tool"] == "SubagentHandback":
                        self.ended_at = at
                    for word in action.get("git", []):
                        self.events.append({"at": at, "kind": "git", "text": f"Ran git {word}: {action['text']}"})
            elif b.get("type") == "text":
                texts.append(str(b.get("text") or ""))
        text = "\n".join(texts).strip()
        if text.startswith("[Request interrupted"):
            self.drop()
            self.stopped, self.ended_at = "You interrupted it", at
            return
        if not text or text.startswith(("<command-", "<local-command-", "<bash-")):
            return  # a command such as /model, which starts no work
        self.drop()
        self.ended_at = self.stopped = None
        if e.get("isMeta"):
            return
        self.brief = self.brief or clean(text, 6000)
        origin = e.get("origin")
        typed = origin.get("kind") == "human" if isinstance(origin, dict) else \
            not text.startswith(("<", "This session is being continued", "Another Claude session"))
        if typed and not e.get("isSidechain"):
            self.asked, self.asked_at = clean(text, 1500), at


class Reader:
    def __init__(self, root):
        self.root, self.lock, self.open = Path(root), threading.Lock(), OrderedDict()
        self.titles = {}

    def transcript(self, path):
        t = self.open.pop(path, None) or Transcript(path)
        self.open[path] = t
        while len(self.open) > 300:
            self.open.popitem(last=False)
        return t.update()

    def files(self):
        found = []
        for path in self.root.glob("*/*.jsonl"):
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_size and ID.match(path.stem):
                latest = max([stat.st_mtime, *(m for m in map(_mtime, _agents(path)) if m)])
                found.append((latest, path))
        return sorted(found, key=lambda x: x[0], reverse=True)[:KEEP_SESSIONS]

    def title(self, path):
        """The first thing asked, from the start of the file, so a long list stays quick."""
        if path not in self.titles:
            t = Transcript(path)
            with path.open("rb") as f:
                for line in f.readlines(3_000_000):
                    t.read(line)
                    if t.asked:
                        break
            if not t.asked:
                return "Untitled session", t.cwd
            self.titles[path] = (clean(t.asked.replace("\n", " "), 90), t.cwd)
        return self.titles[path]

    def sessions(self, now):
        out = []
        for latest, path in self.files():
            try:
                title, cwd = self.title(path)
            except OSError:
                continue  # removed or locked since it was listed
            out.append({"id": path.stem, "title": title, "folder": re.split(r"[\\/]", cwd or "")[-1] or path.parent.name,
                        "last": latest, "live": now - latest < ACTIVE_SECONDS, "agents": len(_agents(path))})
        return out

    def state(self, session=None, now=None):
        now = now or time.time()
        with self.lock:
            sessions = self.sessions(now)
            base = {"now": now, "sessions": sessions, "source": str(self.root), "session": None}
            chosen = next((s for s in sessions if s["id"] == session), None)
            if session and not chosen:
                return base | {"unknown": True}
            chosen = chosen or (sessions[0] if sessions else None)
            if not chosen:
                return base
            path = next(p for _, p in self.files() if p.stem == chosen["id"])
            lead = self.transcript(path)
            agents = [self.view("lead", "Lead", lead, now, {})]
            made = {a["id"]: "lead" for a in lead.actions}
            opened = [(p.stem.removeprefix("agent-"), _meta(p), self.transcript(p)) for p in _agents(path)]
            for key, _, t in opened:
                made.update({a["id"]: key for a in t.actions})
            for key, meta, t in opened:
                v = self.view(key, clean(meta.get("description") or t.brief or key, 80), t, now, meta)
                v["parent"] = made.get(text_or_none(meta.get("toolUseId")), "lead")
                agents.append(v)
            agents[1:] = sorted(agents[1:], key=lambda a: a["started"] or 0)
            # The lead's own file goes quiet while it waits for a subagent; say so rather than call it idle.
            if agents[0]["status"] in ("quiet", "finished"):
                if any(a["status"] == "working" for a in agents[1:]):
                    agents[0]["status"], agents[0]["doing"] = "waiting", "Waiting for its agents"
                elif any(a["status"] == "quiet" and now - a["last"] < 3600 for a in agents[1:] if a["last"]):
                    agents[0]["status"], agents[0]["doing"] = "waiting", "An agent has not finished but has gone quiet"
            return base | {"session": chosen | {"asked": lead.asked, "asked_at": lead.asked_at, "folder_path": lead.cwd},
                           "agents": agents, "events": self.events(agents, lead, opened)}

    def view(self, key, name, t, now, meta):
        running = next(reversed(t.pending.values()), None)
        age = now - (t.last or 0)
        asking = next((a for a in t.pending.values() if a["tool"] == "AskUserQuestion"), None)
        if t.stopped:
            status, doing = "stopped", t.stopped
        elif asking:
            status, doing = "asking", asking["text"]
        elif key == "lead" and t.ended_at:
            status, doing = "finished", "Finished its turn. Waiting for your next message"
        elif key != "lead" and (t.ended_at or (meta.get("finished") is True and meta["at"] >= (t.last or 0) - 1)):
            status, doing = "finished", "Finished"
        elif running:
            # A long command writes nothing until it ends, so a running step is not proof that it is alive.
            status = "working" if age < ACTIVE_SECONDS else "quiet"
            doing = running["text"]
        else:
            status, doing = ("working", "Thinking") if age < ACTIVE_SECONDS else ("quiet", "No activity")
        return {"id": key, "name": name, "parent": None, "status": status, "doing": doing,
                "since": running["at"] if running else t.last, "model": t.model, "kind": meta.get("agentType") if isinstance(meta.get("agentType"), str) else None,
                "started": t.first, "last": t.last, "worked": round(t.worked), "calls": t.calls, "errors": t.errors, "files": len(t.files),
                "tokens": sum(t.usage.values()), "report": bool(t.report)}

    def events(self, agents, lead, opened):
        """The moments that matter: starts, reports, git steps, failed steps and questions."""
        names = {a["id"]: a["name"] for a in agents}
        out = []
        for key, t in [("lead", lead), *((k, t) for k, _, t in opened)]:
            who = {"agent": key, "name": names[key]}
            out += [e | who for e in t.events]
            out += [{"at": a["done_at"], "kind": "failed", "text": f"Step failed: {a['text']}"} | who
                    for a in t.actions if a["state"] == "failed"]
            out += [{"at": a["at"], "kind": "asking", "text": a["text"]} | who for a in t.actions if a["tool"] == "AskUserQuestion"]
            if key != "lead":
                out.append({"at": t.first, "kind": "started", "text": "Started"} | who)
                if t.report_at:
                    out.append({"at": t.report_at, "kind": "report", "text": "Handed back its report"} | who)
        return sorted((e for e in out if e["at"]), key=lambda e: -e["at"])[:80]

    def agent(self, session, key):
        with self.lock:
            path = next((p for _, p in self.files() if p.stem == session), None)
            if path and key != "lead":
                path = next((p for p in _agents(path) if p.stem == "agent-" + key), None)
            if not path:
                return None
            t = self.transcript(path)
            return {"id": key, "brief": t.asked if key == "lead" else t.brief, "said": t.said,
                    "report": t.report, "files": [{"path": p, "edits": n} for p, n in reversed(t.files.items())],
                    "actions": list(reversed(t.actions))}


def _mtime(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _agents(path):
    return sorted((path.parent / path.stem / "subagents").glob("agent-*.jsonl"))


def _meta(path):
    try:
        beside = path.with_name(path.stem + ".meta.json")
        meta = json.loads(beside.read_text("utf-8"))
        return meta | {"at": beside.stat().st_mtime} if isinstance(meta, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


CSP = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; " \
      "form-action 'none'; frame-ancestors 'none'"
STATIC = {"/": ("index.html", "text/html"), "/jarvis.js": ("jarvis.js", "text/javascript"),
          "/jarvis.css": ("jarvis.css", "text/css")}


def handler(reader, port, pass_key):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            # Another website must not be able to read this through the browser.
            if self.headers.get("Host") not in hosts or self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
                return self.reply(403, b"Refused", "text/plain")
            if url.path in STATIC:
                name, kind = STATIC[url.path]
                return self.reply(200, (HERE / name).read_bytes(), kind)
            # Other people signed in to this computer can reach the address, but not the key printed at start.
            if not secrets.compare_digest(self.headers.get("X-Jarvis-Key", "").encode(), pass_key.encode()):
                return self.json({"error": "Open the link shown in the Jarvis window."}, 401)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/api/state":
                return self.json(reader.state(q.get("session")))
            if url.path == "/api/agent":
                found = reader.agent(q.get("session"), q.get("id"))
                return self.json(found or {"error": "No such agent"}, 200 if found else 404)
            return self.reply(404, b"Not found", "text/plain")

        def json(self, data, code=200):
            self.reply(code, json.dumps(data).encode(), "application/json")

        def reply(self, code, body, kind):
            self.send_response(code)
            for k, v in {"Content-Type": kind + "; charset=utf-8", "Content-Length": len(body), "Cache-Control": "no-store",
                         "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
                         "Referrer-Policy": "no-referrer"}.items():
                self.send_header(k, str(v))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass  # the page was closed

        def log_message(self, *args):
            pass

    return Handler


def snapshot(reader, session, out):
    """One file that opens anywhere without the program: the state at this moment."""
    state = reader.state(session)
    if state.get("unknown"):
        sys.exit(f"No session {session} found. Nothing was saved.")
    if not state["session"]:
        sys.exit("No activity found to save.")
    data = {"state": state | {"sessions": [s for s in state["sessions"] if s["id"] == state["session"]["id"]]},
            "agents": {a["id"]: reader.agent(state["session"]["id"], a["id"]) for a in state["agents"]}}
    safe = json.dumps(data).replace("<", "\\u003c")
    page = (HERE / "index.html").read_text("utf-8")
    page = page.replace('<link rel="stylesheet" href="/jarvis.css">', f"<style>{(HERE / 'jarvis.css').read_text('utf-8')}</style>")
    page = page.replace('<script type="module" src="/jarvis.js"></script>',
                        f'<script type="application/json" id="snapshot">{safe}</script>'
                        f"<script type=\"module\">{(HERE / 'jarvis.js').read_text('utf-8')}</script>")
    Path(out).write_text(page, "utf-8")
    print(f"Saved {out}. It holds your prompts, reports and file names: share it with care.")


def main():
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    p = argparse.ArgumentParser(description="See what your Claude Code agents are doing.")
    p.add_argument("--folder", default=str(home / "projects"), help="where Claude Code keeps its activity files")
    p.add_argument("--port", type=int, default=8790)
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--snapshot", metavar="FILE", help="save the current state as one web page and exit")
    p.add_argument("--session", help="session id for --snapshot (default: the latest)")
    a = p.parse_args()
    reader = Reader(a.folder)
    if a.snapshot:
        return snapshot(reader, a.session, a.snapshot)
    try:
        pass_key = secrets.token_urlsafe(24)
        server = Server(("127.0.0.1", a.port), handler(reader, a.port, pass_key))
    except OSError as e:
        sys.exit(f"Port {a.port} is not available ({e.strerror}). Try: --port {a.port + 1}")
    url = f"http://127.0.0.1:{a.port}/#{pass_key}"
    print(f"Jarvis: {url}\nOpen that whole link. It changes at each start. Ctrl+C stops it.\nReading {a.folder}", flush=True)
    if not a.no_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
