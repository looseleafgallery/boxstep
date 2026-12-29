"""Public CLI and two harnesses in a disposable home. Never starts a real agent."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
CLI = HERE.parents[1] / "core/boxstep.py"


class CodexTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": tmp.name + os.pathsep + os.defpath,
                    "CODEX_HOME": str(self.home / "codex home"), "BOXSTEP_WORKSPACE": "lab",
                    "BOXSTEP_TERMINAL": "1", "GIT_CONFIG_NOSYSTEM": "1"}
        self.roles = self.home / ".config/boxstep/codex"
        self.roles.mkdir(parents=True)
        self.md = self.roles / "review.md"
        self.md.write_text("Private role instructions.\n")
        self.hooks = Path(self.env["CODEX_HOME"]) / "hooks.json"
        self.hooks.parent.mkdir()
        shutil.copyfile(HERE / "hooks.json", self.hooks)
        (self.home / "boxstep").symlink_to(CLI)
        (self.home / "python3").symlink_to(sys.executable)
        self.codex = self.home / "codex"
        self.codex.write_text("""#!/bin/sh
set -e
test "$#" = 0
printf '%s' "$START" | boxstep hook codex
CODEX_THREAD_ID="$THREAD" boxstep whoami --json > "$HOME/who"
""")
        self.codex.chmod(0o755)

    def cli(self, *args, env=None, text="", code=0):
        p = subprocess.run([CLI, *args], cwd=self.home, env=env or self.env, text=True,
                           input=text, capture_output=True, timeout=12)
        self.assertEqual(p.returncode, code, p.stderr)
        if code:
            self.assertFalse(p.stdout)
            return p.stderr
        return json.loads(p.stdout) if p.stdout.startswith("{") else p.stdout

    def plan(self, code=0):
        return self.cli("launch", "--role", "codex:review", "--in", self.home, "--bound", "--json", code=code)

    def hook(self, env, event, sid="cx", **fields):
        return self.cli("hook", "codex", env=env, text=json.dumps(
            dict(fields, session_id=sid, hook_event_name=event, cwd=str(self.home))))

    def start(self, plan, sid="cx"):
        self.assertNotIn("Private role", json.dumps(plan))
        env = dict(self.env, THREAD=sid, START=json.dumps(dict(session_id=sid, hook_event_name="SessionStart",
                                                   source="startup", cwd=str(self.home))))
        # The CLI assigns the thread ID to shell tools after it starts.
        result = subprocess.run(plan["run"], input="", cwd=self.home, env=env, text=True,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads((self.home / "who").read_text())["writer"])
        return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]

    def managed(self, sid="cx"):
        return dict(self.env, BOXSTEP_CODEX_ROLE="review", CODEX_THREAD_ID=sid,
                    BOXSTEP_CODEX_REVISION=self.plan()["binding"]["revision"])

    def test_lifecycle_and_restart(self):
        self.assertEqual(self.start(self.plan()), self.md.read_text())
        env = self.managed()
        self.assertEqual(self.cli("whoami", "--json", env=env)["session_id"], "codex-cx")
        self.cli("propose", text='{"question":"Release?"}', env=env)
        self.hook(env, "UserPromptSubmit", agent_id="child", prompt="go 1")
        self.hook(env, "Stop", last_assistant_message="go 1")
        self.hook(env, "UserPromptSubmit", prompt="Notes\ngo 1")
        self.assertEqual(len(self.cli("ready", "--json")["threads"]), 1)
        self.hook(env, "UserPromptSubmit", prompt="go 1@1")
        self.assertEqual(self.cli("ready", "--json")["threads"], [])
        self.hook(env, "SessionEnd")
        self.assertFalse(self.cli("whoami", "--json", env=env)["writer"])
        restart = ("launch", "review", "--bound", "--json")
        self.start(self.cli(*restart), "next")
        self.assertEqual(self.cli("whoami", "--json", env=self.managed("next"))["handle"], "review")
        self.md.write_text("Changed.")
        self.assertIn("binding changed", self.cli("launch", "review", "--again", "--bound", "--json", code=3))

    def test_disabled_and_preflight(self):
        self.hook(self.env, "SessionStart", source="startup")
        env = self.managed()
        self.hook(env, "SessionStart", source="fork")
        self.hook(env, "SessionStart", source="startup", agent_id="sub")
        self.md.write_text("Changed.")
        self.assertFalse(self.hook(env, "SessionStart", source="startup")["continue"])
        self.assertEqual(self.cli("overview", "--json")["agents"], [])
        self.hooks.write_text("{}")
        self.assertIn("hooks", self.plan(code=3))
        self.md.unlink()
        self.assertEqual(self.cli("roles", "--json")["roles"], [])

    def test_portable(self):
        self.md.unlink()
        snapshot = self.roles / "review.json"
        data = {"version": 1, "role": "review", "instructions": "Review imports.",
                "profiles": {"direct": {"model": "external", "effort": "high"}},
                "requires": ["repo.read"], "standards": [{"name": "units", "text": "Use days."}]}
        snapshot.write_text(json.dumps(data))
        plan = self.plan()
        resolved = self.cli("resolve", snapshot, "--profile", "direct", "--harness", "codex", "--json")
        self.assertEqual(plan["binding"]["revision"], resolved["revision"])
        self.assertEqual(self.start(plan), "Review imports.\n\n## units\nUse days.")
        data["requires"] = ["unknown"]
        snapshot.write_text(json.dumps(data))
        self.assertIn("lacks unknown", self.plan(code=3))

    def test_collision_and_consultation(self):
        other = self.home / ".claude/agents/review.md"
        other.parent.mkdir(parents=True)
        other.write_text("Native")
        self.assertEqual(self.cli("roles", "--json")["roles"], ["claude-code:review", "codex:review"])
        claude = dict(self.env, CLAUDE_CODE_SESSION_ID="cx", BOXSTEP_TERMINAL="2")

        def event(kind):
            self.cli("hook", "claude-code", env=claude, text=json.dumps(dict(
                hook_event_name=kind, session_id="cx", agent_type="review", source="startup")))
        event("SessionStart")
        event("SessionEnd")
        self.start(self.plan())
        env = self.managed()
        self.assertEqual(self.cli("whoami", "--json", env=env)["handle"], "review.2")
        event("SessionStart")
        (self.roles.parent / "consultations.json").write_text('{"lab":["review","review.2"]}')
        self.cli("consult", "send", "review.2", "check", env=claude, text="Review?")
        self.hook(env, "SessionEnd")
        self.start(self.cli("launch", "review.2", "--bound", "--json"), "next")
        replacement = self.managed("next")
        inbox = self.cli("consult", "receive", env=replacement)
        self.assertEqual(inbox["messages"][0]["message"]["text"], "Review?")
        self.cli("consult", "complete", "check", "done", env=replacement, text="Reviewed.")
        self.assertEqual(self.cli("consult", "receive", env=claude)["messages"][0]["message"]["text"], "Reviewed.")

    def test_setup_preserves_other_hooks_and_never_changes_trust(self):
        other = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "other"}]}]}}
        self.hooks.write_text(json.dumps(other))

        def setup(*args):
            return subprocess.run([sys.executable, HERE / "setup.py", *args], capture_output=True,
                                  text=True, env=self.env, timeout=10)
        self.assertEqual(setup().returncode, 0)
        self.assertEqual(json.loads(self.hooks.read_text()), other)
        self.assertEqual(setup("--apply").returncode, 0)
        first = self.hooks.read_bytes()
        self.assertEqual(json.loads(first)["hooks"]["Stop"][0], other["hooks"]["Stop"][0])
        self.assertEqual(setup("--apply").returncode, 0)
        self.assertEqual(first, self.hooks.read_bytes())
        self.assertEqual(list(self.hooks.parent.iterdir()), [self.hooks])
        self.hooks.write_text("{")
        self.assertNotEqual(setup("--apply").returncode, 0)
        self.assertEqual(self.hooks.read_text(), "{")
