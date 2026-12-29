"""BOX-30 exercises the public CLI against two disposable harnesses, without a role repo."""
import json
import os
from pathlib import Path
import py_compile
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().with_name("boxstep.py")


class CatalogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.adapters = self.home / "adapters"
        self.env = {"HOME": str(self.home), "BOXSTEP_ADAPTERS": str(self.adapters),
                    "XDG_STATE_HOME": str(self.home / "state"), "PATH": os.defpath}

    def harness(self, dirname, name, roles, capabilities=()):
        folder = self.adapters / dirname
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "adapter.py").write_text(f"""
NAME = {name!r}
CAPABILITIES = {capabilities!r}
def roles(env): return {roles!r}
def launch(role, name): return NAME, [role, name]
def hook_events(payload): return [dict(payload, harness=NAME)]
def caller_session(env): return env.get("TEST_SESSION")
""")

    def cli(self, *args, event=None, refused=False):
        p = subprocess.run([sys.executable, "-B", CLI, *args], env=self.env, capture_output=True,
                           text=True, input=json.dumps(event) if event else None, timeout=10)
        self.assertEqual(p.returncode, 3 if refused else 0, p.stderr)
        if refused:
            self.assertEqual(p.stdout, "")
            return p.stderr
        return json.loads(p.stdout) if "--json" in args else p.stdout

    def new(self, selector, refused=False):
        return self.cli("launch", "--role", selector, "--in", self.home, "--json", refused=refused)

    def test_portable_snapshot(self):
        self.harness("a", "local", ["native"], ["repo.read"])
        self.harness("b", "other", ["different"])
        path = self.home / "snapshot.json"
        data = {"version": 1, "role": "cartographer", "instructions": "Review maps.",
                "requires": ["repo.read"], "standards": [{"name": "scale", "text": "Use meters."}],
                "profiles": {"direct": {"model": "large", "effort": "high"},
                             "dispatched": {"model": "small", "effort": "low"}}}

        def resolve(profile="direct", harness="local", refused=False):
            path.write_text(json.dumps(data))
            return self.cli("resolve", path, "--profile", profile, "--harness", harness, "--json", refused=refused)

        first = resolve()
        self.assertEqual(first, resolve())
        self.assertEqual(first["defaults"], data["profiles"]["direct"])
        self.assertEqual(resolve("dispatched")["defaults"], data["profiles"]["dispatched"])
        self.assertIn("other lacks repo.read", resolve(harness="other", refused=True))
        self.assertIn("missing portable profile", resolve("unknown", refused=True))
        data["standards"][0]["text"] = "Use feet."
        changed = resolve()
        self.assertEqual({k for k in first if first[k] != changed[k]}, {"revision", "standards"})
        self.assertNotEqual(first["standards"][0]["revision"], changed["standards"][0]["revision"])
        self.assertEqual(self.new("native")["run"], ["local", "native", "native"])

    def test_portable_data_cannot_configure_execution(self):
        path = self.home / "snapshot.json"
        marker = self.home / "executed"
        command = "touch " + str(marker)
        data = {"version": 1, "role": "sample", "instructions": command,
                "requires": [], "standards": [], "profiles": {"direct": {"model": "x", "effort": "y"}}}
        args = ("resolve", path, "--profile", "direct", "--json")
        path.write_text(json.dumps(data))
        self.assertEqual(self.cli(*args)["role"], "sample")
        for obj, key in [(data, "command"), (data, "identity"), (data, "capabilities"),
                         (data["profiles"]["direct"], "credentials"), (data, "path")]:
            obj[key] = command
            path.write_text(json.dumps(data))
            self.cli(*args, refused=True)
            del obj[key]
        path.write_text('{"role":"shadow",' + json.dumps(data)[1:])
        self.assertIn("duplicate", self.cli(*args, refused=True))
        self.assertFalse(marker.exists())

    def test_order_independent_and_qualified_only_on_collision(self):
        for first, second in (("left", "right"), ("right", "left")):
            self.harness("a", first, ["sample"])
            self.harness("b", second, ["sample"])
            self.assertEqual(self.cli("roles", "--json"),
                             {"version": 1, "roles": ["left:sample", "right:sample"]})
            self.assertIn("choose left:sample or right:sample", self.new("sample", refused=True))
            for source in ("left", "right"):
                self.assertEqual(self.new(source + ":sample")["run"], [source, "sample", "sample"])
            self.assertIn("missing:sample", self.new("missing:sample", refused=True))

    def test_unique_legacy_responses(self):
        self.harness("a", "left", ["sample"])
        self.assertEqual(self.cli("roles", "--json"), {"version": 1, "roles": ["sample"]})
        expected = {"version": 1, "run": ["left", "sample", "sample"], "handle": None,
                    "workspace": None, "folder": str(self.home)}
        self.assertEqual(self.new("sample"), expected)
        self.assertEqual(self.new("left:sample"), expected)

    def test_restart_refuses_a_missing_or_incapable_previous_harness(self):
        self.harness("a", "left", ["sample"])
        self.harness("b", "right", ["sample"])
        self.cli("hook", "right", event={"event": "SessionStarted", "session_id": "demo", "role": "sample",
                                         "folder": str(self.home), "source": "startup"})
        before = self.cli("overview", "--json")
        self.assertEqual(before["agents"][0]["session"], "demo")
        again = ("launch", "sample", "--again", "--json")
        self.assertEqual(self.cli(*again)["run"][0], "right")
        self.harness("b", "right", [])
        self.assertIn("refusing to switch", self.cli(*again, refused=True))
        role = {"role": "sample", "revision": "r7", "requires": ["repo.read"]}
        self.harness("b", "right", [role])
        self.assertIn("lacks repo.read", self.cli(*again, refused=True))
        self.assertIn("lacks repo.read", self.new("right:sample", refused=True))
        self.harness("b", "right", [role], ["repo.read"])
        self.assertEqual(self.cli(*again)["run"][0], "right")
        self.assertEqual(self.cli("overview", "--json"), before)

    def test_a_qualified_new_role_does_not_take_over_an_idle_instance(self):
        self.harness("a", "left", ["sample"])
        self.harness("b", "right", ["sample"])
        surface = self.adapters / "surface"
        surface.mkdir()
        (surface / "adapter.py").write_text("""
NAME = "surface"
def placement(env): return {"surface": NAME, "pane": env["PANE"]}
def meant_new(env): return env.get("SELECTION")
def pane_ids(env): return None
""")
        self.env.update(PANE="1", TEST_SESSION="old")
        self.cli("hook", "left", event={"event": "SessionStarted", "role": "sample", "session_id": "old"})
        self.cli("propose", event={"question": "Keep this open?"})
        self.cli("hook", "left", event={"event": "SessionEnded", "session_id": "old", "reason": "other"})
        self.env.update(PANE="2", TEST_SESSION="new", SELECTION="right:sample")
        self.cli("hook", "right", event={"event": "SessionStarted", "role": "sample", "session_id": "new"})
        overview = self.cli("overview", "--json")
        self.assertEqual([(a["handle"], a["session"]) for a in overview["agents"]],
                         [("sample", None), ("sample.2", "new")])
        self.assertEqual(overview["threads"][0]["agent"], "sample")

    def test_duplicate_source_names_cannot_identify_the_previous_harness(self):
        self.harness("a", "same", ["sample"])
        self.harness("b", "same", ["other"])
        self.assertIn("duplicate harness", self.new("same:sample", refused=True))

    def test_bad_entries_never_yield_a_launch(self):
        for entries in ("sample", ["left:sample"], [None], ["sample", "sample"],
                        [{"role": "sample", "requires": "repo.read"}],
                        [{"role": "sample", "revision": 5}], [{"role": "sample", "require": []}]):
            with self.subTest(entries=entries):
                self.harness("a", "left", entries)
                self.cli("roles", "--json", refused=True)
                self.new("sample", refused=True)

    def offer(self, source, profile="local", revision="r1", tools=("repo.read",)):
        self.harness(source, source, [{"role": "sample", "profile": profile, "revision": revision,
                                       "requires": ["repo.read"]}], tools)
        binary = self.home / source
        binary.write_text(f'#!/bin/sh\nexec "{CLI}" hook {source}\n')
        binary.chmod(0o755)
        self.env["PATH"] = str(self.home) + os.pathsep + os.defpath

    def bound(self, source, *args, refused=False):
        return self.cli("launch", "--role", source + ":sample", "--in", self.home,
                        *args, "--bound", "--json", refused=refused)

    def status(self, handle="sample"):
        return self.cli("binding", handle, "--json")

    def test_roster_keeps_members_separate_and_pins_picker_and_restart(self):
        self.offer("left")
        self.offer("right")
        for name in ("first", "second"):
            self.cli("roster", "set", name, "left:sample")
        self.assertEqual(self.cli("roster", "show", "first", "--json"), {"selector": "left:sample"})
        menu = self.cli("roles", "--bound", "--json")
        self.assertEqual(menu["roles"], ["left:sample", "right:sample", "@first", "@second"])
        digest = menu["fingerprints"][2]
        for name, handle in (("first", "first"), ("second", "second"), ("first", "first.2")):
            plan = self.cli("launch", "--role", "@" + name, "--in", self.home, "--expect", digest,
                            "--bound", "--json")
            event = {"event": "SessionStarted", "session_id": handle, "role": "sample", "source": "startup",
                     "folder": str(self.home)}
            subprocess.run(plan["run"], env=self.env, input=json.dumps(event), text=True, check=True, timeout=10)
            self.assertEqual(self.status(handle)["member"], name)
            self.assertEqual(self.status(handle)["observed"], plan["binding"])
        self.cli("roster", "set", "first", "right:sample")
        self.assertIn("role changed", self.cli("launch", "--role", "@first", "--in", self.home,
                      "--expect", digest, "--bound", "--json", refused=True))
        self.cli("roster", "remove", "first")
        self.assertNotIn("first", self.cli("roster", "list", "--json"))
        restart = self.cli("launch", "first", "--again", "--bound", "--json")
        self.assertEqual(restart["binding"]["harness"], "left")
        self.assertEqual(restart["member"], "first")
        self.cli("hook", "left", event={"event": "SessionEnded", "session_id": "second"})
        self.cli("hook", "left", event=dict(event, session_id="plain"))
        self.assertEqual(self.status()["session"], "plain")

    def test_roster_rejects_unqualified_roles_and_agent_edits(self):
        self.offer("left")
        self.cli("roster", "set", "member", "sample", refused=True)
        self.cli("roster", "set", "member", "right:sample", refused=True)
        self.env["TEST_SESSION"] = "agent"
        self.assertIn("only the operator", self.cli("roster", "set", "member", "left:sample", refused=True))

    def test_bound_launch_is_read_only_until_the_matching_writer_registers(self):
        self.offer("left")
        self.offer("right", "careful", "r2")
        self.bound("left")  # abandon this plan
        self.assertFalse(self.cli("overview", "--json")["agents"])
        plans = [self.bound(name) for name in ("left", "right")]
        jobs = [subprocess.Popen(plan["run"], env=self.env, stdin=subprocess.PIPE, text=True) for plan in plans]
        try:
            for i in (1, 0):
                jobs[i].communicate(json.dumps({"event": "SessionStarted", "session_id": str(i), "role": "sample",
                                                "source": "startup", "folder": str(self.home)}), timeout=10)
                self.assertEqual(jobs[i].returncode, 0)
        finally:
            for job in jobs:
                if job.poll() is None:
                    job.kill()
                    job.wait()
        for handle, i in (("sample", 1), ("sample.2", 0)):
            result = self.status(handle)
            self.assertEqual(result["session"], str(i))
            self.assertEqual(result["binding"], plans[i]["binding"])
            self.assertEqual(result["observed"], result["binding"])
        self.assertEqual(self.status()["binding"], {"role": "sample", "source": "right", "harness": "right",
                                                      "revision": "r2", "profile": "careful", "requires": ["repo.read"]})

    def test_picker_snapshot_and_restart_drift(self):
        self.offer("left")
        digest, = self.cli("roles", "--bound", "--json")["fingerprints"]
        plan = self.bound("left", "--expect", digest)
        subprocess.run(plan["run"], env=self.env, check=True, text=True, timeout=10,
                       input=json.dumps({"event": "SessionStarted", "session_id": "s", "role": "sample",
                                         "source": "startup", "folder": str(self.home)}))
        restart = ("launch", "sample", "--again", "--bound", "--json")
        self.assertEqual(self.cli(*restart)["binding"], plan["binding"])
        # Reproduce a same-size edit within the bytecode cache's timestamp resolution.
        adapter = self.adapters / "left" / "adapter.py"
        stamp = adapter.stat().st_mtime_ns
        py_compile.compile(str(adapter), doraise=True,
                           invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
        self.offer("left", revision="r2")
        os.utime(adapter, ns=(stamp, stamp))
        self.assertIn("role changed", self.bound("left", "--expect", digest, refused=True))
        self.assertIn("binding changed", self.cli(*restart, refused=True))
        self.assertEqual(self.status()["session"], "s")
        confirm = ("binding", "sample", "--confirm")
        self.cli(*confirm, digest, "--json", refused=True)
        new = self.status()["fingerprint"]
        self.env["TEST_SESSION"] = "s"
        self.cli(*confirm, new, "--json", refused=True)
        del self.env["TEST_SESSION"]
        self.cli(*confirm, new, "--json")
        self.assertEqual(self.status()["observed"]["revision"], "r1")
        self.assertEqual(self.cli(*restart)["binding"]["revision"], "r2")
        self.offer("left", profile="changed", revision="r2")
        self.assertIn("binding changed", self.cli(*restart, refused=True))
        self.offer("left", tools=())
        self.assertIn("lacks repo.read", self.cli(*restart, refused=True))
        self.offer("right")
        (self.adapters / "left" / "adapter.py").unlink()
        self.assertIn("refusing to switch", self.cli(*restart, refused=True))
        self.assertEqual(self.status()["session"], "s")


    def test_external_legacy_instance_and_missing_executable(self):
        self.offer("left")
        self.cli("hook", "left", event={"event": "SessionStarted", "session_id": "external", "role": "sample",
                                         "source": "startup", "folder": str(self.home)})
        self.assertIsNone(self.status()["binding"])
        restart = ("launch", "sample", "--again", "--bound", "--json")
        self.assertEqual(self.cli(*restart)["binding"]["harness"], "left")
        self.assertIsNone(self.status()["binding"])
        (self.home / "left").unlink()
        self.assertIn("left could not be run", self.cli(*restart, refused=True))
        self.assertEqual(self.status()["session"], "external")
