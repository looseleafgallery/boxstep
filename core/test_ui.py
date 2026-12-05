"""Tests for the full-screen view's rows, keys and screen. No terminal is needed for most of them.

  python3 -m unittest core/test_ui.py
"""
import os
import pty
import select
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ui  # noqa: E402

NOW = 1764900000.0  # 2025-12-05T02:00:00Z


def row(handle, state="live", pane="w1:p1", **more):
    base = {"handle": handle, "role": (handle or "").split(".")[0] or None, "state": state, "session_id": "s-" + str(handle),
            "title": handle, "observed": "idle", "waiting": 0, "oldest_waiting": None, "task": "task of %s" % handle,
            "surface": "herdr" if pane else None, "pane": pane, "place": "main / 1", "dir": "repo"}
    base.update(more)
    return base


def loaded(*rows, surface="herdr"):
    state = ui.State()
    state.loaded({"agents": list(rows), "surface": surface}, NOW)
    return state


def keys(state, *pressed):
    out = None
    for key in pressed:
        out = ui.press(state, key, NOW)
    return out


class Rows(unittest.TestCase):
    def test_a_row_shows_handle_role_state_status_count_age_task_and_place(self):
        cells = ui.agent_cells(row("dev", waiting=2, oldest_waiting="2025-12-05T01:48:00Z", observed="working"), NOW)
        self.assertEqual(cells, ["dev", "dev", "live", "working", "2", "12m", "task of dev", "main / 1"])

    def test_an_unindexed_pane_is_named_by_its_title_and_empty_cells_are_dashes(self):
        cells = ui.agent_cells(row(None, state="unindexed", title="scratch", role=None, observed=None, task=None, place=None), NOW)
        self.assertEqual(cells, ["scratch", "-", "unindexed", "-", "-", "-", "-", "-"])

    def test_a_contended_row_sits_indented_under_its_instance(self):
        self.assertEqual(ui.agent_cells(row("dev", state="contended"), NOW)[0], "  dev")

    def test_control_characters_never_reach_the_screen(self):
        cells = ui.agent_cells(row("dev", task="a\x1b[2Jb\nc", place="x\x07y"), NOW)
        self.assertEqual((cells[6], cells[7]), ("a [2Jb c", "x y"))

    def test_age_is_in_the_largest_whole_unit(self):
        for iso, want in (("2025-12-05T01:59:20Z", "40s"), ("2025-12-05T01:48:00Z", "12m"), ("2025-12-04T23:00:00Z", "3h"),
                          ("2025-12-03T02:00:00Z", "2d"), (None, ""), ("not a time", ""), ("2025-12-05T03:00:00Z", "0s")):
            self.assertEqual(ui.age(iso, NOW), want, iso)

    def test_the_table_fits_the_width_by_cutting_the_widest_column(self):
        head, body = ui.table(ui.AGENT_HEAD, [ui.agent_cells(row("dev", task="t" * 200), NOW)], 80)
        self.assertLessEqual(max(len(head), len(body[0])), 80)
        self.assertIn("…", body[0])
        self.assertIn("main / 1", body[0])  # the other columns are whole

    def test_the_task_narrows_before_the_name(self):
        cells = ui.agent_cells(row(None, state="unindexed", title="a long title of a pane", task="a long title of a pane"), NOW)
        _, body = ui.table(ui.AGENT_HEAD, [cells], 90)
        self.assertLessEqual(len(body[0]), 90)
        self.assertTrue(body[0].startswith("a long title of a pane "))
        self.assertIn("a long titl…", body[0])
        _, body = ui.table(ui.AGENT_HEAD, [cells], 40)  # too narrow for everything: still no wider
        self.assertLessEqual(len(body[0]), 40)


class Keys(unittest.TestCase):
    def three(self):
        return loaded(row("architect", pane="w1:p1"), row("dev", pane="w1:p2"), row("dev.2", state="idle", pane=None))

    def selected(self, state):
        return state.selected[0]

    def test_moving_stops_at_the_ends(self):
        state = self.three()
        self.assertEqual(self.selected(state), "architect")
        keys(state, "k")
        self.assertEqual(self.selected(state), "architect")
        keys(state, "j", "DOWN", "j", "j")
        self.assertEqual(self.selected(state), "dev.2")
        keys(state, "g")
        self.assertEqual(self.selected(state), "architect")
        keys(state, "G", "UP")
        self.assertEqual(self.selected(state), "dev")

    def test_enter_asks_to_go_to_the_selected_rows_pane(self):
        state = self.three()
        result = keys(state, "j", "ENTER")
        self.assertEqual((result[0], result[1]["pane"]), ("focus", "w1:p2"))

    def test_enter_on_a_row_with_no_pane_says_why_and_goes_nowhere(self):
        state = self.three()
        self.assertIsNone(keys(state, "G", "ENTER"))
        self.assertEqual(state.message, "dev.2 has no pane to go to (idle)")
        state = loaded(row("dev", pane=None))
        keys(state, "ENTER")
        self.assertEqual(state.message, "dev isn't shown in a pane boxstep can find")

    def test_the_filter_narrows_as_typed_and_keeps_the_selection_while_its_row_is_shown(self):
        state = self.three()
        keys(state, "j")  # dev
        keys(state, "/", "d", "e", "v")
        self.assertEqual([r["handle"] for r, _ in state.visible(NOW)], ["dev", "dev.2"])
        self.assertEqual(self.selected(state), "dev")
        keys(state, ".", "2")
        self.assertEqual(self.selected(state), "dev.2")  # dev is gone: the first row shown
        keys(state, "ENTER")
        self.assertEqual((state.entry, state.filter), (None, "dev.2"))
        keys(state, "ESC")  # esc clears the filter before it quits
        self.assertEqual((state.filter, self.selected(state)), ("", "dev.2"))
        self.assertEqual(keys(state, "ESC"), "quit")

    def test_esc_while_typing_a_filter_clears_it(self):
        state = self.three()
        keys(state, "/", "x", "y", "ESC")
        self.assertEqual((state.entry, state.filter, len(state.visible(NOW))), (None, "", 3))

    def test_a_filter_word_matches_any_column_and_every_word_must_match(self):
        state = loaded(row("dev", observed="working"), row("architect", observed="idle"))
        keys(state, "/", *"working dev", "ENTER")
        self.assertEqual([r["handle"] for r, _ in state.visible(NOW)], ["dev"])

    def test_typing_q_into_a_filter_does_not_quit(self):
        state = self.three()
        self.assertIsNone(keys(state, "/", "q"))
        self.assertEqual(state.filter, "q")

    def test_a_reload_keeps_the_selection_on_its_row_or_on_the_row_now_at_its_place(self):
        state = self.three()
        keys(state, "j")
        state.loaded({"agents": [row("a"), row("architect"), row("dev", pane="w1:p2")], "surface": "herdr"}, NOW)
        self.assertEqual(self.selected(state), "dev")
        state.loaded({"agents": [row("a"), row("architect")], "surface": "herdr"}, NOW)
        self.assertEqual(self.selected(state), "architect")  # dev went; the row at its place
        state.loaded({"agents": [], "surface": "herdr"}, NOW)
        self.assertIsNone(state.selected)
        self.assertIsNone(keys(state, "ENTER", "j", "G"))

    def test_the_kind_switch_keeps_the_selection_and_names_what_is_not_built(self):
        state = self.three()
        keys(state, "j")
        self.assertIsNone(keys(state, ":", *"agents", "ENTER"))
        self.assertEqual((state.kind, self.selected(state)), ("agents", "dev"))
        keys(state, ":", *"threads", "ENTER")
        self.assertEqual((state.kind, state.message), ("agents", "the :threads view isn't built yet"))
        keys(state, ":", *"pods", "ENTER")
        self.assertEqual(state.message, "no kind called pods; there is: agents")
        self.assertEqual(keys(state, ":", "q", "ENTER"), "quit")

    def test_q_quits_r_reloads_and_any_key_closes_the_keys(self):
        state = self.three()
        self.assertEqual(keys(state, "r"), "reload")
        keys(state, "?")
        self.assertTrue(state.help)
        self.assertIsNone(keys(state, "q"))  # closes the keys, does not quit
        self.assertFalse(state.help)
        self.assertEqual(keys(state, "q"), "quit")


class Screen(unittest.TestCase):
    def test_the_screen_has_a_title_a_header_the_rows_and_a_foot(self):
        state = loaded(row("architect"), row("dev", waiting=1, oldest_waiting="2025-12-05T01:48:00Z"))
        keys(state, "j")
        lines = ui.screen(state, NOW, 100, 10)
        self.assertEqual(len(lines), 10)
        self.assertEqual(lines[0], (":agents  2", "head"))
        self.assertTrue(lines[1][0].startswith("AGENT"))
        self.assertEqual([style for _, style in lines[2:4]], ["", "selected"])
        self.assertIn("12m", lines[3][0])
        self.assertIn("enter go to pane", lines[-1][0])

    def test_the_title_counts_what_the_filter_shows_and_no_surface_is_said(self):
        state = loaded(row("architect"), row("dev"), surface=None)
        keys(state, "/", *"dev", "ENTER")
        lines = ui.screen(state, NOW, 100, 10)
        self.assertEqual(lines[0][0], ":agents  1 of 2  /dev")
        self.assertIn("no surface", lines[-1][0])

    def test_a_long_list_scrolls_to_keep_the_selection_on_screen_and_nothing_is_wider_than_the_screen(self):
        state = loaded(*[row("a%02d" % i, pane="p%d" % i, task="t" * 90) for i in range(40)])
        keys(state, *["j"] * 30)
        lines = ui.screen(state, NOW, 60, 12)
        self.assertEqual(len(lines), 12)
        self.assertEqual(sum(style == "selected" for _, style in lines), 1)
        self.assertTrue(next(text for text, style in lines if style == "selected").startswith("a30"))
        self.assertLessEqual(max(len(text) for text, _ in lines), 60)

    def test_empty_lists_say_so(self):
        self.assertIn("no agents", " ".join(t for t, _ in ui.screen(loaded(), NOW, 80, 8)))
        state = loaded(row("dev"))
        keys(state, "/", "z", "z", "ENTER")
        self.assertIn("nothing matches the filter", " ".join(t for t, _ in ui.screen(state, NOW, 80, 8)))

    def test_the_keys_screen_lists_every_key(self):
        state = loaded(row("dev"))
        keys(state, "?")
        text = " ".join(t for t, _ in ui.screen(state, NOW, 100, 20))
        for name, _ in ui.KEYS:
            self.assertIn(name, text)


class Program(unittest.TestCase):
    """`boxstep ui` in a terminal of its own, against an empty store and no surface."""

    def run_ui(self, *args, send=b"", wait=1.5):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = {"HOME": tmp.name, "PATH": "/usr/bin:/bin", "TERM": "xterm-256color",
               "XDG_STATE_HOME": os.path.join(tmp.name, "state"), "XDG_CACHE_HOME": os.path.join(tmp.name, "cache")}
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(sys.executable, [sys.executable, os.path.join(HERE, "boxstep.py"), "ui", *args], env)
        out, end = b"", time.time() + 10
        sent = not send
        while time.time() < end:
            ready, _, _ = select.select([fd], [], [], 0.1)
            if ready:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    break
                if not data:
                    break
                out += data
            if not sent and b":agents" in out:
                time.sleep(0.1)
                os.write(fd, send)
                sent = True
        _, status = os.waitpid(pid, 0)
        os.close(fd)
        return os.waitstatus_to_exitcode(status), out.decode("utf-8", "replace")

    def test_it_paints_the_agents_list_and_quits_on_q(self):
        code, out = self.run_ui(send=b"q")
        self.assertEqual(code, 0)
        self.assertIn(":agents  0", out)
        self.assertIn("no agents", out)
        self.assertIn("no surface", out)

    def test_paint_once_draws_and_exits(self):
        code, out = self.run_ui("--paint-once")
        self.assertEqual(code, 0)
        self.assertIn(":agents", out)

    def test_a_kind_that_is_not_built_is_refused_before_the_screen_is_taken(self):
        res = subprocess.run([sys.executable, os.path.join(HERE, "boxstep.py"), "ui", "--kind", "threads"],
                             capture_output=True, text=True, env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin",
                                                                  "XDG_STATE_HOME": "/nonexistent-state"})
        self.assertEqual(res.returncode, 2)
        self.assertEqual(res.stderr, "boxstep: the :threads view isn't built yet\n")


if __name__ == "__main__":
    unittest.main()
