"""Run from this folder: python -m unittest"""
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import jarvis

T0 = 1_800_000_000


def line(kind, content, at, **extra):
    message = {"role": kind, "content": content} | extra.pop("message", {})
    stamp = datetime.fromtimestamp(T0 + at, timezone.utc).isoformat().replace("+00:00", "Z")
    return json.dumps({"type": kind, "timestamp": stamp, "message": message, "cwd": "/work/app"} | extra) + "\n"


def tool(name, key, at, **data):
    return line("assistant", [{"type": "tool_use", "id": key, "name": name, "input": data}], at,
                message={"id": "m" + key, "model": "claude-x", "stop_reason": "tool_use", "usage": {"output_tokens": 10}})


def result(key, at, error=False, text="ok"):
    return line("user", [{"type": "tool_result", "tool_use_id": key, "is_error": error, "content": text}], at)


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.main = self.root / "proj" / "s1.jsonl"
        self.subs = self.root / "proj" / "s1" / "subagents"
        self.subs.mkdir(parents=True)
        self.reader = jarvis.Reader(self.root)

    def lead(self, *lines, mode="a"):
        with self.main.open(mode) as f:
            f.write("".join(lines))

    def sub(self, key, *lines, **meta):
        with (self.subs / f"agent-{key}.jsonl").open("a") as f:
            f.write("".join(lines))
        (self.subs / f"agent-{key}.meta.json").write_text(json.dumps(meta))

    def state(self, at):
        return self.reader.state(now=T0 + at)

    def agent(self, at, key="lead"):
        return next(a for a in self.state(at)["agents"] if a["id"] == key)

    def test_status_follows_the_file(self):
        self.lead(line("user", "Build it", 0, origin={"kind": "human"}))
        self.assertEqual(self.agent(5)["doing"], "Thinking")
        self.lead(tool("Bash", "a", 10, command="make", description="Build the app"))
        self.assertEqual((self.agent(12)["status"], self.agent(12)["doing"]), ("working", "Build the app"))
        self.assertEqual(self.agent(500)["status"], "quiet")  # nothing recorded: not claimed as working
        self.lead(result("a", 600, error=True, text="boom"), line("assistant", "Done", 601, message={"stop_reason": "end_turn"}))
        lead = self.agent(602)
        self.assertEqual((lead["status"], lead["errors"], lead["calls"], lead["tokens"]), ("finished", 1, 1, 10))
        self.assertEqual(self.state(602)["events"][0]["kind"], "failed")
        self.lead(line("user", "More", 700))
        self.assertEqual(self.agent(701)["status"], "working")

    def test_a_question_needs_the_user(self):
        self.lead(tool("AskUserQuestion", "q", 0, questions=[{"question": "Which one?"}]))
        self.assertEqual((self.agent(9999)["status"], self.agent(9999)["doing"]), ("asking", "Asking you: Which one?"))

    def test_subagents_parents_and_reports(self):
        self.lead(line("user", "Go", 0), tool("Agent", "x", 1, description="Look"), result("x", 2),
                  line("assistant", "Waiting", 3, message={"stop_reason": "end_turn"}))
        self.sub("aa", line("user", "Your brief", 2, isSidechain=True), tool("Agent", "y", 50), description="Look", toolUseId="x")
        self.sub("bb", line("user", "Deeper", 51), description="Deep", toolUseId="y")
        lead, aa, bb = self.state(60)["agents"]
        self.assertEqual((lead["status"], lead["doing"]), ("waiting", "Waiting for its agents"))
        self.assertEqual((aa["name"], aa["parent"], bb["parent"]), ("Look", "lead", "aa"))
        self.sub("aa", result("y", 70), tool("SubagentHandback", "h", 71, message="All good, nothing broken"), result("h", 72),
                 description="Look", toolUseId="x", finished=True)
        self.assertEqual(self.agent(80, "aa")["status"], "finished")
        found = self.reader.agent("s1", "aa")
        self.assertEqual((found["report"], found["brief"]), ("All good, nothing broken", "Your brief"))
        self.assertIsNone(self.reader.agent("s1", "../../s1"))

    def test_half_written_and_broken_lines(self):
        whole = tool("Read", "a", 1, file_path="C:\\work\\notes.txt")
        self.lead("not json\n", "[]\n", '{"type":"user","message":null}\n', whole[:40])
        self.assertEqual(self.agent(2)["calls"], 0)
        self.lead(whole[40:])
        self.assertEqual((self.agent(2)["calls"], self.agent(2)["doing"]), (1, "Reading notes.txt"))
        self.assertEqual(self.agent(3)["calls"], 1)  # not counted twice
        self.lead(line("user", "New", 5), mode="w")  # replaced by a shorter file
        self.assertEqual(self.agent(6)["calls"], 0)

    def test_only_what_the_user_typed_is_their_request(self):
        self.lead(line("user", "Real ask", 0, origin={"kind": "human"}), line("user", "Report text", 1, origin={"kind": "peer"}),
                  line("user", "Skill text", 2, isMeta=True), line("user", "This session is being continued from", 3))
        self.assertEqual(self.state(4)["session"]["asked"], "Real ask")

    def test_time_worked_leaves_out_pauses(self):
        self.lead(line("user", "a", 0), line("user", "b", 60), line("user", "c", 20000), line("user", "d", 20030))
        self.assertEqual(self.agent(20031)["worked"], 90)

    def test_one_reply_over_several_lines_counts_tokens_once(self):
        m = {"message": {"id": "same", "usage": {"output_tokens": 7}}}
        self.lead(line("assistant", "a", 0, **m), line("assistant", "b", 1, message=dict(m["message"])))
        self.assertEqual(self.agent(2)["tokens"], 7)

    def test_git_steps_count_only_when_they_worked(self):
        self.lead(tool("Bash", "a", 0, command="git -C x commit -m hi && git push"), result("a", 1),
                  tool("Bash", "b", 2, command="git push"), result("b", 3, error=True))
        kinds = [e["kind"] for e in self.state(4)["events"]]
        self.assertEqual((kinds.count("git"), kinds.count("failed")), (2, 1))

    def test_a_mention_of_git_is_not_a_git_step(self):
        for command in ("cat > t.py <<'E'\ngit commit -m x && git push\nE", "echo 'git push'", 'grep "git commit" x',
                        "git log --grep commit", "git status; echo push"):
            self.assertEqual(jarvis.git_steps(command), [], command)
        for command in ('git add . && git commit -qm "a\n\nb; git" && git push -q', "cat <<E\nx\nE\ngit commit; git push",
                        "cd x; git -C y commit -m z || git -c a=b push"):
            self.assertEqual(jarvis.git_steps(command), ["commit", "push"], command)

    def test_keys_are_hidden(self):
        for secret in ("sk-ant-abcdefghijklmnop1234", "ghp_" + "a1" * 15, "AKIAABCDEFGHIJKLMNOP", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.abc"):
            self.assertNotIn(secret, jarvis.clean(f"use {secret} now"))
        for text in ("API_KEY=hunter2222", 'password: "hunter2222"', "Authorization: Bearer hunter2222", "curl -H 'X-Token: hunter2222'"):
            self.assertNotIn("hunter2222", jarvis.clean(text))
        self.assertEqual(jarvis.clean("Count the tokens: fine"), "Count the tokens: fine")

        for text in ("--password hunter2222", "curl -u me:hunter2222 x", "postgres://me:hunter2222@host/db", "pwd=hunter2222",
                     "DB_PASS=hunter2222", "Bearer hunter2222", "Cookie: a=hunter2222; b=hunter2222", "AccountKey=hunter2222",
                     'password = "correct horse hunter2222"', "glpat-hunter2222hunter2222", "npm_hunter2222hunter2222"):
            self.assertNotIn("hunter2222", jarvis.clean(text), text)
        start = time.time()
        for long in ("a" * 60000, "a-" * 30000, "://" * 20000, "token " * 10000, "cookie" * 10000):
            jarvis.clean(long, 12000)
        self.assertLess(time.time() - start, 2)

    def test_odd_lines_do_not_break_the_page(self):
        self.lead(line("user", "Fine", 0), line("user", "x", 1, cwd=5),
                  line("assistant", [{"type": "tool_use", "id": [1], "name": 3, "input": 4}], 3),
                  line("assistant", "x", 4, message={"id": "a", "usage": {"output_tokens": "many"}}),
                  line("assistant", "x", 5, message={"id": "b", "usage": {"output_tokens": float("nan")}}),
                  line("user", [{"type": "tool_result", "tool_use_id": {}, "is_error": True, "content": [{"type": "text", "text": None}]}], 6),
                  "[" * 100000 + "\n", '{"type":"user","timestamp":"9999999-01-01"}\n', line("user", "Still here", 7))
        self.sub("aa", line("user", "Hi", 1), description=["x"], toolUseId=[2], finished="yes", agentType={})
        json.dumps(self.state(8), allow_nan=False)
        self.assertEqual(self.state(8)["session"]["asked"], "Still here")

    def test_stopped_turns(self):
        self.lead(line("user", "Go", 0), tool("AskUserQuestion", "q", 1, questions=[]), line("user", "Never mind", 5))
        self.assertEqual(self.agent(6)["doing"], "Thinking")  # the old question no longer waits
        self.lead(tool("Bash", "a", 7), line("user", "[Request interrupted by user]", 8))
        self.assertEqual((self.agent(9)["status"], self.agent(9)["doing"]), ("stopped", "You interrupted it"))
        self.lead(line("user", "<command-name>/model</command-name>", 10))
        self.assertEqual(self.agent(11)["status"], "stopped")
        self.lead(line("user", "Again", 12), line("assistant", "Usage limit reached", 13, isApiErrorMessage=True, message={"stop_reason": "stop_sequence"}))
        self.assertEqual((self.agent(14)["status"], self.agent(14)["doing"]), ("stopped", "Usage limit reached"))
        self.lead(tool("Bash", "b", 15), result("b", 16, error=True, text="The user doesn't want to proceed with this tool use."))
        self.assertEqual((self.agent(17)["status"], self.agent(17)["errors"]), ("working", 0))

    def test_a_resumed_agent_is_not_finished(self):
        self.lead(line("user", "Go", 0))
        self.sub("aa", line("user", "Brief", 1), tool("Bash", "a", 100, description="More"), finished=True)
        os.utime(self.subs / "agent-aa.meta.json", (T0 + 50, T0 + 50))
        self.assertEqual((self.agent(101, "aa")["status"], self.agent(101, "aa")["doing"]), ("working", "More"))
        self.assertEqual(self.state(400)["agents"][0]["status"], "waiting")

    def test_an_unknown_session_is_never_swapped_for_another(self):
        self.lead(line("user", "Go", 0))
        self.assertIsNone(self.reader.state("typo")["session"])
        with self.assertRaises(SystemExit):
            jarvis.snapshot(self.reader, "typo", self.root / "s.html")

    def test_empty_folder(self):
        self.assertIsNone(jarvis.Reader(self.root / "none").state()["session"])

    def test_server_refuses_other_sites_and_paths(self):
        self.lead(line("user", "Hi </script>", 0))
        server = jarvis.Server(("127.0.0.1", 0), jarvis.BaseHTTPRequestHandler)
        port = server.server_port
        server.RequestHandlerClass = jarvis.handler(self.reader, port, "k1")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def get(path, method="GET", **headers):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            headers = {"X-Jarvis-Key": "k1"} | {k.replace("_", "-"): v for k, v in headers.items()}
            c.request(method, path, headers=headers)
            r = c.getresponse()
            r.read()
            c.close()
            return r.status
        self.assertEqual((get("/"), get("/api/state"), get("/jarvis.js")), (200, 200, 200))
        self.assertEqual((get("/api/state", X_Jarvis_Key=""), get("/api/state", X_Jarvis_Key="é")), (401, 401))
        self.assertEqual(get("/api/state", Host="evil.example"), 403)
        self.assertEqual(get("/api/state", Sec_Fetch_Site="cross-site"), 403)
        self.assertEqual((get("/jarvis.py"), get("/../jarvis.py"), get("/api/agent?session=s1&id=..%2F..%2Fx")), (404, 404, 404))
        self.assertEqual(get("/api/state", method="POST"), 501)

    def test_snapshot_cannot_break_out_of_its_script(self):
        self.lead(line("user", "Hi </script><img src=x>", 0))
        out = self.root / "s.html"
        jarvis.snapshot(self.reader, None, out)
        page = out.read_text("utf-8")
        self.assertNotIn("<img src=x>", page)
        self.assertNotIn('src="/jarvis.js"', page)


if __name__ == "__main__":
    unittest.main()
