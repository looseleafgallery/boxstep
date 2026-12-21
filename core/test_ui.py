"""Tests for the full-screen view's rows, keys and screen. No terminal is needed for most of them.

  python3 -m unittest core/test_ui.py
"""
import json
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


def trow(handle, number, group="waiting", kind="decision", headline="Ship it?", pane="w1:p1", **more):
    card = dict({"id": str(number), "kind": kind, "action" if kind == "go" else "question": headline}, **more.pop("card", {}))
    versions = more.pop("versions", None) or [{"n": 1, "created_at": "2025-12-05T01:48:00Z", "card": card}]
    thread = {"number": str(number), "state": "decided" if group == "ruled" else "proposed", "versions": versions,
              "blocked_by": more.get("blocked_by"), "ruling": more.pop("ruling", None), "outcome": None,
              "context": more.pop("context", []), "closed_at": None, "dropped_by": None}
    base = {"handle": handle, "role": handle.split(".")[0], "number": str(number), "group": group, "kind": kind,
            "headline": headline, "created_at": "2025-12-05T01:48:00Z", "version": len(versions), "blocked_by": None,
            "blocks": [], "thread": thread, "surface": "herdr" if pane else None, "pane": pane,
            "agent_state": "live" if pane else "no session holds it"}
    base.update(more)
    return base


def threads(*rows, surface="herdr"):
    state = ui.State("threads")
    state.loaded({"threads": list(rows), "surface": surface}, NOW)
    return state


def thread_key_of(row):
    return (row["handle"], row["number"])


def text_of(state, width=100, height=40):
    return "\n".join(t for t, _ in ui.screen(state, NOW, width, height))


def keys(state, *pressed):
    out = None
    for key in pressed:
        out = ui.press(state, key, NOW)
    return out


class ReadKeys(unittest.TestCase):
    def test_a_character_outside_ascii_is_one_key_and_an_unnamed_function_key_is_none(self):
        import curses
        self.assertEqual([ui.key_of(got) for got in ("b", "é", "\n", "\x1b", "\x7f", "\x01", curses.KEY_UP, curses.KEY_RIGHT, curses.KEY_RESIZE, curses.KEY_F1)],
                         ["b", "é", "ENTER", "ESC", "BACKSPACE", None, "UP", "RIGHT", None, None])


LONG = "git -C /somewhere/long/enough/to/wrap/on/any/screen worktree add --detach /somewhere/else/that/is/long/too 2cd24ffbba06b7d8ce2f52740f73394242268465"


class CopyText(unittest.TestCase):
    def opened(self, **more):
        state = threads(trow("dev", 3, **more))
        keys(state, "ENTER")
        return state

    def test_the_one_command_of_an_open_thread_is_copied_whole_at_once(self):
        state = self.opened(card={"context": "Run `%s` in a shell pane." % LONG})
        self.assertEqual(keys(state, "Y"), ("copy", LONG, "copied (Y again for the rest): " + LONG))
        self.assertIsNone(state.picking)
        alone = self.opened(headline="`make it`")
        self.assertEqual(keys(alone, "Y"), ("copy", "make it", "copied: make it"))  # nothing else to list
        shown = [t for t, _ in ui.screen(state, NOW, 60, 30)]
        self.assertFalse(any(LONG in t for t in shown))  # on screen it is cut: that is why Y exists

    def test_with_several_pieces_y_lists_commands_first_and_enter_copies_the_chosen_one_without_backticks(self):
        state = self.opened(headline="Which way?", card={"context": "Try `make one` then\n`make two`\n" + LONG},
                            context=[{"at": "2025-12-05T01:50:00Z", "text": "note: `make one` again"}])
        self.assertIsNone(keys(state, "Y"))
        self.assertEqual(state.picking["pieces"], ["make one", "make two", "Which way?", "Try `make one` then", LONG, "note: `make one` again"])
        shown = [t for t, _ in ui.screen(state, NOW, 60, 12)]
        self.assertEqual(shown[0], ":threads  dev#3  copy what?   1 of 6")
        self.assertEqual(shown[-1], "enter copy it   j/k move   esc back")
        self.assertEqual(keys(state, "j", "ENTER"), ("copy", "make two", "copied: make two"))
        self.assertIsNone(state.picking)
        self.assertEqual(keys(state, "Y", "G", "k", "ENTER"), ("copy", LONG, "copied: " + LONG))
        self.assertIsNone(keys(state, "Y", "ESC"))
        self.assertEqual((state.picking, state.message), (None, "nothing copied"))
        self.assertIsNotNone(state.detail)  # esc left the picker, not the thread

    def test_a_second_y_straight_after_the_one_command_lists_the_rest(self):
        state = self.opened(card={"context": "Run `make it` in a shell pane.\nThen look."})
        self.assertEqual(keys(state, "Y")[1], "make it")
        self.assertIsNone(keys(state, "Y"))
        self.assertEqual(state.picking["pieces"], ["make it", "Ship it?", "Run `make it` in a shell pane.", "Then look."])
        self.assertEqual(keys(state, "G", "ENTER"), ("copy", "Then look.", "copied: Then look."))
        self.assertEqual(keys(state, "Y", "j", "Y")[1], "make it")  # another key between: Y copies the command again
        self.assertIsNone(state.picking)

    def test_text_that_reads_as_an_answer_is_not_copied(self):
        state = self.opened(card={"context": "then type `go 3`"})
        self.assertIsNone(keys(state, "Y"))
        self.assertEqual(state.message, "not copied: this reads as an answer to #3; type it yourself; Y again for the rest")
        state = self.opened(card={"context": "first\n7@2: b, fine\ndrop #4: no"})
        self.assertIsNone(keys(state, "Y", "j", "j", "ENTER"))
        self.assertEqual(state.message, "not copied: this reads as an answer to #7; type it yourself")
        self.assertIsNone(keys(state, "Y", "G", "ENTER"))
        self.assertEqual(state.message, "not copied: this reads as an answer to #4; type it yourself")

    def test_text_holding_a_control_or_format_character_is_not_copied(self):
        for ch in ("\x1b", "\x9b", "\x7f", "\u202e", "\u200b"):
            state = self.opened(card={"context": "run `ls %s-l`" % ch})
            self.assertIsNone(keys(state, "Y"), repr(ch))
            self.assertEqual(state.message, "not copied: it holds a control character (U+%04X); Y again for the rest" % ord(ch))
        state = self.opened(card={"context": "run `caf\u00e9 \"x\" (y)`"})
        self.assertEqual(keys(state, "Y")[1], 'caf\u00e9 "x" (y)')

    def test_y_is_for_an_open_thread_and_a_thread_that_goes_closes_the_picker(self):
        state = threads(trow("dev", 3, card={"context": "a\nb"}))
        self.assertIsNone(keys(state, "Y"))
        self.assertIsNone(state.picking)
        keys(state, "ENTER", "Y")
        self.assertIsNotNone(state.picking)
        state.loaded({"threads": [], "surface": "herdr"}, NOW)
        self.assertEqual((state.picking, state.detail), (None, None))


class Watch(unittest.TestCase):
    def watch(self, answers, wait=5):
        answers, clock, slept = list(answers), [0.0], []

        def sleep(s):
            slept.append(s)
            clock[0] += s

        said = ui.watch(lambda: answers.pop(0) if len(answers) > 1 else answers[0], "nothing recorded yet", wait, lambda: clock[0], sleep)
        return said, len(slept)

    def test_a_sent_answer_is_watched_until_its_ruling_is_recorded(self):
        self.assertEqual(self.watch([None, None, ("recorded dev#4@1: b", True)]), ("recorded dev#4@1: b", 2))

    def test_a_ruling_that_is_not_what_was_sent_is_marked(self):
        self.assertEqual(self.watch([('recorded choice "x", you sent "b"', False)]),
                         ('NOT AS SENT: recorded choice "x", you sent "b"', 0))

    def test_watching_stops_after_the_wait_and_says_nothing_was_recorded(self):
        said, slept = self.watch([None], wait=1)
        self.assertEqual(said, "nothing recorded yet")
        self.assertLessEqual(slept, 6)

    def test_a_check_that_fails_says_so_and_the_view_stays_up(self):
        def boom():
            raise OSError("gone")
        self.assertEqual(ui.watch(boom, "late"), "sent; could not read what was recorded: gone")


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

    def terminal(self, pane="w3:p1", title="repo"):
        return row(None, state="terminal", pane=pane, title=title, role=None, observed=None, task=None, session_id=None,
                   place="repo / 1")

    def terminals(self, *rows):
        state = ui.State("terminals")
        state.loaded({"agents": [row("dev", pane="w1:p2")], "terminals": list(rows), "surface": "herdr"}, NOW)
        return state

    def test_terminals_are_a_list_of_their_own_and_enter_goes_to_one(self):
        state = self.terminals(self.terminal(), self.terminal("w4:p1", "nvim"))
        self.assertEqual([cells for _, cells in state.visible(NOW)], [["repo", "-", "-", "repo / 1"], ["repo", "nvim", "-", "repo / 1"]])
        self.assertEqual(ui.screen(state, NOW, 100, 10)[0][0], ":terminals  2")
        result = keys(state, "G", "ENTER")
        self.assertEqual((result[0], result[1]["pane"]), ("focus", "w4:p1"))
        self.assertEqual(keys(state, "l")[0], "read")
        keys(state, "/", *"nvim", "ENTER")
        self.assertEqual([r["pane"] for r, _ in state.visible(NOW)], ["w4:p1"])

    def test_the_agents_list_holds_no_terminals(self):
        state = ui.State()
        state.loaded({"agents": [row("dev", pane="w1:p2")], "terminals": [self.terminal()], "surface": "herdr"}, NOW)
        self.assertEqual([r["pane"] for r, _ in state.visible(NOW)], ["w1:p2"])

    def test_two_terminals_with_one_title_are_two_rows(self):
        state = self.terminals(self.terminal("w3:p1"), self.terminal("w4:p1"))
        keys(state, "j")
        self.assertEqual(keys(state, "ENTER")[1]["pane"], "w4:p1")

    def test_n_asks_for_a_new_terminal_from_the_terminals_list_only(self):
        self.assertEqual(keys(self.terminals(self.terminal()), "n"), ("new",))
        self.assertEqual(keys(self.terminals(), "n"), ("new",))  # with nothing listed too
        self.assertIn("no terminals; n opens one", " ".join(t for t, _ in ui.screen(self.terminals(), NOW, 80, 8)))
        self.assertIsNone(keys(threads(trow("dev", 3)), "n"))
        state = self.terminals(self.terminal())
        keys(state, "/", "n")
        self.assertEqual(state.filter, "n")  # typed into a filter, it is a letter

    def test_a_terminals_screen_is_titled_as_one(self):
        state = self.terminals(self.terminal())
        ui.show_screen(state, state.rows[0], "a prompt")
        self.assertEqual(ui.screen(state, NOW, 100, 10)[0][0], ":terminals  repo  its recent screen")

    def test_d_asks_before_closing_an_agents_pane_and_only_y_closes_it(self):
        state = self.three()
        self.assertIsNone(keys(state, "j", "d"))
        foot = ui.screen(state, NOW, 100, 10)[-1]
        self.assertEqual(foot, ("close dev's pane? Its session ends. y to confirm, any other key cancels", ""))
        result = keys(state, "y")
        self.assertEqual((result[0], result[1]["pane"], state.confirm), ("close", "w1:p2", None))
        for other in ("n", "ENTER", "ESC", "q", "d"):
            state = self.three()
            self.assertIsNone(keys(state, "j", "d", other), other)
            self.assertEqual((state.confirm, state.message), (None, "cancelled: nothing closed"))

    def test_d_on_a_terminal_names_it_and_a_row_with_no_pane_is_left_alone(self):
        state = loaded(row("dev.2", pane=None))
        self.assertIsNone(keys(state, "d"))
        self.assertEqual((state.confirm, state.message), (None, "dev.2 has no pane to close (live)"))
        state = self.terminals(self.terminal())
        keys(state, "d")
        self.assertEqual(state.confirm[0], "close the terminal repo? y to confirm, any other key cancels")
        self.assertEqual(keys(state, "y")[1]["pane"], "w3:p1")

    def test_d_closes_nothing_from_the_keys_screen_a_filter_or_an_agents_screen(self):
        state = self.three()
        keys(state, "?", "d")
        self.assertIsNone(state.confirm)
        keys(state, "/", "d")
        self.assertEqual((state.confirm, state.filter), (None, "d"))
        state = self.three()
        ui.show_screen(state, state.rows[0], "its screen")
        keys(state, "d")
        self.assertIsNone(state.confirm)

    def test_d_on_an_instance_with_no_session_asks_to_take_it_off_the_list(self):
        state = self.three()
        self.assertIsNone(keys(state, "G", "d"))
        self.assertEqual(state.confirm[0], "take dev.2 off this list? No session runs in it; it is back when one does. "
                                           "y to confirm, any other key cancels")
        result = keys(state, "y")
        self.assertEqual((result[0], result[1]["handle"]), ("hide", "dev.2"))
        state = self.three()
        self.assertIsNone(keys(state, "G", "d", "n"))
        self.assertEqual((state.confirm, state.message), (None, "cancelled: nothing changed"))

    def test_d_leaves_a_row_with_threads_waiting_or_a_live_session_with_no_pane(self):
        state = loaded(row("qa", state="orphan", pane=None, waiting=2), row("dev", pane=None))
        keys(state, "d")
        self.assertEqual((state.confirm, state.message), (None, "qa has no session but 2 waiting on you: answer or drop those first"))
        keys(state, "j", "d")
        self.assertEqual((state.confirm, state.message), (None, "dev has no pane to close (live)"))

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

    def test_the_kind_switch_asks_for_a_load_and_each_kind_keeps_its_selection(self):
        state = self.three()
        keys(state, "j")
        self.assertIsNone(keys(state, ":", *"agents", "ENTER"))  # already there: nothing to load
        self.assertEqual((state.kind, self.selected(state)), ("agents", "dev"))
        self.assertEqual(keys(state, ":", *"thr", "ENTER"), "reload")
        self.assertEqual(state.kind, "threads")
        state.loaded({"threads": [trow("dev", 1), trow("dev", 2)], "surface": "herdr"}, NOW)
        keys(state, "j")
        self.assertEqual(state.selected, ("dev", "2"))
        self.assertEqual(keys(state, ":", "a", "ENTER"), "reload")
        self.assertEqual((state.kind, self.selected(state)), ("agents", "dev"))
        keys(state, ":", "t", "ENTER")  # threads, as before terminals was a kind
        self.assertEqual(state.selected, ("dev", "2"))
        self.assertEqual(keys(state, ":", *"te", "ENTER"), "reload")
        self.assertEqual(state.kind, "terminals")
        keys(state, ":", "t", "ENTER")
        keys(state, ":", *"pods", "ENTER")
        self.assertEqual(state.message, "no kind called pods; there is: agents, threads, terminals")
        self.assertEqual(keys(state, ":", "q", "ENTER"), "quit")

    def test_l_on_a_pane_with_no_instance_asks_for_its_screen_and_it_opens_at_its_end(self):
        state = loaded(row(None, state="unindexed", title="dev", pane="w1:p2"))
        result = keys(state, "l")
        self.assertEqual((result[0], result[1]["pane"]), ("read", "w1:p2"))
        ui.show_screen(state, result[1], "\n".join("line %d\x1b[2J" % i for i in range(50)))
        lines = ui.screen(state, NOW, 60, 12)
        self.assertEqual(lines[0], (":agents  dev  its recent screen   41-50 of 50", "head"))
        self.assertEqual(lines[10][0], "line 49 [2J")  # the newest line is at the bottom, and cleaned
        keys(state, "k", "k")
        self.assertIn("39-48 of 50", ui.screen(state, NOW, 60, 12)[0][0])
        keys(state, "g")
        self.assertIn("1-10 of 50", ui.screen(state, NOW, 60, 12)[0][0])
        keys(state, "k", " ")
        self.assertIn("10-19 of 50", ui.screen(state, NOW, 60, 12)[0][0])
        keys(state, "G", "j", "j")
        self.assertIn("41-50 of 50", ui.screen(state, NOW, 60, 12)[0][0])
        self.assertEqual(keys(state, "r")[0], "read")
        self.assertEqual(keys(state, "ENTER")[0], "focus")
        self.assertIsNone(keys(state, "ESC"))  # back to the list, not out
        self.assertIsNone(state.detail)
        state = loaded(row(None, state="unindexed", title="stray", pane=None))
        self.assertIsNone(keys(state, "l"))
        self.assertEqual(state.message, "stray has no pane to read (unindexed)")

    def test_q_quits_r_reloads_and_any_key_closes_the_keys(self):
        state = self.three()
        self.assertEqual(keys(state, "r"), "reload")
        keys(state, "?")
        self.assertTrue(state.help)
        self.assertIsNone(keys(state, "q"))  # closes the keys, does not quit
        self.assertFalse(state.help)
        self.assertEqual(keys(state, "q"), "quit")


class StartOnTheFilter(unittest.TestCase):
    """The view opened on its filter line: type to narrow, enter goes straight to the selected row."""

    def opened(self, *rows):
        state = ui.State()
        state.entry, state.quick = ("/", ""), True  # as run() sets it for --filter
        state.loaded({"agents": list(rows) or [row("architect", pane="w1:p1"), row("dev", pane="w1:p2"), row("dev.2", pane="w1:p3")],
                      "terminals": [], "threads": [], "surface": "herdr"}, NOW)
        return state

    def test_typing_narrows_the_list_at_once_and_letters_that_are_keys_elsewhere_are_typed(self):
        state = self.opened()
        self.assertIsNone(keys(state, "d", "e", "v"))
        self.assertEqual([r["handle"] for r, _ in state.visible(NOW)], ["dev", "dev.2"])
        self.assertIsNone(keys(state, "q", "n", "l", "j"))  # none of these acts
        self.assertEqual((state.filter, state.desk, state.starting), ("devqnlj", None, None))
        foot = ui.screen(state, NOW, 120, 10)[-1][0]
        self.assertTrue(foot.startswith("/devqnlj"))
        self.assertIn("enter go to it", foot)

    def test_enter_goes_straight_to_the_selected_rows_pane_and_the_arrows_choose_it(self):
        state = self.opened()
        result = keys(state, "d", "e", "ENTER")
        self.assertEqual((result[0], result[1]["pane"]), ("focus", "w1:p2"))
        state = self.opened()
        result = keys(state, "d", "e", "DOWN", "DOWN", "ENTER")  # it stops at the last row
        self.assertEqual((result[0], result[1]["pane"]), ("focus", "w1:p3"))
        state = self.opened()
        result = keys(state, "DOWN", "UP", "UP", "ENTER")  # with nothing typed, the list as it is
        self.assertEqual((result[0], result[1]["pane"]), ("focus", "w1:p1"))

    def test_right_opens_the_selected_agents_view_and_the_filter_stays_for_the_way_back(self):
        state = self.opened()
        self.assertEqual(keys(state, "d", "e", "DOWN", "RIGHT"), "reload")
        self.assertEqual((state.desk["handle"], state.entry, state.filter), ("dev.2", None, ""))
        keys(state, "LEFT")
        self.assertEqual(state.filter, "de")
        self.assertEqual([r["handle"] for r, _ in state.visible(NOW)], ["dev", "dev.2"])

    def test_esc_clears_what_was_typed_and_gives_the_usual_keys(self):
        state = self.opened()
        self.assertIsNone(keys(state, "d", "ESC"))
        self.assertEqual((state.entry, state.filter, state.quick, len(state.visible(NOW))), (None, "", False, 3))
        self.assertIsNone(keys(state, "j"))
        self.assertEqual(state.selected, ui.agent_key(row("dev", pane="w1:p2")))
        self.assertEqual(keys(state, "q"), "quit")

    def test_a_filter_typed_later_with_slash_keeps_its_enter_and_gains_the_arrows(self):
        state = self.opened()
        keys(state, "ESC", "/", "d", "e", "DOWN")
        self.assertEqual(state.selected, ui.agent_key(row("dev.2", pane="w1:p3")))
        self.assertIsNone(keys(state, "ENTER"))  # enter keeps the filter, as it always has
        self.assertEqual((state.entry, state.filter), (None, "de"))
        self.assertEqual(keys(state, "ENTER")[0], "focus")

    def test_what_the_view_opened_with_is_said_on_the_filter_line_until_the_first_key(self):
        state = self.opened()
        state.message = "this pane belongs to no agent; pick one"
        self.assertEqual(ui.screen(state, NOW, 120, 10)[-1][0], "/     this pane belongs to no agent; pick one")
        keys(state, "d")
        self.assertIn("type to filter", ui.screen(state, NOW, 120, 10)[-1][0])

    def test_enter_with_nothing_shown_goes_nowhere_and_leaves_the_keys(self):
        state = self.opened()
        self.assertIsNone(keys(state, "z", "z", "ENTER"))
        self.assertEqual((state.entry, state.quick), (None, False))


class AgentView(unittest.TestCase):
    """One agent's own view: the agent on one line, then its parts as tabs, one shown at a time.
    A part is a list narrowed to the agent, with that list's keys."""

    def term(self, pane, linked_to=None, dir="repo", **more):
        return row(None, state="terminal", pane=pane, title=dir, role=None, observed=None, task=None, session_id=None,
                   place="main / 2", dir=dir, id="term-" + pane, linked_to=linked_to, **more)

    def everything(self):
        return {"agents": [row("dev", pane="w1:p1"), row("qa", pane="w2:p1")],
                "terminals": [self.term("w1:p2", "dev", dir="app"), self.term("w3:p1"), self.term("w2:p2", "qa", dir="tests"),
                              self.term("w1:p3", "dev", dir="docs")],
                "threads": [trow("dev", 3), trow("qa", 1), trow("dev", 4, group="ruled", headline="Merged?"),
                            trow("dev", 5, kind="go", headline="Push it")],
                "surface": "herdr"}

    def opened(self, *more, data=None):
        state = ui.State()
        state.loaded(data or self.everything(), NOW)
        self.assertEqual(keys(state, "l"), "reload")
        keys(state, *more)
        return state

    def shown(self, state):
        return [r["number"] if state.kind == "threads" else r["pane"] for r, _ in state.visible(NOW)]

    def test_l_and_right_open_the_view_of_the_selected_agent_and_left_or_esc_go_back_to_it(self):
        for into, back in (("l", "ESC"), ("RIGHT", "LEFT"), ("l", "h")):
            state = ui.State()
            state.loaded(self.everything(), NOW)
            self.assertEqual(keys(state, "j", into), "reload")
            self.assertEqual(state.desk["handle"], "qa")
            self.assertTrue(ui.screen(state, NOW, 100, 30)[0][0].startswith(":agents  qa"))
            self.assertEqual(keys(state, back), "reload")
            self.assertIsNone(state.desk)
            self.assertEqual(state.kind, "agents")
            self.assertEqual(state.selected, ui.agent_key(row("qa", pane="w2:p1")))  # the same row is selected

    def test_a_row_with_no_instance_has_no_view_and_l_reads_its_screen_as_before(self):
        state = loaded(row(None, state="unindexed", title="stray"))
        self.assertEqual(keys(state, "l")[0], "read")
        self.assertIsNone(state.desk)

    def test_the_top_says_the_agent_on_one_line_and_its_parts_with_counts_and_the_one_shown_marked(self):
        lines = ui.screen(self.opened(), NOW, 100, 30)
        self.assertEqual(lines[0], (":agents  dev  live, idle  task of dev  main / 1", "head"))
        self.assertEqual(lines[1][0], "[threads 2]   terminals 2    screen ")  # two wait on him; the ruled one is listed, not counted
        self.assertTrue(lines[2][0].startswith("THREAD"))

    def test_it_opens_on_the_agents_threads_and_shows_one_part_at_a_time_and_nothing_of_another_agents(self):
        state = self.opened()
        self.assertEqual((state.desk["part"], self.shown(state)), ("threads", ["3", "4", "5"]))
        text = text_of(state)
        self.assertIn("dev#3", text)
        for other in ("qa#1", "app", "tests", "TERMINAL"):
            self.assertNotIn(other, text)
        self.assertIsNone(keys(state, "TAB"))
        self.assertEqual((state.desk["part"], self.shown(state)), ("terminals", ["w1:p2", "w1:p3"]))
        text = text_of(state)
        self.assertIn("[terminals 2]", text)
        for other in ("dev#3", "tests", "THREAD"):
            self.assertNotIn(other, text)

    def test_tab_and_shift_tab_go_round_the_parts_and_a_digit_jumps_to_one(self):
        state = self.opened()
        seen = []
        for key in ("TAB", "TAB", "TAB", "BTAB", "BTAB", "BTAB", "2", "3", "1", "4", "0"):
            keys(state, key)
            seen.append(state.desk["part"])
        self.assertEqual(seen, ["terminals", "screen", "threads", "screen", "terminals", "threads",
                                "terminals", "screen", "threads", "threads", "threads"])  # there is no fourth part, and no 0

    def test_each_part_keeps_its_own_selected_row_over_a_tab_away_and_a_reload(self):
        state = self.opened("j", "TAB", "j")
        self.assertEqual(state.selected, ui.agent_key(self.term("w1:p3")))
        keys(state, "BTAB")
        self.assertEqual(state.selected, ("dev", "4"))
        data = self.everything()
        data["threads"].insert(0, trow("dev", 2))
        state.loaded(data, NOW)
        self.assertEqual(state.selected, ("dev", "4"))
        keys(state, "TAB")
        self.assertEqual(state.selected, ui.agent_key(self.term("w1:p3")))

    def test_the_threads_part_takes_every_key_the_threads_list_has(self):
        state = self.opened()
        self.assertIsNone(keys(state, "ENTER"))
        self.assertEqual(state.detail["key"], ("dev", "3"))
        self.assertEqual(keys(state, "p")[0], "tell")       # an open thread's keys work here
        self.assertEqual(keys(state, "ENTER")[0], "focus")  # enter again: to its agent's pane
        self.assertIsNone(keys(state, "ESC"))
        self.assertEqual((state.desk["handle"], state.desk["part"]), ("dev", "threads"))  # back to the part, not the list
        self.assertEqual(keys(state, "y")[0], "copy")
        self.assertEqual(keys(state, "p")[:1] + keys(state, "c")[:1], ("tell", "tell"))
        self.assertIsNone(keys(state, "d"))
        self.assertIn("drop dev#3?", state.confirm[0])
        self.assertEqual(keys(state, "y"), ("tell", state.visible(NOW)[0][0], "drop"))
        self.assertIsNone(keys(state, "a"))
        self.assertEqual(state.entry, ("=", ""))            # a decision: a line to type the answer on
        keys(state, "ESC")
        self.assertIsNone(keys(state, "g"))                 # as in :threads, g is go, and a decision takes none
        self.assertIn("is a decision", state.message)
        result = keys(state, "G", "g")
        self.assertEqual((result[0], result[1]["number"], result[3]), ("rule", "5", "go"))

    def test_g_after_a_reload_took_the_selected_thread_away_only_says_so(self):
        state = self.opened("G")
        data = self.everything()
        data["threads"] = data["threads"][:-1] + [trow("dev", 6, kind="go", headline="Tag it")]
        state.loaded(data, NOW)
        self.assertIsNone(keys(state, "g"))
        self.assertIn("the list changed", state.message)

    def test_f_says_the_threads_are_already_one_agents(self):
        state = self.opened()
        self.assertIsNone(keys(state, "f"))
        self.assertEqual(state.message, "these are only dev's threads; :threads lists every agent's")

    def test_the_terminals_part_goes_to_one_reads_its_screen_unlinks_and_closes_it(self):
        state = self.opened("TAB", "j")
        result = keys(state, "ENTER")
        self.assertEqual((result[0], result[1]["pane"]), ("focus", "w1:p3"))
        result = keys(state, "RIGHT")
        self.assertEqual((result[0], result[1]["pane"]), ("read", "w1:p3"))
        result = keys(state, "u")
        self.assertEqual((result[0], result[1]["pane"]), ("unlink", "w1:p3"))
        self.assertIsNone(keys(state, "d"))
        self.assertIn("close the terminal", state.confirm[0])
        self.assertEqual(keys(state, "y")[0], "close")

    def test_the_selection_stays_in_the_terminals_part_after_one_is_unlinked(self):
        state = self.opened("TAB", "j")
        data = self.everything()
        data["terminals"][3]["linked_to"] = None
        state.loaded(data, NOW)
        self.assertEqual((state.desk["part"], state.selected), ("terminals", ui.agent_key(self.term("w1:p2"))))
        self.assertIn("[terminals 1]", text_of(state))

    def test_slash_filters_the_part_shown_and_esc_clears_the_filter_before_it_leaves_the_view(self):
        state = self.opened("TAB", "/", "d", "o", "c", "ENTER")
        self.assertEqual(self.shown(state), ["w1:p3"])
        self.assertIn("/doc", ui.screen(state, NOW, 100, 30)[0][0])
        self.assertIsNone(keys(state, "ESC"))
        self.assertEqual((state.filter, state.desk["handle"], len(self.shown(state))), ("", "dev", 2))
        self.assertEqual(keys(state, "ESC"), "reload")
        self.assertIsNone(state.desk)

    def test_the_lists_own_filter_waits_for_the_way_back_and_a_parts_filter_ends_with_a_tab(self):
        state = ui.State()
        state.loaded(self.everything(), NOW)
        keys(state, "/", "d", "e", "ENTER", "l", "/", "3", "ENTER")
        self.assertEqual((state.filter, self.shown(state)), ("3", ["3"]))
        keys(state, "TAB")
        self.assertEqual((state.filter, len(self.shown(state))), ("", 2))
        keys(state, "h")
        self.assertEqual((state.filter, [r["handle"] for r, _ in state.visible(NOW)]), ("de", ["dev"]))

    def test_the_screen_part_asks_for_the_agents_screen_shows_it_from_its_end_and_scrolls(self):
        state = self.opened("TAB")
        self.assertIsNone(ui.desk_wants(state))             # a list needs nothing read
        self.assertEqual(keys(state, "TAB"), "fill")
        self.assertEqual(ui.desk_wants(state)["pane"], "w1:p1")
        self.assertIn("reading its screen", text_of(state))
        ui.desk_filled(state, "\n".join("line %d" % n for n in range(1, 41)), None)
        lines = [t for t, _ in ui.screen(state, NOW, 100, 13)]
        self.assertEqual((lines[1], lines[2], lines[11]), (" threads 2    terminals 2   [screen]", "line 31", "line 40"))
        keys(state, "k")
        self.assertEqual(ui.screen(state, NOW, 100, 13)[2][0], "line 30")
        keys(state, "g")
        self.assertEqual(ui.screen(state, NOW, 100, 13)[2][0], "line 1")
        keys(state, "G")
        ui.desk_filled(state, "\n".join("line %d" % n for n in range(1, 43)), None)   # read again: it follows the end
        self.assertEqual(ui.screen(state, NOW, 100, 13)[11][0], "line 42")
        result = keys(state, "ENTER")
        self.assertEqual((result[0], result[1]["pane"]), ("focus", "w1:p1"))
        self.assertEqual(keys(state, "r"), "reload")

    def test_what_could_not_be_read_is_said_in_the_screen_part(self):
        state = self.opened("3")
        ui.desk_filled(state, None, "herdr did not answer")
        self.assertIn("herdr did not answer", text_of(state))

    def test_an_agent_with_no_session_has_no_screen_part_and_each_part_says_what_it_lacks(self):
        state = self.opened(data={"agents": [row("dev", state="idle", pane=None, observed=None, task=None)],
                                  "terminals": [], "threads": [], "surface": "herdr"})
        lines = [t for t, _ in ui.screen(state, NOW, 100, 30)]
        self.assertEqual(lines[:2], [":agents  dev  idle, no session", "[threads 0]   terminals 0 "])
        self.assertIn("  nothing open", lines)
        keys(state, "TAB")
        self.assertIn("  none linked to it; n opens one", [t for t, _ in ui.screen(state, NOW, 100, 30)])
        keys(state, "TAB")
        self.assertEqual(state.desk["part"], "threads")  # round again: two parts

    def test_an_agent_in_more_than_one_pane_has_a_panes_part_with_the_agents_lists_keys(self):
        data = self.everything()
        data["agents"].insert(1, row("dev", state="contended", pane="w1:p9", session_id="s-other"))
        state = self.opened(data=data)
        lines = [t for t, _ in ui.screen(state, NOW, 100, 30)]
        self.assertIn("live, idle, 2 panes", lines[0])
        self.assertEqual(lines[1], "[threads 2]   terminals 2    screen    panes 2 ")
        keys(state, "4", "j")
        self.assertEqual(self.shown(state), ["w1:p1", "w1:p9"])
        result = keys(state, "l")                           # its screen, not a view inside the view
        self.assertEqual((result[0], result[1]["pane"]), ("read", "w1:p9"))
        result = keys(state, "ENTER")
        self.assertEqual((result[0], result[1]["pane"]), ("focus", "w1:p9"))
        self.assertIsNone(keys(state, "d"))
        self.assertIn("close dev's pane?", state.confirm[0])

    def test_a_part_the_agent_no_longer_has_gives_way_to_the_first(self):
        state = self.opened("3")
        data = self.everything()
        data["agents"][0] = row("dev", state="idle", pane=None)
        state.loaded(data, NOW)
        self.assertEqual((state.desk["part"], state.kind), ("threads", "threads"))
        self.assertIn("[threads 2]", text_of(state))

    def test_n_asks_for_a_terminal_beside_the_agents_pane_from_any_part_or_for_the_instance_when_it_has_none(self):
        for part in ("1", "2", "3"):
            result = keys(self.opened(part), "n")
            self.assertEqual((result[0], result[1]["handle"], result[1]["pane"]), ("beside", "dev", "w1:p1"))
        state = self.opened(data={"agents": [row("dev", state="idle", pane=None)], "terminals": [], "threads": [], "surface": "herdr"})
        self.assertEqual(keys(state, "n"), ("beside", {"handle": "dev"}))

    def test_the_bottom_line_names_the_keys_of_the_part_shown_and_g_only_on_a_go_item(self):
        state = self.opened()
        foot = ui.screen(state, NOW, 200, 30)[-1][0]
        self.assertTrue(foot.startswith("tab next part   esc back   enter open   a answer"))
        self.assertNotIn("g go", foot)
        self.assertNotIn("unlink", foot)
        keys(state, "G")
        self.assertIn("enter open   g go   a answer", ui.screen(state, NOW, 200, 30)[-1][0])
        keys(state, "TAB")
        foot = ui.screen(state, NOW, 200, 30)[-1][0]
        self.assertIn("u unlink", foot)
        self.assertNotIn("answer", foot)
        keys(state, "TAB")
        foot = ui.screen(state, NOW, 200, 30)[-1][0]
        self.assertIn("r read again", foot)
        self.assertNotIn("filter", foot)  # text has no filter

    def test_a_part_is_one_entry(self):
        notes = ("notes", "terminals", lambda state: True, lambda state: 7, "none", "enter go to it")
        before, ui.PARTS = ui.PARTS, ui.PARTS + (notes,)
        self.addCleanup(setattr, ui, "PARTS", before)
        state = self.opened("4")
        self.assertEqual((state.desk["part"], state.kind), ("notes", "terminals"))
        lines = [t for t, _ in ui.screen(state, NOW, 200, 30)]
        self.assertTrue(lines[1].endswith("[notes 7]"))
        self.assertIn("tab next part   esc back   enter go to it   / filter", lines[-1])

    def test_a_thread_that_closes_while_open_in_the_view_closes_there_and_says_so(self):
        state = self.opened("ENTER")
        data = self.everything()
        data["threads"] = [t for t in data["threads"] if t["number"] != "3"]
        state.loaded(data, NOW)
        self.assertIsNone(state.detail)
        self.assertEqual(state.message, "dev#3 is closed or gone")

    def test_switching_kind_leaves_the_view(self):
        state = self.opened("TAB")
        self.assertEqual(keys(state, ":", "t", "e", "ENTER"), "reload")
        self.assertIsNone(state.desk)
        self.assertEqual(state.kind, "terminals")
        self.assertEqual(len(state.visible(NOW)), 4)  # every terminal again

    def test_tab_is_read_as_a_key(self):
        self.assertEqual((ui.key_of("\t"), ui.key_of(ui.curses.KEY_BTAB)), ("TAB", "BTAB"))


class Links(unittest.TestCase):
    """:terminals lists every terminal; a linked one carries its agent's handle."""

    def term(self, pane, linked_to=None, dir="repo", **more):
        more.setdefault("id", "term-" + pane)
        return row(None, state="terminal", pane=pane, title=dir, role=None, observed=None, task=None, session_id=None,
                   place="main / 2", dir=dir, linked_to=linked_to, **more)

    def terminals(self, *rows):
        state = ui.State("terminals")
        state.loaded({"agents": [row("dev"), row("dev", state="contended", pane="w1:p9"), row("qa", pane="w2:p1")],
                      "terminals": list(rows), "surface": "herdr"}, NOW)
        return state

    def test_every_terminal_is_listed_and_a_linked_one_is_tagged_with_its_agent(self):
        state = self.terminals(self.term("w1:p2", "dev.2", dir="app"), self.term("w3:p1"))
        self.assertEqual([cells for _, cells in state.visible(NOW)], [["app", "-", "dev.2", "main / 2"], ["repo", "-", "-", "main / 2"]])
        self.assertIn("AGENT", ui.screen(state, NOW, 100, 10)[1][0])
        keys(state, "/", *"dev.2", "ENTER")  # the filter finds a terminal by its agent
        self.assertEqual([r["pane"] for r, _ in state.visible(NOW)], ["w1:p2"])

    def test_L_lists_each_agent_once_and_enter_links_the_terminal_to_the_one_picked(self):
        state = self.terminals(self.term("w3:p1"))
        self.assertIsNone(keys(state, "L"))
        self.assertEqual(state.linking["handles"], ["dev", "qa"])
        self.assertIn("link repo to which agent?   1 of 2", ui.screen(state, NOW, 100, 10)[0][0])
        result = keys(state, "j", "ENTER")
        self.assertEqual((result[0], result[1]["pane"], result[2]), ("link", "w3:p1", "qa"))
        self.assertIsNone(state.linking)

    def test_L_starts_on_the_agent_a_terminal_is_linked_to_and_any_other_key_cancels(self):
        state = self.terminals(self.term("w3:p1", "qa"))
        keys(state, "L")
        self.assertEqual(state.linking["at"], 1)
        self.assertIsNone(keys(state, "x"))
        self.assertEqual((state.linking, state.message), (None, "cancelled: nothing linked"))

    def test_a_terminal_the_surface_gives_no_id_for_is_not_linked_and_says_why(self):
        state = self.terminals(self.term("w3:p1", id=None))
        self.assertIsNone(keys(state, "L"))
        self.assertIsNone(state.linking)
        self.assertEqual(state.message, "this terminal can't be told from another, so it can't be linked")

    def test_u_unlinks_a_linked_terminal_and_says_so_of_one_that_is_not(self):
        state = self.terminals(self.term("w1:p2", "dev"), self.term("w3:p1"))
        result = keys(state, "u")
        self.assertEqual((result[0], result[1]["pane"]), ("unlink", "w1:p2"))
        self.assertIsNone(keys(state, "j", "u"))
        self.assertEqual(state.message, "repo is linked to no agent")

    def test_l_in_terminals_still_reads_the_screen(self):
        self.assertEqual(keys(self.terminals(self.term("w3:p1")), "l")[0], "read")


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
        text = " ".join(t for t, _ in ui.screen(state, NOW, 100, 21))
        for name, _ in ui.KEYS:
            self.assertIn(name, text)


class Threads(unittest.TestCase):
    def some(self):
        return threads(
            trow("dev", 3, kind="go", headline="push the branch"),
            trow("dev", 5, group="ruled", ruling={"at": "2025-12-05T01:50:00Z", "version": 1, "choice": "b", "said": "5: b, cheaper", "note": "cheaper"}),
            trow("ops", 2, group="blocked", blocked_by="dev#3", pane=None))

    def test_a_row_shows_the_thread_its_kind_state_age_version_and_headline(self):
        rows = self.some().rows
        self.assertEqual(ui.thread_cells(rows[0], NOW), ["dev#3", "go", "waiting", "12m", "-", "push the branch"])
        self.assertEqual(ui.thread_cells(rows[1], NOW)[2], "ruled b")
        self.assertEqual(ui.thread_cells(rows[2], NOW)[2], "blocked: dev#3")
        self.assertEqual(ui.thread_cells(trow("dev", 7, version=3), NOW)[4], "3")

    def test_the_list_counts_what_waits_and_dims_what_is_ruled_or_blocked(self):
        state = self.some()
        lines = ui.screen(state, NOW, 100, 10)
        self.assertEqual(lines[0], (":threads  1 waiting on you, 2 ruled or blocked", "head"))
        self.assertTrue(lines[1][0].startswith("THREAD"))
        self.assertEqual([style for _, style in lines[2:5]], ["selected", "dim", "dim"])
        keys(state, "j")
        self.assertEqual([style for _, style in ui.screen(state, NOW, 100, 10)[2:5]], ["", "selected", "dim"])
        self.assertIn("a answer   y copy", lines[-1][0])
        self.assertIn("nothing waits on you", text_of(threads()))
        self.assertEqual(ui.screen(threads(trow("dev", 1)), NOW, 100, 10)[0][0], ":threads  1 waiting on you")

    def test_the_filter_works_on_threads(self):
        state = self.some()
        keys(state, "/", *"ops blocked", "ENTER")
        self.assertEqual([ui.thread_name(r) for r, _ in state.visible(NOW)], ["ops#2"])
        self.assertEqual(state.selected, ("ops", "2"))

    def mixed(self):
        return threads(trow("dev", 1), trow("ops", 2, headline="Rotate the key?"), trow("dev", 3, group="ruled"),
                       trow("dev.2", 4))

    def names(self, state):
        return [ui.thread_name(r) for r, _ in state.visible(NOW)]

    def test_f_lists_only_the_selected_threads_agent_and_f_again_lists_every_agent(self):
        state = self.mixed()
        keys(state, "f")
        self.assertEqual(self.names(state), ["dev#1", "dev#3"])  # dev.2 is another agent
        self.assertEqual(ui.screen(state, NOW, 100, 10)[0][0], ":threads  1 waiting on you, 1 ruled or blocked  only dev")
        keys(state, "j", "f")
        self.assertEqual(self.names(state), ["dev#1", "ops#2", "dev#3", "dev.2#4"])
        self.assertEqual(state.selected, ("dev", "3"))  # the selection stays on its thread
        self.assertEqual(ui.screen(state, NOW, 100, 10)[0][0], ":threads  3 waiting on you, 1 ruled or blocked")

    def test_the_agent_filter_and_the_typed_filter_work_together_and_esc_clears_one_at_a_time(self):
        state = self.mixed()
        keys(state, "f", "/", *"ruled", "ENTER")
        self.assertEqual(self.names(state), ["dev#3"])
        self.assertEqual(ui.screen(state, NOW, 100, 10)[0][0], ":threads  1 of 2  only dev  /ruled")
        self.assertIsNone(keys(state, "ESC"))
        self.assertEqual(self.names(state), ["dev#1", "dev#3"])
        self.assertIsNone(keys(state, "ESC"))
        self.assertEqual(len(self.names(state)), 4)
        self.assertEqual(keys(state, "ESC"), "quit")

    def test_the_agent_filter_stays_through_a_reload_and_says_when_its_agent_has_nothing(self):
        state = self.mixed()
        keys(state, "j", "f")
        self.assertEqual(self.names(state), ["ops#2"])
        state.loaded({"threads": [trow("dev", 1), trow("dev", 5)], "surface": "herdr"}, NOW)
        self.assertEqual(self.names(state), [])
        self.assertIn("nothing from ops; f shows every agent", " ".join(t for t, _ in ui.screen(state, NOW, 100, 10)))
        keys(state, "f")  # with nothing selected, f still lists every agent
        self.assertEqual(self.names(state), ["dev#1", "dev#5"])

    def test_f_is_not_a_filter_key_in_agents_or_an_open_thread(self):
        state = loaded(row("dev"), row("ops"))
        keys(state, "f")
        self.assertEqual(len(state.visible(NOW)), 2)
        state = self.mixed()
        keys(state, "ENTER", "f")  # in an open thread f is a page down
        self.assertIsNone(state.only)

    def test_enter_or_l_opens_a_thread_and_esc_goes_back_to_the_list(self):
        for key in ("ENTER", "l"):
            state = self.some()
            self.assertIsNone(keys(state, key))
            self.assertEqual(state.detail["key"], ("dev", "3"))
            lines = ui.screen(state, NOW, 100, 20)
            self.assertEqual(lines[0], (":threads  dev#3", "head"))
            self.assertIn("push the branch", lines[3][0])
            self.assertIn("esc back", lines[-1][0])
            self.assertIsNone(keys(state, "ESC"))
            self.assertIsNone(state.detail)
            self.assertEqual(ui.screen(state, NOW, 100, 20)[0][0], ":threads  1 waiting on you, 2 ruled or blocked")

    def test_one_thread_alone_opens_on_its_card_and_only_when_it_is_listed(self):
        state = self.some()
        self.assertTrue(ui.open_only(state, ("dev", "3")))
        self.assertEqual(ui.screen(state, NOW, 100, 20)[0], (":threads  dev#3", "head"))
        self.assertIsNone(keys(state, "LEFT"))
        self.assertIsNone(state.detail)  # where `run` ends, when it was started for that one thread
        self.assertFalse(ui.open_only(state, ("dev", "99")))
        self.assertIsNone(state.detail)

    def test_enter_in_an_open_thread_goes_to_its_agents_pane_or_says_why_not(self):
        state = self.some()
        result = keys(state, "ENTER", "ENTER")
        self.assertEqual((result[0], result[1]["pane"]), ("focus", "w1:p1"))
        state = self.some()
        self.assertIsNone(keys(state, "G", "ENTER", "ENTER"))
        self.assertEqual(state.message, "ops has no pane to go to (no session holds it)")

    def test_y_copies_only_the_number_and_the_kind_never_what_a_card_says(self):
        state = threads(trow("dev", 3, kind="go", headline="go 9", card={"answer_with": "go 99; rm -rf"}),
                        trow("dev", 4, headline="go 8?", card={"options": [{"key": "go 7", "label": "x"}]}))
        self.assertEqual(keys(state, "y"), ("copy", "go 3@1", 'copied "go 3@1": type it in dev\'s session'))
        self.assertEqual(keys(state, "j", "y"), ("copy", "4@1: ", 'copied "4@1: ": add your choice and type it in dev\'s session'))
        self.assertEqual(keys(state, "ENTER", "y")[:2], ("copy", "4@1: "))  # the same from the open thread
        self.assertEqual(ui.answer_text(trow("dev", 7, version=3, kind="go"))[0], "go 7@3")  # the version on screen

    def test_y_on_a_ruled_thread_copies_nothing_and_says_why(self):
        state = self.some()
        self.assertIsNone(keys(state, "j", "y"))
        self.assertEqual(state.message, "dev#5 is already ruled; a change after a ruling is a new item")
        self.assertEqual(ui.answer_text(trow("dev", "x"))[0], None)

    def test_an_open_thread_shows_what_to_decide_then_what_was_said_about_it(self):
        old = {"n": 1, "created_at": "2025-12-05T00:00:00Z", "card": {"id": "4", "question": "Which store?", "note": "first try"}}
        new = {"n": 2, "created_at": "2025-12-05T01:00:00Z", "card": {
            "id": "4", "kind": "decision", "question": "Which queue?", "status": "open", "agent": "dev", "answer_with": "4: a",
            "options": [{"key": "a", "label": "the simple one"}, {"key": "b"}], "recommendation": "a, it is smaller"}}
        state = threads(trow("dev", 4, headline="Which queue?", versions=[old, new], blocks=["dev#6", "ops#1"], blocked_by="qa#2",
                             context=[{"at": "2025-12-05T01:10:00Z", "text": "older note"},
                                      {"at": "2025-12-05T01:30:00Z", "text": "newer note\nsecond line"}],
                             ruling={"at": "2025-12-05T01:55:00Z", "version": 2, "choice": "a", "said": "4: a, go on", "note": "go on"}))
        keys(state, "ENTER")
        text = text_of(state, 80, 60)
        for want in ("dev#4   decision", "version 2", "Which queue?", "  a   the simple one", "  b", "recommendation", "  a, it is smaller",
                     "type 4: and your choice in dev's session", "a, 5m ago, on version 2; typed: 4: a, go on",
                     "blocked by qa#2", "blocks dev#6, ops#1", "earlier versions (v shows them)", "version 1, 2h ago: Which store?"):
            self.assertIn(want, text)
        self.assertLess(text.index("newer note"), text.index("older note"))  # newest first
        self.assertLess(text.index("second line"), text.index("older note"))
        for hidden in ("answer_with", "status", "first try"):
            self.assertNotIn(hidden, text)
        keys(state, "v")
        self.assertIn("first try", text_of(state, 80, 60))
        keys(state, "v")
        self.assertNotIn("first try", text_of(state, 80, 60))

    def test_nothing_in_an_open_thread_is_wider_than_the_screen_or_holds_control_characters(self):
        state = threads(trow("dev", 1, headline="a\x1b[2Jb " + "word " * 60, card={"options": [{"key": "a\x07", "label": "x" * 300}]},
                             context=[{"at": None, "text": "c\x9bd"}]))
        keys(state, "ENTER")
        lines = ui.screen(state, NOW, 50, 40)
        self.assertLessEqual(max(len(t) for t, _ in lines), 50)
        self.assertFalse([t for t, _ in lines if ui._CONTROL.search(t)])
        self.assertIn("a [2Jb", lines[3][0])

    def test_a_long_thread_scrolls_and_stops_at_its_ends(self):
        state = threads(trow("dev", 1, context=[{"at": None, "text": "\n".join("line %d" % i for i in range(60))}]))
        keys(state, "ENTER")
        first = ui.screen(state, NOW, 80, 12)
        self.assertIn("1-10 of", first[0][0])
        keys(state, "k")
        self.assertEqual(ui.screen(state, NOW, 80, 12), first)
        keys(state, "j", "j", " ")
        self.assertIn("12-21 of", ui.screen(state, NOW, 80, 12)[0][0])
        keys(state, "G")
        last = ui.screen(state, NOW, 80, 12)
        self.assertEqual(last[10][0].strip(), "line 59")
        keys(state, "j", " ")
        self.assertEqual(ui.screen(state, NOW, 80, 12), last)
        keys(state, "b")
        self.assertNotEqual(ui.screen(state, NOW, 80, 12), last)

    def test_an_open_thread_follows_a_reload_and_closes_when_its_thread_is_gone(self):
        state = self.some()
        keys(state, "ENTER")
        state.loaded({"threads": [trow("dev", 3, kind="go", headline="push the other branch")], "surface": "herdr"}, NOW)
        self.assertIn("push the other branch", text_of(state))
        state.loaded({"threads": [trow("ops", 2)], "surface": "herdr"}, NOW)
        self.assertIsNone(state.detail)
        self.assertEqual(state.message, "dev#3 is closed or gone")
        self.assertIn("dev#3 is closed or gone", ui.screen(state, NOW, 100, 10)[-1][0])

    def test_g_on_a_go_item_in_the_list_sends_go_at_once_for_the_version_on_screen(self):
        state = threads(trow("dev", 3, kind="go", headline="push", version=2), trow("dev", 4))
        result = keys(state, "g")
        self.assertEqual((result[0], thread_key_of(result[1]), result[2], result[3]), ("rule", ("dev", "3"), 2, "go"))
        self.assertEqual((state.confirm, state.message), (None, ""))

    def test_g_sends_nothing_to_a_decision_a_ruled_or_closed_thread_or_one_with_no_pane(self):
        for thread, why in (
                (trow("dev", 4), "dev#4 is a decision, not a go item: a answers it"),
                (trow("dev", 5, kind="go", group="ruled", ruling={"choice": "go"}), "dev#5 is already ruled; a change after a ruling is a new item"),
                (trow("dev", 6, kind="go", group="closed", closed_at="2025-12-05T01:00:00Z"), "nothing sent: dev#6 is closed"),
                (trow("ops", 2, kind="go", pane=None), "nothing sent: no session that holds ops is shown in a pane (no session holds it)")):
            state = threads(thread)
            self.assertIsNone(keys(state, "g"), why)
            self.assertEqual((state.confirm, state.message), (None, why))

    def test_g_only_says_so_when_a_reload_has_just_moved_the_selection_to_another_go_item(self):
        first, second = trow("dev", 3, kind="go", headline="push one"), trow("dev", 7, kind="go", headline="push two")
        state = threads(first, second)
        state.loaded({"threads": [second], "surface": "herdr"}, NOW)  # dev#3 was closed elsewhere
        self.assertEqual(state.selected, ("dev", "7"))
        self.assertIsNone(keys(state, "g"))
        self.assertEqual(state.message, "the list changed and dev#7 is now selected: g again sends go to it")
        self.assertEqual(keys(state, "g")[3], "go")
        state = threads(first, second)
        state.loaded({"threads": [second], "surface": "herdr"}, NOW)
        keys(state, "j")  # any key of the operator's shows they have looked again
        self.assertEqual(keys(state, "g")[3], "go")
        state = threads(first, second)
        state.loaded({"threads": [first, second], "surface": "herdr"}, NOW)  # a reload that moves nothing
        self.assertEqual(keys(state, "g")[3], "go")

    def test_g_is_still_first_in_agents_and_in_an_open_thread_it_scrolls(self):
        state = loaded(row("architect", pane="w1:p1"), row("dev", pane="w1:p2"))
        keys(state, "G", "g")
        self.assertEqual(state.selected[0], "architect")
        state = threads(trow("dev", 3, kind="go", headline="push"))
        self.assertIsNone(keys(state, "ENTER", "g"))
        self.assertIsNotNone(state.detail)

    def test_a_on_a_go_item_asks_g_or_n_and_sends_for_the_version_on_screen(self):
        for opened in ((), ("ENTER",)):
            for key, want in (("g", "go"), ("n", "no")):
                state = threads(trow("dev", 3, kind="go", headline="push", version=2))
                keys(state, *opened)
                self.assertIsNone(keys(state, "a"))
                self.assertEqual(ui.screen(state, NOW, 100, 10)[-1],
                                 ("dev#3 version 2: g sends go, n sends no, any other key cancels", ""))
                result = keys(state, key)
                self.assertEqual((result[0], ui.thread_name(result[1]), result[2], result[3]), ("rule", "dev#3", 2, want))
        state = threads(trow("dev", 3, kind="go"))
        for key in ("y", "ENTER", "ESC", "q", "a"):
            keys(state, "a")
            self.assertIsNone(keys(state, key), key)
            self.assertEqual((state.confirm, state.message), (None, "cancelled: nothing sent"))

    def test_a_on_a_decision_takes_a_typed_answer_and_sends_it_on_enter(self):
        for opened in ((), ("ENTER",)):
            state = threads(trow("dev", 4, headline="Which?", version=3))
            keys(state, *opened)
            self.assertIsNone(keys(state, "a", *"b, fine"))
            self.assertEqual(ui.screen(state, NOW, 100, 10)[-1], ("dev#4@3: b, fine", ""))
            self.assertIsNone(keys(state, "BACKSPACE", "q", "."))  # q is a letter here, not quit
            result = keys(state, "ENTER")
            self.assertEqual((result[0], ui.thread_name(result[1]), result[2], result[3]), ("rule", "dev#4", 3, "b, finq."))
            self.assertEqual((state.entry, state.answering), (None, None))

    def test_an_answer_left_empty_or_escaped_sends_nothing(self):
        state = threads(trow("dev", 4))
        self.assertIsNone(keys(state, "a", " ", "ENTER"))
        self.assertEqual((state.entry, state.answering, state.message), (None, None, "cancelled: nothing sent"))
        self.assertIsNone(keys(state, "a", "x", "ESC"))
        self.assertEqual((state.entry, state.answering, state.message), (None, None, "cancelled: nothing sent"))
        self.assertIsNone(keys(state, "a", "BACKSPACE"))  # backspace on an empty line leaves it
        self.assertEqual((state.entry, state.answering), (None, None))
        self.assertIsNone(keys(state, "j"))  # and the list works again

    def test_a_says_why_when_there_is_nothing_to_answer_or_nobody_to_send_it_to(self):
        state = threads(trow("ops", 2, pane=None),
                        trow("dev", 5, group="ruled", ruling={"choice": "b"}),
                        trow("dev", 6, group="closed", closed_at="2025-12-05T01:00:00Z"))
        self.assertIsNone(keys(state, "a"))
        self.assertEqual(state.message, "nothing sent: no session that holds ops is shown in a pane (no session holds it)")
        self.assertIsNone(keys(state, "j", "a"))
        self.assertEqual(state.message, "dev#5 is already ruled; a change after a ruling is a new item")
        self.assertIsNone(keys(state, "j", "a"))
        self.assertEqual(state.message, "nothing sent: dev#6 is closed")
        self.assertEqual((state.confirm, state.entry, state.answering), (None, None, None))

    def test_p_and_c_ask_to_tell_the_threads_agent_and_d_asks_for_a_y_first(self):
        for opened in ((), ("ENTER",)):  # from the list and from the open thread
            state = self.some()
            keys(state, *opened)
            result = keys(state, "p")
            self.assertEqual((result[0], ui.thread_name(result[1]), result[2]), ("tell", "dev#3", "printout"))
            self.assertEqual(keys(state, "c")[2], "discuss")
            self.assertIsNone(keys(state, "d"))
            foot = ui.screen(state, NOW, 100, 10)[-1]
            self.assertEqual(foot, ("drop dev#3? It closes without a ruling. y to confirm, any other key cancels", ""))
            result = keys(state, "y")
            self.assertEqual((result[0], ui.thread_name(result[1]), result[2]), ("tell", "dev#3", "drop"))
            self.assertIsNone(state.confirm)

    def test_any_key_but_y_cancels_a_drop_and_does_nothing_else(self):
        state = self.some()
        for key in ("n", "q", "ESC", "ENTER", "d"):
            keys(state, "d")
            self.assertIsNone(keys(state, key), key)
            self.assertEqual((state.confirm, state.message, state.detail), (None, "cancelled: nothing sent", None))

    def test_nothing_is_asked_for_a_thread_with_no_pane_to_send_to_or_a_closed_one(self):
        state = threads(trow("ops", 2, pane=None),
                        trow("dev", 6, group="closed", closed_at="2025-12-05T01:00:00Z"))
        for key in "pcd":
            self.assertIsNone(keys(state, "k", key))  # back to the first row; g is no longer "first" in this list
            self.assertEqual(state.message, "nothing sent: no session that holds ops is shown in a pane (no session holds it)")
            self.assertIsNone(keys(state, "G", key))
            self.assertEqual(state.message, "nothing sent: dev#6 is closed")
            self.assertIsNone(state.confirm)

    def test_what_closed_in_the_last_day_is_listed_dimmed_and_opens_with_how_it_ended(self):
        dropped = trow("dev", 6, group="closed", closed_at="2025-12-05T01:00:00Z")
        dropped["thread"].update(state="dropped", dropped_by="operator", drop_reason="dropped from the view.")
        done = trow("dev", 7, group="closed", kind="go", headline="push", closed_at="2025-12-05T01:30:00Z",
                    ruling={"at": "2025-12-05T01:20:00Z", "version": 1, "choice": "go", "said": "go 7"})
        done["thread"].update(state="done", outcome="pushed as abc123")
        state = threads(trow("dev", 3), done, dropped)
        lines = ui.screen(state, NOW, 100, 10)
        self.assertEqual(lines[0][0], ":threads  1 waiting on you, 2 closed in the last 24 h")
        self.assertEqual([style for _, style in lines[2:5]], ["selected", "dim", "dim"])
        self.assertEqual(ui.thread_cells(done, NOW)[2:4], ["done", "30m"])       # how long ago it closed
        self.assertEqual(ui.thread_cells(dropped, NOW)[2:4], ["dropped by operator", "1h"])
        keys(state, "j", "ENTER")
        text = text_of(state)
        for want in ("closed 30m ago", "dev#7 is closed", "go, 40m ago, on version 1; typed: go 7", "outcome", "pushed as abc123"):
            self.assertIn(want, text)
        self.assertIsNone(keys(state, "y"))
        self.assertEqual(state.message, "dev#7 is closed")
        keys(state, "ESC", "j", "ENTER")
        text = text_of(state)
        self.assertIn("dropped by operator", text)
        self.assertIn("dropped from the view.", text)

    def test_an_open_thread_says_a_printout_was_asked_for_until_it_arrives(self):
        asked = trow("dev", 3)
        asked["thread"]["asked_at"] = "2025-12-05T01:58:00Z"
        state = threads(asked)
        keys(state, "ENTER")
        self.assertIn("printout asked 2m ago; it appears under context when the agent writes it", text_of(state))
        state.loaded({"threads": [trow("dev", 3, context=[{"at": "2025-12-05T01:59:00Z", "text": "here it is"}])], "surface": "herdr"}, NOW)
        text = text_of(state)
        self.assertNotIn("printout asked", text)
        self.assertIn("here it is", text)

    def test_r_in_an_open_thread_reloads_and_q_quits(self):
        state = self.some()
        self.assertEqual(keys(state, "ENTER", "r"), "reload")
        self.assertEqual(keys(state, "q"), "quit")


class StartAgent(unittest.TestCase):
    def picking(self, *roles):
        state = loaded(row("dev", pane="w1:p2"))
        self.assertEqual(keys(state, "n"), ("roles",))
        ui.start_with(state, list(roles))
        return state

    def test_n_in_agents_asks_for_the_roles_and_lists_them(self):
        self.assertEqual(keys(loaded(), "n"), ("roles",))  # with no agent listed too
        self.assertIn("no agents; n starts one", text_of(loaded()))
        state = self.picking("architect", "dev", "scratch")
        shown = ui.screen(state, NOW, 80, 10)
        self.assertEqual(shown[0][0], ":agents  start an agent in which role?   1 of 3")
        self.assertEqual([(t.strip(), s) for t, s in shown[2:5]], [("architect", "selected"), ("dev", ""), ("scratch", "")])
        keys(state, "j", "j", "j", "k")
        self.assertEqual(state.starting["at"], 1)

    def test_no_roles_says_so(self):
        state = loaded()
        ui.start_with(state, [])
        self.assertIsNone(state.starting)
        self.assertEqual(state.message, "nothing here has a role to start an agent in")

    def test_enter_asks_for_the_folder_which_begins_as_home_and_enter_starts_it(self):
        state = self.picking("architect", "dev")
        self.assertIsNone(keys(state, "j", "ENTER"))
        self.assertEqual(ui.screen(state, NOW, 80, 10)[-1][0], "start dev in (enter starts it, esc cancels): ~")
        self.assertEqual(keys(state, "ENTER"), ("start", "dev", "~"))
        self.assertIsNone(state.starting)
        self.assertIsNone(state.entry)

    def test_another_folder_can_be_typed(self):
        state = self.picking("dev")
        self.assertEqual(keys(state, "ENTER", "BACKSPACE", *"~/code/app", "ENTER"), ("start", "dev", "~/code/app"))

    def test_esc_or_an_empty_folder_starts_nothing(self):
        for pressed in (("ESC",), ("x",), ("ENTER", "ESC"), ("ENTER", "BACKSPACE", "ENTER"), ("ENTER", "BACKSPACE", "BACKSPACE")):
            state = self.picking("dev")
            self.assertIsNone(keys(state, *pressed), pressed)
            self.assertIsNone(state.starting, pressed)
            self.assertIsNone(state.entry, pressed)
            self.assertEqual(state.message, "cancelled: nothing started", pressed)

    def test_a_role_is_cleaned_before_it_is_drawn(self):
        state = self.picking("de\x1bv")
        self.assertNotIn("\x1b", "".join(t for t, _ in ui.screen(state, NOW, 80, 10)))


class StartAgentCore(unittest.TestCase):
    """boxstep.start_agent, with a harness and a surface that only record what they were asked."""

    def setUp(self):
        import types
        import boxstep
        self.boxstep, self.asked = boxstep, []
        self.home = os.path.realpath(tempfile.mkdtemp())
        os.mkdir(os.path.join(self.home, "my app"))
        old = os.environ.get("HOME")
        os.environ["HOME"] = self.home
        self.addCleanup(lambda: os.environ.__setitem__("HOME", old) if old is not None else os.environ.pop("HOME"))
        self.harness = types.SimpleNamespace(roles=lambda env: ["dev", "scratch"],
                                             launch=lambda role, name: ("agentx", ["--role", role, "--name", name]))
        self.surface = types.SimpleNamespace(
            start_agent=lambda env, executable, args, cwd, name: (self.asked.append((executable, args, cwd, name)), ("w7:p1", None))[1])

    def test_at_home_it_is_named_for_its_role(self):
        self.assertEqual(self.boxstep.harness_roles([self.surface, self.harness]), ["dev", "scratch"])
        self.assertIsNone(self.boxstep.start_agent([self.surface, self.harness], "dev", "~"))
        self.assertEqual(self.asked, [("agentx", ["--role", "dev", "--name", "dev"], self.home, "dev")])

    def test_elsewhere_it_is_named_for_its_role_and_folder(self):
        self.assertIsNone(self.boxstep.start_agent([self.surface, self.harness], "dev", "~/my app"))
        self.assertEqual(self.asked, [("agentx", ["--role", "dev", "--name", "dev-my-app"], os.path.join(self.home, "my app"), "dev-my-app")])

    def test_nothing_is_started_for_no_folder_an_unknown_role_or_no_surface(self):
        mods = [self.surface, self.harness]
        self.assertEqual(self.boxstep.start_agent(mods, "dev", "~/nowhere"), "nothing started: ~/nowhere is not a folder")
        self.assertEqual(self.boxstep.start_agent(mods, "dev; rm", "~"), "no harness here has a role called dev; rm")
        self.assertEqual(self.boxstep.start_agent([self.harness], "dev", "~"), "nothing here can start an agent")
        self.assertEqual(self.asked, [])

    def test_what_the_surface_says_is_passed_on(self):
        self.surface.start_agent = lambda *a: (None, "herdr could not start dev: no")
        self.assertEqual(self.boxstep.start_agent([self.surface, self.harness], "dev", "~"), "herdr could not start dev: no")


class Program(unittest.TestCase):
    """`boxstep ui` in a terminal of its own, against an empty store and no surface."""

    def run_ui(self, *args, send=b"", wait=1.5, locale=None, env=None, then=b"", shown=b":agents"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = dict(env or {"HOME": tmp.name, "PATH": "/usr/bin:/bin", "TERM": "xterm-256color",
                           "XDG_STATE_HOME": os.path.join(tmp.name, "state"), "XDG_CACHE_HOME": os.path.join(tmp.name, "cache")})
        if locale:
            env["LC_ALL"] = locale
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
            if not sent and shown in out:
                time.sleep(0.1)
                os.write(fd, send)
                sent = True
            elif sent and then and b"off the list" in out:
                os.write(fd, then)
                then = b""
        _, status = os.waitpid(pid, 0)
        os.close(fd)
        return os.waitstatus_to_exitcode(status), out.decode("utf-8", "replace")

    def test_it_paints_the_agents_list_and_quits_on_q(self):
        code, out = self.run_ui(send=b"q")
        self.assertEqual(code, 0)
        self.assertIn(":agents  0", out)
        self.assertIn("no agents", out)
        self.assertIn("no surface", out)

    def test_a_typed_character_outside_ascii_is_shown_whole_and_an_arrow_types_nothing(self):
        code, out = self.run_ui(send="/caf\u00e9".encode() + b"\x1b[C" + b"\x1b" + b"q", locale="en_US.UTF-8")
        self.assertEqual(code, 0)
        self.assertIn("\u00e9", out)  # each key is painted as it is typed
        self.assertNotIn("\u00c3", out)
        self.assertNotIn("\u0105", out)

    def test_n_says_why_when_no_terminal_can_be_opened_and_the_view_stays(self):
        code, out = self.run_ui("--kind", "terminals", send=b"nq", shown=b":terminals")
        self.assertEqual(code, 0)
        self.assertIn("no terminals; n opens one", out)
        self.assertIn("herdr can't be found", out)

    def test_n_a_role_and_enter_start_an_agent_at_home_through_the_surface_and_the_view_closes(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = os.path.realpath(tmp.name)
        os.makedirs(os.path.join(home, ".claude", "agents"))
        for name in ("architect.md", "dev.md"):
            open(os.path.join(home, ".claude", "agents", name), "w").close()
        herdr = os.path.join(home, "herdr")
        with open(herdr, "w") as f:
            f.write("""#!/bin/sh
case "$1 $2" in
"workspace create") echo "$@" >> "$(dirname "$0")/args"; echo '{"result": {"root_pane": {"pane_id": "w7:p1"}}}' ;;
"agent start") echo "$@" >> "$(dirname "$0")/args"; echo '{"error":{"code":"agent_not_ready"}}'; exit 1 ;;
"agent focus") echo "$@" >> "$(dirname "$0")/args" ;;
esac
""")
        os.chmod(herdr, 0o755)
        env = {"HOME": home, "PATH": "/usr/bin:/bin", "TERM": "xterm-256color", "HERDR_BIN_PATH": herdr,
               "XDG_STATE_HOME": os.path.join(home, "state"), "XDG_CACHE_HOME": os.path.join(home, "cache")}
        code, out = self.run_ui(send=b"nj\r\r", env=env)
        self.assertEqual(code, 0)
        self.assertIn("start an agent in which role?", out)
        with open(os.path.join(home, "args")) as f:
            self.assertEqual(f.read().splitlines(), [
                "workspace create --cwd %s --label dev --no-focus" % home,
                "agent start dev --kind claude --pane w7:p1 --timeout 20000 -- --agent dev --name dev",
                "agent focus w7:p1"])

    def test_n_in_an_agents_view_opens_a_terminal_unshown_links_it_to_the_agent_and_then_goes_to_it(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = os.path.realpath(tmp.name)
        herdr = os.path.join(home, "herdr")
        with open(herdr, "w") as f:
            f.write("""#!/bin/sh
case "$1 $2" in
"agent list") echo '{"result": {"agents": []}}' ;;
"workspace list") echo '{"result": {"workspaces": []}}' ;;
"pane list") echo '{"result": {"panes": []}}' ;;
"workspace create") echo "$@" >> "$(dirname "$0")/args"; echo '{"result": {"root_pane": {"pane_id": "w9:p1", "terminal_id": "term_9"}}}' ;;
"agent focus") echo "$@" >> "$(dirname "$0")/args" ;;
esac
""")
        os.chmod(herdr, 0o755)
        env = {"HOME": home, "PATH": "/usr/bin:/bin", "TERM": "xterm-256color", "HERDR_BIN_PATH": herdr,
               "XDG_STATE_HOME": os.path.join(home, "state"), "XDG_CACHE_HOME": os.path.join(home, "cache")}
        for event in ({"hook_event_name": "SessionStart", "session_id": "a", "source": "startup", "agent_type": "dev"},
                      {"hook_event_name": "SessionEnd", "session_id": "a", "reason": "other"}):
            subprocess.run([sys.executable, os.path.join(HERE, "boxstep.py"), "hook", "claude-code"], input=json.dumps(event),
                           text=True, capture_output=True, env=env, check=True)
        code, out = self.run_ui(send=b"ln", env=env)
        self.assertEqual(code, 0)
        self.assertIn("terminals 0", out)
        with open(os.path.join(home, "args")) as f:
            self.assertEqual(f.read().splitlines(), ["workspace create --cwd %s --no-focus" % home, "agent focus w9:p1"])
        with open(os.path.join(home, "state", "boxstep", "index.json")) as f:
            self.assertEqual(json.load(f)["terminals"]["herdr"]["term_9"]["instance"], "dev")

    def test_filter_opens_the_view_on_its_filter_line_and_esc_gives_the_keys(self):
        code, out = self.run_ui("--kind", "agents", "--filter", send=b"zq\x1bq", shown=b"type to filter")
        self.assertEqual(code, 0)       # the first q was typed into the filter; the one after esc quit
        self.assertIn("  /z", out)             # the title shows the filter as it is typed
        self.assertIn("enter go to it", out)
        self.assertIn("n new agent", out)       # after esc, the usual keys on the bottom line

    def here(self, focused, link=None, **more):
        """`ui --kind agents --here` with a stand-in herdr: an agent `dev` in w1:p1, a terminal
        in w9:p1, and `focused` the pane herdr says the operator is in."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = os.path.realpath(tmp.name)
        herdr = os.path.join(home, "herdr")
        panes = [{"pane_id": "w1:p1", "tab_id": "w1:t1", "workspace_id": "w1", "agent": "claude", "terminal_id": "term_1",
                  "agent_session": {"value": "a"}, "focused": focused == "w1:p1"},
                 {"pane_id": "w9:p1", "tab_id": "w9:t1", "workspace_id": "w9", "agent": None, "terminal_id": "term_9",
                  "cwd": "/code/app", "focused": focused == "w9:p1"}]
        with open(herdr, "w") as f:
            f.write("""#!/bin/sh
case "$1 $2" in
"agent list") echo '{"result": {"agents": [{"pane_id": "w1:p1", "tab_id": "w1:t1", "workspace_id": "w1", "agent_session": {"value": "a"}, "agent_status": "idle"}]}}' ;;
"workspace list") echo '{"result": {"workspaces": [{"workspace_id": "w1", "label": "dev"}, {"workspace_id": "w9", "label": "mine"}]}}' ;;
"tab list") echo '{"result": {"tabs": []}}' ;;
"pane list") cat <<'JSON'
%s
JSON
;;
esac
""" % json.dumps({"result": {"panes": panes}}))
        os.chmod(herdr, 0o755)
        env = dict({"HOME": home, "PATH": "/usr/bin:/bin", "TERM": "xterm-256color", "HERDR_BIN_PATH": herdr,
                    "XDG_STATE_HOME": os.path.join(home, "state"), "XDG_CACHE_HOME": os.path.join(home, "cache")}, **more)
        subprocess.run([sys.executable, os.path.join(HERE, "boxstep.py"), "hook", "claude-code"], text=True, capture_output=True,
                       env=env, check=True, input=json.dumps(
                           {"hook_event_name": "SessionStart", "session_id": "a", "source": "startup", "agent_type": "dev"}))
        if link:
            import index
            with index.changing(os.path.join(home, "state", "boxstep")) as idx:
                index.terminal_linked(idx, "herdr", link, "dev")
        return env

    def test_here_opens_the_view_of_the_agent_whose_pane_is_focused(self):
        code, out = self.run_ui("--kind", "agents", "--here", send=b"q", env=self.here("w1:p1"), shown=b"[threads")
        self.assertEqual(code, 0)
        self.assertIn(":agents  dev", out)
        self.assertIn("terminals 0", out)

    def test_here_in_a_terminal_linked_to_an_agent_opens_that_agents_view(self):
        code, out = self.run_ui("--kind", "agents", "--here", send=b"\tq", env=self.here("w9:p1", link="term_9"), shown=b"[threads")
        self.assertEqual(code, 0)
        self.assertIn(":agents  dev", out)
        self.assertIn("app", out)  # the terminal he is in, one tab along

    def test_here_takes_the_pane_named_by_whoever_opened_the_view_over_the_focused_one(self):
        env = self.here("w9:p1", BOXSTEP_HERE="w1:p1")  # focus says his own terminal; the key said dev's pane
        code, out = self.run_ui("--kind", "agents", "--here", send=b"q", env=env, shown=b"[threads")
        self.assertEqual(code, 0)
        self.assertIn(":agents  dev", out)

    def test_here_in_a_terminal_of_his_own_opens_the_list_with_its_usual_keys_and_says_so(self):
        code, out = self.run_ui("--kind", "agents", "--here", send=b"q", env=self.here("w9:p1"), shown=b"pick one")
        self.assertEqual(code, 0)       # q quits: no filter line is open
        self.assertIn("this pane belongs to no agent; pick one", out)
        self.assertNotIn("type to filter", out)
        self.assertIn(":agents  1", out)
        self.assertNotIn("its threads", out)

    def test_here_goes_with_the_agents_kind_only(self):
        out = subprocess.run([sys.executable, os.path.join(HERE, "boxstep.py"), "ui", "--kind", "threads", "--here"],
                             capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stderr.strip()), (2, "boxstep: --here opens an agent's view, so it goes with --kind agents"))

    def test_d_and_y_take_an_instance_with_no_session_off_the_list_and_it_stays_off(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = {"HOME": tmp.name, "PATH": "/usr/bin:/bin", "TERM": "xterm-256color",
               "XDG_STATE_HOME": os.path.join(tmp.name, "state"), "XDG_CACHE_HOME": os.path.join(tmp.name, "cache")}
        boxstep = lambda *args, **kw: subprocess.run([sys.executable, os.path.join(HERE, "boxstep.py"), *args],
                                                     capture_output=True, text=True, env=env, **kw)
        for event, more in (("SessionStart", '"source": "startup", "agent_type": "dev"'), ("SessionEnd", '"reason": "other"')):
            boxstep("hook", "claude-code", input='{"hook_event_name": "%s", "session_id": "s1", %s}' % (event, more))
        self.assertIn('"handle": "dev"', boxstep("agents", "--json").stdout)
        code, out = self.run_ui(send=b"dy", env=env, then=b"q")
        self.assertEqual(code, 0)
        self.assertIn("dev is off the list until a session runs in it", out)
        self.assertNotIn('"handle": "dev"', boxstep("agents", "--json").stdout)
        boxstep("hook", "claude-code", input='{"hook_event_name": "SessionStart", "session_id": "s2", "source": "startup", "agent_type": "dev"}')
        self.assertIn('"handle": "dev"', boxstep("agents", "--json").stdout)  # back, under the same handle

    def test_paint_once_draws_and_exits(self):
        code, out = self.run_ui("--paint-once")
        self.assertEqual(code, 0)
        self.assertIn(":agents", out)

    def test_it_paints_the_threads_list(self):
        code, out = self.run_ui("--kind", "threads", "--paint-once")
        self.assertEqual(code, 0)
        self.assertIn(":threads  0 waiting on you", out)
        self.assertIn("nothing waits on you", out)

    def one_thread(self):
        """An environment whose store holds one thread, dev#1."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = {"HOME": tmp.name, "PATH": "/usr/bin:/bin", "TERM": "xterm-256color",
               "XDG_STATE_HOME": os.path.join(tmp.name, "state"), "XDG_CACHE_HOME": os.path.join(tmp.name, "cache")}
        for args, said, more in ((("hook", "claude-code"), '{"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup", "agent_type": "dev"}', {}),
                                 (("propose",), '{"question": "Ship it?"}', {"CLAUDE_CODE_SESSION_ID": "s1"})):
            done = subprocess.run([sys.executable, os.path.join(HERE, "boxstep.py"), *args], input=said, capture_output=True,
                                  text=True, env=dict(env, **more))
            self.assertEqual(done.returncode, 0, done.stderr)
        return env

    def test_thread_is_one_threads_card_and_it_ends_when_the_card_is_left(self):
        code, out = self.run_ui("--kind", "threads", "--thread", "dev#1", send=b"h", env=self.one_thread(), shown=b":threads  dev#1")
        self.assertEqual(code, 0)
        self.assertIn("Ship it?", out)
        self.assertNotIn("waiting on you", out)  # the list was never under it

    def test_thread_for_a_thread_there_is_none_of_says_so_and_takes_no_key(self):
        code, out = self.run_ui("--kind", "threads", "--thread", "dev#9", env=self.one_thread())
        self.assertEqual(code, 1)
        self.assertIn("boxstep: there is no thread dev#9", out)

    def test_thread_goes_with_the_threads_kind_alone_and_a_whole_name(self):
        for args in (("--kind", "agents", "--thread", "dev#1"), ("--kind", "threads", "--thread", "1"),
                     ("--kind", "threads", "--thread", "dev#1", "--filter"), ("--thread", "dev#1")):
            res = subprocess.run([sys.executable, os.path.join(HERE, "boxstep.py"), "ui", *args], capture_output=True, text=True,
                                 env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "XDG_STATE_HOME": "/nonexistent-state"})
            self.assertEqual((res.returncode, res.stderr), (2, "boxstep: --thread takes <handle>#<number>, and goes with --kind threads alone\n"), args)

    def test_a_kind_there_is_none_of_is_refused_before_the_screen_is_taken(self):
        res = subprocess.run([sys.executable, os.path.join(HERE, "boxstep.py"), "ui", "--kind", "pods"],
                             capture_output=True, text=True, env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin",
                                                                  "XDG_STATE_HOME": "/nonexistent-state"})
        self.assertEqual(res.returncode, 2)
        self.assertEqual(res.stderr, "boxstep: no kind called pods; there is: agents, threads, terminals\n")


if __name__ == "__main__":
    unittest.main()
