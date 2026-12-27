"""Tests for the index of instances and sessions. Run: python3 -m unittest core/test_index.py

The lifecycle cases and invariants I1, I2 and I6 (invariants.md). The command-line cases run
core/boxstep.py with the state folder in a temp folder, and with no surface to ask.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

# Nothing a test runs may reach the real store: commands started from here inherit these.
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp(prefix="boxstep-test-state-")
os.environ["XDG_CACHE_HOME"] = tempfile.mkdtemp(prefix="boxstep-test-cache-")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import index  # noqa: E402

PANE = {"surface": "s", "pane": "p1"}


def start(idx, sid, role="dev", source="startup", now="2026-01-01T00:00:00Z", **more):
    return index.session_started(idx, dict({"session_id": sid, "role": role, "title": role,
                                            "source": source, "harness": "h"}, **more), now)


class LinkTest(unittest.TestCase):
    """I7: a terminal is linked to at most one instance, and a link ends with its terminal."""

    def setUp(self):
        self.idx = index.empty()
        start(self.idx, "a")
        start(self.idx, "b", role="qa")

    def test_i7_a_terminal_is_linked_to_one_instance_and_linking_it_again_moves_it(self):
        index.terminal_linked(self.idx, "s", "t1", "dev")
        index.terminal_linked(self.idx, "s", "t2", "dev")
        self.assertEqual(index.links(self.idx, "s"), {"t1": "dev", "t2": "dev"})  # an instance has many
        index.terminal_linked(self.idx, "s", "t1", "qa")
        self.assertEqual(index.links(self.idx, "s"), {"t1": "qa", "t2": "dev"})
        self.assertEqual(index.links(self.idx, "another surface"), {})

    def test_i7_a_link_ends_with_its_terminal_and_a_later_terminal_is_never_linked_by_it(self):
        index.terminal_linked(self.idx, "s", "t1", "dev")
        index.terminal_linked(self.idx, "s", "t2", "dev")
        index.terminals_listed(self.idx, "s", None)  # the surface didn't answer: nothing is dropped
        self.assertEqual(index.links(self.idx, "s"), {"t1": "dev", "t2": "dev"})
        index.terminals_listed(self.idx, "s", ["t2", "t3"])
        self.assertEqual(index.links(self.idx, "s"), {"t2": "dev"})
        index.terminals_listed(self.idx, "s", ["t1", "t2"])  # the same name again is not the same link
        self.assertEqual(index.links(self.idx, "s"), {"t2": "dev"})

    def test_a_link_is_to_the_instance_so_it_outlives_the_session(self):
        index.terminal_linked(self.idx, "s", "t1", "dev")
        index.session_ended(self.idx, "a", "exit")
        self.assertEqual(start(self.idx, "c")["handle"], "dev")  # a new session continues the instance
        self.assertEqual(index.links(self.idx, "s"), {"t1": "dev"})

    def test_unlinking_gives_the_handle_it_had_and_a_link_needs_an_instance_and_a_terminal(self):
        index.terminal_linked(self.idx, "s", "t1", "dev")
        self.assertEqual(index.terminal_unlinked(self.idx, "s", "t1"), "dev")
        self.assertIsNone(index.terminal_unlinked(self.idx, "s", "t1"))
        self.assertEqual(index.links(self.idx, "s"), {})
        with self.assertRaises(ValueError):
            index.terminal_linked(self.idx, "s", "t1", "nobody")
        with self.assertRaises(ValueError):
            index.terminal_linked(self.idx, "s", None, "dev")


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        self.idx = index.empty()

    def instance_of(self, sid):
        return self.idx["sessions"][sid]["instance"]

    def test_fresh_start_with_no_orphan_makes_the_first_instance(self):
        res = start(self.idx, "a")
        self.assertEqual((res["handle"], res["created"], res["earlier"]), ("dev", True, []))

    def test_fresh_start_with_one_orphan_continues_it(self):
        start(self.idx, "a")
        index.session_ended(self.idx, "a", "other")
        res = start(self.idx, "b")
        self.assertEqual((res["handle"], res["created"]), ("dev", False))

    def two_orphans(self, n=2):
        for sid in "abcdefghijkl"[:n]:
            start(self.idx, sid)
        for sid in "abcdefghijkl"[:n]:
            index.session_ended(self.idx, sid, "other")

    def with_threads(self, *handles):
        real = index.has_open_threads
        index.has_open_threads = lambda idx, handle: handle in handles
        self.addCleanup(setattr, index, "has_open_threads", real)

    def test_fresh_start_with_two_orphans_and_no_threads_continues_the_lowest_handle(self):
        self.two_orphans(11)
        res = start(self.idx, "z")
        self.assertEqual((res["handle"], res["created"], res["earlier"]), ("dev", False, []))
        self.assertEqual(start(self.idx, "y")["handle"], "dev.2")

    def test_fresh_start_continues_the_one_orphan_that_has_open_threads(self):
        self.two_orphans(3)
        self.with_threads("dev.3")
        self.assertEqual(start(self.idx, "z")["handle"], "dev.3")

    def test_fresh_start_with_two_orphans_that_have_threads_is_a_new_instance_and_is_told_of_them(self):
        self.two_orphans(3)
        self.with_threads("dev.2", "dev.3")
        res = start(self.idx, "z")
        self.assertEqual((res["handle"], res["created"], res["earlier"]), ("dev.4", True, ["dev.2", "dev.3"]))

    def test_fresh_start_beside_a_live_session_is_a_new_instance(self):
        start(self.idx, "a")
        self.assertEqual(start(self.idx, "b")["handle"], "dev.2")

    def test_roles_do_not_share_instances(self):
        start(self.idx, "a", role="dev")
        index.session_ended(self.idx, "a", "other")
        self.assertEqual(start(self.idx, "b", role="qa")["handle"], "qa")

    def test_a_renamed_role_keeps_its_instances_and_a_new_session_continues_the_one_with_threads(self):
        start(self.idx, "a", role="old")
        index.session_ended(self.idx, "a", "other")
        start(self.idx, "b", role="new")
        index.session_ended(self.idx, "b", "other")
        self.with_threads("old")
        self.assertEqual(start(self.idx, "c", role="new")["handle"], "new")
        index.session_ended(self.idx, "c", "other")
        self.assertEqual(index.role_renamed(self.idx, "old", "new"), ["old"])
        self.assertEqual(self.idx["instances"]["old"]["role"], "new")
        self.assertEqual(self.instance_of("a"), "old")
        res = start(self.idx, "d", role="new")
        self.assertEqual((res["handle"], res["created"]), ("old", False))
        self.assertEqual(start(self.idx, "e", role="old")["handle"], "old.2")

    def test_renaming_a_role_moves_every_instance_of_it_and_no_other(self):
        for sid, role in (("a", "old"), ("b", "old"), ("c", "qa")):
            start(self.idx, sid, role=role)
        self.assertEqual(index.role_renamed(self.idx, "old", "new"), ["old", "old.2"])
        self.assertEqual({h: i["role"] for h, i in self.idx["instances"].items()},
                         {"old": "new", "old.2": "new", "qa": "qa"})
        self.assertEqual([self.instance_of(s) for s in "abc"], ["old", "old.2", "qa"])

    def test_renaming_a_role_with_no_instance_or_to_itself_changes_nothing(self):
        start(self.idx, "a")
        before = json.dumps(self.idx, sort_keys=True)
        with self.assertRaises(LookupError):
            index.role_renamed(self.idx, "nope", "new")
        with self.assertRaises(ValueError):
            index.role_renamed(self.idx, "dev", "dev")
        self.assertEqual(json.dumps(self.idx, sort_keys=True), before)

    def test_a_session_with_no_role_is_not_indexed(self):
        self.assertIsNone(start(self.idx, "a", role=None))
        self.assertEqual(self.idx, index.empty())

    def test_resume_and_compact_change_nothing(self):
        start(self.idx, "a")
        before = json.dumps(self.idx, sort_keys=True)
        for source in ("resume", "compact"):
            self.assertEqual(start(self.idx, "a", source=source)["handle"], "dev")
        self.assertEqual(json.dumps(self.idx, sort_keys=True), before)

    def test_resume_of_an_ended_session_makes_it_live_again(self):
        start(self.idx, "a")
        index.session_ended(self.idx, "a", "prompt_input_exit")
        start(self.idx, "a", source="resume")
        self.assertEqual(index.writer(self.idx, "dev"), "a")

    def test_resume_after_takeover_is_contended_until_the_writer_ends(self):
        start(self.idx, "a")
        index.session_ended(self.idx, "a", "other")
        start(self.idx, "b")
        self.assertEqual(start(self.idx, "a", source="resume")["handle"], "dev")
        self.assertEqual(index.writer(self.idx, "dev"), "b")
        self.assertEqual(index.live_sessions(self.idx, "dev"), ["b", "a"])
        self.assertEqual(index.require_writer(self.idx, "b"), "dev")
        with self.assertRaisesRegex(index.Contended, "held by session b"):
            index.require_writer(self.idx, "a")
        index.session_ended(self.idx, "b", "other")
        self.assertEqual(index.require_writer(self.idx, "a"), "dev")

    def test_a_contended_session_is_promoted_when_the_writers_pane_is_gone(self):
        start(self.idx, "a")
        index.session_ended(self.idx, "a", "other")
        start(self.idx, "b", placement=PANE)
        start(self.idx, "a", source="resume")
        index.reconcile(self.idx, "s", [])
        self.assertEqual(index.writer(self.idx, "dev"), "a")

    def test_clear_keeps_the_instance_of_the_session_cleared_in_the_same_process(self):
        start(self.idx, "x")
        start(self.idx, "a", pid=10)
        self.assertEqual(self.instance_of("a"), "dev.2")
        index.session_ended(self.idx, "x", "other")
        index.session_ended(self.idx, "a", "clear")
        res = start(self.idx, "b", source="clear", pid=10)
        self.assertEqual((res["handle"], res["created"]), ("dev.2", False))

    def test_clear_needs_no_role_of_its_own(self):
        start(self.idx, "a", pid=10)
        index.session_ended(self.idx, "a", "clear")
        self.assertEqual(start(self.idx, "b", role=None, source="clear", pid=10)["handle"], "dev")

    def test_clear_with_no_process_to_match_follows_the_fresh_start_rule(self):
        start(self.idx, "a", pid=10)
        index.session_ended(self.idx, "a", "clear")
        self.assertEqual(start(self.idx, "b", source="clear", pid=11)["handle"], "dev")
        self.assertIsNone(start(self.idx, "c", role=None, source="clear"))

    def test_a_fork_waits_for_its_record_then_joins_its_parents_instance_as_writer(self):
        start(self.idx, "x")
        start(self.idx, "a")
        res = start(self.idx, "f", source="fork", ancestors=[5])
        self.assertIsNone(res["handle"])
        self.assertTrue(index.unplaced(self.idx, "f"))
        with self.assertRaises(index.Unplaced):
            index.require_writer(self.idx, "f")
        self.assertIsNone(index.session_linked(self.idx, "f", None))
        self.assertTrue(index.unplaced(self.idx, "f"))
        res = index.session_linked(self.idx, "f", {"via": "fork", "session_id": "a", "moved": True})
        self.assertEqual(res["handle"], "dev.2")
        self.assertEqual(self.idx["sessions"]["a"]["end_reason"], "forked")
        self.assertEqual(index.require_writer(self.idx, "f"), "dev.2")
        self.assertFalse(index.unplaced(self.idx, "f"))

    def test_a_copy_beside_its_running_original_is_a_new_instance_and_its_writer(self):
        start(self.idx, "a")
        start(self.idx, "f", source="fork")
        before = dict(self.idx["sessions"]["a"])
        res = index.session_linked(self.idx, "f", {"via": "fork", "session_id": "a", "moved": False})
        self.assertEqual((res["handle"], res["created"]), ("dev.2", True))
        self.assertEqual(self.idx["sessions"]["a"], before)
        self.assertEqual(index.require_writer(self.idx, "f"), "dev.2")
        self.assertEqual(index.require_writer(self.idx, "a"), "dev")
        self.assertEqual(self.idx["instances"]["dev.2"]["role"], "dev")

    def test_a_copy_of_an_ended_session_is_a_new_instance_not_an_idle_one(self):
        start(self.idx, "a")
        index.session_ended(self.idx, "a", "other")
        start(self.idx, "f", source="fork")
        res = index.session_linked(self.idx, "f", {"via": "fork", "session_id": "a"})
        self.assertEqual((res["handle"], res["created"]), ("dev.2", True))
        self.assertIsNone(index.writer(self.idx, "dev"))
        self.assertEqual(self.idx["sessions"]["a"]["end_reason"], "other")

    def test_a_move_of_a_session_that_already_ended_keeps_its_instance(self):
        start(self.idx, "a")
        index.session_ended(self.idx, "a", "other")
        start(self.idx, "f", source="fork")
        res = index.session_linked(self.idx, "f", {"via": "fork", "session_id": "a", "moved": True})
        self.assertEqual((res["handle"], res["created"]), ("dev", False))

    def test_a_fork_of_a_session_the_index_never_saw_follows_the_fresh_start_rule(self):
        start(self.idx, "f", source="fork")
        self.assertEqual(index.session_linked(self.idx, "f", {"via": "fork", "session_id": "gone"})["handle"], "dev")

    def test_a_session_started_under_a_live_sessions_process_is_its_child_and_never_placed(self):
        start(self.idx, "a", pid=10)
        res = start(self.idx, "c", pid=30, ancestors=[20, 10, 1])
        self.assertIsNone(res["handle"])
        self.assertEqual(self.idx["sessions"]["c"]["child_of"], "a")
        self.assertEqual(sorted(self.idx["instances"]), ["dev"])
        self.assertIsNone(index.session_linked(self.idx, "c", {"via": "subprocess", "session_id": "a"}))
        self.assertFalse(index.unplaced(self.idx, "c"))
        with self.assertRaisesRegex(index.Unplaced, "started from session a"):
            index.require_writer(self.idx, "c")
        index.session_ended(self.idx, "a", "other")
        self.assertEqual(start(self.idx, "d", pid=40)["handle"], "dev")

    def test_a_child_with_no_role_is_recorded_and_one_whose_record_names_nothing_stays_a_child(self):
        start(self.idx, "a", pid=10)
        start(self.idx, "c", role=None, pid=30, ancestors=[10])
        self.assertIsNone(index.session_linked(self.idx, "c", None))
        self.assertEqual(self.idx["sessions"]["c"]["child_of"], "a")
        self.assertFalse(index.unplaced(self.idx, "c"))

    def test_an_ended_sessions_process_makes_no_children(self):
        start(self.idx, "a", pid=10)
        index.session_ended(self.idx, "a", "other")
        self.assertEqual(start(self.idx, "b", pid=30, ancestors=[10])["handle"], "dev")

    def test_a_session_taken_for_a_child_is_placed_when_its_record_says_it_is_a_fork(self):
        start(self.idx, "a", pid=10)
        start(self.idx, "m", pid=30, ancestors=[10])
        res = index.session_linked(self.idx, "m", {"via": "fork", "session_id": "a", "moved": True})
        self.assertEqual((res["handle"], res["contradicts"]), ("dev", "a"))
        self.assertEqual(self.idx["sessions"]["a"]["end_reason"], "forked")
        self.assertEqual(index.writer(self.idx, "dev"), "m")
        self.assertNotIn("child_of", self.idx["sessions"]["m"])

    def test_a_record_never_moves_a_session_that_is_placed(self):
        start(self.idx, "a")
        start(self.idx, "b")
        before = json.dumps(self.idx, sort_keys=True)
        self.assertIsNone(index.session_linked(self.idx, "b", {"via": "fork", "session_id": "a"}))
        self.assertEqual(json.dumps(self.idx, sort_keys=True), before)

    def test_a_killed_session_is_ended_when_its_pane_is_gone(self):
        start(self.idx, "a", placement=PANE)
        index.reconcile(self.idx, "s", [])
        self.assertEqual(self.idx["sessions"]["a"]["end_reason"], "pane-gone")
        self.assertEqual(start(self.idx, "b")["handle"], "dev")

    # A session's life is its process, not its pane (a background session's pane was closed and
    # the session shown again in another, 2026-12-05).

    def test_i1_a_running_session_whose_pane_is_gone_stays_live_and_keeps_its_instance_unplaced(self):
        start(self.idx, "a", placement=PANE, pid=10)
        index.reconcile(self.idx, "s", ["p9"], alive=lambda s: s["pid"] == 10)
        session = self.idx["sessions"]["a"]
        self.assertEqual((session["ended_at"], session["placement"]), (None, None))
        self.assertEqual(index.writer(self.idx, "dev"), "a")
        self.assertEqual(start(self.idx, "b")["handle"], "dev.2")  # dev is not idle

    def test_a_session_whose_pane_and_process_are_gone_ends(self):
        start(self.idx, "a", placement=PANE, pid=10)
        index.reconcile(self.idx, "s", ["p9"], alive=lambda s: False)
        self.assertEqual(self.idx["sessions"]["a"]["end_reason"], "pane-gone")

    def test_an_unplaced_session_ends_when_its_process_is_gone_and_not_before(self):
        start(self.idx, "a", pid=10)
        start(self.idx, "nopid", role="architect")
        index.reconcile(self.idx, "s", ["p9"], alive=lambda s: True)
        self.assertIsNone(self.idx["sessions"]["a"]["ended_at"])
        index.reconcile(self.idx, "s", ["p9"], alive=lambda s: False)
        self.assertEqual(self.idx["sessions"]["a"]["end_reason"], "process-gone")
        self.assertIsNone(self.idx["sessions"]["nopid"]["ended_at"])  # no process recorded: nothing to judge by

    def test_a_session_with_a_pane_is_not_judged_by_its_process(self):
        start(self.idx, "a", placement=PANE, pid=10)
        index.reconcile(self.idx, "s", ["p1"], alive=lambda s: False)
        self.assertIsNone(self.idx["sessions"]["a"]["ended_at"])

    def test_an_unplaced_session_takes_the_pane_the_surface_reports_for_it(self):
        start(self.idx, "a", placement=PANE, pid=10)
        index.reconcile(self.idx, "s", ["p9"], alive=lambda s: True, reported={"p9": None})
        self.assertIsNone(self.idx["sessions"]["a"]["placement"])
        index.reconcile(self.idx, "s", ["p9"], alive=lambda s: True, reported={"p9": "a"})
        self.assertEqual(self.idx["sessions"]["a"]["placement"], {"surface": "s", "pane": "p9"})

    def test_a_session_whose_pane_was_given_a_new_id_follows_the_surfaces_report(self):
        start(self.idx, "a", placement=PANE, pid=10)  # the surface moved its pane: p1 is gone, p7 holds it
        index.reconcile(self.idx, "s", ["p7"], alive=lambda s: True, reported={"p7": "a"})
        session = self.idx["sessions"]["a"]
        self.assertEqual((session["ended_at"], session["placement"]), (None, {"surface": "s", "pane": "p7"}))

    def test_a_hidden_instance_keeps_everything_and_is_shown_again_when_a_session_runs_in_it(self):
        start(self.idx, "a")
        with self.assertRaisesRegex(ValueError, "a session is running in dev"):
            index.instance_hidden(self.idx, "dev")
        index.session_ended(self.idx, "a", "other", "2026-01-01T00:00:01Z")
        index.instance_hidden(self.idx, "dev", "2026-01-01T00:00:02Z")
        self.assertTrue(index.hidden(self.idx, "dev"))
        self.assertEqual(self.idx["sessions"]["a"]["instance"], "dev")  # nothing is deleted
        self.assertEqual(index.next_handle(self.idx, "dev"), "dev.2")   # so its handle is never free
        self.assertEqual(start(self.idx, "b")["handle"], "dev")         # the next session of the role continues it
        self.assertFalse(index.hidden(self.idx, "dev"))
        index.session_ended(self.idx, "b", "other", "2026-01-01T00:00:03Z")
        index.instance_hidden(self.idx, "dev")
        start(self.idx, "a", source="resume")                           # and so does one of its own that comes back
        self.assertFalse(index.hidden(self.idx, "dev"))
        with self.assertRaisesRegex(ValueError, "no instance called ops"):
            index.instance_hidden(self.idx, "ops")

    def test_when_two_sessions_claim_one_pane_the_surfaces_report_wins(self):
        start(self.idx, "a", placement=PANE, pid=10)
        start(self.idx, "b", placement=PANE, pid=11)
        index.reconcile(self.idx, "s", ["p1"], alive=lambda s: True, reported={"p1": "b"})
        self.assertIsNone(self.idx["sessions"]["a"]["placement"])
        self.assertEqual(self.idx["sessions"]["b"]["placement"], PANE)
        self.assertEqual([self.idx["sessions"][s]["ended_at"] for s in "ab"], [None, None])

    def test_a_report_that_names_an_ended_session_moves_nothing(self):
        # a harness moved a to b in the same pane and the surface still names a
        start(self.idx, "a", placement=PANE, pid=10)
        index.session_ended(self.idx, "a", "forked")
        start(self.idx, "b", placement=PANE, pid=11)
        index.reconcile(self.idx, "s", ["p1"], alive=lambda s: True, reported={"p1": "a"})
        self.assertEqual(self.idx["sessions"]["b"]["placement"], PANE)

    def test_a_start_in_a_pane_ends_nothing_there(self):
        start(self.idx, "a", placement=PANE)
        self.assertEqual(start(self.idx, "b", placement=PANE)["handle"], "dev.2")
        self.assertEqual(index.writer(self.idx, "dev"), "a")

    def test_reconcile_leaves_sessions_alone_when_it_cannot_tell(self):
        start(self.idx, "a", placement=PANE)
        start(self.idx, "b")
        index.reconcile(self.idx, "s", None)
        index.reconcile(self.idx, "other", [])
        index.reconcile(self.idx, "s", ["p1"])
        self.assertEqual(index.live_sessions(self.idx, "dev"), ["a"])
        self.assertEqual(index.live_sessions(self.idx, "dev.2"), ["b"])

    def test_a_rename_keeps_the_instance_and_its_role(self):
        start(self.idx, "a")
        index.session_renamed(self.idx, "a", "release")
        self.assertEqual(self.idx["sessions"]["a"]["title"], "release")
        self.assertEqual((self.instance_of("a"), self.idx["instances"]["dev"]["role"]), ("dev", "dev"))

    def test_ending_twice_keeps_the_first_reason(self):
        start(self.idx, "a")
        index.session_ended(self.idx, "a", "clear", "2026-01-01T00:00:01Z")
        index.session_ended(self.idx, "a", "other", "2026-01-01T00:00:02Z")
        self.assertEqual(self.idx["sessions"]["a"]["end_reason"], "clear")


class InvariantTest(unittest.TestCase):
    """Every sequence of events below must leave the invariants standing."""

    def run_events(self):
        idx, seen = index.empty(), {}
        script = [("start", "a"), ("start", "b"), ("end", "a"), ("start", "c"), ("resume", "a"),
                  ("end", "b"), ("end", "c"), ("start", "d"), ("resume", "b"), ("resume", "a"),
                  ("clear", "d", "e"), ("end", "e"), ("resume", "d"), ("start", "f"), ("start", "g"),
                  ("fork", "g", "h"), ("child", "h", "i"), ("link", "h", "fork", "g"),
                  ("link", "i", "subprocess", "h"), ("fork", "h", "j"), ("link", "j", "fork", "h"),
                  ("link", "j", "fork", "a"), ("child", "j", "k"), ("link", "k", "fork", "j"), ("end", "k")]
        pids = {}
        for step in script:
            if True:
                pids.setdefault(step[-1], 100 + len(pids))
                if step[0] == "start":
                    start(idx, step[1], placement={"surface": "s", "pane": step[1]}, pid=pids[step[1]])
                elif step[0] == "fork":
                    start(idx, step[2], source="fork", pid=pids[step[2]])
                elif step[0] == "child":
                    start(idx, step[2], pid=pids[step[2]], ancestors=[pids[step[1]]])
                elif step[0] == "link":
                    index.session_linked(idx, step[1], {"via": step[2], "session_id": step[3]})
                elif step[0] == "resume":
                    start(idx, step[1], source="resume")
                elif step[0] == "end":
                    index.session_ended(idx, step[1], "other")
                else:
                    pids[step[2]] = pids[step[1]]
                    index.session_ended(idx, step[1], "clear")
                    start(idx, step[2], source="clear", pid=pids[step[2]])
            yield idx, seen

    def test_i1_an_instance_has_one_writer_and_it_changes_only_when_the_writer_ends(self):
        held, contended = {}, 0
        for idx, _ in self.run_events():
            for handle in idx["instances"]:
                was, now = held.get(handle), index.writer(idx, handle)
                if was and was != now:
                    self.assertTrue(idx["sessions"][was]["ended_at"], "%s lost %s" % (was, handle))
                held[handle] = now
                for sid in index.live_sessions(idx, handle)[1:]:
                    contended += 1
                    with self.assertRaises(index.Contended):
                        index.require_writer(idx, sid)
        self.assertGreater(contended, 0)

    def test_i2_a_session_is_placed_at_most_once_and_never_moves(self):
        placed_late = 0
        for idx, seen in self.run_events():
            for sid, session in idx["sessions"].items():
                was = seen.get(sid)
                if was is None and session["instance"] and sid in seen:
                    placed_late += 1
                if was is not None:
                    self.assertEqual(session["instance"], was, sid)
                seen[sid] = session["instance"]
            self.assertLessEqual(set(seen), set(idx["sessions"]))
        self.assertGreater(placed_late, 1)
        self.assertEqual({sid for sid, home in seen.items() if home is None}, {"i"})

    def test_i6_a_handle_is_never_given_to_a_second_instance(self):
        created = {}
        for idx, _ in self.run_events():
            for handle, instance in idx["instances"].items():
                self.assertEqual(created.setdefault(handle, instance["created_at"]), instance["created_at"])
            self.assertLessEqual(set(created), set(idx["instances"]))
        self.assertEqual(index.next_handle(idx, "dev") in idx["instances"], False)


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.idx = index.empty()

    def instance_of(self, sid):
        return self.idx["sessions"][sid].get("instance")

    def test_a_session_started_in_a_workspace_records_it_and_its_instance_points_at_it(self):
        start(self.idx, "a", workspace={"name": "app", "folder": "/code/app"})
        self.assertEqual(self.idx["workspaces"], {"app": {"folder": "/code/app", "created_at": "2026-01-01T00:00:00Z"}})
        self.assertEqual((self.idx["sessions"]["a"]["workspace"], self.idx["instances"]["dev"]["workspace"]), ("app", "app"))

    def test_a_workspace_takes_any_number_of_instances_and_keeps_its_first_time(self):
        start(self.idx, "a", workspace={"name": "app", "folder": "/code/app"})
        start(self.idx, "b", role="qa", now="2026-01-02T00:00:00Z", workspace={"name": "app", "folder": "/code/app"})
        self.assertEqual([self.idx["instances"][h]["workspace"] for h in ("dev", "qa")], ["app", "app"])
        self.assertEqual(self.idx["workspaces"]["app"]["created_at"], "2026-01-01T00:00:00Z")

    def test_an_instance_goes_where_its_next_session_starts(self):
        start(self.idx, "a", workspace={"name": "app", "folder": "/code/app"})
        index.session_ended(self.idx, "a", "other", "2026-01-01T00:00:01Z")
        start(self.idx, "b", now="2026-01-01T00:00:02Z", workspace={"name": "site", "folder": "/code/site"})
        self.assertEqual((self.instance_of("b"), self.idx["instances"]["dev"]["workspace"]), ("dev", "site"))
        self.assertEqual(sorted(self.idx["workspaces"]), ["app", "site"])  # a workspace is remembered

    def test_a_session_outside_any_workspace_records_none(self):
        start(self.idx, "a")
        start(self.idx, "b", role="qa", workspace=None)
        self.assertNotIn("workspaces", self.idx)
        self.assertNotIn("workspace", self.idx["sessions"]["a"])
        self.assertNotIn("workspace", self.idx["instances"]["qa"])


class MeantTest(unittest.TestCase):
    """A session the operator started for one instance."""
    def setUp(self):
        self.idx = index.empty()
        start(self.idx, "a")
        start(self.idx, "b")
        for sid in ("a", "b"):
            index.session_ended(self.idx, sid, "other")

    def test_it_is_placed_in_that_instance_and_not_in_the_one_the_rule_would_take(self):
        self.assertEqual(start(self.idx, "c", meant="dev.2"), {"handle": "dev.2", "session_id": "c", "created": False, "earlier": []})
        self.assertEqual(start(self.idx, "d")["handle"], "dev")

    def test_one_that_is_held_is_of_another_role_or_is_not_there_counts_for_nothing(self):  # I1
        start(self.idx, "c", meant="dev.2")
        self.assertEqual(start(self.idx, "d", meant="dev.2")["handle"], "dev")
        self.assertEqual(start(self.idx, "e", role="qa", meant="dev")["handle"], "qa")
        self.assertEqual(start(self.idx, "f", role="ops", meant="gone")["handle"], "ops")

    def test_a_new_agent_is_a_new_instance_whatever_is_idle(self):
        here = {"surface": "s", "pane": "p9"}
        self.assertEqual(start(self.idx, "c", meant_new="dev", placement=here),
                         {"handle": "dev.3", "session_id": "c", "created": True, "earlier": []})
        self.assertEqual(start(self.idx, "q", role="qa", meant_new="qa", placement=PANE)["handle"], "qa")
        index.session_ended(self.idx, "c", "other")
        # The variable outlives that session: the next one there goes by the rule.
        self.assertEqual(start(self.idx, "d", meant_new="dev", placement=here)["handle"], "dev")
        self.assertEqual(start(self.idx, "e", role="ops", meant_new="dev", placement={"surface": "s", "pane": "p10"})["handle"], "ops")

    def test_a_session_run_from_inside_another_is_still_its_child(self):
        start(self.idx, "c", meant="dev.2", pid=10)
        self.assertIsNone(start(self.idx, "d", meant="dev.2", pid=11, ancestors=[10])["handle"])

    def test_the_folder_kept_is_the_one_it_last_started_in_and_not_where_a_prompt_came_from(self):
        start(self.idx, "c", folder="/code/app")
        start(self.idx, "c", source="prompt", folder="/code/app/deep")
        self.assertEqual(self.idx["sessions"]["c"]["folder"], "/code/app")
        start(self.idx, "c", source="resume", folder="/code/site")
        self.assertEqual(self.idx["sessions"]["c"]["folder"], "/code/site")
        start(self.idx, "a", source="prompt", folder="/old")  # one of before this was kept
        self.assertEqual(self.idx["sessions"]["a"]["folder"], "/old")


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {"HOME": self.tmp.name, "PATH": "/usr/bin:/bin",
                    "XDG_STATE_HOME": os.path.join(self.tmp.name, "state"),
                    "XDG_CACHE_HOME": os.path.join(self.tmp.name, "cache")}

    def tearDown(self):
        self.tmp.cleanup()

    def boxstep(self, *args, stdin=None, **env):
        return subprocess.run([sys.executable, os.path.join(HERE, "boxstep.py"), *args], input=stdin,
                              capture_output=True, text=True, env=dict(self.env, **env))

    def test_inherited_names_the_variables_each_surface_says_are_its_own(self):
        fake = os.path.join(self.tmp.name, "adapters")
        for name, body in (("surf", "def inherited(env):\n    return [n for n in env if n.startswith('SURF_')]\n"), ("plain", "")):
            os.makedirs(os.path.join(fake, name))
            with open(os.path.join(fake, name, "adapter.py"), "w") as f:
                f.write("NAME = %r\n%s" % (name, body))
        out = self.boxstep("inherited", "--json", BOXSTEP_ADAPTERS=fake, SURF_PANE="p1", SURF_ENV="1")
        self.assertEqual((out.returncode, json.loads(out.stdout)), (0, {"version": 1, "names": ["SURF_ENV", "SURF_PANE"]}))

    def hook(self, **payload):
        return self.boxstep("hook", "claude-code", stdin=json.dumps(payload))

    def role(self, *names):
        folder = os.path.join(self.tmp.name, ".claude", "agents")
        os.makedirs(folder, exist_ok=True)
        for name in names:
            open(os.path.join(folder, name + ".md"), "w").close()

    def ran(self, sid, role, **more):
        self.hook(hook_event_name="SessionStart", session_id=sid, source="startup", agent_type=role, **more)
        self.hook(hook_event_name="SessionEnd", session_id=sid, reason="other")

    def refusal(self, handle):
        res = self.boxstep("launch", handle, "--json")
        self.assertEqual((res.returncode, res.stdout), (3, ""))
        return res.stderr.strip().replace("refused, nothing written: ", "")

    def test_launch_says_what_starts_an_agent_again_and_where(self):
        self.role("dev")
        app = os.path.realpath(os.path.join(self.tmp.name, "app"))
        os.mkdir(app)
        self.ran("a", "dev", session_title="dev-app", cwd=app)
        before = self.index()
        doc = json.loads(self.boxstep("launch", "dev", "--json").stdout)
        self.assertEqual(doc, {"version": 1, "handle": "dev", "run": ["claude", "--agent", "dev", "--name", "dev-app"],
                               "workspace": None, "folder": app})
        self.assertEqual(self.index(), before)

    def test_launch_goes_by_the_agents_workspace_before_the_folder_it_ran_in(self):
        self.role("dev")
        for name in ("app", "deep"):
            os.mkdir(os.path.join(self.tmp.name, name))
        app = os.path.realpath(os.path.join(self.tmp.name, "app"))
        env = {"BOXSTEP_TERMINAL": "3", "BOXSTEP_WORKSPACE": "site", "BOXSTEP_WORKSPACE_FOLDER": app, "BOXSTEP_HOST_BIN": "/nonexistent"}
        self.boxstep("hook", "claude-code", stdin=json.dumps(dict(
            hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev", cwd=os.path.join(self.tmp.name, "deep"))), **env)
        self.hook(hook_event_name="SessionEnd", session_id="a", reason="other")
        doc = json.loads(self.boxstep("launch", "dev", "--json").stdout)
        self.assertEqual((doc["workspace"], doc["folder"], doc["run"][-1]), ("site", app, "dev"))  # untitled: its handle

    def test_launch_reads_the_folder_of_an_older_session_from_its_transcript(self):
        self.role("dev")
        path = os.path.join(self.tmp.name, "t.jsonl")
        with open(path, "w") as f:
            f.write('{"type": "mode"}\n{"type": "user", "cwd": %s}\n{"cwd": "/later"}\n' % json.dumps(self.tmp.name))
        self.ran("a", "dev", transcript_path=path)
        self.assertEqual(json.loads(self.boxstep("launch", "dev", "--json").stdout)["folder"], os.path.realpath(self.tmp.name))

    def test_launch_is_refused_with_the_reason(self):
        self.role("dev", "qa", "docs")
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev", cwd="/")
        self.assertEqual(self.refusal("dev"), "a session is running in dev")
        self.ran("b", "ops", cwd="/")
        self.assertEqual(self.refusal("ops"), "no harness here has a role called ops")
        self.ran("c", "qa")
        self.assertEqual(self.refusal("qa"), "the folder qa ran in is not known")
        self.ran("d", "docs", cwd="/nonexistent/x")
        self.assertEqual(self.refusal("docs"), "there is no folder /nonexistent/x any more")
        self.assertEqual(self.boxstep("launch", "nobody", "--json").returncode, 1)
        self.assertEqual(self.boxstep("launch", "dev").returncode, 2)

    def test_launch_again_is_for_an_agent_whose_session_still_runs(self):
        self.role("dev")
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev", cwd=self.tmp.name, session_title="dev-app")
        self.assertEqual(self.refusal("dev"), "a session is running in dev")
        before = self.index()
        doc = json.loads(self.boxstep("launch", "dev", "--again", "--json").stdout)
        self.assertEqual((doc["handle"], doc["run"], doc["folder"]),
                         ("dev", ["claude", "--agent", "dev", "--name", "dev-app"], os.path.realpath(self.tmp.name)))
        self.assertEqual(self.index(), before)
        self.hook(hook_event_name="SessionStart", session_id="b", source="startup", agent_type="ops", cwd="/")
        res = self.boxstep("launch", "ops", "--again", "--json")  # what would stop the start still does
        self.assertEqual((res.returncode, res.stdout), (3, ""))

    def test_roles_are_those_a_session_can_be_started_in(self):
        self.assertEqual(json.loads(self.boxstep("roles", "--json").stdout), {"version": 1, "roles": []})
        self.role("qa", "dev", "not a role")
        self.assertEqual(json.loads(self.boxstep("roles", "--json").stdout)["roles"], ["dev", "qa"])

    def test_launch_says_what_starts_a_new_agent_in_a_folder(self):
        self.role("dev")
        home = os.path.realpath(self.tmp.name)
        os.mkdir(os.path.join(home, "my app"))
        def launch(folder):
            return json.loads(self.boxstep("launch", "--role", "dev", "--in", folder, "--json").stdout)
        self.assertEqual(launch(os.path.join(self.tmp.name, "my app")), {
            "version": 1, "handle": None, "run": ["claude", "--agent", "dev", "--name", "dev-my-app"],
            "workspace": None, "folder": os.path.join(home, "my app")})
        self.assertEqual(launch(home)["run"][-1], "dev")
        for args, why in ((("ops", home), "no harness here has a role called ops"), (("dev", "/nonexistent/x"), "there is no folder /nonexistent/x")):
            res = self.boxstep("launch", "--role", args[0], "--in", args[1], "--json")
            self.assertEqual((res.returncode, res.stdout, res.stderr.strip()), (3, "", "refused, nothing written: " + why))
        self.assertEqual(self.boxstep("launch", "--role", "dev", "--json").returncode, 2)
        self.assertEqual(self.boxstep("launch", "--role", "--json").returncode, 2)

    def test_a_session_started_for_an_agent_is_that_agent(self):
        self.ran("a", "dev")
        self.hook(hook_event_name="SessionStart", session_id="b", source="startup", agent_type="dev")
        self.hook(hook_event_name="SessionStart", session_id="c", source="startup", agent_type="dev")
        for sid in ("b", "c"):
            self.hook(hook_event_name="SessionEnd", session_id=sid, reason="other")
        start_ = dict(hook_event_name="SessionStart", source="startup", agent_type="dev")
        self.boxstep("hook", "claude-code", stdin=json.dumps(dict(start_, session_id="d")), BOXSTEP_AGENT="dev.2",
                     BOXSTEP_TERMINAL="3", BOXSTEP_WORKSPACE="app", BOXSTEP_HOST_BIN="/nonexistent")
        self.assertEqual(self.index()["sessions"]["d"]["instance"], "dev.2")
        self.boxstep("hook", "claude-code", stdin=json.dumps(dict(start_, session_id="e")), BOXSTEP_AGENT="dev.2")
        self.assertEqual(self.index()["sessions"]["e"]["instance"], "dev")  # a stray variable, outside the host

    def index(self):
        return index.read(os.path.join(self.env["XDG_STATE_HOME"], "boxstep"))

    def test_two_sessions_starting_together_with_one_orphan_exactly_one_inherits(self):
        self.hook(hook_event_name="SessionStart", session_id="old", source="startup", agent_type="dev")
        self.hook(hook_event_name="SessionEnd", session_id="old", reason="other")
        cmd = [sys.executable, os.path.join(HERE, "boxstep.py"), "hook", "claude-code"]
        procs = [subprocess.Popen(cmd, stdin=subprocess.PIPE, text=True, env=self.env) for _ in range(12)]
        for n, proc in enumerate(procs):
            proc.stdin.write(json.dumps({"hook_event_name": "SessionStart", "session_id": "new%d" % n,
                                         "source": "startup", "agent_type": "dev"}))
            proc.stdin.close()
        self.assertEqual([proc.wait() for proc in procs], [0] * 12)
        idx = self.index()
        homes = [idx["sessions"]["new%d" % n]["instance"] for n in range(12)]
        self.assertEqual(homes.count("dev"), 1)
        self.assertEqual(sorted(homes), sorted(["dev"] + ["dev.%d" % n for n in range(2, 13)]))

    def test_whoami_names_the_callers_instance(self):
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", session_title="dev")
        self.hook(hook_event_name="SessionStart", session_id="b", source="startup", session_title="dev")
        res = self.boxstep("whoami", CLAUDE_CODE_SESSION_ID="b")
        self.assertEqual((res.returncode, res.stdout), (0, "dev.2\n"))
        doc = json.loads(self.boxstep("whoami", "--json", CLAUDE_CODE_SESSION_ID="a").stdout)
        self.assertEqual(doc, {"handle": "dev", "role": "dev", "session_id": "a", "writer": True, "writer_session": "a",
                               "others": ["dev.2"]})

    def test_whoami_fails_for_an_unindexed_caller_and_outside_a_session(self):
        self.assertEqual(self.boxstep("whoami", CLAUDE_CODE_SESSION_ID="nope").returncode, 1)
        res = self.boxstep("whoami")
        self.assertEqual((res.returncode, res.stdout), (1, ""))

    def test_role_moves_an_instance_and_its_threads_to_the_new_role(self):
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="old")
        res = self.boxstep("propose", stdin=json.dumps({"question": "keep it?"}), CLAUDE_CODE_SESSION_ID="a")
        self.assertEqual((res.returncode, res.stdout), (0, "old #1\n"))
        hashed = self.boxstep("item-hash", "old", "1").stdout
        self.hook(hook_event_name="SessionEnd", session_id="a", reason="other")
        self.hook(hook_event_name="SessionStart", session_id="b", source="startup", agent_type="new")
        self.hook(hook_event_name="SessionEnd", session_id="b", reason="other")
        res = self.boxstep("role", "old", "new")
        self.assertEqual((res.returncode, res.stdout), (0, "role old is now new: old\n"))
        self.hook(hook_event_name="SessionStart", session_id="c", source="startup", agent_type="new")
        doc = json.loads(self.boxstep("list", "--json", CLAUDE_CODE_SESSION_ID="c").stdout)
        self.assertEqual((doc["handle"], doc["next"], [c["id"] for c in doc["open"]]), ("old", 2, ["1"]))
        self.assertEqual(self.boxstep("item-hash", "old", "1").stdout, hashed)
        who = json.loads(self.boxstep("whoami", "--json", CLAUDE_CODE_SESSION_ID="c").stdout)
        self.assertEqual((who["handle"], who["role"], who["others"]), ("old", "new", ["new"]))

    def test_role_is_refused_from_a_session_and_changes_nothing(self):
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="old")
        for sid in ("a", "not-indexed"):
            res = self.boxstep("role", "old", "new", CLAUDE_CODE_SESSION_ID=sid)
            self.assertEqual(res.returncode, 3)
            self.assertIn("refused, nothing written", res.stderr)
        self.assertEqual(self.index()["instances"]["old"]["role"], "old")

    def test_role_fails_for_a_role_with_no_instance_and_for_a_malformed_call(self):
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev")
        self.assertEqual(self.boxstep("role", "nope", "new").returncode, 1)
        for args in (("dev", "dev"), ("dev", "Not A Role"), ("dev",)):
            self.assertEqual(self.boxstep("role", *args).returncode, 2, args)
        self.assertEqual(self.index()["instances"]["dev"]["role"], "dev")

    def test_a_running_session_is_indexed_at_its_first_prompt_and_renamed_at_the_next(self):
        self.hook(hook_event_name="UserPromptSubmit", session_id="a", session_title="dev")
        self.assertEqual(self.index()["sessions"]["a"]["source"], "prompt")
        self.hook(hook_event_name="UserPromptSubmit", session_id="a", session_title="release")
        idx = self.index()
        self.assertEqual((idx["sessions"]["a"]["title"], idx["sessions"]["a"]["instance"]), ("release", "dev"))

    def test_a_resumed_session_beside_the_writer_is_contended_in_whoami_and_agents(self):
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev")
        self.hook(hook_event_name="SessionEnd", session_id="a", reason="other")
        self.hook(hook_event_name="SessionStart", session_id="b", source="startup", agent_type="dev")
        self.hook(hook_event_name="SessionStart", session_id="a", source="resume", agent_type="dev")
        res = self.boxstep("whoami", "--json", CLAUDE_CODE_SESSION_ID="a")
        self.assertEqual(json.loads(res.stdout), {"handle": "dev", "role": "dev", "session_id": "a",
                                                  "writer": False, "writer_session": "b", "others": []})
        self.assertIn("dev is held by session b", res.stderr)
        self.assertEqual(self.boxstep("whoami", CLAUDE_CODE_SESSION_ID="b").stderr, "")
        rows = json.loads(self.boxstep("agents", "--json").stdout)["agents"]
        self.assertEqual([(r["handle"], r["state"], r["session_id"]) for r in rows],
                         [("dev", "live", "b"), ("dev", "contended", "a")])

    def test_the_hook_never_fails_its_session_and_logs_what_went_wrong(self):
        res = self.boxstep("hook", "claude-code", stdin="not json")
        self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""))
        self.assertEqual(self.boxstep("hook", "no-such", stdin="{}").returncode, 0)
        with open(os.path.join(self.env["XDG_STATE_HOME"], "boxstep", "hook-errors.log")) as f:
            log = f.read()
        self.assertIn("JSONDecodeError", log)
        self.assertIn("no harness adapter named 'no-such'", log)

    def test_agents_lists_every_instance_with_its_state_and_waiting_count(self):
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev", session_title="dev")
        self.hook(hook_event_name="SessionStart", session_id="b", source="startup", agent_type="qa", session_title="qa")
        self.hook(hook_event_name="SessionEnd", session_id="b", reason="other")
        self.hook(hook_event_name="SessionStart", session_id="c", source="startup", agent_type="ops", session_title="ops")
        self.hook(hook_event_name="SessionEnd", session_id="c", reason="other")
        lst = os.path.join(self.env["XDG_CACHE_HOME"], "herdr-inbox", "agent-qa")
        os.makedirs(lst)
        with open(os.path.join(lst, "cards.json"), "w") as f:
            json.dump({"cards": [{"id": "1", "created_at": "2026-01-02T00:00:00Z"},
                                 {"id": "2", "created_at": "2026-01-01T00:00:00Z"},
                                 {"id": "3", "waits_on": "x #1"}, {"id": "4", "status": "answered"}]}, f)
        doc = json.loads(self.boxstep("agents", "--json").stdout)
        self.assertIsNone(doc["surface"])
        got = {r["handle"]: (r["state"], r["waiting"], r["oldest_waiting"], r["pane"]) for r in doc["agents"]}
        self.assertEqual(got, {"dev": ("live", 0, None, None), "ops": ("idle", 0, None, None),
                               "qa": ("orphan", 2, "2026-01-01T00:00:00Z", None)})

    def host(self):
        """A stand-in for boxstep's terminal host: it writes down each call, and lists what
        `HOST_LIST` holds."""
        path = os.path.join(self.tmp.name, "boxstep-host")
        with open(path, "w") as f:
            f.write("""#!/bin/sh
echo "$*" >> "$HOME/calls"
[ "$2" = list ] && cat "$HOME/list"
exit 0
""")
        os.chmod(path, 0o755)
        return {"BOXSTEP_HOST_BIN": path, "BOXSTEP_TERMINAL": "3", "BOXSTEP_WORKSPACE": "app",
                "BOXSTEP_WORKSPACE_FOLDER": "/code/app"}

    def listed(self, session):
        with open(os.path.join(self.tmp.name, "list"), "w") as f:
            json.dump({"view": 3, "workspaces": [{"name": "app", "folder": "/code/app", "terminals": [
                {"id": 3, "pid": 1, "name": "claude", "title": "", "session": session},
                {"id": 4, "pid": 2, "name": "sh", "title": "", "session": ""}]}]}, f)

    def calls(self):
        with open(os.path.join(self.tmp.name, "calls")) as f:
            return [line.strip() for line in f]

    def test_a_session_started_in_the_hosts_terminal_joins_its_workspace_and_the_host_is_told(self):
        env = self.host()
        self.listed("")
        self.boxstep("hook", "claude-code", stdin=json.dumps(
            {"hook_event_name": "SessionStart", "session_id": "a", "source": "startup", "agent_type": "dev"}), **env)
        idx = self.index()
        self.assertEqual(idx["workspaces"]["app"]["folder"], "/code/app")
        self.assertEqual((idx["instances"]["dev"]["workspace"], idx["sessions"]["a"]["workspace"]), ("app", "app"))
        self.assertEqual(idx["sessions"]["a"]["placement"], {"surface": "boxstep", "pane": "3"})
        self.assertIn("ctl agent 3 a", self.calls())
        self.listed("a")
        doc = json.loads(self.boxstep("agents", "--json", **env).stdout)
        self.assertEqual([(r["handle"], r["state"], r["pane"], r["workspace"]) for r in doc["agents"]],
                         [("dev", "live", "3", "app")])
        self.assertEqual([(t["pane"], t["workspace"], t["dir"]) for t in doc["terminals"]], [("4", "app", "app")])
        self.boxstep("hook", "claude-code", stdin=json.dumps(
            {"hook_event_name": "SessionEnd", "session_id": "a", "reason": "other"}), **env)
        self.assertEqual(self.calls()[-1], "ctl agent 3")  # the terminal holds no session now

    def test_each_hook_in_the_hosts_terminal_tells_the_host_what_the_session_is_doing(self):
        env = self.host()
        self.listed("")
        hook = lambda **payload: self.boxstep("hook", "claude-code", stdin=json.dumps(dict(payload, session_id="a")), **env)
        hook(hook_event_name="SessionStart", source="startup", agent_type="dev")
        hook(hook_event_name="PreToolUse", tool_name="Bash")
        asked = hook(hook_event_name="PermissionRequest", tool_name="Bash")
        self.assertEqual((asked.returncode, asked.stdout), (0, ""))  # what it prints could answer the question
        hook(hook_event_name="Notification", notification_type="permission_prompt", message="Claude needs your permission")
        hook(hook_event_name="PostToolUse", tool_name="Bash")
        hook(hook_event_name="PreToolUse", tool_name="Task", agent_id="sub")  # a subagent's: not the session's
        hook(hook_event_name="Stop")
        hook(hook_event_name="SessionEnd", reason="other")
        said = [c for c in self.calls() if c.startswith("ctl status") or c.startswith("ctl agent")]
        self.assertEqual(said, ["ctl agent 3 a", "ctl status 3 a idle", "ctl status 3 a working", "ctl status 3 a blocked",
                                "ctl status 3 a blocked", "ctl status 3 a working", "ctl status 3 a idle", "ctl agent 3"])

    def test_a_hook_outside_the_host_tells_it_nothing(self):
        env = self.host()
        del env["BOXSTEP_TERMINAL"]
        for event in ("SessionStart", "PreToolUse", "Stop"):
            res = self.boxstep("hook", "claude-code", stdin=json.dumps({"hook_event_name": event, "session_id": "a"}), **env)
            self.assertEqual((res.returncode, res.stdout), (0, ""))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "calls")))

    def test_a_session_started_outside_the_host_records_no_workspace_and_asks_it_nothing(self):
        env = self.host()
        del env["BOXSTEP_TERMINAL"]
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev")
        self.boxstep("hook", "claude-code", stdin=json.dumps(
            {"hook_event_name": "SessionStart", "session_id": "b", "source": "startup", "agent_type": "dev"}), **env)
        self.assertNotIn("workspaces", self.index())
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "calls")))

    def test_agents_from_a_plain_terminal_are_the_hosts_and_inside_another_surface_that_ones(self):
        env = self.host()
        self.listed("a")
        self.boxstep("hook", "claude-code", stdin=json.dumps(
            {"hook_event_name": "SessionStart", "session_id": "a", "source": "startup", "agent_type": "dev"}), **env)
        del env["BOXSTEP_TERMINAL"]
        os.remove(os.path.join(self.tmp.name, "calls"))
        doc = json.loads(self.boxstep("agents", "--json", **env).stdout)
        self.assertEqual((doc["surface"], [(r["handle"], r["pane"]) for r in doc["agents"]]), ("boxstep", [("dev", "3")]))
        # in a popup of herdr's, which is in no pane of it: herdr is asked and the host is not
        herdr = os.path.join(self.tmp.name, "herdr")
        with open(herdr, "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(herdr, 0o755)
        os.remove(os.path.join(self.tmp.name, "calls"))
        doc = json.loads(self.boxstep("agents", "--json", **env, HERDR_SOCKET_PATH="/nowhere", HERDR_BIN_PATH=herdr).stdout)
        self.assertEqual((doc["surface"], [(r["handle"], r["state"], r["pane"]) for r in doc["agents"]]), (None, [("dev", "live", None)]))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "calls")))

    def test_agents_finds_a_live_sessions_pane_by_id_or_by_where_it_started(self):
        fake = os.path.join(self.tmp.name, "adapters")
        os.makedirs(os.path.join(fake, "surf"))
        with open(os.path.join(fake, "surf", "adapter.py"), "w") as f:
            f.write("""NAME = 'surf'
def placement(env):
    return {'surface': NAME, 'pane': env['PANE']} if env.get('PANE') else None
def pane_ids(env):
    return ['p1', 'p2', 'p3', 'p4']
def panes(env):
    return [{'pane': 'p1', 'session_id': 'a', 'status': 'idle', 'title': 't1', 'place': 'x', 'dir': 'd'},
            {'pane': 'p2', 'session_id': 'stale', 'status': 'working', 'title': 't2', 'place': 'y', 'dir': 'd'},
            {'pane': 'p3', 'session_id': 'z', 'status': 'idle', 'title': 't3', 'place': 'z', 'dir': 'd'}]
""")
        os.symlink(os.path.join(os.path.dirname(HERE), "adapters", "claude-code"), os.path.join(fake, "claude-code"))
        start_in = lambda sid, pane: self.boxstep(
            "hook", "claude-code", BOXSTEP_ADAPTERS=fake, PANE=pane, stdin=json.dumps(
                {"hook_event_name": "SessionStart", "session_id": sid, "source": "startup", "agent_type": "dev"}))
        start_in("a", "p1")
        start_in("b", "p2")
        start_in("c", "p9")
        start_in("d", "p4")
        doc = json.loads(self.boxstep("agents", "--json", BOXSTEP_ADAPTERS=fake).stdout)
        got = [(r["handle"], r["state"], r["pane"], r["observed"]) for r in doc["agents"]]
        self.assertEqual(got, [("dev", "live", "p1", "idle"), ("dev.2", "live", "p2", "working"),
                               ("dev.3", "live", None, None), (None, "unindexed", "p3", "idle")])
        self.assertEqual(self.index()["sessions"]["d"]["instance"], "dev.3")
        self.assertEqual(self.index()["sessions"]["c"]["end_reason"], "pane-gone")

    def test_agents_lists_the_surfaces_terminals_apart_from_the_agents(self):
        fake = os.path.join(self.tmp.name, "adapters")
        os.makedirs(os.path.join(fake, "surf"))
        with open(os.path.join(fake, "surf", "adapter.py"), "w") as f:
            f.write("""NAME = 'surf'
def pane_ids(env):
    return ['p1', 'p2', 'p3']
def panes(env):
    return [{'pane': 'p1', 'session_id': None, 'status': 'idle', 'title': 't1', 'place': 'x', 'dir': 'd'}]
def terminals(env):
    return [{'pane': 'p2', 'title': None, 'place': 'repo / 1', 'dir': 'repo'},
            {'pane': 'p3', 'title': 'nvim', 'place': 'y', 'dir': ''}]
""")
        doc = json.loads(self.boxstep("agents", "--json", BOXSTEP_ADAPTERS=fake).stdout)
        self.assertEqual([(r["state"], r["pane"]) for r in doc["agents"]], [("unindexed", "p1")])
        self.assertEqual([(r["state"], r["title"], r["pane"], r["place"], r["surface"], r["handle"], r["waiting"]) for r in doc["terminals"]],
                         [("terminal", "repo", "p2", "repo / 1", "surf", None, 0), ("terminal", "nvim", "p3", "y", "surf", None, 0)])
        self.assertEqual(json.loads(self.boxstep("agents", "--json").stdout)["terminals"], [])  # no surface: none

    def test_agents_says_which_instance_a_terminal_is_linked_to_until_the_terminal_is_gone(self):
        fake = os.path.join(self.tmp.name, "adapters")
        os.makedirs(os.path.join(fake, "surf"))
        with open(os.path.join(fake, "surf", "adapter.py"), "w") as f:
            f.write("""import os
NAME = 'surf'
def pane_ids(env):
    return ['p1', 'p2', 'p3']
def panes(env):
    return []
def terminals(env):
    return [{'pane': 'p2', 'id': 't-a', 'title': None, 'place': 'x', 'dir': 'app'},
            {'pane': 'p3', 'id': 't-b', 'title': None, 'place': 'y', 'dir': 'tmp'}]
def terminal_ids(env):
    return env['TERMINALS'].split()
""")
        os.symlink(os.path.join(os.path.dirname(HERE), "adapters", "claude-code"), os.path.join(fake, "claude-code"))
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev")
        state = os.path.join(self.env["XDG_STATE_HOME"], "boxstep")
        with index.changing(state) as idx:
            index.terminal_linked(idx, "surf", "t-a", "dev")
            index.terminal_linked(idx, "surf", "t-gone", "dev")
        agents = lambda listed: json.loads(self.boxstep("agents", "--json", BOXSTEP_ADAPTERS=fake, TERMINALS=listed).stdout)
        doc = agents("t-a t-b t-gone")
        self.assertEqual([(r["pane"], r["id"], r["linked_to"]) for r in doc["terminals"]], [("p2", "t-a", "dev"), ("p3", "t-b", None)])
        self.assertEqual(index.links(self.index(), "surf"), {"t-a": "dev", "t-gone": "dev"})
        agents("t-a t-b")  # the surface no longer has t-gone
        self.assertEqual(index.links(self.index(), "surf"), {"t-a": "dev"})

    def test_a_pane_is_joined_to_its_session_through_the_attach_client_it_holds(self):
        fake = os.path.join(self.tmp.name, "adapters")
        os.makedirs(os.path.join(fake, "surf"))
        with open(os.path.join(fake, "surf", "adapter.py"), "w") as f:
            f.write("""NAME = 'surf'
PANES = {'p5': ['claude', 'attach', 'aaaa1111'], 'p6': ['claude', 'attach', 'bbbb2222'], 'p7': ['vim', 'notes'],
         'p8': ['claude', 'attach', 'cccc3333'], 'p9': ['claude', 'attach', 'dddd4444']}
def placement(env):
    return None
def pane_sessions(env):
    return dict.fromkeys(PANES)
def pane_ids(env):
    return list(PANES)
def pane_commands(env, panes):
    return {p: PANES[p] for p in panes}
def panes(env):
    return [{'pane': p, 'session_id': None, 'status': 'idle', 'title': p, 'place': 'x', 'dir': 'd'} for p in PANES]
""")
        os.symlink(os.path.join(os.path.dirname(HERE), "adapters", "claude-code"), os.path.join(fake, "claude-code"))
        start = lambda sid, role: self.boxstep("hook", "claude-code", BOXSTEP_ADAPTERS=fake, stdin=json.dumps(
            {"hook_event_name": "SessionStart", "session_id": sid, "source": "startup", "agent_type": role}))
        start("aaaa1111-0000", "one")
        start("bbbb2222-0001", "two")
        start("bbbb2222-0002", "three")
        start("cccc3333-0000", "four")
        self.boxstep("hook", "claude-code", BOXSTEP_ADAPTERS=fake, stdin=json.dumps(
            {"hook_event_name": "SessionEnd", "session_id": "cccc3333-0000", "reason": "other"}))
        doc = json.loads(self.boxstep("agents", "--json", BOXSTEP_ADAPTERS=fake).stdout)
        got = {(r["handle"], r["state"], r["pane"]) for r in doc["agents"]}
        self.assertEqual(got, {
            ("one", "live", "p5"),                                # the one session its prefix names
            ("two", "live", None), ("three", "live", None),       # a prefix two sessions share joins neither
            ("four", "idle", None),                               # an attach to an ended session moves nothing
            (None, "unindexed", "p6"), (None, "unindexed", "p7"), (None, "unindexed", "p8"),
            (None, "unindexed", "p9"),                            # a prefix no session has
        })
        self.assertEqual(self.index()["sessions"]["aaaa1111-0000"]["placement"], {"surface": "surf", "pane": "p5"})
        self.assertIsNone(self.index()["sessions"]["cccc3333-0000"]["placement"])

    def test_item_hash_prints_what_the_list_recorded_for_a_number_open_or_closed(self):
        ingest = os.path.join(HERE, "ingest.py")
        item = {"id": "4", "kind": "decision", "question": "  Ship the  Thing? ", "created_at": "2026-12-05T00:00:00Z",
                "status": "open"}
        for cards in ([item], []):
            done = subprocess.run([sys.executable, ingest, "--agent", "dev", "--stdin"], input=json.dumps(cards),
                                  capture_output=True, text=True, env=self.env)
            self.assertEqual(done.returncode, 0, done.stderr)
            res = self.boxstep("item-hash", "dev", "4")
            self.assertEqual((res.returncode, res.stdout.strip()),
                             (0, hashlib.sha256(b"ship the thing?").hexdigest()), res.stderr)
        self.assertEqual(self.boxstep("item-hash", "dev", "4", "--version", "1").stdout, res.stdout)

    def test_item_hash_exits_1_for_what_was_never_listed(self):
        for args in (("dev", "9"), ("nobody", "1"), ("dev", "9", "--version", "2")):
            res = self.boxstep("item-hash", *args)
            self.assertEqual((res.returncode, res.stdout), (1, ""), args)
            self.assertIn("has no item #", res.stderr)

    def test_item_hash_refuses_a_handle_or_number_it_cannot_be(self):
        for args in (("../x", "1"), ("dev", "x"), ("dev", "../1")):
            self.assertEqual(self.boxstep("item-hash", *args).returncode, 2, args)

    def transcript(self, name, *records):
        path = os.path.join(self.tmp.name, name + ".jsonl")
        with open(path, "w") as f:
            for record in ({"type": "custom-title"}, {"type": "mode"}) + records:
                f.write(json.dumps(record) + "\n")
        return path

    def test_a_forked_session_is_pending_until_whoami_reads_its_record(self):
        moved = self.transcript("a", {"type": "continued-in", "sessionId": "a", "continuedInSessionId": "f"})
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev",
                  transcript_path=moved)
        path = os.path.join(self.tmp.name, "f.jsonl")
        self.hook(hook_event_name="SessionStart", session_id="f", source="fork", agent_type="dev",
                  session_title="dev", transcript_path=path)
        rows = json.loads(self.boxstep("agents", "--json").stdout)["agents"]
        self.assertEqual([(r["handle"], r["state"], r["session_id"], r["role"]) for r in rows],
                         [("dev", "live", "a", "dev"), (None, "pending", "f", "dev")])
        res = self.boxstep("whoami", CLAUDE_CODE_SESSION_ID="f")
        self.assertEqual((res.returncode, res.stdout), (1, ""))
        self.assertIn("not placed in an instance yet", res.stderr)
        self.transcript("f", {"type": "derived-from", "sessionId": "f",
                              "sessions": [{"type": "claude_code_session", "id": "a", "via": "fork"}]})
        res = self.boxstep("whoami", CLAUDE_CODE_SESSION_ID="f")
        self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "dev\n", ""))
        idx = self.index()
        self.assertEqual((idx["sessions"]["a"]["end_reason"], index.writer(idx, "dev")), ("forked", "f"))

    def test_a_move_whose_own_record_names_nothing_joins_the_session_that_says_it_went_on_as_it(self):
        self.hook(hook_event_name="SessionStart", session_id="other", source="startup", agent_type="ops",
                  transcript_path=self.transcript("other", {"type": "continued-in", "continuedInSessionId": "f"}))
        moved = self.transcript("a", {"type": "continued-in", "sessionId": "a", "continuedInSessionId": "f"})
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev",
                  transcript_path=moved)
        path = self.transcript("f")
        self.hook(hook_event_name="SessionStart", session_id="f", source="fork", agent_type="dev",
                  session_title="dev", transcript_path=path)
        self.hook(hook_event_name="UserPromptSubmit", session_id="f", agent_type="dev", transcript_path=path)
        idx = self.index()
        self.assertEqual((idx["sessions"]["f"]["instance"], idx["sessions"]["a"]["end_reason"],
                          index.writer(idx, "dev"), idx["sessions"]["other"]["ended_at"]),
                         ("dev", "forked", "f", None))
        rows = json.loads(self.boxstep("agents", "--json").stdout)["agents"]
        self.assertEqual([(r["handle"], r["state"], r["session_id"]) for r in rows if r["role"] == "dev"],
                         [("dev", "live", "f")])

    def test_a_fork_no_record_names_stays_pending(self):
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev",
                  transcript_path=self.transcript("a"))
        path = self.transcript("f")
        self.hook(hook_event_name="SessionStart", session_id="f", source="fork", agent_type="dev", transcript_path=path)
        self.hook(hook_event_name="UserPromptSubmit", session_id="f", agent_type="dev", transcript_path=path)
        idx = self.index()
        self.assertEqual((idx["sessions"]["f"]["instance"], idx["sessions"]["f"]["pending"],
                          idx["sessions"]["a"]["ended_at"]), (None, True, None))

    def test_a_copy_made_while_its_original_runs_is_a_new_instance(self):
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev",
                  transcript_path=self.transcript("a"))
        path = self.transcript("f", {"type": "derived-from", "sessionId": "f", "sessions": [{"id": "a", "via": "fork"}]})
        self.hook(hook_event_name="SessionStart", session_id="f", source="fork", agent_type="dev", transcript_path=path)
        res = self.boxstep("whoami", "--json", CLAUDE_CODE_SESSION_ID="f")
        self.assertEqual((json.loads(res.stdout)["handle"], json.loads(res.stdout)["writer"], res.stderr), ("dev.2", True, ""))
        idx = self.index()
        self.assertEqual((index.writer(idx, "dev"), idx["sessions"]["a"]["ended_at"]), ("a", None))

    def test_a_pending_session_is_placed_by_its_next_prompt_or_its_end(self):
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev")
        for sid, event, home in (("f", "UserPromptSubmit", "dev.2"), ("g", "SessionEnd", "dev.3")):
            path = os.path.join(self.tmp.name, sid + ".jsonl")
            self.hook(hook_event_name="SessionStart", session_id=sid, source="fork", agent_type="dev", transcript_path=path)
            self.hook(hook_event_name="UserPromptSubmit", session_id=sid, agent_type="dev", transcript_path=path)
            self.assertIsNone(self.index()["sessions"][sid]["instance"])
            self.transcript(sid, {"type": "derived-from", "sessionId": sid, "sessions": [{"id": "a", "via": "fork"}]})
            self.hook(hook_event_name=event, session_id=sid, agent_type="dev", transcript_path=path, reason="other")
            self.assertEqual(self.index()["sessions"][sid]["instance"], home)

    def test_a_session_taken_for_a_child_and_shown_to_be_a_move_is_placed_and_noted(self):
        # A stand-in harness process named `claude` runs the new session's hook beneath it.
        harness = os.path.join(self.tmp.name, "claude")
        os.symlink("/bin/dash" if os.path.exists("/bin/dash") else "/bin/sh", harness)
        payload, go = os.path.join(self.tmp.name, "payload"), os.path.join(self.tmp.name, "go")
        path = self.transcript("m", {"type": "derived-from", "sessionId": "m", "sessions": [{"id": "a", "via": "fork"}]})
        os.rename(path, path + ".later")
        with open(payload, "w") as f:
            json.dump({"hook_event_name": "SessionStart", "session_id": "m", "source": "startup",
                       "agent_type": "dev", "transcript_path": path}, f)
        script = ('while [ ! -e "$3" ]; do sleep 0.05; done; '
                  '/bin/sh -c \'CLAUDE_PID=$$ exec "$0" "$1" hook claude-code < "$2"\' "$0" "$1" "$2"; exit $?')
        proc = subprocess.Popen([harness, "-c", script, sys.executable, os.path.join(HERE, "boxstep.py"), payload, go],
                                env=self.env)
        self.addCleanup(proc.kill)
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev",
                  transcript_path=self.transcript("a", {"type": "continued-in", "sessionId": "a", "continuedInSessionId": "m"}))
        doc = self.index()
        doc["sessions"]["a"]["pid"] = proc.pid
        with open(os.path.join(self.env["XDG_STATE_HOME"], "boxstep", "index.json"), "w") as f:
            json.dump(doc, f)
        open(go, "w").close()
        self.assertEqual(proc.wait(timeout=20), 0)
        self.assertEqual(self.index()["sessions"]["m"].get("child_of"), "a")
        os.rename(path + ".later", path)
        self.hook(hook_event_name="UserPromptSubmit", session_id="m", agent_type="dev", transcript_path=path)
        idx = self.index()
        self.assertEqual((idx["sessions"]["m"]["instance"], idx["sessions"]["a"]["end_reason"]), ("dev", "forked"))
        self.assertEqual(index.writer(idx, "dev"), "m")
        with open(os.path.join(self.env["XDG_STATE_HOME"], "boxstep", "hook-errors.log")) as f:
            self.assertIn("session m was taken at its start for a child of session a (source startup)", f.read())

    def test_a_clear_with_no_role_of_its_own_is_indexed_by_its_process(self):
        self.env["CLAUDE_PID"] = "999991"
        self.hook(hook_event_name="SessionStart", session_id="a", source="startup", agent_type="dev")
        self.hook(hook_event_name="SessionEnd", session_id="a", reason="clear")
        self.hook(hook_event_name="SessionStart", session_id="b", source="clear")
        self.assertEqual(self.boxstep("whoami", CLAUDE_CODE_SESSION_ID="b").stdout, "dev\n")

    def test_usage_for_anything_else(self):
        self.assertEqual(self.boxstep("agents").returncode, 2)


if __name__ == "__main__":
    unittest.main()
