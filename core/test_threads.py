"""Tests for threads: the store, the commands that change it, the import of lists written before
it, and the list command sessions have always used.

  python3 -m unittest core/test_threads.py
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

# Nothing a test runs may reach the real store: commands started from here inherit these.
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp(prefix="boxstep-test-state-")
os.environ["XDG_CACHE_HOME"] = tempfile.mkdtemp(prefix="boxstep-test-cache-")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import index  # noqa: E402
import ingest  # noqa: E402
import threads  # noqa: E402

T0, T1 = "2026-01-02T03:04:05Z", "2026-01-02T03:05:00Z"


def state(*events):
    return threads.replay(list(events))


def grow(st, *makers):
    """Applies each maker to the state so far; returns every event."""
    events = []
    for make in makers:
        made = make(threads.replay(st + events))
        events += made if isinstance(made, list) else [made]
    return events


class StoreIsolation(unittest.TestCase):
    def test_the_suite_never_points_at_the_real_store(self):
        home = os.path.expanduser("~")
        for path in (index.STATE_DIR, ingest.CACHE_DIR):
            self.assertFalse(path.startswith(os.path.join(home, ".local")) or path.startswith(os.path.join(home, ".cache")), path)
        self.assertIn("boxstep-test-state-", index.STATE_DIR)


class Events(unittest.TestCase):
    def test_propose_takes_the_next_number_and_keeps_the_card_as_given(self):
        ev = threads.propose(threads.empty(), {"question": "Ship it?", "odd": {"x": 1}}, T0, "s1")
        st = threads.replay([ev])
        self.assertEqual(ev["thread"], "1")
        self.assertEqual(threads.open_cards(st), [{"id": "1", "question": "Ship it?", "odd": {"x": 1},
                                                   "created_at": T0, "status": "open"}])
        self.assertEqual(threads.next_number(st), 2)
        self.assertEqual(threads.item_hash(st, "1"), hashlib.sha256(b"ship it?").hexdigest())

    def test_an_item_needs_a_headline(self):
        for card in ({}, {"question": "  "}, "x", {"context": "only"}):
            with self.assertRaises(threads.Refused):
                threads.propose(threads.empty(), card, T0)

    def test_a_revision_is_a_new_version_and_the_first_hash_stays(self):
        events = grow([], lambda st: threads.propose(st, {"question": "a?"}, T0),
                      lambda st: threads.revise(st, "1", {"question": "b?"}, T1))
        st = threads.replay(events)
        thread = st["threads"]["1"]
        self.assertEqual([v["card"]["question"] for v in thread["versions"]], ["a?", "b?"])
        self.assertEqual(threads.open_cards(st)[0]["created_at"], T0)
        self.assertEqual(threads.item_hash(st, "1"), hashlib.sha256(b"a?").hexdigest())
        self.assertEqual(threads.item_hash(st, "1", "2"), hashlib.sha256(b"b?").hexdigest())
        self.assertIsNone(threads.item_hash(st, "1", "3"))
        with self.assertRaisesRegex(threads.Refused, "already that"):
            threads.revise(st, "1", {"question": "b?"}, T1)

    def test_a_ruled_thread_is_not_revised_and_its_ruling_keeps_its_version(self):
        events = grow([], lambda st: threads.propose(st, {"question": "a?"}, T0))
        events.append({"event": "ThreadRuled", "thread": "1", "at": T1, "version": 1, "choice": "go", "said": "go 1"})
        st = threads.replay(events)
        self.assertEqual((st["threads"]["1"]["state"], st["threads"]["1"]["ruling"]["version"]), ("decided", 1))
        with self.assertRaisesRegex(threads.Refused, "already decided: propose the change as a new item, #2"):
            threads.revise(st, "1", {"question": "b?"}, T1)
        self.assertEqual(len(threads.open_cards(st)), 1)  # decided is still open on the list
        self.assertEqual(threads.waiting(st), (0, None))  # and no longer waits on the operator

    def test_outcome_and_drop_close_and_a_closed_thread_takes_nothing_more(self):
        events = grow([], lambda st: threads.propose(st, {"question": "a?"}, T0),
                      lambda st: threads.propose(st, {"action": "push"}, T0),
                      lambda st: threads.add_context(st, "1", " more ", T1),
                      lambda st: threads.record_outcome(st, "1", "did it", T1),
                      lambda st: threads.drop(st, "2", T1, reason="not needed"))
        st = threads.replay(events)
        one, two = st["threads"]["1"], st["threads"]["2"]
        self.assertEqual((one["state"], one["outcome"], one["context"][0]["text"]), ("done", "did it", "more"))
        self.assertEqual((two["state"], two["dropped_by"]), ("dropped", "agent"))
        self.assertEqual(threads.open_cards(st), [])
        for change in (lambda: threads.add_context(st, "1", "x", T1), lambda: threads.drop(st, "2", T1),
                       lambda: threads.record_outcome(st, "1", "x", T1), lambda: threads.revise(st, "2", {"action": "y"}, T1)):
            with self.assertRaisesRegex(threads.Refused, "is closed"):
                change()
        with self.assertRaisesRegex(threads.Refused, "no #9; the next free number is #3"):
            threads.drop(st, "9", T1)

    def test_a_blocked_thread_is_open_and_not_counted_as_waiting(self):
        events = grow([], lambda st: threads.propose(st, {"question": "a?"}, T0),
                      lambda st: threads.propose(st, {"question": "b?", "waits_on": "outward #4"}, T1),
                      lambda st: threads.propose(st, {"question": "c?"}, T1),
                      lambda st: threads.block(st, "1", "dev#3", T1))
        st = threads.replay(events)
        self.assertEqual(threads.open_cards(st)[0]["waits_on"], "dev#3")
        self.assertEqual(threads.waiting(st), (1, T1))
        st = threads.replay(events + [threads.unblock(st, "1", T1)])
        self.assertNotIn("waits_on", threads.open_cards(st)[0])
        self.assertEqual(threads.waiting(st), (2, T0))
        with self.assertRaisesRegex(threads.Refused, "not blocked"):
            threads.unblock(st, "1", T1)

    def test_i3_a_log_in_which_a_number_begins_twice_is_an_error(self):
        first = threads.propose(threads.empty(), {"question": "a?"}, T0)
        for again in ("ThreadProposed", "ThreadImported"):
            with self.assertRaisesRegex(ValueError, "#1 begins twice"):
                threads.replay([first, threads.drop(threads.replay([first]), "1", T1), dict(first, event=again)])

    def test_a_list_sent_after_blocked_is_the_same_with_or_without_waits_on(self):
        events = grow([], lambda st: threads.propose(st, {"question": "a?", "created_at": T0, "status": "open"}, T0),
                      lambda st: threads.block(st, "1", "dev#3", T1))
        st = threads.replay(events)
        plain = {"id": "1", "question": "a?", "created_at": T0, "status": "open"}
        self.assertEqual(threads.from_list(st, [plain], T1), [])
        self.assertEqual(threads.from_list(st, [dict(plain, waits_on="dev#3")], T1), [])
        with self.assertRaises(threads.Refused):
            threads.from_list(st, [dict(plain, waits_on="other")], T1)

    def test_i3_a_number_is_never_reused_across_import_drop_and_revision(self):
        legacy = {"high_water": 7, "item_hashes": {"2": "h2", "9": "h9"},
                  "cards": [{"id": "5", "question": "five?"}, {"id": "8", "question": "eight?"}]}
        events = threads.from_legacy("dev", legacy, T0)
        st = threads.replay(events)
        self.assertEqual(threads.next_number(st), 10)  # above the high water, every card and every hash
        events += grow(events, lambda st: threads.drop(st, "5", T1), lambda st: threads.revise(st, "8", {"question": "8?"}, T1),
                       lambda st: threads.propose(st, {"question": "new?"}, T1))
        st = threads.replay(events)
        self.assertEqual(events[-1]["thread"], "10")
        for used in ("2", "5", "8", "9", "10"):
            with self.assertRaisesRegex(threads.Refused, "already used|changed while open"):
                threads.from_list(st, threads.open_cards(st) + [{"id": used, "question": "again?"}], T1)

    def test_a_shown_card_closed_over_a_day_ago_is_left_out(self):
        events = grow([], lambda st: threads.propose(st, {"question": "a?"}, T0), lambda st: threads.drop(st, "1", T1))
        st = threads.replay(events)
        closed = ingest.parse_time(T1)
        self.assertEqual([c["closed_seen_at"] for c in threads.shown_cards(st, closed + 3600)], [T1])
        self.assertEqual(threads.shown_cards(st, closed + 25 * 3600), [])


class WholeList(unittest.TestCase):
    def test_a_new_number_is_proposed_and_an_omitted_one_is_done_closed_by_list(self):
        one, two = {"id": "1", "question": "a?"}, {"id": "2", "kind": "go", "action": "push"}
        events = threads.from_list(threads.empty(), [one, two], T0, "s1")
        st = threads.replay(events)
        self.assertEqual(threads.open_cards(st), [one, two])
        self.assertEqual(threads.from_list(st, [one, two], T1), [])  # the same list changes nothing
        more = threads.from_list(st, [two], T1, "s1")
        self.assertEqual([(e["event"], e["thread"], e.get("text")) for e in more], [("OutcomeRecorded", "1", "closed by list")])
        thread = threads.replay(events + more)["threads"]["1"]
        self.assertEqual((thread["state"], thread["ruling"], thread["dropped_by"]), ("done", None, None))

    def test_changed_content_under_an_open_number_is_refused(self):
        st = threads.replay(threads.from_list(threads.empty(), [{"id": "1", "question": "a?"}], T0))
        with self.assertRaisesRegex(threads.Refused, "#1 changed while open: close it and give the new content #2"):
            threads.from_list(st, [{"id": "1", "question": "b?"}], T1)


class Legacy(unittest.TestCase):
    DOC = {"written_at": T0, "writer": "agent-dev", "high_water": 6, "session_id": "old",
           "item_hashes": {"1": "h1", "4": "h4", "6": "h6"},
           "cards": [{"id": "6", "kind": "go", "action": "push", "created_at": T0, "status": "open", "extra": [1]},
                     {"id": "4", "question": "four?", "closed_seen_at": T1},
                     {"id": "3", "question": "three?", "status": "answered"},
                     {"id": "slug", "question": "not a number"}]}

    def test_open_items_numbering_and_every_hash_survive(self):
        st = threads.replay(threads.from_legacy("dev", self.DOC, T1))
        self.assertEqual(threads.open_cards(st), [self.DOC["cards"][0]])
        self.assertEqual(threads.next_number(st), 7)
        self.assertEqual(threads.flat_hashes(st), {"1": "h1", "4": "h4", "6": "h6"})  # the list's own, not recomputed
        self.assertEqual(st["imported_from"], ["dev"])

    def test_an_item_closed_before_the_import_is_dropped_by_the_import(self):
        st = threads.replay(threads.from_legacy("dev", self.DOC, T1))
        four = st["threads"]["4"]
        self.assertEqual((four["state"], four["dropped_by"], four["closed_at"], four["outcome"]), ("dropped", "import", T1, None))
        self.assertNotIn("3", st["threads"])  # closed with no stamp: only its number is kept
        self.assertEqual([c["id"] for c in threads.shown_cards(st, ingest.parse_time(T1) + 60)], ["6", "4"])


class Log(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_events_round_trip_through_the_log(self):
        events = grow([], lambda st: threads.propose(st, {"question": "a?"}, T0), lambda st: threads.drop(st, "1", T1))
        threads.append("dev.2", events[:1], self.dir)
        threads.append("dev.2", events[1:], self.dir)
        self.assertEqual(threads.load("dev.2", self.dir), events)
        self.assertEqual(threads.load("other", self.dir), [])
        self.assertTrue(threads.exists("dev.2", self.dir))

    def test_a_last_line_cut_short_by_a_crash_is_ignored_then_removed_and_logged_once(self):
        ev = threads.propose(threads.empty(), {"question": "a?"}, T0)
        threads.append("dev", [ev], self.dir)
        path = os.path.join(threads.folder("dev", self.dir), "events.jsonl")
        with open(path, "a") as f:
            f.write('{"event": "ThreadProposed", "thr')
        self.assertEqual(threads.load("dev", self.dir), [ev])
        more = threads.propose(threads.state_of("dev", self.dir), {"question": "b?"}, T1)
        threads.append("dev", [more], self.dir)
        threads.append("dev", [threads.drop(threads.state_of("dev", self.dir), "2", T1)], self.dir)
        self.assertEqual([e["event"] for e in threads.load("dev", self.dir)], ["ThreadProposed", "ThreadProposed", "ThreadDropped"])
        with open(os.path.join(self.dir, "hook-errors.log")) as f:
            self.assertEqual(f.read().count("unfinished event"), 1)

    def test_a_broken_line_in_the_middle_is_an_error_not_skipped(self):
        threads.append("dev", [threads.propose(threads.empty(), {"question": "a?"}, T0)], self.dir)
        path = os.path.join(threads.folder("dev", self.dir), "events.jsonl")
        with open(path, "a") as f:
            f.write("not json\n{}\n")
        with self.assertRaises(ValueError):
            threads.load("dev", self.dir)

    def test_a_handle_is_one_folder_name(self):
        for bad in ("..x", "../x", "a/b", "", ".hidden", "A", "x" * 40):
            with self.assertRaises(ValueError):
                threads.folder(bad, self.dir)
        self.assertTrue(threads.folder("dev.2", self.dir).endswith("/threads/dev.2"))


class Commands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {"HOME": self.tmp.name, "PATH": "/usr/bin:/bin",
                    "XDG_STATE_HOME": os.path.join(self.tmp.name, "state"),
                    "XDG_CACHE_HOME": os.path.join(self.tmp.name, "cache"),
                    "XDG_CONFIG_HOME": os.path.join(self.tmp.name, "config")}
        self.lists = os.path.join(self.tmp.name, "cache", "herdr-inbox")

    def tearDown(self):
        self.tmp.cleanup()

    def run_(self, script, *args, stdin=None, session=None):
        env = dict(self.env, **({"CLAUDE_CODE_SESSION_ID": session} if session else {}))
        return subprocess.run([sys.executable, os.path.join(HERE, script), *args], input=stdin,
                              capture_output=True, text=True, env=env)

    def boxstep(self, *args, **kw):
        return self.run_("boxstep.py", *args, **kw)

    def ingest(self, *args, **kw):
        return self.run_("ingest.py", *args, **kw)

    def start(self, sid, role="dev", **more):
        res = self.boxstep("hook", "claude-code", stdin=json.dumps(dict(
            {"hook_event_name": "SessionStart", "session_id": sid, "source": "startup", "agent_type": role}, **more)))
        self.assertEqual(res.returncode, 0, res.stderr)

    def legacy(self, name, doc):
        os.makedirs(os.path.join(self.lists, "agent-" + name), exist_ok=True)
        with open(os.path.join(self.lists, "agent-" + name, "cards.json"), "w") as f:
            json.dump(doc, f)

    def view(self, name):
        with open(os.path.join(self.lists, "agent-" + name, "cards.json")) as f:
            return json.load(f)

    def index_doc(self):
        return index.read(os.path.join(self.env["XDG_STATE_HOME"], "boxstep"))

    def events(self, handle):
        return threads.load(handle, os.path.join(self.env["XDG_STATE_HOME"], "boxstep"))

    def all_threads(self):
        return {i["handle"]: i for i in json.loads(self.boxstep("threads", "--json").stdout)["instances"]}

    # ── a session's own commands ──

    def test_a_session_proposes_revises_and_closes_without_naming_itself(self):
        self.start("s1")
        res = self.boxstep("propose", stdin='{"question": "Ship it?", "options": [{"key": "a"}]}', session="s1")
        self.assertEqual((res.returncode, res.stdout), (0, "dev #1\n"), res.stderr)
        self.assertEqual(self.boxstep("propose", stdin='{"kind": "go", "action": "push"}', session="s1").stdout, "dev #2\n")
        self.assertEqual(self.boxstep("propose", "--thread", "1", stdin='{"question": "Ship it now?"}', session="s1").returncode, 0)
        self.assertEqual(self.boxstep("context", "1", stdin="the tests pass", session="s1").returncode, 0)
        self.assertEqual(self.boxstep("blocked", "2", "--by", "1", session="s1").returncode, 0)
        listed = json.loads(self.boxstep("list", "--json", session="s1").stdout)
        self.assertEqual((listed["handle"], listed["next"]), ("dev", 3))
        self.assertEqual([(c["id"], c.get("question") or c.get("action"), c.get("waits_on")) for c in listed["open"]],
                         [("1", "Ship it now?", None), ("2", "push", "1")])
        self.assertEqual(self.boxstep("blocked", "2", "--clear", session="s1").returncode, 0)
        self.assertEqual(self.boxstep("outcome", "2", stdin="pushed", session="s1").returncode, 0)
        self.assertEqual(self.boxstep("drop", "1", stdin="no longer needed", session="s1").returncode, 0)
        shown = json.loads(self.boxstep("show", "1", session="s1").stdout)
        self.assertEqual((shown["state"], shown["dropped_by"], len(shown["versions"]), shown["context"][0]["text"]),
                         ("dropped", "agent", 2, "the tests pass"))
        self.assertEqual(json.loads(self.boxstep("list", "--json", session="s1").stdout)["open"], [])
        self.assertEqual({(e["by"], e["session"]) for e in self.events("dev")}, {("agent", "s1")})  # on every event
        self.assertEqual([e["on"] for e in self.events("dev") if e["event"] == "ThreadBlocked"], ["1"])
        self.assertEqual(self.boxstep("show", "9", session="s1").returncode, 1)

    def test_what_the_rules_refuse_exits_3_and_writes_nothing(self):
        self.start("s1")
        self.boxstep("propose", stdin='{"question": "a?"}', session="s1")
        before = self.events("dev")
        for args, stdin, why in ((("propose",), '{"context": "no headline"}', "needs a `question` or an `action`"),
                                 (("outcome", "1"), "", "an outcome needs text"),
                                 (("drop", "7"), "", "there is no #7; the next free number is #2"),
                                 (("blocked", "1", "--clear"), None, "not blocked")):
            res = self.boxstep(*args, stdin=stdin, session="s1")
            self.assertEqual(res.returncode, 3, args)
            self.assertIn("refused, nothing written: ", res.stderr)
            self.assertIn(why, res.stderr)
        self.assertEqual(self.events("dev"), before)
        self.assertEqual(self.boxstep("propose", stdin="not json", session="s1").returncode, 2)
        for args in (("propose", "--thread", "x"), ("drop",), ("blocked", "1"), ("list",)):
            self.assertEqual(self.boxstep(*args, stdin="", session="s1").returncode, 2, args)

    def test_12_every_write_from_a_contended_session_is_refused_naming_the_writer(self):
        self.start("s1")
        self.boxstep("propose", stdin='{"question": "a?"}', session="s1")
        self.boxstep("hook", "claude-code", stdin=json.dumps({"hook_event_name": "SessionEnd", "session_id": "s1", "reason": "other"}))
        self.start("s2")
        self.start("s1", source="resume")  # comes back while s2 holds the instance
        before = self.events("dev")
        writes = [(self.boxstep, ("propose",), '{"question": "b?"}'), (self.boxstep, ("propose", "--thread", "1"), '{"question": "c?"}'),
                  (self.boxstep, ("context", "1"), "x"), (self.boxstep, ("outcome", "1"), "x"), (self.boxstep, ("drop", "1"), ""),
                  (self.boxstep, ("blocked", "1", "--by", "2"), None), (self.boxstep, ("blocked", "1", "--clear"), None),
                  (self.ingest, ("--agent", "dev", "--stdin"), "[]")]
        for run, args, stdin in writes:
            res = run(*args, stdin=stdin, session="s1")
            self.assertEqual(res.returncode, 3, args)
            self.assertIn("dev is held by session s2", res.stderr)
        self.assertEqual(self.events("dev"), before)
        self.assertEqual(len(json.loads(self.boxstep("list", "--json", session="s1").stdout)["open"]), 1)  # it may read
        self.assertEqual(self.boxstep("drop", "1", stdin="", session="s2").returncode, 0)

    def test_a_caller_with_no_instance_cannot_use_the_thread_commands(self):
        res = self.boxstep("propose", stdin='{"question": "a?"}')
        self.assertEqual(res.returncode, 3)
        self.assertIn("not a session boxstep has indexed", res.stderr)
        self.start("s1")
        self.start("f", source="fork", transcript_path=os.path.join(self.tmp.name, "f.jsonl"))
        res = self.boxstep("propose", stdin='{"question": "a?"}', session="f")
        self.assertEqual(res.returncode, 3)
        self.assertIn("has not been placed in an instance yet", res.stderr)
        res = self.ingest("--agent", "dev", "--stdin", stdin="[]", session="f")
        self.assertEqual(res.returncode, 3)
        self.assertIn("has not been placed in an instance yet", res.stderr)
        self.assertEqual(self.ingest("--agent", "dev", "--list", session="f").returncode, 0)  # it may read by name

    def test_i4_no_session_event_changes_a_thread(self):
        self.start("s1", transcript_path=os.path.join(self.tmp.name, "s1.jsonl"))
        self.boxstep("propose", stdin='{"question": "a?"}', session="s1")
        before = self.events("dev")
        hook = lambda **p: self.boxstep("hook", "claude-code", stdin=json.dumps(p))
        hook(hook_event_name="UserPromptSubmit", session_id="s1", agent_type="dev", prompt="keep going, don't go 1 yet")
        hook(hook_event_name="SessionStart", session_id="s1", source="compact", agent_type="dev")
        hook(hook_event_name="SessionEnd", session_id="s1", reason="clear")
        hook(hook_event_name="SessionStart", session_id="s2", source="clear")
        hook(hook_event_name="SessionEnd", session_id="s2", reason="other")
        hook(hook_event_name="SessionStart", session_id="s2", source="resume", agent_type="dev")
        with open(os.path.join(self.tmp.name, "f.jsonl"), "w") as f:
            f.write(json.dumps({"type": "derived-from", "sessionId": "f", "sessions": [{"id": "s2", "via": "fork"}]}) + "\n")
        hook(hook_event_name="SessionStart", session_id="f", source="fork", agent_type="dev",
             transcript_path=os.path.join(self.tmp.name, "f.jsonl"))
        hook(hook_event_name="SessionEnd", session_id="f", reason="other")
        self.assertEqual(self.events("dev"), before)
        self.assertEqual(sorted(self.all_threads()), ["dev", "dev.2"])
        self.assertEqual(self.events("dev.2"), [])  # a copy starts with no threads

    # ── answers that name a version ──

    def test_i5_a_versioned_answer_rules_only_the_version_it_names(self):
        self.three_threads()
        self.assertEqual(self.say("s1", "go 2@1"), "")
        self.assertEqual((self.thread(2)["ruling"]["version"], self.thread(2)["ruling"]["said"]), (1, "go 2@1"))
        self.boxstep("propose", "--thread", "1", stdin='{"question": "Ship it today?"}', session="s1")
        before = self.events("dev")
        self.assertEqual(self.say("s1", "1@1: yes"), "boxstep: nothing recorded: #1 is at version 2 now; you saw version 1.\n")
        self.assertEqual(self.say("s1", "go 1@3"), "boxstep: nothing recorded: #1 is at version 2 now; you saw version 3.\n")
        self.assertEqual(self.say("s1", "drop 1@1: stale"), "boxstep: nothing recorded: #1 is at version 2 now; you saw version 1.\n")
        self.assertEqual(self.events("dev"), before)
        self.assertEqual(self.say("s1", "1@2: yes"), "")
        self.assertEqual((self.thread(1)["ruling"]["version"], self.thread(1)["ruling"]["choice"]), (2, "yes"))
        self.assertEqual(self.say("s1", "go 3"), "")  # an answer that names no version keeps its meaning
        self.assertEqual(self.thread(3)["ruling"]["version"], 1)
        self.assertRegex(self.say("s1", "no 3@1"), r"^boxstep: #3 was already ruled")  # ruled comes first

    def test_prose_holding_a_versioned_answer_is_told_the_versioned_form(self):
        self.three_threads()
        before = self.events("dev")
        self.assertEqual(self.say("s1", "ok, go 2@1"),
                         "boxstep: #2 looks answered in prose; nothing recorded. Type go 2@1 on its own line.\n")
        self.assertEqual(self.say("s1", "go 2@1?"),
                         "boxstep: #2 looks answered in prose; nothing recorded. Type go 2@1 on its own line.\n")
        self.assertEqual(self.events("dev"), before)

    # ── ruling from the view ──

    def rule(self, handle, number, version, answer):
        return self.py("boxstep.rule_from_view(mods, {'handle': %r, 'number': %r}, %r, %r)" % (handle, str(number), version, answer))

    def test_a_ruling_from_the_view_is_one_versioned_line_that_the_sessions_hook_records(self):
        self.held_in_a_pane()
        self.boxstep("propose", stdin='{"question": "Which?", "options": [{"key": "a"}, {"key": "b"}]}', session="s1")  # 4
        before = self.events("dev")
        self.assertEqual(self.rule("dev", 2, 1, "go"), "sent to dev: go 2@1")
        self.assertEqual(self.rule("dev", 4, 1, "  b,  fine. "), "sent to dev: 4@1: b, fine.")
        self.assertEqual(self.rule("dev", 1, 1, "wait for the audit"), "sent to dev: 1@1: wait for the audit")
        self.assertEqual(self.sent(), ["p1|go 2@1", "p1|4@1: b, fine.", "p1|1@1: wait for the audit"])
        self.assertEqual(self.events("dev"), before)  # sending records nothing: the session's hook does
        for line in self.sent():
            self.assertEqual(self.say("s1", line[3:]), "")
        two, four, one = self.thread(2)["ruling"], self.thread(4)["ruling"], self.thread(1)["ruling"]
        self.assertEqual((two["choice"], two["version"], two["said"]), ("go", 1, "go 2@1"))
        self.assertEqual((four["choice"], four["note"], four["said"]), ("b", "fine.", "4@1: b, fine."))
        self.assertEqual((one["choice"], one["note"]), ("wait for the audit", None))

    def recorded(self, number, version, answer):
        return self.py("boxstep.recorded({'handle': 'dev', 'number': %r}, %r, %r)" % (str(number), version, answer))

    def test_the_view_reads_back_what_the_hook_recorded_for_its_answer(self):
        self.held_in_a_pane()
        self.boxstep("propose", stdin='{"question": "Which?", "options": [{"key": "a"}, {"key": "b"}]}', session="s1")  # 4
        self.boxstep("propose", stdin='{"question": "Which?", "options": [{"key": "a"}, {"key": "b"}]}', session="s1")  # 5
        self.assertIsNone(self.recorded(4, 1, "b, fine."))
        said, check, late = self.py("(lambda r: [r[0], r[1] is not None, r[2]])(boxstep.rule_and_watch(mods, {'handle': 'dev', 'number': '2'}, 1, 'go'))")
        self.assertEqual((said, check, late), ("sent to dev: go 2@1", True, "sent, nothing recorded yet: check dev's pane"))
        self.assertEqual(self.py("(lambda r: [r[0], r[1] is not None, r[2]])(boxstep.rule_and_watch(mods, {'handle': 'dev', 'number': '2'}, 7, 'go'))")[1:],
                         [False, None])
        self.say("s1", "go 2@1")
        self.assertEqual(self.recorded(2, 1, "go"), ["recorded dev#2@1: go", True])
        self.say("s1", "4@1: b, fine")  # the surface dropped the full stop
        self.assertEqual(self.recorded(4, 1, "b, fine."), ['recorded dev#4@1: b, note "fine" (you typed "fine.")', True])
        self.say("s1", "5@1: a")  # not what was sent
        self.assertEqual(self.recorded(5, 1, "b"), ['dev#5@1: recorded choice "a" at version 1, you sent "b"', False])
        self.say("s1", "1@1: wait for the audit")
        self.assertEqual(self.recorded(1, 1, "wait for the audit"), ["recorded dev#1@1: wait for the audit", True])
        self.boxstep("drop", "3", session="s1", stdin="")
        self.assertEqual(self.recorded(3, 1, "go"), ["sent, but dev#3 was closed with no ruling", False])

    def test_nothing_is_sent_for_a_version_that_is_no_longer_current(self):
        self.held_in_a_pane()
        self.boxstep("propose", "--thread", "1", stdin='{"question": "Ship it today?"}', session="s1")
        self.assertEqual(self.rule("dev", 1, 1, "yes"), "nothing sent: dev#1 is at version 2 now; you saw version 1. Read it again")
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.rule("dev", 1, 2, "yes"), "sent to dev: 1@2: yes")

    def test_nothing_is_sent_for_an_answer_the_thread_cannot_take(self):
        self.held_in_a_pane()
        self.say("s1", "go 3")
        self.boxstep("drop", "1", stdin="", session="s1")
        for args, want in (
                (("dev", 2, 1, "sure"), "nothing sent: #2 is a go item: answer go 2 or no 2"),
                (("dev", 3, 1, "no"), 'nothing sent: dev#3 is already ruled "go"'),
                (("dev", 1, 1, "yes"), "nothing sent: dev#1 is closed"),
                (("dev", 9, 1, "yes"), "nothing sent: dev#9 is closed"),
                (("dev", 2, "1", "go"), "nothing sent: this row names no thread"),
                (("../x", 2, 1, "go"), "nothing sent: this row names no thread")):
            self.assertEqual(self.rule(*args), want, args)
        self.boxstep("propose", stdin='{"question": "Which?"}', session="s1")  # 4
        self.assertEqual(self.rule("dev", 4, 1, "   "), "nothing sent: #4: there is no answer after the colon")
        self.assertEqual(self.rule("dev", 4, 1, "a, 2: go on"),
                         "nothing sent: that would read as more than one answer; say it without `,` or `;` before a number and colon")
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.rule("dev", 4, 1, "one line\nnot two"), "sent to dev: 4@1: one line not two")

    def test_an_answer_holding_a_control_or_format_character_is_not_sent(self):
        self.held_in_a_pane()
        self.boxstep("propose", stdin='{"question": "Which?", "options": [{"key": "a"}, {"key": "b"}]}', session="s1")  # 4
        for ch in ("\x7f", "\x9b", "\u202e", "\u200b", "\x1b"):
            self.assertEqual(self.rule("dev", 4, 1, "b, fi%sne" % ch),
                             "nothing sent: the answer holds a control character (U+%04X); type it without" % ord(ch), repr(ch))
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.rule("dev", 4, 1, 'b, "quoted" (paren) \u00e9'), 'sent to dev: 4@1: b, "quoted" (paren) \u00e9')
        self.assertEqual(self.sent(), ['p1|4@1: b, "quoted" (paren) \u00e9'])

    def test_a_ruling_is_not_sent_to_a_session_that_does_not_hold_its_instance(self):
        self.held_in_a_pane()
        self.boxstep("hook", "claude-code", stdin=json.dumps({"hook_event_name": "SessionEnd", "session_id": "s1", "reason": "other"}))
        self.start("s2")
        self.env.update(PANE="p1")
        self.start("s1", source="resume")
        self.env.pop("PANE")
        self.assertEqual(self.rule("dev", 2, 1, "go"), "nothing sent: no session that holds dev is shown in a pane")
        self.assertEqual(self.sent(), [])

    # ── what the view sends to a session ──

    def surf(self, deliver="(open(env['HOME'] + '/sent', 'a').write(pane + '|' + text + chr(10)), None)[1]"):
        fake = os.path.join(self.tmp.name, "adapters")
        os.makedirs(os.path.join(fake, "surf"), exist_ok=True)
        with open(os.path.join(fake, "surf", "adapter.py"), "w") as f:
            f.write("""NAME = 'surf'
def placement(env):
    return {'surface': NAME, 'pane': env['PANE']} if env.get('PANE') else None
def pane_ids(env):
    return ['p1', 'p2']
def panes(env):
    return [{'pane': 'p1', 'session_id': 's1', 'status': 'idle', 'title': 'dev', 'place': 'x', 'dir': 'd'}]
def deliver(env, pane, text):
    return %s
""" % deliver)
        if not os.path.exists(os.path.join(fake, "claude-code")):
            os.symlink(os.path.join(os.path.dirname(HERE), "adapters", "claude-code"), os.path.join(fake, "claude-code"))
        self.env.update(BOXSTEP_ADAPTERS=fake)

    def py(self, expr):
        code = "import sys, json; sys.path.insert(0, %r); import boxstep; mods = boxstep.adapters(); print(json.dumps(%s))" % (HERE, expr)
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=self.env)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def tell(self, handle, number, verb):
        return self.py("boxstep.tell(mods, {'handle': %r, 'number': %r}, %r)" % (handle, str(number), verb))

    def sent(self):
        path = os.path.join(self.tmp.name, "sent")
        return open(path).read().splitlines() if os.path.exists(path) else []

    def held_in_a_pane(self):
        self.surf()
        self.env.update(PANE="p1")
        self.three_threads()
        self.env.pop("PANE")

    def test_a_printout_goes_to_the_holders_pane_and_is_recorded_until_context_arrives(self):
        self.held_in_a_pane()
        before = self.events("dev")
        self.assertEqual(self.tell("dev", 1, "printout"), "sent to dev: printout #1")
        self.assertEqual(self.sent(), ["p1|printout #1: write what I need to decide it as context on the thread (boxstep context 1), then say so in one line."])
        (event,) = self.events("dev")[len(before):]
        self.assertEqual({k: event[k] for k in ("event", "thread", "by", "session")},
                         {"event": "ContextRequested", "thread": "1", "by": "operator", "session": None})
        self.assertEqual(self.thread(1)["asked_at"], event["at"])
        self.boxstep("context", "1", stdin="here is what you need", session="s1")
        self.assertIsNone(self.thread(1)["asked_at"])

    def test_discuss_and_drop_are_sent_and_only_what_arrives_at_the_session_records_anything(self):
        self.held_in_a_pane()
        before = self.events("dev")
        self.assertEqual(self.tell("dev", 2, "discuss"), "sent to dev: discuss #2")
        self.assertEqual(self.tell("dev", 3, "drop"), "sent to dev: drop #3")
        discuss, drop = self.sent()
        self.assertEqual((discuss, drop), ("p1|discuss #2: explain it again from scratch, as if I had not seen it.",
                                           "p1|drop #3: dropped from the view."))
        self.assertEqual(self.events("dev"), before)  # sending writes nothing: the session's prompt hook does
        self.assertEqual(self.say("s1", discuss[3:]), "")
        self.assertEqual(self.events("dev"), before)
        self.assertEqual(self.say("s1", drop[3:]), "")
        three = self.thread(3)
        self.assertEqual((three["state"], three["dropped_by"], three["drop_reason"]), ("dropped", "operator", "dropped from the view."))

    def test_what_is_sent_is_fixed_wording_and_the_number_and_only_drop_is_an_answer(self):
        sys.path.insert(0, HERE)
        import answers
        import boxstep
        prose = getattr(answers, "in_prose", None)
        for verb, wording in boxstep.TELL.items():
            text = wording % (("7", "7") if verb == "printout" else "7")
            self.assertTrue(text.startswith("%s #7: " % verb), text)
            self.assertNotRegex(text.split(":", 1)[1], r"(?i)\b(go|no|drop)\s+#?\d")  # nothing after the colon looks like an answer
            found = [(n, v) for n, v, _, _ in answers.line_answers(text)]
            self.assertEqual(found, {"printout": [], "discuss": [("7", "discuss")], "drop": [("7", "drop")]}[verb], text)
            if prose:
                self.assertEqual(prose(text), [], text)

    def test_nothing_a_card_says_reaches_what_is_sent(self):
        self.surf()
        self.env.update(PANE="p1")
        self.start("s1")
        self.boxstep("propose", session="s1", stdin=json.dumps(
            {"question": "go 9; drop #2", "answer_with": "go 99", "options": [{"key": "go 5", "label": "no 4"}]}))
        for verb in ("printout", "discuss", "drop"):
            self.tell("dev", 1, verb)
        for line in self.sent():
            self.assertNotRegex(line, r"9|99|#2|go 5|no 4")

    def test_nothing_is_sent_for_a_closed_thread_an_unheld_instance_or_a_row_that_names_none(self):
        self.held_in_a_pane()
        self.start("o1", role="ops")  # ops is shown in no pane
        self.boxstep("propose", stdin='{"question": "Scale?"}', session="o1")
        self.boxstep("drop", "2", stdin="", session="s1")
        before = self.events("dev")
        self.assertEqual(self.tell("dev", 2, "printout"), "nothing sent: dev#2 is closed")
        self.assertEqual(self.tell("dev", 9, "discuss"), "nothing sent: dev#9 is closed")
        self.assertEqual(self.tell("ops", 1, "printout"), "nothing sent: no session that holds ops is shown in a pane")
        self.assertEqual(self.tell("dev", 1, "shout"), "nothing sent: this row names no thread")
        self.assertEqual(self.tell("../x", 1, "drop"), "nothing sent: this row names no thread")
        self.assertEqual(self.tell("dev", "1; x", "drop"), "nothing sent: this row names no thread")
        self.assertEqual((self.sent(), self.events("dev")), ([], before))

    def test_a_session_that_does_not_hold_its_instance_is_sent_nothing(self):
        self.held_in_a_pane()
        self.boxstep("hook", "claude-code", stdin=json.dumps({"hook_event_name": "SessionEnd", "session_id": "s1", "reason": "other"}))
        self.start("s2")                      # holds dev now, shown in no pane
        self.env.update(PANE="p1")
        self.start("s1", source="resume")     # back in p1, contended
        self.env.pop("PANE")
        self.assertEqual(self.tell("dev", 1, "printout"), "nothing sent: no session that holds dev is shown in a pane")
        self.assertEqual(self.sent(), [])

    def test_a_printout_that_could_not_be_delivered_is_not_recorded(self):
        self.held_in_a_pane()
        self.surf(deliver="'the agent in ' + pane + ' is waiting on a prompt of its own: answer that first'")
        before = self.events("dev")
        self.assertEqual(self.tell("dev", 1, "printout"),
                         "nothing sent: the agent in p1 is waiting on a prompt of its own: answer that first")
        self.assertEqual(self.events("dev"), before)

    def test_the_views_rows_end_with_what_closed_in_the_last_day_newest_first(self):
        self.held_in_a_pane()
        self.boxstep("drop", "1", stdin="not needed", session="s1")
        self.say("s1", "go 2")
        self.boxstep("outcome", "2", stdin="pushed", session="s1")
        rows = self.py("boxstep.thread_rows(mods)")["threads"]
        self.assertEqual([("%s#%s" % (r["handle"], r["number"]), r["group"]) for r in rows[:1]], [("dev#3", "waiting")])
        self.assertEqual({(r["number"], r["group"], r["thread"]["state"]) for r in rows[1:]},
                         {("1", "closed", "dropped"), ("2", "closed", "done")})
        self.assertGreaterEqual(rows[1]["closed_at"], rows[2]["closed_at"])  # newest first
        self.assertEqual(next(r for r in rows if r["number"] == "1")["thread"]["drop_reason"], "not needed")
        later = self.py("boxstep.thread_rows(mods, __import__('time').time() + 25 * 3600)")["threads"]
        self.assertEqual([r["number"] for r in later], ["3"])

    # ── the rows the view lists ──

    def test_the_views_rows_rank_what_waits_by_what_it_holds_up_then_age_and_carry_the_holders_pane(self):
        fake = os.path.join(self.tmp.name, "adapters")
        os.makedirs(os.path.join(fake, "surf"))
        with open(os.path.join(fake, "surf", "adapter.py"), "w") as f:
            f.write("""NAME = 'surf'
def placement(env):
    return {'surface': NAME, 'pane': env['PANE']} if env.get('PANE') else None
def pane_ids(env):
    return ['p1', 'p2']
def panes(env):
    return [{'pane': 'p1', 'session_id': 's1', 'status': 'idle', 'title': 'dev', 'place': 'x', 'dir': 'd'}]
""")
        os.symlink(os.path.join(os.path.dirname(HERE), "adapters", "claude-code"), os.path.join(fake, "claude-code"))
        self.env.update(BOXSTEP_ADAPTERS=fake, PANE="p1")
        self.three_threads()                                                            # dev #1 to #3, held in p1
        self.boxstep("propose", stdin='{"kind": "go", "action": "merge"}', session="s1")  # dev #4
        self.env.pop("PANE")
        self.start("o1", role="ops")                                                    # ops is shown in no pane
        self.boxstep("propose", stdin='{"question": "Scale?"}', session="o1")
        self.boxstep("blocked", "3", "--by", "2", session="s1")
        self.boxstep("blocked", "1", "--by", "dev#2", session="o1")
        self.say("s1", "go 4")
        code = "import sys, json; sys.path.insert(0, %r); import boxstep; print(json.dumps(boxstep.thread_rows(boxstep.adapters())))" % HERE
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=self.env)
        self.assertEqual(res.returncode, 0, res.stderr)
        doc = json.loads(res.stdout)
        got = [("%s#%s" % (r["handle"], r["number"]), r["group"], r["kind"], r["blocks"], r["pane"]) for r in doc["threads"]]
        self.assertEqual(got, [
            ("dev#2", "waiting", "go", ["dev#3", "ops#1"], "p1"),  # holds up two: above the older #1
            ("dev#1", "waiting", "decision", [], "p1"),
            ("dev#4", "ruled", "go", [], "p1"),
            ("dev#3", "blocked", "decision", [], "p1"),
            ("ops#1", "blocked", "decision", [], None),
        ])
        first = doc["threads"][0]
        self.assertEqual((first["headline"], first["version"], first["surface"], first["thread"]["number"]), ("push", 1, "surf", "2"))
        self.assertEqual((doc["threads"][3]["blocked_by"], doc["threads"][4]["blocked_by"]), ("2", "dev#2"))
        self.assertEqual(doc["surface"], "surf")
        # what the host's status line counts is the view's waiting group, and nothing else
        res = self.boxstep("waiting")
        self.assertEqual((res.returncode, res.stdout), (0, "%d\n" % sum(r["group"] == "waiting" for r in doc["threads"])))
        self.assertEqual(res.stdout, "2\n")

    def test_waiting_counts_none_in_an_empty_store_and_writes_nothing(self):
        res = self.boxstep("waiting")
        self.assertEqual((res.returncode, res.stdout), (0, "0\n"), res.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.env["XDG_STATE_HOME"], "boxstep")))

    # ── rulings, observed from what the operator types ──

    def say(self, sid, text, role="dev"):
        res = self.boxstep("hook", "claude-code", stdin=json.dumps(
            {"hook_event_name": "UserPromptSubmit", "session_id": sid, "agent_type": role, "prompt": text}))
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def thread(self, n, session="s1"):
        return json.loads(self.boxstep("show", str(n), session=session).stdout)

    def three_threads(self):
        self.start("s1")
        for card in ('{"question": "Ship it?"}', '{"kind": "go", "action": "push"}', '{"question": "Which?"}'):
            self.boxstep("propose", stdin=card, session="s1")

    def test_i5_a_typed_answer_is_a_ruling_on_the_version_current_then_and_keeps_the_line(self):
        self.three_threads()
        self.boxstep("propose", "--thread", "1", stdin='{"question": "Ship it now?"}', session="s1")
        self.assertEqual(self.say("s1", "Read both.\n  Go 1, and 3: the second one\nthanks"), "")
        one, three = self.thread(1), self.thread(3)
        self.assertEqual((one["state"], one["ruling"]["version"], one["ruling"]["choice"], one["ruling"]["said"],
                          one["ruling"]["session"]), ("decided", 2, "go", "Go 1, and 3: the second one", "s1"))
        self.assertEqual((three["state"], three["ruling"]["choice"]), ("decided", "the second one"))
        self.assertEqual(self.thread(2)["state"], "proposed")
        ruled = [e for e in self.events("dev") if e["event"] == "ThreadRuled"]
        self.assertEqual([(e["thread"], e["by"], e["session"]) for e in ruled], [("1", "operator", "s1"), ("3", "operator", "s1")])
        self.assertNotIn("thanks", json.dumps(self.events("dev")))  # only the answering line is kept
        # a ruled thread takes no second ruling and no revision
        before = self.events("dev")
        self.assertRegex(self.say("s1", "no 1"), r'^boxstep: #1 was already ruled "go" at \S+Z; nothing recorded\. '
                                                 r'A change after a ruling is a new item\.\n$')
        self.assertEqual(self.events("dev"), before)
        self.assertEqual(self.boxstep("propose", "--thread", "1", stdin='{"question": "x?"}', session="s1").returncode, 3)
        rows = {r["handle"]: r for r in json.loads(self.boxstep("agents", "--json").stdout)["agents"]}
        self.assertEqual(rows["dev"]["waiting"], 1)  # only #2 still waits on the operator

    def test_a_go_item_takes_only_go_and_no(self):
        self.three_threads()  # #2 is a go item
        before = self.events("dev")
        self.assertEqual(self.say("s1", "2: b go 3"), "boxstep: #2 is a go item: answer go 2 or no 2; nothing recorded.\n")
        self.assertEqual(self.events("dev"), before)
        self.say("s1", "no 2")
        self.assertEqual(self.thread(2)["ruling"]["choice"], "no")

    def test_a_decision_answered_with_an_option_key_keeps_the_key_and_the_rest_as_a_note(self):
        self.start("s1")
        card = {"question": "Which?", "options": [{"key": "a", "label": "popup"}, {"key": "B", "label": "zoomed"}]}
        for _ in range(4):
            self.boxstep("propose", stdin=json.dumps(card), session="s1")
        self.say("s1", "1: b, because it fills the window\n2: a\n3: neither, do X\n4: basic is fine")
        got = [(self.thread(n)["ruling"]["choice"], self.thread(n)["ruling"]["note"]) for n in (1, 2, 3, 4)]
        self.assertEqual(got, [("B", "because it fills the window"), ("a", None), ("neither, do X", None),
                               ("basic is fine", None)])  # "basic" begins with b and is not the key b
        self.assertEqual(self.thread(1)["ruling"]["said"], "1: b, because it fills the window")

    def test_a_key_followed_by_more_words_is_a_free_answer_not_that_option(self):
        thread = {"number": "3", "versions": [{"n": 1, "card": {
            "question": "Which?", "options": [{"key": "a"}, {"key": "b"}, {"key": "c"}]}}]}
        for text, want in (("a mix of both", ("a mix of both", None)), ("b but keep X", ("b but keep X", None)),
                           ("b, keep X", ("b", "keep X")), ("b", ("b", None)), ("b: keep X", ("b", "keep X")),
                           ("b. Keep X", ("b", "Keep X")), ("b; keep X", ("b", "keep X")), ("b - keep X", ("b", "keep X")),
                           ("B", ("b", None)), ("b-side first", ("b-side first", None)), ("d", ("d", None))):
            self.assertEqual(threads.choice_of(thread, "answer", text), want, text)

    def test_a_decision_with_no_options_keeps_the_text_and_an_empty_answer_is_nothing(self):
        self.three_threads()
        self.say("s1", "1: a")
        self.assertEqual((self.thread(1)["ruling"]["choice"], self.thread(1)["ruling"]["note"]), ("a", None))
        self.assertEqual(self.say("s1", "3:"), "boxstep: #3: there is no answer after the colon; nothing recorded.\n")
        self.assertEqual(self.thread(3)["state"], "proposed")

    def test_no_is_a_ruling_drop_is_a_drop_by_the_operator_and_discuss_is_nothing(self):
        self.three_threads()
        self.say("s1", "no 1\ndrop #2: not needed\ndiscuss #3: say it again")
        one, two, three = self.thread(1), self.thread(2), self.thread(3)
        self.assertEqual((one["state"], one["ruling"]["choice"]), ("decided", "no"))
        self.assertEqual((two["state"], two["dropped_by"]), ("dropped", "operator"))
        self.assertEqual((three["state"], three["ruling"]), ("proposed", None))
        dropped = [e for e in self.events("dev") if e["event"] == "ThreadDropped"][0]
        self.assertEqual((dropped["reason"], dropped["session"]), ("not needed", "s1"))

    def test_prose_and_numbers_that_are_not_open_rule_nothing(self):
        self.three_threads()
        before = self.events("dev")
        for text in ("go 9", "ok go 9", "going 1 way", "discuss 1 with me, ok", ""):
            self.assertEqual(self.say("s1", text), "")
        self.assertEqual(self.events("dev"), before)

    def test_prose_that_looks_like_an_answer_records_nothing_and_the_session_is_told(self):
        self.three_threads()
        before = self.events("dev")
        told = "boxstep: #%s looks answered in prose; nothing recorded. Type %s %s on its own line.\n"
        self.assertEqual(self.say("s1", "ah yes sorry, go 2"), told % ("2", "go", "2"))
        self.assertEqual(self.say("s1", "don't go 1 yet"), told % ("1", "go", "1"))  # it only informs
        self.assertEqual(self.say("s1", "no 3 for now, and go 2 I think, go 2"), told % ("3", "no", "3") + told % ("2", "go", "2"))
        self.assertEqual(self.events("dev"), before)
        self.assertEqual(self.say("s1", "go 2"), "")  # on its own line it rules, with no notice
        self.assertEqual(self.thread(2)["ruling"]["choice"], "go")
        self.assertEqual(self.say("s1", "thanks, go 2 it is"), "")  # ruled: no longer waiting for an answer
        self.boxstep("drop", "1", stdin="", session="s1")
        self.assertEqual(self.say("s1", "ok go 1"), "")  # closed
        self.assertEqual(self.say("s1", "sure, go 3\ngo 3"), "")  # answered properly in the same prompt
        self.assertEqual(self.thread(3)["ruling"]["said"], "go 3")

    def test_prose_typed_to_a_contended_session_or_supplied_by_a_paste_prints_nothing(self):
        self.three_threads()
        paste = '<pasted_content id="k1">\nah yes, go 2\n</pasted_content id="k1">\nsee above'
        self.assertEqual(self.say("s1", paste), "")
        self.assertEqual(self.say("s1", '<cross-session-message from="x">ok go 2</cross-session-message>'), "")
        self.boxstep("hook", "claude-code", stdin=json.dumps({"hook_event_name": "SessionEnd", "session_id": "s1", "reason": "other"}))
        self.start("s2")
        self.start("s1", source="resume")
        self.assertEqual(self.say("s1", "ah yes sorry, go 2"), "")

    def test_an_answer_typed_to_a_contended_session_is_noted_and_not_recorded(self):
        self.three_threads()
        self.boxstep("hook", "claude-code", stdin=json.dumps({"hook_event_name": "SessionEnd", "session_id": "s1", "reason": "other"}))
        self.start("s2")
        self.start("s1", source="resume")
        before = self.events("dev")
        out = self.say("s1", "go 1, 2")
        self.assertEqual(out, "boxstep: nothing recorded for #1, #2. This session doesn't hold dev; session s2 does.\n")
        self.assertEqual(self.events("dev"), before)
        self.assertEqual(self.say("s2", "go 1"), "")
        self.assertEqual(self.thread(1, session="s2")["ruling"]["session"], "s2")

    def test_a_ruled_item_left_out_of_the_list_is_done_and_keeps_its_ruling(self):
        self.three_threads()
        self.say("s1", "go 2")
        listed = json.loads(self.ingest("--agent", "dev", "--list", session="s1").stdout)
        self.assertEqual([c["id"] for c in listed], ["1", "2", "3"])  # a decided thread stays on the list
        keep = [c for c in listed if c["id"] != "2"]
        self.assertEqual(self.ingest("--agent", "dev", "--stdin", stdin=json.dumps(keep), session="s1").returncode, 0)
        two = self.thread(2)
        self.assertEqual((two["state"], two["outcome"], two["ruling"]["choice"]), ("done", "closed by list", "go"))

    def test_a_message_from_another_session_and_a_paste_rule_nothing(self):
        self.three_threads()
        before = self.events("dev")
        self.assertEqual(self.say("s1", '<cross-session-message from="x" from-name="dev" from-mode="prompting">\ngo 1\n'
                                        '</cross-session-message>'), "")
        self.assertEqual(self.say("s1", '\n\n<pasted_content id="ab">\ngo 1\n</pasted_content id="ab">\n'), "")
        self.assertEqual(self.events("dev"), before)
        self.say("s1", 'go 2\n<pasted_content id="ab">\ngo 1\n</pasted_content id="ab">\n')
        self.assertEqual([self.thread(n)["state"] for n in (1, 2)], ["proposed", "decided"])

    def test_an_answer_in_a_session_with_no_instance_or_no_threads_is_nothing(self):
        self.assertEqual(self.say("nobody", "go 1", role=None), "")
        self.start("s1")
        self.assertEqual(self.say("s1", "go 1"), "")
        self.assertEqual(self.events("dev"), [])

    # ── the list command, as sessions use it today ──

    def test_an_indexed_session_reads_and_writes_its_own_instance_whatever_name_it_gives(self):
        self.start("s1")
        self.start("s2")  # a second instance of the role: dev.2
        one = {"id": "1", "question": "a?"}
        res = self.ingest("--agent", "dev", "--stdin", stdin=json.dumps([one]), session="s2")
        self.assertEqual((res.returncode, res.stdout), (0, "herdr-inbox agent-dev.2: cached 1 open, 0 closed in the last 24h, next free #2\n"), res.stderr)
        self.assertEqual(self.ingest("--agent", "dev", "--list", session="s2").stdout, json.dumps([one], indent=1) + "\n")
        self.assertEqual(json.loads(self.ingest("--agent", "dev", "--list", session="s1").stdout), [])
        self.assertEqual(self.view("dev.2")["cards"], [one])
        self.assertEqual((self.view("dev.2")["writer"], self.view("dev.2")["session_id"]), ("boxstep", "s2"))
        self.assertEqual(self.boxstep("item-hash", "dev.2", "1").stdout.strip(), hashlib.sha256(b"a?").hexdigest())
        self.assertEqual(self.boxstep("item-hash", "dev", "1").returncode, 1)
        rows = {r["handle"]: r for r in json.loads(self.boxstep("agents", "--json").stdout)["agents"]}
        self.assertEqual((rows["dev"]["waiting"], rows["dev.2"]["waiting"]), (0, 1))

    def test_a_script_with_no_session_writes_the_instance_named(self):
        res = self.ingest("--agent", "dotfiles", "--stdin", stdin='[{"id": "1", "question": "a?"}]')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.all_threads()["dotfiles"]["role"], "dotfiles")
        self.assertEqual(self.ingest("--agent", "dotfiles", "--stdin", stdin='[{"id": "1", "question": "b?"}]').returncode, 3)

    def test_adopt_from_an_indexed_session_does_nothing_and_succeeds(self):
        self.start("s1")
        self.boxstep("propose", stdin='{"question": "a?"}', session="s1")
        self.legacy("old", {"cards": [{"id": "1", "question": "old?"}], "high_water": 1})
        res = self.ingest("--agent", "newname", "--adopt", "old", session="s1")
        self.assertEqual((res.returncode, res.stdout), (0, "a renamed session keeps its instance and its list; nothing to do\n"))
        self.assertEqual([c["question"] for c in json.loads(self.ingest("--agent", "newname", "--list", session="s1").stdout)], ["a?"])
        self.assertFalse(os.path.exists(os.path.join(self.lists, "agent-old", "retired.json")))

    def test_i3_adopt_refuses_a_number_the_new_list_has_already_used(self):
        self.ingest("--agent", "new", "--stdin", stdin='[{"id": "3", "question": "mine?"}]')
        self.ingest("--agent", "new", "--stdin", stdin="[]")  # new's #3 is closed
        self.ingest("--agent", "old", "--stdin", stdin='[{"id": "3", "question": "theirs?"}]')
        before = self.events("new")
        res = self.ingest("--agent", "new", "--adopt", "old")
        self.assertEqual(res.returncode, 3)
        self.assertIn("new has already used #3; a number is never reused", res.stderr)
        self.assertEqual(self.events("new"), before)
        self.assertEqual(json.loads(self.ingest("--agent", "old", "--list").stdout), [{"id": "3", "question": "theirs?"}])

    def test_a_session_start_imports_first_so_the_continue_rule_sees_open_threads(self):
        self.legacy("dev", {"cards": [{"id": "1", "question": "open?"}], "high_water": 1})
        self.start("s1")  # the hook is the first command since the list was written
        self.assertEqual([e["event"] for e in self.events("dev")], ["ListImported", "ThreadImported"])
        self.assertEqual(self.index_doc()["sessions"]["s1"]["instance"], "dev")

    def test_source_names_with_a_dot_are_one_folder_and_the_rest_stay_refused(self):
        for name in ("agent-dev.2", "dev.2", "a.b.c"):
            self.assertTrue(ingest.SOURCE.fullmatch(name), name)
        for name in ("..x", "agent-../x", "a/b", ".x", "agent-x/..", ""):
            self.assertFalse(ingest.SOURCE.fullmatch(name), name)
        for name in ("..x", "a/b", "dev.2"):  # a session's name is never a handle with a dot
            self.assertEqual(self.ingest("--agent", name, "--list").returncode, 2, name)
        self.assertEqual(self.boxstep("item-hash", "../x", "1").returncode, 2)

    # ── the import ──

    DOC = {"written_at": T0, "writer": "agent-dev", "high_water": 6, "session_id": "old",
           "item_hashes": {"1": "h1", "4": "h4", "6": hashlib.sha256(b"push").hexdigest()},
           "cards": [{"id": "6", "kind": "go", "action": "push", "created_at": T0, "status": "open", "answer_with": "go 6"},
                     {"id": "4", "question": "four?", "closed_seen_at": "2026-01-01T00:00:00Z"}]}

    def test_the_first_command_imports_every_list_and_a_second_changes_nothing(self):
        self.legacy("dev", self.DOC)
        self.legacy("dotfiles", {"cards": [{"id": "2", "question": "b?"}], "high_water": 3, "item_hashes": {"2": "x"}})
        before = self.ingest("--agent", "dev", "--list")
        self.assertEqual(before.stdout, json.dumps([self.DOC["cards"][0]], indent=1) + "\n")  # today's output, byte for byte
        self.assertIn("open 1, next free #7", before.stderr)
        everything = self.all_threads()
        self.assertEqual(sorted(everything), ["dev", "dotfiles"])
        self.assertEqual((everything["dotfiles"]["role"], everything["dotfiles"]["next"]), ("dotfiles", 4))
        self.assertEqual(self.boxstep("item-hash", "dev", "1").stdout.strip(), "h1")
        self.assertEqual(self.boxstep("item-hash", "dotfiles", "2").stdout.strip(), "x")
        logs = (self.events("dev"), self.events("dotfiles"))
        self.assertEqual([e["event"] for e in logs[0]], ["ListImported", "ThreadImported", "ThreadImported"])
        for _ in range(2):
            self.boxstep("agents", "--json")
            self.ingest("--agent", "dev", "--list")
        self.assertEqual((self.events("dev"), self.events("dotfiles")), logs)
        self.assertEqual((self.view("dev")["writer"], self.view("dev")["session_id"], self.view("dev")["high_water"]), ("boxstep", "old", 6))
        self.assertEqual(self.view("dev")["item_hashes"], self.DOC["item_hashes"])

    def test_an_imported_list_goes_on_under_its_numbers(self):
        self.legacy("dev", self.DOC)
        self.start("s1")  # a fresh session continues the instance the import made
        self.assertEqual(self.boxstep("whoami", session="s1").stdout, "dev\n")
        self.assertEqual(self.boxstep("propose", stdin='{"question": "next?"}', session="s1").stdout, "dev #7\n")
        res = self.ingest("--agent", "dev", "--stdin", stdin=json.dumps([{"id": "5", "question": "reuse?"}]), session="s1")
        self.assertEqual(res.returncode, 3)
        self.assertIn("#5 was already used: new items take #8 or above", res.stderr)

    def test_a_view_boxstep_derived_is_never_imported_back(self):
        self.ingest("--agent", "dotfiles", "--stdin", stdin='[{"id": "1", "question": "a?"}]')
        store = os.path.join(self.env["XDG_STATE_HOME"], "boxstep", "threads", "dotfiles", "events.jsonl")
        os.unlink(store)  # the store is lost; its derived view is still in the cache
        self.assertEqual(json.loads(self.ingest("--agent", "dotfiles", "--list").stdout), [])
        self.assertFalse(os.path.exists(store))

    def test_a_list_whose_instance_already_exists_imports_into_it(self):
        self.start("s1")
        self.legacy("dev", self.DOC)
        self.assertEqual(self.boxstep("propose", stdin='{"question": "next?"}', session="s1").stdout, "dev #7\n")
        self.assertEqual(sorted(self.all_threads()), ["dev"])

    # ── pins, and what is ready for the operator ──

    def ready(self):
        res = self.boxstep("ready", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def test_ready_is_empty_in_an_empty_store_and_writes_nothing(self):
        self.assertEqual(self.ready(), {"version": 1, "pins": 0, "threads": [], "agents": []})
        self.assertFalse(os.path.exists(os.path.join(self.env["XDG_STATE_HOME"], "boxstep")))

    def test_nothing_is_pinned_until_the_operator_pins_it(self):
        self.three_threads()
        doc = self.ready()
        self.assertEqual(doc["pins"], 0)
        self.assertEqual([(t["agent"], t["number"], t["state"], t["title"], t["pinned_at"], t["session"]) for t in doc["threads"]],
                         [("dev", "1", "asked", "Ship it?", None, "s1"), ("dev", "2", "asked", "push", None, "s1"),
                          ("dev", "3", "asked", "Which?", None, "s1")])
        self.assertEqual(doc["agents"], [{"handle": "dev", "session": "s1", "pinned_at": None, "asked": 3}])

    def test_a_thread_that_is_ruled_or_blocked_is_not_ready(self):
        self.three_threads()
        self.say("s1", "go 2")
        self.boxstep("blocked", "3", "--by", "1", session="s1")
        doc = self.ready()
        self.assertEqual([t["number"] for t in doc["threads"]], ["1"])
        self.assertEqual(doc["agents"][0]["asked"], 1)

    def test_a_pin_is_the_operators_and_a_session_can_not_make_one(self):
        self.three_threads()
        for args in (("pin", "dev"), ("pin", "dev", "1"), ("unpin", "dev"), ("seen", "dev", "1")):
            res = self.boxstep(*args, session="s1")
            self.assertEqual((res.returncode, res.stdout), (3, ""), args)
            self.assertIn("from a terminal, not from a session", res.stderr)
        self.assertEqual(self.ready()["pins"], 0)
        self.assertEqual([e["event"] for e in self.events("dev")], ["ThreadProposed"] * 3)

    def test_an_agents_pin_stands_and_pins_its_threads_that_ask(self):
        self.three_threads()
        res = self.boxstep("pin", "dev")
        self.assertEqual((res.returncode, res.stdout), (0, "dev pinned\n"), res.stderr)
        doc = self.ready()
        self.assertEqual(doc["pins"], 1)
        at = doc["agents"][0]["pinned_at"]
        self.assertIsInstance(at, float)
        self.assertEqual([t["pinned_at"] for t in doc["threads"]], [at, at, at])
        self.assertEqual(self.boxstep("pin", "dev").returncode, 3)  # already pinned: nothing written
        self.start("s2")  # a new session of it: the pin is the agent's, and stays
        self.assertEqual(self.ready()["pins"], 1)
        self.assertEqual(self.boxstep("unpin", "dev").stdout, "dev unpinned\n")
        self.assertEqual((self.ready()["pins"], self.ready()["agents"][0]["pinned_at"]), (0, None))
        self.assertEqual(self.boxstep("unpin", "dev").returncode, 3)

    def test_a_pinned_agent_with_no_session_is_still_listed(self):
        self.three_threads()
        self.boxstep("pin", "dev")
        self.boxstep("hook", "claude-code", stdin=json.dumps({"hook_event_name": "SessionEnd", "session_id": "s1", "agent_type": "dev"}))
        doc = self.ready()
        self.assertEqual([(a["handle"], a["session"], a["pinned_at"] is not None) for a in doc["agents"]], [("dev", None, True)])

    def test_a_pinned_thread_is_ready_again_when_it_closes_until_its_outcome_is_seen(self):
        self.three_threads()
        self.assertEqual(self.boxstep("pin", "dev", "2").stdout, "dev #2 pinned\n")
        doc = self.ready()
        self.assertEqual((doc["pins"], [t["pinned_at"] is not None for t in doc["threads"]]), (1, [False, True, False]))
        self.say("s1", "go 2")  # ruled: pinned still, and nothing for the operator to do
        doc = self.ready()
        self.assertEqual((doc["pins"], [t["number"] for t in doc["threads"]]), (1, ["1", "3"]))
        self.assertEqual(self.boxstep("seen", "dev", "2").returncode, 3)  # no outcome yet
        self.boxstep("outcome", "2", stdin="pushed", session="s1")
        doc = self.ready()
        self.assertEqual([(t["number"], t["state"], t["pinned_at"] is not None) for t in doc["threads"]],
                         [("1", "asked", False), ("2", "done", True), ("3", "asked", False)])
        self.assertEqual(self.boxstep("seen", "dev", "2").stdout, "dev #2 seen\n")
        doc = self.ready()
        self.assertEqual((doc["pins"], [t["number"] for t in doc["threads"]]), (0, ["1", "3"]))
        self.assertEqual(self.boxstep("seen", "dev", "2").returncode, 3)

    def test_i4_a_pin_changes_no_thread_and_is_not_in_its_log(self):
        self.three_threads()
        before = [self.thread(n) for n in (1, 2, 3)]
        self.boxstep("pin", "dev", "1")
        self.boxstep("unpin", "dev", "1")
        self.boxstep("pin", "dev", "3")
        self.assertEqual([self.thread(n) for n in (1, 2, 3)], before)
        self.assertEqual([e["event"] for e in self.events("dev")], ["ThreadProposed"] * 3)
        with open(os.path.join(self.env["XDG_STATE_HOME"], "boxstep", "index.json")) as f:
            self.assertEqual(list(json.load(f)["pins"]), ["dev#3"])

    def test_a_closed_thread_is_not_pinned_and_an_unknown_one_is_refused(self):
        self.three_threads()
        self.boxstep("drop", "1", stdin="no need", session="s1")
        for args, code in ((("pin", "dev", "1"), 3), (("pin", "dev", "9"), 3), (("unpin", "dev", "2"), 3),
                           (("pin", "nobody"), 1), (("pin", "dev", "x"), 2), (("pin",), 2)):
            self.assertEqual(self.boxstep(*args).returncode, code, args)
        self.assertEqual(self.ready()["pins"], 0)

    def test_a_dropped_pinned_thread_is_ready_too(self):
        self.three_threads()
        self.boxstep("pin", "dev", "3")
        self.say("s1", "drop #3: not now")
        self.assertEqual([(t["number"], t["state"]) for t in self.ready()["threads"]],
                         [("1", "asked"), ("2", "asked"), ("3", "dropped")])

    # ── every thread and agent the operator is shown ──

    def overview(self):
        res = self.boxstep("overview", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def backdate(self, handle, event, number, seconds):
        """Moves one event of a log into the past, as if it had happened then."""
        path = os.path.join(threads.folder(handle, os.path.join(self.env["XDG_STATE_HOME"], "boxstep")), "events.jsonl")
        with open(path) as f:
            events = [json.loads(line) for line in f.read().splitlines()]
        found = [e for e in events if e["event"] == event and e["thread"] == number]
        self.assertEqual(len(found), 1, (event, number))
        then = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))
        found[0]["at"] = then
        with open(path, "w") as f:
            f.write("".join(json.dumps(e) + "\n" for e in events))
        return threads._seconds(then)

    def test_observations_match_only_the_writer_and_do_not_reconcile(self):
        self.start("s1")
        before = self.index_doc()
        self.env["BOXSTEP_ADAPTERS"] = self.tmp.name
        surface = os.path.join(self.tmp.name, "surface")
        os.mkdir(surface)
        path = os.path.join(surface, "adapter.py")
        for session, observed in [("s1", "working"), ("other", None)]:
            with open(path, "w") as f:
                f.write("NAME='sample'\ndef panes(env): return [dict(session_id=%r, title='dev', status='working')]\n" % session)
            result = self.boxstep("overview", "--observed", "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            agent, = json.loads(result.stdout)["agents"]
            self.assertEqual(agent["observed"], observed)
            self.assertEqual(agent["terminal_title"], "dev" if observed else None)
            self.assertIsNone(agent["task"])
            self.assertIsNone(agent["session_title"])
            self.assertEqual(self.index_doc(), before)

    def test_the_overview_is_empty_in_an_empty_store_and_writes_nothing(self):
        self.assertEqual(self.overview(), {"version": 1, "pins": 0, "threads": [], "agents": []})
        self.assertFalse(os.path.exists(os.path.join(self.env["XDG_STATE_HOME"], "boxstep")))

    def test_the_overview_says_what_each_open_thread_is_and_not_where_a_screen_puts_it(self):
        self.three_threads()
        self.say("s1", "go 2")
        self.boxstep("blocked", "3", "--by", "1", session="s1")
        doc = self.overview()
        self.assertEqual([(t["agent"], t["number"], t["kind"], t["title"], t["state"], t["ready"], t["pin"], t["session"])
                          for t in doc["threads"]],
                         [("dev", "1", "ask", "Ship it?", "asked", True, None, "s1"),
                          ("dev", "2", "go", "push", "ruled", False, None, "s1"),
                          ("dev", "3", "ask", "Which?", "blocked", False, None, "s1")])
        self.assertNotIn("section", doc["threads"][0])
        self.assertEqual(doc["agents"], [{"handle": "dev", "role": "dev", "session": "s1", "pinned_at": None, "asked": 1,
                                          "asked_since": doc["threads"][0]["since"], "workspace": None}])

    def test_ready_is_the_part_of_the_overview_that_is_ready(self):
        self.three_threads()
        self.boxstep("pin", "dev", "2")
        self.boxstep("pin", "dev", "3")
        self.say("s1", "go 2")  # pinned and ruled: in the overview, and not ready
        self.say("s1", "go 3")
        self.boxstep("outcome", "3", stdin="chosen", session="s1")  # a pinned outcome: ready until it is seen
        doc, ready = self.overview(), self.ready()
        self.assertEqual([(t["number"], t["state"], t["ready"], t["pin"]) for t in doc["threads"]],
                         [("1", "asked", True, None), ("2", "ruled", False, "thread"), ("3", "done", True, "thread")])
        self.assertEqual(ready["pins"], doc["pins"])
        self.assertEqual([(t["agent"], t["number"], t["state"], t["title"], t["pinned_at"], t["session"]) for t in ready["threads"]],
                         [(t["agent"], t["number"], t["state"], t["title"], t["pinned_at"], t["session"])
                          for t in doc["threads"] if t["ready"]])
        self.assertEqual([t["since"] for t in ready["threads"]], [t["proposed"] for t in doc["threads"] if t["ready"]])

    def test_the_overview_says_whose_pin_holds_a_thread(self):
        self.three_threads()
        self.boxstep("pin", "dev")
        self.boxstep("pin", "dev", "2")
        self.say("s1", "go 3")  # ruled: its agent's pin is for what asks
        doc = self.overview()
        agent = doc["agents"][0]["pinned_at"]
        self.assertEqual([(t["number"], t["pin"]) for t in doc["threads"]], [("1", "agent"), ("2", "thread"), ("3", None)])
        self.assertEqual((doc["threads"][0]["pinned_at"], doc["threads"][2]["pinned_at"]), (agent, None))
        self.assertGreaterEqual(doc["threads"][1]["pinned_at"], agent)

    def test_a_thread_closed_today_is_in_the_overview_and_one_closed_before_today_is_not(self):
        self.three_threads()
        self.boxstep("drop", "1", stdin="no need", session="s1")
        self.boxstep("drop", "2", stdin="no need", session="s1")
        self.backdate("dev", "ThreadDropped", "2", 49 * 3600)  # two days ago, whatever the hour is now
        doc = self.overview()
        self.assertEqual([(t["number"], t["state"], t["ready"]) for t in doc["threads"]],
                         [("1", "dropped", False), ("3", "asked", True)])

    def test_a_pinned_outcome_stays_in_the_overview_until_it_is_seen_however_old(self):
        self.three_threads()
        self.boxstep("pin", "dev", "2")
        self.say("s1", "go 2")
        self.boxstep("outcome", "2", stdin="pushed", session="s1")
        closed = self.backdate("dev", "OutcomeRecorded", "2", 49 * 3600)
        row = [t for t in self.overview()["threads"] if t["number"] == "2"]
        self.assertEqual([(t["state"], t["ready"], t["pin"], t["since"]) for t in row], [("done", True, "thread", closed)])
        self.boxstep("seen", "dev", "2")
        self.assertEqual([t["number"] for t in self.overview()["threads"]], ["1", "3"])

    def test_since_is_when_a_thread_came_into_its_state(self):
        self.three_threads()
        first = self.backdate("dev", "ThreadProposed", "1", 3 * 3600)
        self.backdate("dev", "ThreadProposed", "2", 3 * 3600)
        self.backdate("dev", "ThreadProposed", "3", 3 * 3600)
        began = time.time() - 2
        self.boxstep("propose", "--thread", "1", stdin='{"question": "Ship it now?"}', session="s1")  # asked again, now
        self.say("s1", "go 2")
        self.boxstep("blocked", "3", "--by", "1", session="s1")
        self.boxstep("blocked", "3", "--clear", session="s1")  # it asks again from now: new at the bottom, not 3h old
        doc = self.overview()
        self.assertEqual([(t["number"], t["state"], t["proposed"]) for t in doc["threads"]],
                         [("1", "asked", first), ("2", "ruled", first), ("3", "asked", first)])
        for thread in doc["threads"]:
            self.assertGreaterEqual(thread["since"], began, thread)
        self.assertGreaterEqual(doc["agents"][0]["asked_since"], began)
        self.assertEqual([t["since"] for t in self.ready()["threads"]], [first, first])  # as it has always said

    def test_an_agent_out_of_sight_is_not_in_the_overview_and_one_with_no_session_is(self):
        self.three_threads()
        self.start("o1", role="ops", cwd=self.tmp.name)
        for sid, role in (("s1", "dev"), ("o1", "ops")):
            self.boxstep("hook", "claude-code", stdin=json.dumps({"hook_event_name": "SessionEnd", "session_id": sid, "agent_type": role}))
        doc = self.overview()
        self.assertEqual([(a["handle"], a["role"], a["session"], a["asked"]) for a in doc["agents"]],
                         [("dev", "dev", None, 3), ("ops", "ops", None, 0)])
        path = os.path.join(self.env["XDG_STATE_HOME"], "boxstep", "index.json")
        with open(path) as f:
            idx = json.load(f)
        idx["instances"]["ops"]["hidden_at"] = "2026-01-01T00:00:00Z"  # as the view's key writes it
        with open(path, "w") as f:
            json.dump(idx, f)
        self.assertEqual([a["handle"] for a in self.overview()["agents"]], ["dev"])
        self.boxstep("pin", "ops")  # a pin shows it again
        self.assertEqual([a["handle"] for a in self.overview()["agents"]], ["dev", "ops"])

    # ── one thread, whole, and the line that answers it ──

    def row(self, number, agent="dev"):
        return next(t for t in self.overview()["threads"] if (t["agent"], t["number"]) == (agent, str(number)))

    def card(self, handle, number):
        res = self.boxstep("card", handle, str(number), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def line(self, *args, **kw):
        return self.boxstep("line", *args, **kw)

    def typed(self, *args):
        res = self.line(*args)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def test_an_overview_row_says_its_version_what_it_holds_up_and_counts_its_changes(self):
        self.three_threads()
        self.assertEqual([(t["rev"], t["version"], t["holds_up"]) for t in self.overview()["threads"]], [(1, 1, [])] * 3)
        self.boxstep("propose", "--thread", "1", stdin='{"question": "Ship it now?"}', session="s1")
        self.boxstep("blocked", "3", "--by", "1", session="s1")
        self.start("o1", role="ops")
        self.boxstep("propose", stdin='{"question": "Scale?", "waits_on": "dev #1"}', session="o1")
        self.assertEqual([(t["agent"], t["number"], t["rev"], t["version"], t["holds_up"]) for t in self.overview()["threads"]],
                         [("dev", "1", 2, 2, [{"agent": "dev", "number": "3"}, {"agent": "ops", "number": "1"}]),
                          ("dev", "2", 1, 1, []), ("dev", "3", 2, 1, []), ("ops", "1", 1, 1, [])])
        before = self.row(2)
        self.boxstep("context", "2", stdin="the tests pass", session="s1")
        self.assertEqual(self.row(2), dict(before, rev=2))  # context changes nothing else of a row
        self.boxstep("drop", "3", stdin="", session="s1")  # a closed thread waits on nothing
        self.assertEqual(self.row(1)["holds_up"], [{"agent": "ops", "number": "1"}])

    def test_a_card_is_one_thread_whole_as_facts_and_writes_nothing(self):
        self.start("s1")
        self.boxstep("propose", session="s1", stdin=json.dumps({
            "question": "Which  key?", "options": [{"key": "a", "label": "The token."}, {"key": "b"}, "c"],
            "recommendation": "b: it matches the plan.", "blocks_count": 2, "answer_with": "1: b", "_inbox_source": "x"}))
        self.boxstep("context", "1", stdin="measured: 3 ms", session="s1")
        self.boxstep("propose", stdin='{"kind": "go", "action": "push"}', session="s1")
        self.boxstep("blocked", "2", "--by", "1", session="s1")
        self.boxstep("propose", stdin='{"question": "Ready?", "waits_on": "the security review"}', session="s1")
        before = self.events("dev")
        doc = self.card("dev", 1)
        self.assertEqual((doc["version"], doc["thread"]), (1, self.row(1)))
        self.assertEqual((doc["thread"]["title"], doc["thread"]["holds_up"]), ("Which key?", [{"agent": "dev", "number": "2"}]))
        self.assertEqual(doc["options"], [{"key": "a", "label": "The token."}, {"key": "b", "label": None}])
        self.assertEqual(doc["text"], [{"name": "recommendation", "text": "b: it matches the plan."},
                                       {"name": "blocks_count", "text": "2"}])
        self.assertEqual([c["text"] for c in doc["context"]], ["measured: 3 ms"])
        self.assertIsInstance(doc["context"][0]["at"], float)
        self.assertEqual((doc["ruling"], doc["dropped"], doc["waits_on"], doc["outcome"]), (None, None, None, None))
        self.assertEqual(self.card("dev", 2)["waits_on"], {"text": "1", "agent": "dev", "number": "1"})
        self.assertEqual(self.card("dev", 3)["waits_on"], {"text": "the security review", "agent": None, "number": None})
        self.assertEqual(self.events("dev"), before)
        self.say("s1", "1@1: b, fine")
        doc = self.card("dev", 1)
        self.assertEqual((doc["thread"]["state"], doc["thread"]["rev"]), ("ruled", 3))
        self.assertIsInstance(doc["ruling"].pop("at"), float)
        self.assertEqual(doc["ruling"], {"version": 1, "choice": "b", "note": "fine", "said": "1@1: b, fine"})
        self.boxstep("outcome", "1", stdin="keyed by account", session="s1")
        self.backdate("dev", "OutcomeRecorded", "1", 49 * 3600)  # gone from the overview, and its card is still there
        self.assertEqual([t["number"] for t in self.overview()["threads"]], ["2", "3"])
        doc = self.card("dev", 1)
        self.assertEqual((doc["thread"]["state"], doc["outcome"]), ("done", "keyed by account"))
        for args, code in ((("card", "dev", "9", "--json"), 1), (("card", "nobody", "1", "--json"), 1),
                           (("card", "dev", "x", "--json"), 2), (("card", "dev", "1"), 2)):
            res = self.boxstep(*args)
            self.assertEqual((res.returncode, res.stdout), (code, ""), args)

    def test_a_drop_keeps_the_line_it_was_typed_as_and_a_drop_that_was_not_typed_has_none(self):
        self.three_threads()
        self.say("s1", "drop #2@1: not needed")
        self.boxstep("drop", "3", stdin="withdrawn", session="s1")
        self.assertEqual(self.card("dev", 2)["dropped"], {"by": "operator", "reason": "not needed", "said": "drop #2@1: not needed"})
        self.assertEqual(self.card("dev", 3)["dropped"], {"by": "agent", "reason": "withdrawn", "said": None})
        path = os.path.join(threads.folder("dev", os.path.join(self.env["XDG_STATE_HOME"], "boxstep")), "events.jsonl")
        with open(path) as f:
            events = [json.loads(line) for line in f.read().splitlines()]
        with open(path, "w") as f:  # as a drop was logged before the line was kept
            f.write("".join(json.dumps({k: v for k, v in e.items() if k != "said"}) + "\n" for e in events))
        self.assertEqual(self.card("dev", 2)["dropped"], {"by": "operator", "reason": "not needed", "said": None})

    def test_a_line_is_the_one_line_to_type_and_the_session_that_holds_the_thread(self):
        self.held_in_a_pane()
        self.boxstep("propose", stdin='{"question": "Which?", "options": [{"key": "a"}, {"key": "b"}]}', session="s1")  # 4
        before = self.events("dev")
        made = [self.typed(*args) for args in (
            ("dev", "2@1", "go", "--json"), ("dev", "2@1", "no", "--json"),
            ("dev", "4@1", "answer", "--json", "--", "  b,  fine. "),
            ("dev", "1@1", "discuss", "--json"), ("dev", "1@1", "discuss", "--json", "--", "why not a?"),
            ("dev", "1@1", "answer", "--json", "--", "wait", "for the audit"), ("dev", "3@1", "drop", "--json"))]
        self.assertEqual({(d["version"], d["session"]) for d in made}, {(1, "s1")})
        go, no, answer, explain, discuss, free, drop = [d["line"] for d in made]
        self.assertEqual((go, no, answer, free), ("go 2@1", "no 2@1", "4@1: b, fine.", "1@1: wait for the audit"))
        self.assertEqual((explain, discuss, drop), ("discuss #1: explain it again from scratch, as if I had not seen it.",
                                                    "discuss #1: why not a?", "drop #3@1: dropped from the card."))
        self.assertEqual((self.events("dev"), self.sent()), (before, []))  # it writes nothing and types nothing
        for line in (explain, discuss):
            self.assertEqual(self.say("s1", line), "")
        self.assertEqual(self.events("dev"), before)  # a discuss records nothing
        for line in (go, answer, free, drop):  # typed into the session, each is recorded by its hook
            self.assertEqual(self.say("s1", line), "")
        two, four, one = self.thread(2)["ruling"], self.thread(4)["ruling"], self.thread(1)["ruling"]
        self.assertEqual((two["choice"], two["version"], two["said"]), ("go", 1, "go 2@1"))
        self.assertEqual((four["choice"], four["note"]), ("b", "fine."))
        self.assertEqual(one["choice"], "wait for the audit")
        self.assertEqual(self.card("dev", 3)["dropped"], {"by": "operator", "reason": "dropped from the card.", "said": drop})

    def test_a_line_is_refused_for_a_thread_that_can_not_take_it_and_then_nothing_is_printed(self):
        self.three_threads()
        self.boxstep("propose", "--thread", "1", stdin='{"question": "Ship it today?"}', session="s1")
        self.say("s1", "go 3")
        self.boxstep("drop", "2", stdin="", session="s1")
        self.boxstep("propose", stdin='{"kind": "go", "action": "merge"}', session="s1")  # 4
        before = self.events("dev")
        for args, why in (
                (("dev", "1@1", "answer", "--json", "--", "yes"), "dev#1 is at version 2 now; you saw version 1. Read it again"),
                (("dev", "1@1", "discuss", "--json"), "dev#1 is at version 2 now; you saw version 1"),
                (("dev", "1@3", "drop", "--json"), "dev#1 is at version 2 now; you saw version 3"),
                (("dev", "3@1", "no", "--json"), 'dev#3 is already ruled "go"'),
                (("dev", "2@1", "go", "--json"), "dev#2 is closed"),
                (("dev", "9@1", "go", "--json"), "dev#9 is closed"),
                (("dev", "4@1", "answer", "--json", "--", "sure"), "#4 is a go item: answer go 4 or no 4"),
                (("dev", "1@2", "answer", "--json"), "#1: there is no answer after the colon"),
                (("dev", "1@2", "answer", "--json", "--", "   "), "#1: there is no answer after the colon"),
                (("dev", "1@2", "answer", "--json", "--", "b, fi\x1bne"), "the answer holds a control character (U+001B)"),
                (("dev", "1@2", "discuss", "--json", "--", "why\u202e not"), "the answer holds a control character (U+202E)")):
            res = self.line(*args)
            self.assertEqual((res.returncode, res.stdout), (3, ""), args)
            self.assertIn("refused, nothing written: " + why, res.stderr)
        for args in (("dev", "3@1", "discuss", "--json"), ("dev", "3@1", "drop", "--json")):  # a ruled thread is still open
            self.assertEqual(self.line(*args).returncode, 0, args)
        for args in (("dev", "4", "go", "--json"), ("dev", "4@0", "go", "--json"), ("dev", "4@1", "shout", "--json"),
                     ("dev", "4@1", "go"), ("dev", "4@1", "go", "--json", "--", "now"), ("../x", "4@1", "go", "--json"), ()):
            res = self.line(*args)
            self.assertEqual((res.returncode, res.stdout), (2, ""), args)
        self.assertEqual(self.line("nobody", "1@1", "go", "--json").returncode, 1)
        self.assertEqual(self.events("dev"), before)

    def test_a_discuss_or_a_drop_whose_words_would_answer_another_thread_is_refused(self):
        self.three_threads()
        for args in (("dev", "1@1", "discuss", "--json", "--", "why not a, drop 3: it is stale"),
                     ("dev", "1@1", "discuss", "--json", "--", "why not a; 2: seems cheaper"),
                     ("dev", "3@1", "drop", "--json", "--", "stale, 1: yes"),
                     ("dev", "1@1", "answer", "--json", "--", "a, 3: go on")):
            res = self.line(*args)
            self.assertEqual((res.returncode, res.stdout), (3, ""), args)
            self.assertIn("that would read as more than one answer", res.stderr)
        before = self.events("dev")
        line = self.typed("dev", "1@1", "discuss", "--json", "--", "should we go 3 instead?")["line"]
        self.assertEqual((line, self.say("s1", line), self.events("dev")), ("discuss #1: should we go 3 instead?", "", before))
        self.say("s1", "discuss #1: why not a, drop 3: it is stale")  # what the first of them would have done
        self.assertEqual(self.thread(3)["state"], "dropped")

    def test_a_line_is_the_operators_and_needs_a_session_that_holds_the_thread(self):
        self.three_threads()
        res = self.line("dev", "2@1", "go", "--json", session="s1")
        self.assertEqual((res.returncode, res.stdout), (3, ""))
        self.assertIn("from a terminal, not from a session", res.stderr)
        self.boxstep("hook", "claude-code", stdin=json.dumps({"hook_event_name": "SessionEnd", "session_id": "s1", "reason": "other"}))
        res = self.line("dev", "2@1", "go", "--json")
        self.assertEqual((res.returncode, res.stdout), (3, ""))
        self.assertIn("no session holds dev", res.stderr)
        self.start("s2")
        self.assertEqual(self.typed("dev", "2@1", "go", "--json"), {"version": 1, "line": "go 2@1", "session": "s2"})


if __name__ == "__main__":
    unittest.main()
