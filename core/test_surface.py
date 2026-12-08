"""Tests for the surface contract. Run: python3 -m unittest core/test_surface.py

The contract's own tests run here against the fake surface; an adapter runs them beside its code.
"""
import glob
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fake_surface as fake  # noqa: E402
import surface  # noqa: E402

AGENT = {"pane": "a1", "id": "term-a1", "agent": True, "session_id": "s1", "status": "idle", "title": "dev",
         "place": "x / 1", "dir": "repo", "argv": ["agentx"], "screen": "one\ntwo\nthree\n"}
TERMINAL = {"pane": "t1", "id": "term-t1", "agent": False, "title": None, "place": "x / 2", "dir": "repo", "argv": ["sh"]}


class FakeConformance(surface.Conformance, unittest.TestCase):
    surface = fake

    def world(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = fake.make(os.path.join(tmp.name, "surface.json"), [AGENT, TERMINAL])
        return {"env": env, "absent": {}, "agent": "a1", "terminal": "t1", "gone": "z9",
                "inside": dict(env, BOXSTEP_FAKE_PANE="a1")}


class Fake(unittest.TestCase):
    """What the fake does beyond answering in the right shape, so a test can lean on it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = fake.make(os.path.join(tmp.name, "surface.json"), [AGENT, TERMINAL])

    def test_a_closed_pane_is_gone_and_neither_its_name_nor_its_id_is_given_again(self):
        first, _ = fake.open_terminal_beside(self.env)
        self.assertIsNone(fake.close(self.env, first["pane"]))
        self.assertNotIn(first["pane"], fake.pane_ids(self.env))
        second, _ = fake.open_terminal_beside(self.env)
        self.assertNotEqual(second["pane"], first["pane"])
        self.assertNotEqual(second["id"], first["id"])

    def test_a_terminal_beside_an_agent_is_in_its_folder_and_is_not_shown(self):
        made, _ = fake.open_terminal_beside(self.env, "a1")
        self.assertIsNone(fake.here(self.env))
        self.assertEqual([t["dir"] for t in fake.terminals(self.env) if t["pane"] == made["pane"]], ["repo"])
        pane, _ = fake.open_terminal(self.env)
        self.assertEqual(fake.here(self.env)["pane"], pane)  # a terminal of its own is shown

    def test_what_is_typed_reaches_only_an_agent_that_can_take_it(self):
        self.assertIsNone(fake.deliver(self.env, "a1", "go 3@1"))
        self.assertEqual(fake.deliver(self.env, "t1", "go 3@1"), "t1 holds no agent")
        blocked = fake.make(self.env["BOXSTEP_FAKE_SURFACE"], [dict(AGENT, status="blocked")])
        self.assertEqual(fake.deliver(blocked, "a1", "x"), "the agent in a1 is waiting on a prompt of its own: answer that first")
        self.assertEqual(fake.world(blocked)["typed"], [])

    def test_a_started_agent_holds_its_command_and_one_that_did_not_start_leaves_no_pane(self):
        pane, why = fake.start_agent(self.env, "agentx", ["--role", "dev"], "/code/app", "dev-app")
        self.assertIsNone(why)
        self.assertEqual(fake.pane_commands(self.env, [pane]), {pane: ["agentx", "--role", "dev"]})
        self.assertEqual([p["title"] for p in fake.panes(self.env) if p["pane"] == pane], ["dev-app"])
        env = fake.make(self.env["BOXSTEP_FAKE_SURFACE"], [AGENT], missing=["agentx"])
        self.assertEqual(fake.start_agent(env, "agentx", [], "/", "dev"), (None, "the fake surface could not start dev: agentx not found"))
        self.assertEqual(fake.pane_ids(env), ["a1"])

    def test_read_gives_the_last_lines_asked_for(self):
        self.assertEqual(fake.read(self.env, "a1", 2), ("two\nthree\n", None))


class Problems(unittest.TestCase):
    def module(self, **fns):
        return types.SimpleNamespace(**dict({"NAME": "x", "panes": lambda env: [], "pane_ids": lambda env: []}, **fns))

    def test_the_least_a_surface_can_be_is_a_name_its_agent_panes_and_every_pane(self):
        self.assertEqual(surface.problems(self.module()), [])
        self.assertEqual(surface.problems(types.SimpleNamespace(NAME="", pane_ids=lambda env: [])),
                         ["NAME is not a name", "panes is missing: core lists a surface through it"])
        self.assertEqual(surface.problems(types.SimpleNamespace(NAME="x", panes=lambda env: [])),
                         ["panes needs pane_ids or pane_sessions"])

    def test_a_function_core_only_calls_beside_another_needs_that_other(self):
        self.assertEqual(surface.problems(self.module(open_terminal_beside=lambda env, pane=None: None)),
                         ["open_terminal_beside needs focus"])
        self.assertEqual(surface.problems(self.module(terminal_ids=lambda env: [])), ["terminal_ids needs terminals"])
        self.assertEqual(surface.problems(self.module(pane_commands=lambda env, panes: {})), ["pane_commands needs pane_sessions"])

    def test_a_function_must_take_what_core_passes(self):
        said = surface.problems(self.module(read=lambda env: None, focus="w1"))
        self.assertEqual([s.split(":")[0] for s in said], ["focus is not a function", "read can't be called as core calls it"])

    def test_an_answer_of_the_wrong_shape_is_named(self):
        row = {"pane": "p1", "session_id": None, "status": "idle", "title": None, "place": None, "dir": None}
        self.assertEqual(surface.shape("panes", [row]), [])
        self.assertEqual(surface.shape("panes", [dict(row, status=None)]), ["status is None"])
        self.assertEqual(surface.shape("panes", [row, row]), ["a pane is listed twice"])
        self.assertEqual(surface.shape("terminals", [{"pane": "p1"}]), [])
        self.assertEqual(surface.shape("terminals", [{"pane": "p1", "id": 4}]), ["id is 4"])
        self.assertEqual(surface.shape("focus", ""), ["not None or a reason: ''"])
        self.assertEqual(surface.shape("read", (None, None)), ["neither an answer nor a reason"])
        self.assertEqual(surface.shape("start_agent", ("p1", "dev started, but it could not be shown")), [])
        self.assertEqual(surface.shape("open_terminal_beside", ("p1", None)), ["not a pane: 'p1'"])
        self.assertRaises(ValueError, surface.shape, "resize", None)


class Shipped(unittest.TestCase):
    def test_every_surface_adapter_in_this_checkout_meets_the_contract(self):
        seen = 0
        for path in sorted(glob.glob(os.path.join(os.path.dirname(HERE), "adapters", "*", "adapter.py"))):
            spec = importlib.util.spec_from_file_location("shipped_adapter_%d" % seen, path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            if surface.is_surface(module):
                seen += 1
                self.assertEqual(surface.problems(module), [], path)
        self.assertTrue(seen)


class Core(unittest.TestCase):
    """boxstep's command line with the fake as its only surface."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        adapters = os.path.join(self.tmp.name, "adapters")
        os.makedirs(os.path.join(adapters, "fake"))
        os.symlink(os.path.join(HERE, "fake_surface.py"), os.path.join(adapters, "fake", "adapter.py"))
        os.symlink(os.path.join(os.path.dirname(HERE), "adapters", "claude-code"), os.path.join(adapters, "claude-code"))
        self.env = dict(fake.make(os.path.join(self.tmp.name, "surface.json"), [dict(AGENT, session_id=None), TERMINAL]),
                        HOME=self.tmp.name, PATH="/usr/bin:/bin", BOXSTEP_ADAPTERS=adapters,
                        XDG_STATE_HOME=os.path.join(self.tmp.name, "state"),
                        XDG_CACHE_HOME=os.path.join(self.tmp.name, "cache"))

    def boxstep(self, *args, stdin=None, **env):
        return subprocess.run([sys.executable, os.path.join(HERE, "boxstep.py"), *args], input=stdin,
                              capture_output=True, text=True, env=dict(self.env, **env))

    def test_a_session_is_listed_in_the_pane_it_started_in_beside_the_surfaces_terminals(self):
        started = self.boxstep("hook", "claude-code", BOXSTEP_FAKE_PANE="a1", stdin=json.dumps(
            {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup", "agent_type": "dev"}))
        self.assertEqual(started.returncode, 0, started.stderr)
        doc = json.loads(self.boxstep("agents", "--json").stdout)
        self.assertEqual(doc["surface"], "fake")
        self.assertEqual([(r["handle"], r["state"], r["surface"], r["pane"], r["observed"], r["place"]) for r in doc["agents"]],
                         [("dev", "live", "fake", "a1", "idle", "x / 1")])
        self.assertEqual([(r["state"], r["pane"], r["id"], r["title"]) for r in doc["terminals"]],
                         [("terminal", "t1", "term-t1", "repo")])
        self.assertIsNone(fake.close(self.env, "a1"))
        doc = json.loads(self.boxstep("agents", "--json").stdout)
        self.assertEqual([(r["handle"], r["pane"]) for r in doc["agents"]], [("dev", None)])

    def test_with_the_surface_out_of_reach_the_agents_are_still_listed_without_panes(self):
        self.boxstep("hook", "claude-code", BOXSTEP_FAKE_PANE="a1", stdin=json.dumps(
            {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup", "agent_type": "dev"}))
        doc = json.loads(self.boxstep("agents", "--json", BOXSTEP_FAKE_SURFACE="").stdout)
        self.assertIsNone(doc["surface"])
        self.assertEqual([(r["handle"], r["state"], r["pane"]) for r in doc["agents"]], [("dev", "live", None)])
        self.assertEqual(doc["terminals"], [])


if __name__ == "__main__":
    unittest.main()
