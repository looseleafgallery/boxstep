"""Tests for boxstep's own host as a surface. Run: python3 -m unittest adapters/boxstep/test_adapter.py

The host is stood in for by a script that prints what `boxstep-host ctl list` prints and writes
down the words it was called with.
"""
import importlib.util
import json
import os
import stat
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("boxstep_surface", os.path.join(HERE, "adapter.py"))
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)

LIST = {"view": 3, "workspaces": [
    {"name": "api", "folder": "/home/u/src/api", "terminals": [
        {"id": 1, "pid": 100, "name": "sh", "title": "", "session": None},
        {"id": 3, "pid": 102, "name": "claude", "title": "dev", "session": "s1"},
    ]},
    {"name": "notes", "folder": "/home/u/notes", "terminals": [
        {"id": 4, "pid": 103, "name": "zsh", "title": "u@host: ~/notes", "session": None},
    ]},
]}


class SurfaceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.calls = os.path.join(self.tmp, "calls")
        self.host(json.dumps(LIST))
        self.env = {"BOXSTEP_HOST_BIN": os.path.join(self.tmp, "boxstep-host"), "BOXSTEP_TERMINAL": "1",
                    "BOXSTEP_WORKSPACE": "api", "BOXSTEP_WORKSPACE_FOLDER": "/home/u/src/api", "PATH": "/usr/bin:/bin"}

    def host(self, prints, code=0):
        path = os.path.join(self.tmp, "boxstep-host")
        with open(path, "w") as f:
            f.write("#!/bin/sh\necho \"$@\" >> '%s'\ncat <<'END'\n%s\nEND\nexit %d\n" % (self.calls, prints, code))
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)

    def called(self):
        with open(self.calls) as f:
            return f.read().splitlines()

    def test_placement_is_the_terminal_the_caller_runs_in(self):
        self.assertEqual(adapter.placement(self.env), {"surface": "boxstep", "pane": "1"})
        self.assertIsNone(adapter.placement({}))

    def test_the_workspace_is_the_one_the_caller_runs_in(self):
        self.assertEqual(adapter.workspace(self.env), {"name": "api", "folder": "/home/u/src/api"})
        self.assertIsNone(adapter.workspace({}))
        self.assertIsNone(adapter.workspace({"BOXSTEP_WORKSPACE": "api"}))  # a stray variable, outside the host

    def test_a_terminal_says_which_agent_it_was_started_for(self):
        self.assertEqual(adapter.meant(dict(self.env, BOXSTEP_AGENT="dev.2")), "dev.2")
        self.assertIsNone(adapter.meant(dict(self.env, BOXSTEP_AGENT="")))
        self.assertIsNone(adapter.meant(self.env))
        self.assertIsNone(adapter.meant({"BOXSTEP_AGENT": "dev.2"}))  # a stray variable, outside the host
        self.assertEqual(adapter.meant_new(dict(self.env, BOXSTEP_NEW_AGENT="dev")), "dev")
        self.assertIsNone(adapter.meant_new(dict(self.env, BOXSTEP_NEW_AGENT="")))
        self.assertIsNone(adapter.meant_new({"BOXSTEP_NEW_AGENT": "dev"}))

    def test_every_terminal_is_listed_with_the_session_the_host_was_told_of(self):
        self.assertEqual(adapter.pane_sessions(self.env), {"1": None, "3": "s1", "4": None})
        self.assertEqual(adapter.pane_ids(self.env), ["1", "3", "4"])
        self.assertEqual(self.called()[0], "ctl list")

    def test_a_terminal_with_a_session_is_an_agent_pane(self):
        self.assertEqual(adapter.panes(self.env), [{
            "pane": "3", "session_id": "s1", "status": "unknown", "title": "dev",
            "place": "api", "workspace": "api", "dir": "api"}])

    def test_an_agent_panes_status_is_what_the_host_holds_and_a_guess_ends_in_a_question_mark(self):
        doc = json.loads(json.dumps(LIST))
        doc["workspaces"][0]["terminals"][1].update(status="blocked", guessed=False)
        self.host(json.dumps(doc))
        self.assertEqual(adapter.panes(self.env)[0]["status"], "blocked")
        doc["workspaces"][0]["terminals"][1].update(status="idle", guessed=True)
        self.host(json.dumps(doc))
        self.assertEqual(adapter.panes(self.env)[0]["status"], "idle?")

    def test_the_host_is_told_what_a_session_is_doing(self):
        adapter.activity(self.env, "3", "s1", "working")
        self.assertEqual(self.called(), ["ctl status 3 s1 working"])

    def test_the_rest_are_terminals_but_for_the_callers_own(self):
        self.assertEqual(adapter.terminals(self.env), [{
            "pane": "4", "id": "4", "title": "u@host: ~/notes", "place": "notes", "workspace": "notes", "dir": "notes"}])
        other = dict(self.env, BOXSTEP_TERMINAL="4")
        self.assertEqual([t["pane"] for t in adapter.terminals(other)], ["1"])
        self.assertEqual(adapter.terminals(other)[0]["title"], "sh")  # no title: the program's name

    def test_here_is_the_terminal_in_view_or_the_one_named(self):
        self.assertEqual(adapter.here(self.env), {"pane": "3", "id": "3"})
        self.assertEqual(adapter.here(self.env, "4"), {"pane": "4", "id": "4"})
        self.assertIsNone(adapter.here(self.env, "9"))

    def test_the_host_is_told_which_session_a_terminal_holds_and_when_it_holds_none(self):
        adapter.session_in(self.env, "3", "s2")
        adapter.session_in(self.env, "3", None)
        self.assertEqual(self.called(), ["ctl agent 3 s2", "ctl agent 3"])

    def test_a_caller_in_a_plain_terminal_is_answered_while_a_host_runs(self):
        env = {k: v for k, v in self.env.items() if not k.startswith("BOXSTEP_") or k == "BOXSTEP_HOST_BIN"}
        self.assertIsNone(adapter.placement(env))
        self.assertTrue(adapter.usable(env))
        self.assertEqual(adapter.pane_sessions(env), {"1": None, "3": "s1", "4": None})
        self.assertEqual([p["pane"] for p in adapter.panes(env)], ["3"])
        self.assertEqual([t["pane"] for t in adapter.terminals(env)], ["1", "4"])  # none of them is the caller's own
        self.assertEqual(adapter.here(env), {"pane": "3", "id": "3"})
        self.assertIsNone(adapter.focus(env, "3"))
        self.assertEqual(self.called()[-1], "ctl view 3")

    def test_a_terminal_opened_from_outside_is_in_the_workspace_in_view(self):
        env = {"BOXSTEP_HOST_BIN": self.env["BOXSTEP_HOST_BIN"], "PATH": "/usr/bin:/bin"}
        with open(os.path.join(self.tmp, "boxstep-host"), "w") as f:
            f.write("""#!/bin/sh
echo "$@" >> '%s'
[ "$2" = open ] && { echo '{"terminal": 9}'; exit 0; }
cat <<'END'
%s
END
""" % (self.calls, json.dumps(LIST)))
        self.assertEqual(adapter.open_terminal(env), ("9", None))
        self.assertEqual(self.called()[-1], "ctl open api")
        self.assertEqual(adapter.open_terminal_beside(env), ({"pane": "9", "id": "9"}, None))
        self.assertEqual(self.called()[-1], "ctl open api hidden")
        adapter.open_terminal_beside(env, "4")
        self.assertEqual(self.called()[-1], "ctl open notes hidden")

    def test_with_no_host_a_caller_outside_can_do_nothing_and_is_told_why(self):
        env = {"BOXSTEP_HOST_BIN": self.env["BOXSTEP_HOST_BIN"], "PATH": "/usr/bin:/bin"}
        with open(os.path.join(self.tmp, "boxstep-host"), "w") as f:
            f.write("#!/bin/sh\necho 'boxstep-host: no host is running' >&2\nexit 1\n")
        self.assertFalse(adapter.usable(env))
        for ask in (adapter.pane_sessions, adapter.pane_ids, adapter.panes, adapter.terminals, adapter.here):
            self.assertIsNone(ask(env))
        why = "no host is running"
        self.assertIn(why, adapter.focus(env, "3"))
        self.assertIn(why, adapter.deliver(env, "3", "go 1@1"))
        self.assertIn(why, adapter.open_terminal(env)[1])
        self.assertIn(why, adapter.start_agent(env, "claude", [], "/tmp", "dev")[1])

    def test_a_refusal_is_passed_on_in_the_hosts_words(self):
        path = os.path.join(self.tmp, "boxstep-host")
        with open(path, "w") as f:
            f.write("#!/bin/sh\necho 'boxstep-host: there is no terminal with that id' >&2\nexit 1\n")
        self.assertEqual(adapter.focus(self.env, "9"), "boxstep's host could not go to 9: there is no terminal with that id")

    def test_a_line_is_sent_apart_from_the_enter_that_submits_it(self):
        self.assertIsNone(adapter.deliver(self.env, "3", "go 3@2"))
        self.assertEqual(self.called()[1:], ["ctl send 3 go 3@2", "ctl send 3 "])  # the enter, which the reading here takes for a line's end

    def test_no_host_or_a_refusal_or_nonsense_is_no_answer(self):
        self.host("boxstep-host: no host is running", code=1)
        self.assertIsNone(adapter.pane_sessions(self.env))
        self.assertIsNone(adapter.panes(self.env))
        self.host("not json")
        self.assertIsNone(adapter.terminals(self.env))
        self.host('{"workspaces": "?"}')
        self.assertIsNone(adapter.here(self.env))
        self.assertIsNone(adapter.pane_ids(dict(self.env, BOXSTEP_HOST_BIN="/nowhere/boxstep-host", PATH="/nowhere")))


if __name__ == "__main__":
    unittest.main()
