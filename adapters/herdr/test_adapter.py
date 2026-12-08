"""Tests for the herdr surface adapter. Run: python3 -m unittest adapters/herdr/test_adapter.py

The lists have the shape herdr 0.9.5 prints for `agent list`, `workspace list` and `tab list`.
"""
import importlib.util
import os
import stat
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "core"))
import surface  # noqa: E402  the contract's tests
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

    LISTS = """case "$1 $2" in
"pane list") echo '{"result": {"panes": [{"pane_id": "w1:p1", "tab_id": "w1:t1", "workspace_id": "w1", "agent": "claude", "cwd": "/home/u", "terminal_id": "term_1"}, {"pane_id": "w3:p1", "tab_id": "w3:t1", "workspace_id": "w3", "agent": null, "cwd": "/home/u", "foreground_cwd": "/home/u/repo", "terminal_title": null}, {"pane_id": "w4:p2", "tab_id": "w4:t9", "workspace_id": "w4", "agent": null, "cwd": "/tmp", "terminal_title": "nvim", "terminal_id": "term_4"}, {"pane_id": "w5:p1", "tab_id": "w5:t1", "workspace_id": "w5", "agent": null, "cwd": "/home/u"}]}}' ;;
"workspace list") echo '{"result": {"workspaces": [{"workspace_id": "w1", "label": "~"}, {"workspace_id": "w3", "label": "repo"}, {"workspace_id": "w4"}, {"workspace_id": "w5", "label": "view"}]}}' ;;
"tab list") echo "$4" >> "$(dirname "$0")/asked"; echo '{"result": {"tabs": [{"tab_id": "w3:t1", "label": "1"}]}}' ;;
"agent focus") echo '{"error":{"code":"agent_not_found"}}'; exit 1 ;;
"tab focus") echo "$@" > "$(dirname "$0")/args" ;;
esac"""

    def test_terminals_are_the_panes_with_no_agent_but_the_callers_own(self):
        env, tmp = self.herdr(self.LISTS)
        self.assertEqual(adapter.terminals(dict(env, HERDR_PANE_ID="w5:p1")), [
            {"pane": "w3:p1", "id": None, "title": None, "place": "repo / 1", "dir": "repo"},
            {"pane": "w4:p2", "id": "term_4", "title": "nvim", "place": "w4 / w4:t9", "dir": "tmp"}])
        with open(os.path.join(tmp, "asked")) as f:
            self.assertNotIn("w1", f.read().split())  # a workspace of agents only is not asked about
        self.assertIsNone(adapter.terminals({"PATH": "/nonexistent", "HOME": "/nonexistent"}))

    def test_terminal_ids_are_herdrs_own_for_every_terminal_whatever_runs_in_it(self):
        env, _ = self.herdr(self.LISTS)
        self.assertEqual(adapter.terminal_ids(dict(env, HERDR_PANE_ID="w5:p1")), ["term_1", "term_4"])  # the agent's too
        self.assertIsNone(adapter.terminal_ids({"PATH": "/nonexistent", "HOME": "/nonexistent"}))

    def test_here_is_the_pane_the_caller_names_or_else_the_one_herdr_has_focused(self):
        env, _ = self.herdr("""echo '{"result": {"panes": [{"pane_id": "w1:p1", "terminal_id": "term_1"}, {"pane_id": "w3:p1", "terminal_id": "term_3", "focused": true}, {"pane_id": "w4:p2"}]}}'""")
        self.assertEqual(adapter.here(env), {"pane": "w3:p1", "id": "term_3"})
        self.assertEqual(adapter.here(env, "w1:p1"), {"pane": "w1:p1", "id": "term_1"})
        self.assertEqual(adapter.here(env, "w4:p2"), {"pane": "w4:p2", "id": None})
        self.assertIsNone(adapter.here(env, "w9:p9"))  # a pane herdr doesn't have
        env, _ = self.herdr("""echo '{"result": {"panes": [{"pane_id": "w1:p1"}]}}'""")
        self.assertIsNone(adapter.here(env))  # nothing focused
        self.assertIsNone(adapter.here({"PATH": "/nonexistent", "HOME": "/nonexistent"}))

    BESIDE = """echo "$@" >> "$(dirname "$0")/args"
case "$1 $2" in
"pane get") echo '{"result": {"pane": {"pane_id": "w7:p1", "workspace_id": "w7", "cwd": "/home/u", "foreground_cwd": "/code/app"}}}' ;;
"tab create") %s ;;
"workspace create") echo '{"result": {"root_pane": {"pane_id": "w9:p1", "terminal_id": "term_9"}}}' ;;
esac"""

    def test_a_terminal_beside_an_agent_is_a_tab_in_its_workspace_and_folder_and_is_not_shown(self):
        env, tmp = self.herdr(self.BESIDE % """echo '{"result": {"root_pane": {"pane_id": "w7:p2", "terminal_id": "term_8"}}}'""")
        self.assertEqual(adapter.open_terminal_beside(env, "w7:p1"), ({"pane": "w7:p2", "id": "term_8"}, None))
        self.assertEqual(self.asked(tmp), ["pane get w7:p1", "tab create --workspace w7 --cwd /code/app --no-focus"])

    def test_with_no_agent_pane_the_terminal_gets_a_workspace_of_its_own_still_not_shown(self):
        env, tmp = self.herdr(self.BESIDE % "true")
        self.assertEqual(adapter.open_terminal_beside(env), ({"pane": "w9:p1", "id": "term_9"}, None))
        self.assertEqual(self.asked(tmp), ["workspace create --cwd %s --no-focus" % tmp])

    def test_a_terminal_that_could_not_be_opened_says_why(self):
        env, _ = self.herdr(self.BESIDE % 'echo "workspace w7 not found" >&2; exit 1')
        self.assertEqual(adapter.open_terminal_beside(env, "w7:p1"), (None, "herdr could not open a terminal: workspace w7 not found"))
        self.assertEqual(adapter.open_terminal_beside({"PATH": "/nonexistent", "HOME": "/nonexistent"}, "w7:p1"), (None, "herdr can't be found"))

    def test_focus_goes_to_a_terminal_by_its_tab(self):
        env, tmp = self.herdr(self.LISTS)
        self.assertIsNone(adapter.focus(env, "w4:p2"))
        with open(os.path.join(tmp, "args")) as f:
            self.assertEqual(f.read(), "tab focus w4:t9\n")
        self.assertEqual(adapter.focus(env, "w9:p9"), 'herdr could not go to w9:p9: {"error":{"code":"agent_not_found"}}')

    def test_read_reads_a_terminal_as_a_pane(self):
        env, tmp = self.herdr("""case "$1" in
agent) echo '{"error":{"code":"agent_not_found"}}' >&2; exit 1 ;;
pane) echo "$@" > "$(dirname "$0")/args"; echo "a prompt" ;;
esac""")
        self.assertEqual(adapter.read(env, "w3:p1", 50), ("a prompt\n", None))
        with open(os.path.join(tmp, "args")) as f:
            self.assertEqual(f.read(), "pane read w3:p1 --source recent --lines 50 --format text\n")

    def test_open_terminal_makes_a_workspace_of_its_own_and_shows_it(self):
        env, tmp = self.herdr("""echo "$@" > "$(dirname "$0")/args"; echo '{"result": {"root_pane": {"pane_id": "w7:p1"}}}'""")
        self.assertEqual(adapter.open_terminal(env), ("w7:p1", None))
        with open(os.path.join(tmp, "args")) as f:
            self.assertEqual(f.read(), "workspace create --cwd %s --focus\n" % tmp)
        env, _ = self.herdr('echo "server is not running" >&2; exit 1')
        self.assertEqual(adapter.open_terminal(env), (None, "herdr could not open a terminal: server is not running"))
        self.assertEqual(adapter.open_terminal({"PATH": "/nonexistent", "HOME": "/nonexistent"}), (None, "herdr can't be found"))

    START = """echo "$@" >> "$(dirname "$0")/args"
case "$1 $2" in
"workspace create") echo '{"result": {"root_pane": {"pane_id": "w7:p1"}}}' ;;
"agent start") %s ;;
"pane process-info") echo '{"result": {"process_info": {"foreground_processes": [{"argv": ["%s"]}]}}}' ;;
esac"""

    def asked(self, tmp):
        with open(os.path.join(tmp, "args")) as f:
            return f.read().splitlines()

    def test_start_agent_makes_a_workspace_of_its_own_and_shows_it_once_the_agent_has_started(self):
        env, tmp = self.herdr(self.START % ("true", "fish"))
        self.assertEqual(adapter.start_agent(env, "claude", ["--agent", "dev", "--name", "dev-app"], "/code/app", "dev-app"), ("w7:p1", None))
        self.assertEqual(self.asked(tmp), [
            "workspace create --cwd /code/app --label dev-app --no-focus",
            "agent start dev-app --kind claude --pane w7:p1 --timeout 20000 -- --agent dev --name dev-app",
            "agent focus w7:p1"])

    def test_an_agent_that_waits_on_a_question_of_its_own_has_started(self):
        env, tmp = self.herdr(self.START % ("""echo '{"error":{"code":"agent_not_ready"}}'; exit 1""", "fish"))
        self.assertEqual(adapter.start_agent(env, "claude", [], "/code/app", "dev"), ("w7:p1", None))
        self.assertEqual(self.asked(tmp)[-1], "agent focus w7:p1")  # shown, and nothing closed
        self.assertNotIn("pane close w7:p1", self.asked(tmp))
        env, tmp = self.herdr(self.START % ("echo 'timed out' >&2; exit 1", "/usr/local/bin/claude"))
        self.assertEqual(adapter.start_agent(env, "claude", [], "/code/app", "dev"), ("w7:p1", None))  # slow, but running
        self.assertEqual(self.asked(tmp)[-1], "agent focus w7:p1")
        self.assertNotIn("pane close w7:p1", self.asked(tmp))

    def test_an_agent_that_did_not_start_leaves_no_workspace_behind_and_what_was_on_screen_stays(self):
        env, tmp = self.herdr(self.START % ("echo 'claude: command not found' >&2; exit 1", "fish"))
        self.assertEqual(adapter.start_agent(env, "claude", [], "/code/app", "dev"), (None, "herdr could not start dev: claude: command not found"))
        self.assertEqual(self.asked(tmp)[-1], "pane close w7:p1")
        # Nothing asked herdr to show anything: the view that asked is still the thing on screen.
        self.assertEqual([a for a in self.asked(tmp) if "focus" in a.replace("--no-focus", "")], [])
        env, _ = self.herdr('echo "server is not running" >&2; exit 1')
        self.assertEqual(adapter.start_agent(env, "claude", [], "/code/app", "dev"), (None, "herdr could not open a place for dev: server is not running"))
        self.assertEqual(adapter.start_agent({"PATH": "/nonexistent", "HOME": "/nonexistent"}, "claude", [], "/", "dev"), (None, "herdr can't be found"))

    def test_an_agent_that_started_but_could_not_be_shown_says_so_and_is_left_running(self):
        script = """echo "$@" >> "$(dirname "$0")/args"
case "$1 $2" in
"workspace create") echo '{"result": {"root_pane": {"pane_id": "w7:p1"}}}' ;;
"agent focus") echo "pane w7:p1 not found" >&2; exit 1 ;;
esac"""
        env, tmp = self.herdr(script)
        self.assertEqual(adapter.start_agent(env, "claude", [], "/code/app", "dev"),
                         ("w7:p1", "dev started, but herdr could not go to w7:p1: pane w7:p1 not found"))
        self.assertNotIn("pane close w7:p1", self.asked(tmp))

    def test_close_closes_the_pane_or_says_why_it_could_not(self):
        env, tmp = self.herdr('echo "$@" > "%s/args"' % "$(dirname \"$0\")")
        self.assertIsNone(adapter.close(env, "w3:p1"))
        with open(os.path.join(tmp, "args")) as f:
            self.assertEqual(f.read(), "pane close w3:p1\n")
        env, _ = self.herdr('echo "pane w9:p9 not found" >&2; exit 1')
        self.assertEqual(adapter.close(env, "w9:p9"), "herdr could not close w9:p9: pane w9:p9 not found")
        self.assertEqual(adapter.close({"PATH": "/nonexistent", "HOME": "/nonexistent"}, "w3:p1"), "herdr can't be found")

    def test_pane_sessions_are_every_pane_with_the_session_herdr_reports_for_it(self):
        listing = ('{"result": {"panes": [{"pane_id": "w1:p1", "agent_session": {"value": "s1"}}, '
                   '{"pane_id": "w1:p2", "agent_session": null}, {"pane_id": "w1:p3"}]}}')
        env, _ = self.herdr("cat <<'JSON'\n%s\nJSON" % listing)
        self.assertEqual(adapter.pane_sessions(env), {"w1:p1": "s1", "w1:p2": None, "w1:p3": None})
        self.assertEqual(adapter.pane_ids(env), ["w1:p1", "w1:p2", "w1:p3"])
        self.assertIsNone(adapter.pane_sessions({"PATH": "/nonexistent", "HOME": "/nonexistent"}))

    def test_pane_commands_asks_only_about_agent_panes_and_gives_each_ones_command_line(self):
        script = """case "$1 $2" in
"pane list") echo '{"result": {"panes": [{"pane_id": "w1:p1", "agent": "claude"}, {"pane_id": "w1:p2"}, {"pane_id": "w1:p3", "agent": "claude"}]}}' ;;
"pane process-info") echo "$4" >> "$(dirname "$0")/asked"
  if [ "$4" = "w1:p1" ]; then echo '{"result": {"process_info": {"foreground_processes": [{"argv": ["/bin/claude", "attach", "652eb981"]}]}}}'
  else echo '{"result": {"process_info": {"foreground_processes": []}}}'; fi ;;
esac"""
        env, tmp = self.herdr(script)
        self.assertEqual(adapter.pane_sessions(env), {"w1:p1": None, "w1:p2": None, "w1:p3": None})
        self.assertEqual(adapter.pane_commands(env, ["w1:p1", "w1:p2", "w1:p3"]), {"w1:p1": ["/bin/claude", "attach", "652eb981"]})
        with open(os.path.join(tmp, "asked")) as f:
            self.assertEqual(f.read().split(), ["w1:p1", "w1:p3"])  # the shell pane is never asked about

    def test_panes_is_none_when_herdr_is_not_installed(self):
        self.assertIsNone(adapter.panes({"HOME": "/nonexistent", "PATH": "/nonexistent"}))
        self.assertIsNone(adapter.pane_ids({"HOME": "/nonexistent", "PATH": "/nonexistent"}))


class Contract(surface.Conformance, unittest.TestCase):
    """The surface contract's tests (core/SURFACE.md), against a herdr that answers from a script."""
    surface = adapter

    HERDR = r"""case "$*" in *w9:p9*) echo "pane w9:p9 not found" >&2; exit 1 ;; esac
case "$1 $2" in
"pane list") echo '{"result": {"panes": [
  {"pane_id": "w1:p1", "tab_id": "w1:t1", "workspace_id": "w1", "agent": "claude", "cwd": "/home/u", "terminal_id": "term_1", "agent_session": {"kind": "id", "value": "s1"}, "focused": true},
  {"pane_id": "w3:p1", "tab_id": "w3:t1", "workspace_id": "w3", "agent": null, "cwd": "/home/u/repo", "terminal_id": "term_3"}]}}' ;;
"agent list") echo '{"result": {"agents": [{"agent": "claude", "agent_session": {"kind": "id", "value": "s1"}, "agent_status": "idle", "cwd": "/home/u", "pane_id": "w1:p1", "tab_id": "w1:t1", "terminal_title_stripped": "dev", "workspace_id": "w1"}]}}' ;;
"workspace list") echo '{"result": {"workspaces": [{"workspace_id": "w1", "label": "~"}, {"workspace_id": "w3", "label": "repo"}]}}' ;;
"tab list") echo '{"result": {"tabs": [{"tab_id": "w1:t1", "label": "1"}, {"tab_id": "w3:t1", "label": "1"}]}}' ;;
"pane get") echo '{"result": {"pane": {"pane_id": "w1:p1", "workspace_id": "w1", "cwd": "/home/u"}}}' ;;
"pane process-info") echo '{"result": {"process_info": {"foreground_processes": [{"argv": ["claude"]}]}}}' ;;
"workspace create"|"tab create") echo '{"result": {"root_pane": {"pane_id": "w7:p1", "terminal_id": "term_7"}}}' ;;
"agent focus") if [ "$3" = "w3:p1" ]; then echo '{"error":{"code":"agent_not_found"}}' >&2; exit 1; fi ;;
"agent read") echo "what the pane showed" ;;
esac"""

    def world(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "herdr")
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + self.HERDR + "\n")
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        env = {"HERDR_BIN_PATH": path, "PATH": "/usr/bin:/bin", "HOME": tmp}
        return {"env": env, "absent": {"PATH": "/nonexistent", "HOME": "/nonexistent"},
                "agent": "w1:p1", "terminal": "w3:p1", "gone": "w9:p9", "inside": dict(env, HERDR_PANE_ID="w1:p1")}


if __name__ == "__main__":
    unittest.main()
