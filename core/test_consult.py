"""Exercise the CLI in a disposable workspace, including independent processes."""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().with_name("boxstep.py")


class Mailbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": "/usr/bin:/bin", "BOXSTEP_WORKSPACE": "lab"}
        self.policy = self.home / ".config/boxstep/consultations.json"
        self.policy.parent.mkdir(parents=True)
        self.policy.write_text(json.dumps({"lab": ["one", "two", "three", "remote"]}))
        self.start("a", "one")
        self.start("b", "two")

    def cli(self, sid, *args, text="", code=0, **extra):
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=sid, BOXSTEP_TERMINAL=sid, **extra)
        p = subprocess.run([sys.executable, CLI, *args], input=text, capture_output=True, text=True,
                           timeout=15, env=env)
        if code is None:
            return p.returncode
        self.assertEqual(p.returncode, code, p.stderr)
        if code:
            self.assertEqual(p.stdout, "")
            return p.stderr
        return p.stdout

    def start(self, sid, role, workspace="lab"):
        self.cli(sid, "hook", "claude-code", BOXSTEP_WORKSPACE=workspace, text=json.dumps(
            dict(hook_event_name="SessionStart", session_id=sid, agent_type=role, source="startup")))

    def end(self, sid):
        self.cli(sid, "hook", "claude-code", text=json.dumps(
            dict(hook_event_name="SessionEnd", session_id=sid, reason="other")))

    def mail(self, sid, *args, **kw):
        out = self.cli(sid, "consult", *args, **kw)
        return out if kw.get("code") else json.loads(out)

    def test_operator_target_preview_checks_both_grants_without_creating_mail(self):
        self.start("c", "three")
        self.start("d", "remote", "other")
        self.start("e", "outside")
        args = ("exchange-targets", "one", "--json")
        self.cli("", *args, code=3)
        view = self.policy.with_name("consultation-view.json")
        view.write_text('["lab"]')
        self.cli("a", *args, code=3)
        self.cli("", "exchange-targets", "outside", "--json", code=3)
        self.end("b")
        self.assertEqual(json.loads(self.cli("", *args)), {
            "version": 1, "workspace": "lab", "requester": "one",
            "targets": [{"handle": "three", "running": True}, {"handle": "two", "running": False}]})
        self.start("b2", "two")
        self.policy.write_text('{"lab":["one","two"]}')
        self.assertEqual(json.loads(self.cli("", *args))["targets"], [{"handle": "two", "running": True}])
        view.write_text('[]')
        self.cli("", *args, code=3)
        view.write_text('["lab"]')
        self.end("a")
        self.cli("", *args, code=3)
        self.assertFalse(list(self.home.rglob("v1.sqlite3")))

    def test_operator_composer_rechecks_consent_and_writers(self):
        import os
        import pty
        import select
        view = self.policy.with_name("consultation-view.json")
        grant = self.policy.with_name("consultation-request.json")
        view.write_text('["lab"]')
        self.assertNotIn("can_request", json.loads(self.cli("", "overview", "--json"))["agents"][0])
        grant.write_text('{"lab":["one"]}')
        self.cli("a", "request", "one", code=3)
        self.cli("", "request", "one", code=3)
        self.assertEqual([a["handle"] for a in json.loads(self.cli("", "overview", "--json"))["agents"]
                          if a.get("can_request")], ["one"])

        def compose(confirm, change=lambda: None):
            master, slave = pty.openpty()
            with subprocess.Popen([sys.executable, CLI, "request", "one"], env=self.env,
                                  stdin=slave, stdout=slave, stderr=slave) as job:
                os.close(slave)
                def wait_for(marker):
                    buf = b""
                    while marker not in buf:
                        self.assertTrue(select.select([master], [], [], 5)[0], buf)
                        buf += os.read(master, 4096)
                try:
                    wait_for(b"Teammate number")
                    os.write(master, b"1\nCheck the diff?\n")
                    wait_for(b"Send?")
                    change()
                    os.write(master, confirm + b"\n\n")
                    return job.wait(timeout=10)
                finally:
                    os.close(master)
                    if job.poll() is None:
                        job.kill()

        self.assertEqual(compose(b"n"), 0)
        self.assertEqual(compose(b"y", lambda: grant.write_text("{}")), 3)
        grant.write_text('{"lab":["one"]}')
        self.assertEqual(compose(b"y", lambda: self.end("b")), 3)
        self.start("b2", "two")
        self.assertFalse(self.mail("b2", "receive")["messages"])
        self.assertEqual(compose(b"y"), 0)
        incoming, = self.mail("b2", "receive")["messages"]
        self.assertEqual(incoming["message"]["text"], "[Operator request] Check the diff?")
        cid = incoming["conversation"]
        def row():
            return json.loads(self.cli("", "overview", "--json"))["consultations"][0]
        self.assertEqual(row()["delivery"], "queued")
        self.mail("b2", "ack", cid, cid)
        self.assertEqual(row()["delivery"], "acknowledged")
        self.mail("b2", "reply", cid, "result", text="Reviewed")
        self.assertEqual(self.mail("a", "receive")["messages"][0]["message"]["text"], "Reviewed")

    def test_offline_delivery_and_crash_before_ack(self):
        self.end("b")
        question = self.mail("a", "send", "two", "q", text="Look?")
        self.assertEqual(question, self.mail("a", "send", "two", "q", text="Look?"))
        self.start("b2", "two")
        incoming = self.mail("b2", "receive")
        self.assertEqual(incoming["messages"][0]["message"]["id"], "q")
        # A separate consumer processes a delivery and crashes before ack.
        consumer = """
import json, os, subprocess, sys
cli = [sys.executable, sys.argv[1], 'consult']
message = json.loads(subprocess.check_output(cli + ['receive']))['messages'][0]
subprocess.run(cli + ['reply', message['conversation'], 'r'], input=b'Which part?', check=True)
os._exit(42)
"""
        crash = subprocess.run([sys.executable, "-c", consumer, CLI], capture_output=True, timeout=15,
                               env=dict(self.env, CLAUDE_CODE_SESSION_ID="b2", BOXSTEP_TERMINAL="b2"))
        self.assertEqual(crash.returncode, 42, crash.stderr)
        self.end("b2")
        self.start("b3", "two")
        self.assertEqual(self.mail("b3", "receive"), incoming)
        self.mail("b3", "reply", "q", "r", text="Which part?")
        self.mail("b3", "reply", "q", "r", text="Different", code=3)
        for _ in range(2):
            self.mail("b3", "ack", "q", "q")
        self.assertEqual(self.mail("b3", "receive")["messages"], [])
        self.mail("a", "reply", "q", "detail", text="The last one.")
        result = ("complete", "q", "out", "--artifact", "notes.md")
        done = self.mail("b3", *result, text="Looks good")
        self.end("b3")
        self.start("b4", "two")
        self.assertEqual(self.mail("b4", *result, text="Looks good"), done)
        self.assertEqual([m["sequence"] for m in done["messages"]], [1, 2, 3, 4])
        self.assertEqual([m["message"]["id"] for m in self.mail("a", "receive")["messages"]], ["r", "out"])
        self.mail("a", "cancel", "q", "late", text="Stop", code=3)

    def test_participants_and_workspace(self):
        self.start("c", "three")
        self.start("d", "remote", "elsewhere")
        self.mail("a", "send", "remote", "other", text="?", code=3)
        self.mail("a", "send", "two", "q", text="Review?")
        self.assertEqual(self.mail("c", "receive")["messages"], [])
        for args in [("show", "q"), ("ack", "q", "q"), ("reply", "q", "r"), ("send", "two", "q")]:
            self.mail("c", *args, text="read", code=3)
        self.mail("a", "ack", "q", "q", code=3)
        self.mail("a", "complete", "q", "x", text="ok", code=3)
        self.mail("b", "cancel", "q", "y", text="stop", code=3)
        self.end("b")
        for sid in ("b", "unknown", ""):
            self.mail(sid, "receive", code=3)
        self.policy.write_text('{"lab":["one"]}')
        self.mail("a", "show", "q", code=3)

    def test_contended_session_cannot_act_or_receive(self):
        self.end("b")
        self.start("replacement", "two")
        self.cli("b", "hook", "claude-code", text=json.dumps(
            dict(hook_event_name="SessionStart", session_id="b", agent_type="two", source="resume")))
        self.mail("a", "send", "two", "q", text="Review?")
        self.assertIn("held by session replacement", self.mail("b", "receive", code=3))
        self.mail("b", "complete", "q", "out", text="ok", code=3)
        self.assertEqual(len(self.mail("replacement", "receive")["messages"]), 1)

    def test_owner_reference_never_rules_or_closes(self):
        self.cli("a", "propose", text='{"question":"Publish?"}')
        args = ("send", "two", "q", "--thread")
        self.mail("a", *args, "9@1", text="?", code=3)
        self.mail("b", "send", "one", "q", "--thread", "1@1", text="?", code=3)
        self.mail("a", *args, "1@1", text="Review?")
        self.cli("a", "propose", "--thread", "1", text='{"question":"Publish now?"}')
        self.mail("a", "send", "two", "new", "--thread", "1@1", text="?", code=3)
        self.assertEqual(self.mail("b", "show", "q")["thread_status"], "stale")
        before = self.cli("a", "show", "1"), self.cli("a", "ready", "--json")
        self.mail("b", "reply", "q", "go", text="go 1")
        self.mail("b", "complete", "q", "done", text="go 1@2")
        self.assertEqual(before, (self.cli("a", "show", "1"), self.cli("a", "ready", "--json")))

    def test_cancel_complete_race(self):
        self.mail("a", "send", "two", "q", text="?")
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(self.cli, sid, "consult", kind, "q", kind, text="end", code=None)
                    for sid, kind in [("a", "cancel"), ("b", "complete")]]
            self.assertEqual(sorted(j.result() for j in jobs), [0, 3])
        self.assertEqual(len(self.mail("a", "show", "q")["messages"]), 2)
