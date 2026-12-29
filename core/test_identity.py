"""Integration tests using a synthetic harness, the real CLI and disposable Git worktrees."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

CLI = Path(__file__).resolve().with_name("boxstep.py")


class IdentityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.env = {"HOME": str(self.home), "PATH": str(self.home) + os.pathsep + os.environ["PATH"],
                    "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "Inherited", "GIT_COMMITTER_NAME": "Inherited"}
        self.config = self.home / ".config/boxstep/identities.yaml"
        self.config.parent.mkdir(parents=True)
        self.data = {"identities": {"one": {"name": "One", "email": "one@example.org"},
                                    "two": {"name": "Two", "email": "two@example.org",
                                            "committer": {"name": "Builder", "email": "build@example.org"}}},
                     "workspaces": {str(self.home): "one"}}
        self.save()
        adapter = self.home / "adapters/demo"
        adapter.mkdir(parents=True)
        self.env["BOXSTEP_ADAPTERS"] = str(adapter.parent)
        (adapter / "adapter.py").write_text("""
NAME = "demo"
def roles(env): return ["sample"]
def launch(role, name): return "demo", [role, name]
def caller_session(env): return env.get("TEST_SESSION")
def hook_events(payload): return [dict(payload, harness=NAME)]
""")
        self.program = self.home / "demo"
        self.program.write_text('#!/bin/sh\nexec git commit --allow-empty -qm test\n')
        self.program.chmod(0o755)

    def save(self):
        self.config.write_text(json.dumps(self.data))

    def cli(self, *args, code=0, payload=None, env=None):
        result = subprocess.run([CLI, *args], env=env or self.env, capture_output=True, text=True,
                                input=json.dumps(payload) if payload else None, timeout=10)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout

    def plan(self, *args):
        return json.loads(self.cli("launch", "--role", "sample", "--in", self.home, *args, "--json"))

    def test_roster_identity_takes_precedence_over_workspace(self):
        edit = ("roster", "set", "member", "demo:sample")
        self.cli(*edit, "--identity", "two")
        launch = ("launch", "--role", "@member", "--in", self.home)
        plan = json.loads(self.cli(*launch, "--bound", "--json"))
        self.assertEqual(plan["identity"]["ref"], "two")
        self.cli(*launch, "--identity", "one", "--bound", "--json", code=3)
        self.cli(*edit)
        self.assertEqual(json.loads(self.cli(*launch, "--bound", "--json"))["identity"]["ref"], "one")

    def test_parallel_commits(self):
        def git(folder, *args):
            return subprocess.check_output(["git", *args], env=self.env, cwd=folder, text=True).strip()
        git(self.home, "init", "-q")
        git(self.home, "-c", "user.name=Init", "-c", "user.email=init@example.org", "commit", "-qm", "base", "--allow-empty")
        other = self.home / "other"
        git(self.home, "worktree", "add", "-qb", "other", str(other))
        before = git(self.home, "config", "--list")
        plans = [self.plan(), self.plan("--identity", "two")]
        self.assertNotIn("@example.org", json.dumps(plans))
        self.assertEqual(plans[1]["identity"]["origin"], "explicit")
        jobs = [subprocess.Popen(plan["run"], cwd=folder, env=self.env)
                for plan, folder in zip(plans, [self.home, other])]
        self.assertEqual([p.wait(timeout=15) for p in jobs], [0, 0])
        result = [git(d, "log", "-1", "--format=%an %ae %cn %ce") for d in [self.home, other]]
        self.assertEqual(result, ["One one@example.org One one@example.org", "Two two@example.org Builder build@example.org"])
        self.assertEqual(before, git(other, "config", "--list"))
        self.assertEqual(subprocess.check_output(["sh", "-c", "echo $GIT_AUTHOR_NAME"], env=self.env, text=True), "Inherited\n")

    def test_start_restart_drift_and_external_resume(self):
        self.program.write_text("""#!/bin/sh
echo '{"event":"SessionStarted","session_id":"s","role":"sample","source":"startup","folder":"%s"}' | "%s" hook demo
""" % (self.home, CLI))
        plan = self.plan("--identity", "two")
        subprocess.run(plan["run"], env=self.env, check=True, timeout=10)
        status = lambda: json.loads(self.cli("identity", "status", "sample"))
        self.assertEqual(status()["status"], "reported")
        self.assertEqual(status()["binding"]["ref"], "two")
        restart = ("launch", "sample", "--again", "--json")
        self.assertEqual(json.loads(self.cli(*restart))["identity"]["origin"], "instance")
        self.data["identities"]["two"]["name"] = "Revised"
        self.save()
        self.cli(*restart, code=3)
        self.assertEqual(status()["session"], "s")
        preview = json.loads(self.cli("identity", "preview", "sample"))
        self.assertTrue(preview["confirmation_required"])
        confirm = ("identity", "set", "sample", "two", "--confirm")
        self.cli(*confirm, "wrong", code=3)
        self.cli(*confirm, preview["revision"], env=dict(self.env, TEST_SESSION="s"), code=3)
        self.cli(*confirm, preview["revision"])
        self.assertEqual(json.loads(self.cli(*restart))["identity"]["revision"], preview["revision"])
        self.assertNotEqual(status()["binding"], status()["observed"])
        self.cli("hook", "demo", payload={"event": "SessionEnded", "session_id": "s", "reason": "other"})
        self.assertEqual(status()["status"], "inactive")
        self.assertEqual(json.loads(self.cli("launch", "sample", "--json"))["identity"]["ref"], "two")
        self.cli("hook", "demo", payload={"event": "SessionStarted", "session_id": "s", "source": "resume"})
        self.assertEqual(status()["status"], "unverified")
        self.assertEqual(status()["binding"]["ref"], "two")
        self.config.unlink()
        self.cli(*restart, code=3)

    def test_legacy_and_missing(self):
        self.assertEqual(json.loads(self.cli("identity", "list")), ["one", "two"])
        self.data["workspaces"][str(self.home)] = "missing"
        self.save()
        self.cli("launch", "--role", "sample", "--in", self.home, "--json", code=3)
        self.assertEqual(self.plan("--identity", "one")["identity"]["ref"], "one")
        self.config.unlink()
        self.assertEqual(self.plan()["run"][0], "demo")
        self.assertEqual(json.loads(self.cli("identity", "preview")), {"origin": "inherited"})
