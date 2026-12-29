"""BOX-36. No network, accounts, real agents or operator configuration."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "core/boxstep.py"
DESKTOP = ROOT / ".boxstep-bin/desktop"


def scenario(test, home, portable=True):
    home = Path(home).resolve()
    config = home / ".config/boxstep"
    config.mkdir(parents=True)
    adapters = home / "plugins"
    second = adapters / "local"
    second.mkdir(parents=True)
    (adapters / "claude-code").symlink_to(ROOT / "adapters/claude-code")
    (adapters / "boxstep").symlink_to(ROOT / "adapters/boxstep")
    roles = home / ".claude/agents"
    roles.mkdir(parents=True)
    (roles / "atlas.md").write_text("Review import history.")
    (config / "consultations.json").write_text('{"lab":["atlas","delta"]}')
    names = ["atlas", "delta"]
    (config / "identities.yaml").write_text(json.dumps({"identities": {
        name: {"name": name, "email": name + "@example.org"} for name in names}}))
    # The local adapter opts into a resolved snapshot. The provider has no command field.
    (second / "adapter.py").write_text("""
import portable
NAME = "local"
CAPABILITIES = ["repo.read"]
def roles(env):
    if "SNAPSHOT" not in env:
        return ["delta"]
    data = portable.resolve(env["SNAPSHOT"], "direct", None, None)
    return [{k: data[k] for k in ("role", "profile", "requires", "revision")}]
def launch(role, name): return "local-review", [role, name]
def caller_session(env): return env.get("LOCAL_SESSION")
def hook_events(payload): return [dict(payload, harness=NAME)]
""")
    (home / "boxstep-cli").mkdir()
    (home / "boxstep-cli/boxstep").symlink_to(CLI)
    env = {"HOME": str(home), "XDG_STATE_HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1",
           "BOXSTEP_ADAPTERS": str(adapters), "PATH": os.pathsep.join([str(home / "boxstep-cli"), str(home), os.environ["PATH"]]),
           "CLI": str(CLI)}
    if portable:
        path = home / "snapshot.json"
        path.write_text(json.dumps({"version": 1, "role": "delta", "instructions": "Review.",
                                    "standards": [{"name": "units", "text": "Use days."}],
                                    "requires": ["repo.read"], "profiles": {
                                        "direct": {"model": "local", "effort": "medium"}}}))
        env["SNAPSHOT"] = str(path)

    def cli(*args, sid="", text="", code=0):
        caller = {"CLAUDE_CODE_SESSION_ID" if sid == "a" else "LOCAL_SESSION": sid} if sid else {}
        p = subprocess.run([CLI, *args], env=dict(env, **caller), text=True, input=text,
                           capture_output=True, timeout=15)
        test.assertEqual(p.returncode, code, p.stderr)
        if not code and p.stdout.startswith("{"):
            return json.loads(p.stdout)

    def git(folder, *args):
        return subprocess.check_output(["git", *args], cwd=folder, env=env, text=True).strip()

    repo, other = home / "source", home / "review"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "-c", "user.name=Init", "-c", "user.email=i@example.org", "commit", "--allow-empty", "-qm", "base")
    git(repo, "worktree", "add", "-qb", "review", str(other))
    for binary, adapter in [("claude", "claude-code"), ("local-review", "local")]:
        program = home / binary
        program.write_text('#!/bin/sh\nset -e\ngit commit --allow-empty -qm fixture\nexec "$CLI" hook ' + adapter + '\n')
        program.chmod(0o755)

    def start(role, sid, folder, restart=False):
        args = [role] if restart else ["--role", role, "--in", folder, "--identity", role]
        plan = cli("launch", *args, "--bound", "--json")
        test.assertEqual(plan["folder"], str(folder))
        event = (dict(hook_event_name="SessionStart", session_id=sid, source="startup",
                      agent_type=role, cwd=str(folder)) if sid == "a" else
                 dict(event="SessionStarted", session_id=sid, role=role, source="startup", folder=str(folder)))
        subprocess.run(plan["run"], cwd=folder, env=dict(env, BOXSTEP_WORKSPACE="lab", BOXSTEP_TERMINAL=sid),
                       text=True, input=json.dumps(event), timeout=15, check=True)
        test.assertEqual(git(folder, "log", "-1", "--format=%an %cn"), role + " " + role)
        return plan["binding"]

    start("atlas", "a", repo)
    binding = start("delta", "b", other)
    if portable:
        resolved = cli("resolve", path, "--profile", "direct", "--harness", "local", "--json")
        test.assertEqual(binding["revision"], resolved["revision"])
    else:
        test.assertEqual(binding["profile"], "native")
    cli("consult", "send", "delta", "retention", sid="a", text="How long?")
    cli("consult", "reply", "retention", "clarify", sid="b", text="Which records?")
    cli("consult", "reply", "retention", "scope", sid="a", text="Imports only.")
    test.assertNotIn("consultations", cli("overview", "--json"))
    access = config / "consultation-view.json"
    access.write_text('["lab"]')
    row, = cli("overview", "--json")["consultations"]
    test.assertEqual(row["state"], "open")
    test.assertNotIn("Imports only.", json.dumps(row))
    cli("hook", "local", text=json.dumps(dict(event="SessionEnded", session_id="b")))
    test.assertEqual(start("delta", "c", other, True), binding)
    test.assertEqual(cli("consult", "receive", sid="c")["messages"][-1]["message"]["text"], "Imports only.")
    cli("consult", "complete", "retention", "done", "--artifact", "notes/window.md", sid="c", text="Thirty days.")
    key = row["key"]
    test.assertNotIn("consultations", cli("overview", "--json", sid="c"))
    cli("exchange", key, "--json", sid="a", code=3)
    access.write_text("[]")
    cli("exchange", key, "--json", code=3)
    access.write_text('["lab"]')
    result = cli("exchange", key, "--json")
    test.assertEqual((result["state"], result["count"]), ("completed", 4))
    test.assertEqual(cli("ready", "--json")["threads"], [])
    cli("propose", sid="a", text='{"question":"Approve retention?"}')
    test.assertEqual(len(cli("ready", "--json")["threads"]), 1)
    return env, key


def check_desktop(test, env, key):
    with subprocess.Popen([DESKTOP, "--live"], env=env,
                          stdout=subprocess.PIPE, text=True) as app:
        try:
            url = app.stdout.readline().strip()
            local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with local.open(url + "?exchange=" + key, timeout=12) as response:
                page = response.read()
            test.assertIn(b"Thirty days.", page)
            test.assertIn(b"notes/window.md", page)
        finally:
            app.kill()


class ExchangeTest(unittest.TestCase):
    def test_with_and_without_provider(self):
        for portable in (True, False):
            with self.subTest(portable=portable), tempfile.TemporaryDirectory() as home:
                env, key = scenario(self, home, portable)
                if DESKTOP.exists():
                    check_desktop(self, env, key)
