"""Tests for the herdr surface adapter. Run: python3 -m unittest adapters/herdr/test_adapter.py

The lists have the shape herdr 0.9.5 prints for `agent list`, `workspace list` and `tab list`.
"""
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("herdr_adapter", os.path.join(HERE, "adapter.py"))
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)

AGENTS = [
    {"agent": "claude", "agent_session": {"kind": "id", "value": "s1"}, "agent_status": "working",
     "cwd": "/home/u", "foreground_cwd": "/home/u/repo", "pane_id": "w2:p11", "tab_id": "w2:tG",
     "terminal_title": "* dev", "terminal_title_stripped": "dev", "workspace_id": "w2"},
    {"agent": "claude", "pane_id": "w2:p12", "tab_id": "w2:tZ", "workspace_id": "w9", "cwd": "/home/u"},
]
WORKSPACES = [{"workspace_id": "w2", "label": "~"}]
TABS = [{"tab_id": "w2:tG", "label": "work"}]


class SurfaceTest(unittest.TestCase):
    def test_rows_join_the_three_lists(self):
        first, second = adapter.rows(AGENTS, WORKSPACES, TABS)
        self.assertEqual(first, {"pane": "w2:p11", "session_id": "s1", "status": "working", "title": "dev",
                                 "place": "~ / work", "dir": "repo"})
        self.assertEqual(second, {"pane": "w2:p12", "session_id": None, "status": "unknown", "title": "claude",
                                  "place": "w9 / w2:tZ", "dir": "u"})

    def test_placement_is_the_pane_the_caller_runs_in(self):
        self.assertEqual(adapter.placement({"HERDR_PANE_ID": "w2:p11"}), {"surface": "herdr", "pane": "w2:p11"})
        self.assertIsNone(adapter.placement({}))

    def herdr(self, script):
        import stat
        import tempfile
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "herdr")
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + script + "\n")
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return {"HERDR_BIN_PATH": path, "PATH": "/usr/bin:/bin", "HOME": tmp}, tmp

    def test_deliver_submits_the_text_to_the_pane_as_one_argument_or_says_why_not(self):
        env, tmp = self.herdr('for a in "$@"; do echo "$a"; done > "%s/args"' % "$(dirname \"$0\")")
        self.assertIsNone(adapter.deliver(env, "w1:p2", "printout #3: write it; then say so"))
        with open(os.path.join(tmp, "args")) as f:
            self.assertEqual(f.read().splitlines(), ["agent", "prompt", "w1:p2", "printout #3: write it; then say so"])
        env, _ = self.herdr('echo \'{"error":{"code":"agent_blocked"}}\' >&2; exit 1')
        self.assertEqual(adapter.deliver(env, "w1:p2", "x"), "the agent in w1:p2 is waiting on a prompt of its own: answer that first")
        env, _ = self.herdr('echo "no such pane" >&2; exit 1')
        self.assertEqual(adapter.deliver(env, "w1:p9", "x"), "herdr could not reach w1:p9: no such pane")
        self.assertEqual(adapter.deliver({"PATH": "/nonexistent", "HOME": "/nonexistent"}, "w1:p2", "x"), "herdr can't be found")

    def test_read_gives_what_the_pane_last_showed_or_why_it_could_not(self):
        env, tmp = self.herdr('echo "$@" > "%s/args"; printf "one\\ntwo\\n"' % "$(dirname \"$0\")")
        self.assertEqual(adapter.read(env, "w1:p2", 50), ("one\ntwo\n", None))
        with open(os.path.join(tmp, "args")) as f:
            self.assertEqual(f.read(), "agent read w1:p2 --source recent --lines 50 --format text\n")
        env, _ = self.herdr('echo "no such pane" >&2; exit 1')
        self.assertEqual(adapter.read(env, "w1:p9"), (None, "herdr could not read w1:p9: no such pane"))
        self.assertEqual(adapter.read({"PATH": "/nonexistent", "HOME": "/nonexistent"}, "w1:p2"), (None, "herdr can't be found"))

    def test_focus_asks_herdr_for_the_pane_and_says_why_when_it_cannot(self):
        env, tmp = self.herdr('echo "$@" > "%s/args"' % "$(dirname \"$0\")")
        self.assertIsNone(adapter.focus(env, "w1:p2"))
        with open(os.path.join(tmp, "args")) as f:
            self.assertEqual(f.read(), "agent focus w1:p2\n")
        env, _ = self.herdr('echo "no such pane" >&2; exit 1')
        self.assertEqual(adapter.focus(env, "w9:p9"), "herdr could not go to w9:p9: no such pane")
        self.assertEqual(adapter.focus({"PATH": "/nonexistent", "HOME": "/nonexistent"}, "w1:p2"), "herdr can't be found")

    def test_panes_is_none_when_herdr_is_not_installed(self):
        self.assertIsNone(adapter.panes({"HOME": "/nonexistent", "PATH": "/nonexistent"}))
        self.assertIsNone(adapter.pane_ids({"HOME": "/nonexistent", "PATH": "/nonexistent"}))


if __name__ == "__main__":
    unittest.main()
