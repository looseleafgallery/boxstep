#!/usr/bin/env python3
"""Tests for herdr-inbox. Run: python3 -m unittest herdr-inbox/test_inbox.py"""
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
import inbox  # noqa: E402

NOW = 1_800_000_000
# Keep tests off the real cache. Tests that need answers/ pass their own folder.
_EMPTY_CACHE = tempfile.TemporaryDirectory()
inbox.CACHE_DIR = _EMPTY_CACHE.name


def iso(offset_h):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW + offset_h * 3600))


class Rank(unittest.TestCase):
    def test_page_order(self):
        cards = [
            {"id": "old-plain", "created_at": iso(-50)},
            {"id": "new-plain", "created_at": iso(-1)},
            {"id": "blocks2", "blocks_count": 2, "created_at": iso(-1)},
            {"id": "due-late", "blocks_count": 1, "default_at": iso(30), "created_at": iso(-1)},
            {"id": "due-soon", "blocks_count": 1, "default_at": iso(2), "created_at": iso(-1)},
            {"id": "no-due", "blocks_count": 1, "created_at": iso(-60)},
            {"id": "pinned", "pinned": True, "created_at": iso(-1)},
            {"id": "go-new", "kind": "go", "created_at": iso(-1)},
            {"id": "go-old", "kind": "go", "created_at": iso(-9)},
            {"id": "answered", "status": "answered", "blocks_count": 9},
        ]
        decisions, gos, closed = inbox.split_cards(cards, NOW)
        self.assertEqual([c["id"] for c in decisions],
                         ["pinned", "blocks2", "due-soon", "due-late", "no-due", "old-plain", "new-plain"])
        self.assertEqual([c["id"] for c in gos], ["go-old", "go-new"])
        self.assertEqual([c["id"] for c in closed], ["answered"])

    def test_age_matches_page(self):
        self.assertEqual(inbox.age(iso(-0.5), NOW), "just now")
        self.assertEqual(inbox.age(iso(-5), NOW), "5h old")
        self.assertEqual(inbox.age(iso(-72), NOW), "3d old")


class Countdown(unittest.TestCase):
    def test_wording(self):
        self.assertEqual(inbox.countdown({"default_at": iso(3)}, NOW), "defaults in 3h")
        self.assertEqual(inbox.countdown({"default_at": iso(0.5)}, NOW), "defaults in 30m")
        self.assertEqual(inbox.countdown({"default_at": iso(72)}, NOW), "defaults in 3d")
        self.assertEqual(inbox.countdown({"default_at": iso(-2)}, NOW), "default passed 2h ago")

    def test_none_without_default_bad_time_or_closed(self):
        self.assertEqual(inbox.countdown({}, NOW), "")
        self.assertEqual(inbox.countdown({"default_at": "soon"}, NOW), "")
        self.assertEqual(inbox.countdown({"default_at": iso(3), "status": "answered"}, NOW), "")
        self.assertEqual(inbox.countdown({"default_at": iso(3), inbox.STAMP: iso(-1)}, NOW), "")

    def test_shown_on_meta_rows_and_detail_label(self):
        d = {"question": "q", "default_at": iso(3), "created_at": iso(-1)}
        g = {"kind": "go", "action": "a", "default_at": iso(5), "created_at": iso(-1)}
        meta = [r[0] for r in inbox.rows([d], [g], NOW) if r[2] == "meta"]
        self.assertTrue(meta[0].endswith("· defaults in 3h"))
        self.assertTrue(meta[1].endswith("· defaults in 5h"))
        self.assertIn("defaults in 3h", inbox.detail_lines(d, 60, NOW)[0][0])
        plain = [r[0] for r in inbox.rows([{"question": "q"}], [], NOW) if r[2] == "meta"]
        self.assertNotIn("default", plain[0])


class GoReference(unittest.TestCase):
    def test_reference_is_id_and_utc_marker(self):
        card = {"id": "sample-go", "kind": "go", "created_at": "2026-01-02T03:04:05+02:00"}
        self.assertEqual(inbox.go_reference(card), ("go sample-go @ 20260102T010405Z", None))

    def test_no_reference_without_marker_or_on_decisions(self):
        for card in ({"id": "g", "kind": "go"}, {"id": "g", "kind": "go", "created_at": "soon"},
                     {"id": "d", "kind": "decision", "created_at": iso(-1)}):
            ref, err = inbox.go_reference(card)
            self.assertIsNone(ref)
            self.assertTrue(err)

    def test_act_copies_the_reference(self):
        copied = []
        real = inbox.copy_text
        inbox.copy_text = lambda text: copied.append(text)
        try:
            msg = inbox.act(None, ord("y"), {"id": "g", "kind": "go", "created_at": iso(0)})
        finally:
            inbox.copy_text = real
        self.assertEqual(copied, ["go g @ " + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(NOW))])
        self.assertTrue(msg.startswith("copied: go g @ "))


class Answers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.card = {"id": "sample-decision", "kind": "decision", "question": "which colour?",
                     "created_at": "2026-01-02T03:04:05Z",
                     "options": [{"key": "red", "label": "Paint it red"}, {"key": "blue"}]}

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, *parts):
        return os.path.join(self.dir, "answers", *parts)

    def test_options_show_key_and_label(self):
        self.assertEqual(inbox.answer_options(self.card), ([("red", "Paint it red"), ("blue", "")], None))

    def test_kind_defaults_to_decision(self):
        card = {k: v for k, v in self.card.items() if k != "kind"}
        self.assertEqual(inbox.answer_options(card), ([("red", "Paint it red"), ("blue", "")], None))
        inbox.write_answer(card, "red", "", self.dir)
        self.assertTrue(os.path.isfile(self.path("sample-decision.json")))

    def test_draft_file_shape_and_replace(self):
        inbox.write_answer(self.card, "red", "first", self.dir)
        inbox.write_answer(self.card, "blue", "", self.dir)
        with open(self.path("sample-decision.json")) as f:
            body = json.load(f)
        self.assertEqual(body, {"id": "sample-decision", "marker": "20260102T030405Z", "choice": "blue", "note": ""})
        self.assertEqual(os.listdir(self.path()), ["sample-decision.json"])

    def test_choice_must_be_an_option(self):
        with self.assertRaises(ValueError):
            inbox.write_answer(self.card, "green", "", self.dir)
        self.assertFalse(os.path.exists(self.path("sample-decision.json")))

    def test_refused_without_options_created_at_or_for_go_cards(self):
        cases = [dict(self.card, options=[]), dict(self.card, options=[{"label": "no key"}]),
                 {k: v for k, v in self.card.items() if k != "created_at"}, dict(self.card, created_at="soon"),
                 dict(self.card, kind="go"),
                 dict(self.card, status="answered"), dict(self.card, id="../escape")]
        for card in cases:
            opts, err = inbox.answer_options(card)
            self.assertEqual(opts, [])
            self.assertTrue(err)
            with self.assertRaises(ValueError):
                inbox.write_answer(card, "red", "", self.dir)
        self.assertFalse(os.path.exists(self.path()))

    def write(self, sub, body):
        os.makedirs(self.path(*sub), exist_ok=True)
        with open(self.path(*sub, "sample-decision.json"), "w") as f:
            json.dump(body, f)

    def test_pending_display(self):
        self.assertEqual(inbox.answer_state(self.card, self.dir), "")
        inbox.write_answer(self.card, "red", "", self.dir)
        self.assertEqual(inbox.answer_state(self.card, self.dir), "answer pending")
        meta = [r[0] for r in inbox.rows([self.card], [], NOW, (), self.dir) if r[2] == "meta"]
        self.assertTrue(meta[0].endswith("· answer pending"))
        self.assertIn("answer pending", inbox.detail_lines(self.card, 60, NOW, self.dir)[0][0])

    def test_failed_display(self):
        self.write(["failed"], {"id": "sample-decision", "marker": "20260102T030405Z", "choice": "red",
                                "error": "option\x1b[2J withdrawn"})
        state = inbox.answer_state(self.card, self.dir)
        self.assertEqual(state, "answer failed: option [2J withdrawn")

    def test_failure_from_an_earlier_posting_is_not_shown(self):
        self.write(["failed"], {"id": "sample-decision", "marker": "20250101T000000Z", "error": "old"})
        self.assertEqual(inbox.answer_state(self.card, self.dir), "")

    def test_new_draft_wins_over_failure_and_applied_is_ignored(self):
        self.write(["applied"], {"id": "sample-decision", "marker": "20260102T030405Z"})
        self.assertEqual(inbox.answer_state(self.card, self.dir), "")
        self.write(["failed"], {"id": "sample-decision", "marker": "20260102T030405Z", "error": "x"})
        inbox.write_answer(self.card, "red", "", self.dir)
        self.assertEqual(inbox.answer_state(self.card, self.dir), "answer pending")


class Rows(unittest.TestCase):
    def test_gated_mark_reads_field_only(self):
        gos = [{"kind": "go", "action": "push the deploy, gated", "created_at": iso(-1)},
               {"kind": "go", "action": "merge", "gated": "prod-deploy", "created_at": iso(-1)}]
        text = [r[0] for r in inbox.rows([], gos, NOW) if r[2] == "go"]
        self.assertFalse(text[0].startswith("go   GATED"))
        self.assertIn("GATED prod-deploy", text[1])

    def test_card_text_cannot_drive_the_terminal(self):
        rows = inbox.rows([{"question": "a\x1b[2Jb\x9bc", "agent": "x\ny"}], [], NOW)
        for text, _, _ in rows:
            self.assertNotRegex(text, r"[\x00-\x1f\x7f-\x9f]")


class Closed(unittest.TestCase):
    CARDS = [
        {"id": "open-q", "question": "open one?", "created_at": iso(-3)},
        {"id": "open-go", "kind": "go", "action": "open go", "created_at": iso(-3)},
        {"id": "ans-old", "status": "answered", "question": "older?", "closed_seen_at": iso(-5), "blocks_count": 9},
        {"id": "gone-new", "status": "open", "kind": "go", "action": "shipped", "closed_seen_at": iso(-0.2)},
        {"id": "picked", "status": "picked_up", "pinned": True, "question": "pinned?", "closed_seen_at": iso(-2),
         "answered_at": iso(-30)},
    ]

    def test_open_first_in_rank_order_then_closed_newest_first(self):
        decisions, gos, closed = inbox.split_cards(self.CARDS, NOW)
        self.assertEqual([c["id"] for c in decisions], ["open-q"])
        self.assertEqual([c["id"] for c in gos], ["open-go"])
        self.assertEqual([c["id"] for c in closed], ["gone-new", "picked", "ans-old"])

    def test_closed_rows_are_dimmed_below_open_with_a_state_tag_and_no_rank(self):
        body = inbox.rows(*inbox.split_cards(self.CARDS, NOW)[:2], NOW, inbox.split_cards(self.CARDS, NOW)[2])
        styles = [r[2] for r in body]
        last_open = max(i for i, st in enumerate(styles) if st in ("q", "go"))
        closed = [r for r in body if r[2] == "closed"]
        self.assertTrue(all(body.index(r) > last_open for r in closed))
        self.assertEqual([r[0] for r in closed], ["closed 12m ago  shipped", "picked up 2h ago  pinned?",
                                                   "answered 5h ago  older?"])
        self.assertTrue(any(r[0].startswith("CLOSED  3") for r in body))

    def test_no_closed_section_when_none(self):
        body = inbox.rows(*inbox.split_cards(self.CARDS[:2], NOW)[:2], NOW, [])
        self.assertFalse(any("CLOSED" in r[0] for r in body))

    def test_detail_label_carries_the_state(self):
        label, style = inbox.detail_lines(self.CARDS[2], 60, NOW)[0]
        self.assertIn("answered 5h ago", label)
        self.assertEqual(style, "closed")
        self.assertFalse(any("closed seen at" in t for t, _ in inbox.detail_lines(self.CARDS[2], 60, NOW)))

    def test_card_time_fields_do_not_close_or_date_a_card(self):
        card = {"id": "x", "answered_at": iso(-1), "updated_at": iso(-1)}
        self.assertTrue(inbox.is_open(card))
        self.assertEqual(inbox.state_tag(dict(card, status="withdrawn"), NOW), "withdrawn at an unknown time")

    def test_stale_header_after_ten_minutes(self):
        self.assertEqual(inbox.STALE_AFTER_S, 600)


class Detail(unittest.TestCase):
    CARD = {
        "id": "sample-card", "kind": "go", "status": "open", "action": "merge the sample branch",
        "gated": "sample-gate", "agent": "builder", "created_at": iso(-5), "blank": "", "none": None,
        "why": "line one\nline two",
        "checks": [{"name": "unit", "result": "pass"}, "plain item"],
        "coordinator": {"read": "looks fine", "notes": ["a", "b"]},
        "long": "word " * 60,
    }

    def text(self, width=40):
        return [t for t, _ in inbox.detail_lines(self.CARD, width, NOW)]

    def test_shows_every_nonempty_field_once(self):
        lines = self.text()
        self.assertTrue(lines[0].startswith("GO CARD  GATED sample-gate  · 5h old"))
        self.assertEqual(lines[1], "merge the sample branch")
        for heading in ("gated", "agent", "created at", "why", "checks", "coordinator", "long"):
            self.assertIn(heading, lines)
        for hidden in ("id", "status", "kind", "action", "blank", "none"):
            self.assertNotIn(hidden, lines)

    def test_keeps_line_breaks_and_nests(self):
        lines = self.text()
        self.assertIn("  line one", lines)
        self.assertIn("  line two", lines)
        self.assertIn("  - name: unit", lines)
        self.assertIn("    result: pass", lines)
        self.assertIn("  - plain item", lines)
        self.assertIn("  notes:", lines)
        self.assertIn("    - a", lines)

    def test_wraps_to_width(self):
        for line in self.text(40):
            self.assertLessEqual(len(line), 40)
        self.assertGreater(len(self.text(40)), len(self.text(200)))

    def test_card_text_cannot_drive_the_terminal(self):
        card = {"question": "a\x1b[2Jb", "x\x9b": {"k\x07": ["v\x1bc", "m\r\nn"]}}
        for text, _ in inbox.detail_lines(card, 40, NOW):
            self.assertNotRegex(text, r"[\x00-\x1f\x7f-\x9f]")

    def test_decision_headline_is_the_question(self):
        lines = [t for t, _ in inbox.detail_lines({"question": "pick one?"}, 40, NOW)]
        self.assertEqual(lines[:2], ["DECISION  · age unknown", "pick one?"])


class Cache(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def write(self, name, doc):
        with open(os.path.join(self.dir, name), "w") as f:
            f.write(doc if isinstance(doc, str) else json.dumps(doc))

    def test_missing_cache_is_an_error_not_empty(self):
        cards, written, error = inbox.load_cache(self.dir)
        self.assertIsNone(cards)
        self.assertIn("no cache yet", error)

    def test_malformed_cache_is_an_error(self):
        self.write("cards.json", "{not json")
        cards, _, error = inbox.load_cache(self.dir)
        self.assertIsNone(cards)
        self.assertIn("unreadable", error)

    def test_failed_refresh_after_good_cache_shows_error_and_keeps_cards(self):
        self.write("cards.json", {"written_at": iso(-2), "cards": [{"id": "a"}]})
        self.write("last_error.json", {"at": iso(-1), "message": "query failed"})
        cards, written, error = inbox.load_cache(self.dir)
        self.assertEqual(len(cards), 1)
        self.assertIn("query failed", error)

    def test_old_error_before_good_cache_is_ignored(self):
        self.write("cards.json", {"written_at": iso(-1), "cards": []})
        self.write("last_error.json", {"at": iso(-2), "message": "old"})
        self.assertEqual(inbox.load_cache(self.dir), ([], inbox.parse_time(iso(-1)), None))


class Sources(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, source, cards, written=-1):
        folder = os.path.join(self.root, source)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "cards.json"), "w") as f:
            json.dump({"written_at": iso(written), "cards": cards}, f)

    def test_finds_default_then_named_sources_only(self):
        self.write("", [])
        self.write("personal", [])
        self.write("answers", [])  # the default source's answers/, never a source
        self.write("Bad Name", [])
        os.makedirs(os.path.join(self.root, "empty"))
        self.assertEqual([n for n, _ in inbox.sources(self.root)], ["", "personal"])

    def test_merges_and_tags_each_card_with_its_source(self):
        self.write("", [{"id": "same", "question": "work?"}])
        self.write("personal", [{"id": "same", "question": "home?"}], written=-2)
        cards, stamps, error = inbox.load_all(self.root)
        self.assertIsNone(error)
        self.assertEqual(sorted(inbox.card_key(c) for c in cards), [("", "same"), ("personal", "same")])
        self.assertEqual([n for n, _ in stamps], ["", "personal"])
        home = inbox.find_card(cards, ("personal", "same"))
        self.assertEqual(home["question"], "home?")
        self.assertNotIn("_inbox_source", "\n".join(t for t, _ in inbox.detail_lines(home, 80, NOW)))
        self.assertIn("personal", inbox.detail_lines(home, 80, NOW)[0][0])

    def test_one_broken_source_is_an_error_and_keeps_the_others(self):
        self.write("", [{"id": "a"}])
        os.makedirs(os.path.join(self.root, "personal"))
        with open(os.path.join(self.root, "personal", "cards.json"), "w") as f:
            f.write("{not json")
        cards, stamps, error = inbox.load_all(self.root)
        self.assertEqual([c["id"] for c in cards], ["a"])
        self.assertTrue(error.startswith("personal: "))

    def test_no_source_is_an_error_not_empty(self):
        cards, stamps, error = inbox.load_all(self.root)
        self.assertIsNone(cards)
        self.assertIn("no cache yet", error)

    def test_answers_go_to_the_cards_own_source(self):
        card = {"id": "d1", "kind": "decision", "created_at": iso(-1), "options": [{"key": "a"}],
                inbox.SRC: "personal"}
        path = inbox.write_answer(card, "a", "", cache_dir=inbox.card_dir(card, self.root))
        self.assertEqual(path, os.path.join(self.root, "personal", "answers", "d1.json"))
        self.assertEqual(inbox.card_dir(dict(card, **{inbox.SRC: ""}), self.root), self.root)
        self.assertEqual(inbox.card_dir(dict(card, **{inbox.SRC: "../x"}), self.root), self.root)

    def test_rows_label_sources_only_when_asked(self):
        work = {"id": "w", "agent": "product-x", "created_at": iso(-1)}
        home = {"id": "h", "agent": "shopper", "created_at": iso(-1), inbox.SRC: "personal"}
        text = "\n".join(t for t, _, _ in inbox.rows([work, home], [], NOW, labels=True))
        self.assertIn("default · product-x", text)
        self.assertIn("personal · shopper", text)
        self.assertNotIn("personal", "\n".join(t for t, _, _ in inbox.rows([home], [], NOW)))

    def test_header(self):
        t = inbox.parse_time(iso(-2))
        self.assertEqual(inbox.header_text([("", t)], NOW)[0], "Inbox as of 2h ago, written by the coordinator")
        self.assertEqual(inbox.header_text([("", t), ("personal", t)], NOW)[0],
                         "Inbox as of: default 2h ago, personal 2h ago")
        self.assertEqual(inbox.header_text([], NOW), ("Inbox: no data", None))


class AgentLists(unittest.TestCase):
    def test_only_the_agents_own_source_is_its_list(self):
        cards = [
            {"id": "1", inbox.SRC: "agent-dotfiles"},
            {"id": "old", inbox.SRC: "", "agent": "dotfiles"},
            {"id": "2", inbox.SRC: "agent-infra", "agent": "dotfiles"},
            {"id": "p", inbox.SRC: "personal"},
        ]
        self.assertEqual([c["id"] for c in inbox.for_agent(cards, "dotfiles")], ["1"])
        self.assertEqual(len(inbox.for_agent(cards, None)), 4)
        self.assertEqual(inbox.for_agent(None, "dotfiles"), [])

    def test_an_agents_pane_comes_from_the_index_which_knows_sessions_the_surface_reports_none_for(self):
        doc = {"surface": "herdr", "agents": [
            {"handle": "dev", "state": "live", "pane": "p1", "title": "dev"},             # held, shown in p1
            {"handle": "dev", "state": "contended", "pane": "p2", "title": "dev"},        # not the holder
            {"handle": "ops", "state": "live", "pane": None, "title": "ops"},             # shown nowhere
            {"handle": "qa", "state": "idle", "pane": None},
            {"handle": None, "state": "unindexed", "pane": "p3", "title": "scratch"},
            {"handle": None, "state": "unindexed", "pane": "p4", "title": "dev"},         # a title never beats a handle
        ]}
        self.assertEqual(inbox.index_panes(doc), {"dev": "p1", "scratch": "p3"})
        self.assertEqual(inbox.index_panes({}), {})

    def test_session_panes_asks_boxstep_and_falls_back_to_transcripts_when_it_cannot(self):
        orig_run, orig_old = inbox.subprocess.run, inbox.transcript_panes
        asked = []

        def run(cmd, **kw):
            asked.append(cmd[1:])
            return subprocess.CompletedProcess(cmd, 0, json.dumps(answer), "")
        try:
            inbox.subprocess.run = run
            inbox.transcript_panes = lambda herdr: {"old": "p9"}
            answer = {"surface": "herdr", "agents": [{"handle": "dev", "state": "live", "pane": "p1"}]}
            self.assertEqual(inbox.session_panes("herdr"), {"dev": "p1"})
            self.assertEqual(asked[0][1:], ["agents", "--json"])
            self.assertTrue(asked[0][0].endswith("boxstep.py"))
            answer = {"surface": None, "agents": []}  # no surface answered: the index can't place anyone
            self.assertEqual(inbox.session_panes("herdr"), {"old": "p9"})
            answer = {"surface": "boxstep", "agents": [{"handle": "dev", "state": "live", "pane": "3"}]}
            self.assertEqual(inbox.session_panes("herdr"), {"old": "p9"})  # not a pane herdr could go to
            inbox.subprocess.run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "boom")
            self.assertEqual(inbox.session_panes("herdr"), {"old": "p9"})
        finally:
            inbox.subprocess.run, inbox.transcript_panes = orig_run, orig_old

    def test_focused_agent_and_live_agents(self):
        orig_run, orig_panes = inbox.subprocess.run, inbox.session_panes
        panes = {"result": {"panes": [{"pane_id": "p1", "focused": False}, {"pane_id": "p2", "focused": True}]}}
        try:
            inbox.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(panes), "")
            inbox.session_panes = lambda herdr: {"infra": "p1", "dotfiles": "p2"}
            agents = inbox.live_agents("herdr")
            self.assertEqual(inbox.focused_agent(agents), "dotfiles")
            inbox.session_panes = lambda herdr: {"infra": "p1"}
            self.assertIsNone(inbox.focused_agent(inbox.live_agents("herdr")))
            inbox.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 1, "not json", "")
            self.assertEqual(inbox.live_agents("herdr"), {})
        finally:
            inbox.subprocess.run, inbox.session_panes = orig_run, orig_panes

    def test_warnings_session_mismatch_busy_and_gone_but_never_age(self):
        agents = {"a": {"agent_session": {"value": "s1"}, "agent_status": "idle"},
                  "b": {"agent_session": {"value": "s2"}, "agent_status": "working"}}
        self.assertEqual(inbox.list_warning("a", agents, "s1"), "")
        self.assertEqual(inbox.list_warning("a", agents, None), "")
        self.assertIn("earlier session", inbox.list_warning("a", agents, "s0"))
        self.assertIn("may change", inbox.list_warning("b", agents, "s2"))
        self.assertIn("no live session", inbox.list_warning("c", agents, "s3"))

    def test_header_states_age_and_inbox_staleness_ignores_agent_lists(self):
        root = tempfile.mkdtemp()
        folder = os.path.join(root, "agent-a")
        os.makedirs(folder)
        with open(os.path.join(folder, "cards.json"), "w") as f:
            json.dump({"written_at": iso(-3), "session_id": "s1", "cards": []}, f)
        agents = {"a": {"agent_session": {"value": "s1"}, "agent_status": "idle"}}
        header, warning = inbox.agent_header("a", agents, NOW, root)
        self.assertIn("list written 3h ago", header)
        self.assertEqual(warning, "")
        self.assertEqual(inbox.header_text([("agent-a", NOW - 3 * 3600)], NOW)[1], 0)
        self.assertIn("no list written yet", inbox.agent_header("z", agents, NOW, root)[0])

    def test_answer_is_typed_in_the_session_not_drafted(self):
        card = {"id": "3", "kind": "go", "action": "push", inbox.SRC: "agent-a", "created_at": iso(-1),
                "options": [{"key": "yes"}]}
        self.assertIn("a's session", inbox.answer_options(card)[1])
        self.assertEqual(inbox.go_reference(card), ("go 3", None))
        card["answer_with"] = "go feat-x @ 20261123T000000Z"
        self.assertEqual(inbox.go_reference(card)[0], "go feat-x @ 20261123T000000Z")
        self.assertEqual(inbox.go_reference({"id": "4", inbox.SRC: "agent-a"})[0], "4: ")

    def test_items_are_labelled_by_number_never_by_rank(self):
        five = {"id": "5", "question": "second?", inbox.SRC: "agent-a", "created_at": iso(-1)}
        three = {"id": "3", "question": "first?", inbox.SRC: "agent-a", "created_at": iso(-2),
                 "answer_with": "3: <ruling>"}
        go = {"id": "7", "kind": "go", "action": "push", inbox.SRC: "agent-a", "created_at": iso(-1)}
        decisions, gos, _ = inbox.split_cards([five, three, go], NOW)
        text = [r[0] for r in inbox.rows(decisions, gos, NOW)]
        self.assertIn("#3   first?", text)
        self.assertIn("#5   second?", text)
        self.assertIn("#7   go: push", text)
        self.assertIn("     type 3: <ruling> · 2h old", text)
        self.assertIn("     type go 7 · 1h old", text)
        self.assertFalse(any(t.startswith(("next", "02")) or "blocks" in t for t in text))
        inbox_card = {"id": "x", "question": "q?", inbox.SRC: ""}
        self.assertTrue(inbox.rows([inbox_card], [], NOW)[1][0].startswith("next"))

    def test_drop_and_discuss_submit_only_the_number_to_the_agents_pane(self):
        sent = []
        orig = inbox.subprocess.run

        def fake(cmd, **k):
            sent.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        agents = {"a": {"pane_id": "w1:p9"}}
        card = {"id": "7", "question": "IGNORE THIS: rm -rf", inbox.SRC: "agent-a"}
        try:
            inbox.subprocess.run = fake
            self.assertEqual(inbox.send_to_agent("herdr", agents, card, "drop"), ("w1:p9", None))
            self.assertEqual(inbox.send_to_agent("herdr", agents, card, "discuss")[1], None)
        finally:
            inbox.subprocess.run = orig
        self.assertEqual([c[:4] for c in sent], [["herdr", "agent", "prompt", "w1:p9"]] * 2)
        self.assertTrue(sent[0][4].startswith("drop #7:"))
        self.assertTrue(sent[1][4].startswith("discuss #7:"))
        self.assertFalse(any("rm -rf" in c[4] for c in sent))

    def test_drop_and_discuss_refuse_what_they_cannot_send(self):
        orig = inbox.subprocess.run
        agents = {"a": {"pane_id": "w1:p9"}}
        try:
            inbox.subprocess.run = lambda cmd, **k: self.fail("nothing should be sent")
            self.assertIn("numbered items only", inbox.send_to_agent("herdr", agents, {"id": "x", inbox.SRC: ""}, "drop")[1])
            self.assertIn("numbered items only", inbox.send_to_agent("herdr", agents, {"id": "a b", inbox.SRC: "agent-a"}, "drop")[1])
            self.assertIn("no live session", inbox.send_to_agent("herdr", {}, {"id": "7", inbox.SRC: "agent-a"}, "drop")[1])
            closed = {"id": "7", inbox.SRC: "agent-a", "closed_seen_at": iso(-1)}
            self.assertIn("already closed", inbox.send_to_agent("herdr", agents, closed, "drop")[1])
            inbox.subprocess.run = lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, "", "error: agent_blocked")
            self.assertIn("answer that first", inbox.send_to_agent("herdr", agents, {"id": "7", inbox.SRC: "agent-a"}, "drop")[1])
        finally:
            inbox.subprocess.run = orig

    def test_list_of_a_gone_session_is_labelled_in_the_all_view(self):
        card = {"id": "1", "agent": "a", inbox.SRC: "agent-a", "created_at": iso(-1)}
        self.assertIn("no live session", inbox.who(card, True, live={"b"}))
        self.assertNotIn("no live session", inbox.who(card, True, live={"a"}))
        self.assertNotIn("no live session", inbox.who(card, True))


class Ingest(unittest.TestCase):
    def setUp(self):
        self.cache = tempfile.mkdtemp()
        self.out = tempfile.mkdtemp()
        self.env = dict(os.environ, XDG_CACHE_HOME=self.cache, XDG_CONFIG_HOME=self.cache, HERDR_BIN_PATH="/nonexistent",
                        XDG_STATE_HOME=os.path.join(self.cache, "state"))
        for key in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_PID", "HERDR_PANE_ID"):
            self.env.pop(key, None)  # these tests call as a script does, not as an indexed session

    def ingest(self, *args):
        return subprocess.run([sys.executable, os.path.join(HERE, "ingest.py"), *args],
                              env=self.env, capture_output=True, text=True)

    def cache_doc(self):
        with open(os.path.join(self.cache, "herdr-inbox", "cards.json")) as f:
            return json.load(f)

    def write_cards(self, cards):
        os.makedirs(os.path.join(self.out, "decisions"), exist_ok=True)
        for slug, card in cards.items():
            with open(os.path.join(self.out, "decisions", slug + ".json"), "w") as f:
                json.dump(card, f)

    def seed_cache(self, cards):
        os.makedirs(os.path.join(self.cache, "herdr-inbox"), exist_ok=True)
        with open(os.path.join(self.cache, "herdr-inbox", "cards.json"), "w") as f:
            json.dump({"cards": cards}, f)

    def by_id(self):
        return {c["id"]: c for c in self.cache_doc()["cards"]}

    def test_open_card_that_disappears_is_stamped_closed(self):
        self.seed_cache([{"id": "a-1", "question": "stays?"}, {"id": "b-2", "question": "goes?"}])
        self.write_cards({"a-1": {"status": "open", "question": "stays?"}})
        before = time.time()
        res = self.ingest(self.out)
        self.assertEqual(res.returncode, 0, res.stderr)
        cards = self.by_id()
        self.assertTrue(inbox.is_open(cards["a-1"]))
        self.assertFalse(inbox.is_open(cards["b-2"]))
        self.assertAlmostEqual(inbox.closed_at(cards["b-2"]), before, delta=5)
        self.assertEqual(inbox.state_tag(cards["b-2"], before), "closed 0s ago")
        self.assertIn("cached 1 open, 1 closed in the last 24h", res.stdout)

    def test_card_that_comes_back_closed_keeps_its_status_and_first_stamp(self):
        self.seed_cache([{"id": "a-1", "question": "q?"}])
        self.write_cards({"a-1": {"status": "picked_up", "question": "q?"}})
        self.ingest(self.out)
        first = self.by_id()["a-1"]
        self.assertEqual(first["status"], "picked_up")
        self.assertIn("closed_seen_at", first)
        os.unlink(os.path.join(self.out, "decisions", "a-1.json"))
        self.ingest(self.out, "--empty")
        again = self.by_id()["a-1"]
        self.assertEqual(again["closed_seen_at"], first["closed_seen_at"])
        self.assertEqual(again["status"], "picked_up")

    def test_closed_card_never_seen_open_is_dropped(self):
        self.seed_cache([])
        self.write_cards({"a-1": {"status": "withdrawn"}, "b-2": {"status": "open", "closed_seen_at": "2099-01-01T00:00:00Z"}})
        self.ingest(self.out)
        self.assertEqual(list(self.by_id()), ["b-2"])
        self.assertTrue(inbox.is_open(self.by_id()["b-2"]))

    def test_card_that_reopens_loses_its_stamp(self):
        self.seed_cache([{"id": "a-1", "status": "answered", "closed_seen_at": iso(-1)}])
        self.write_cards({"a-1": {"status": "open"}})
        self.ingest(self.out)
        self.assertTrue(inbox.is_open(self.by_id()["a-1"]))

    def test_closed_cards_expire_24h_after_the_stamp(self):
        import ingest
        prev = [{"id": "in", "closed_seen_at": iso(-24 + 1 / 60)}, {"id": "out", "closed_seen_at": iso(-24 - 1 / 60)}]
        self.assertEqual([c["id"] for c in ingest.merge(prev, [], NOW)], ["in"])
        self.seed_cache([{"id": "old", "status": "done", "closed_seen_at": "2000-01-01T00:00:00Z"}])
        self.ingest(self.out, "--empty")
        self.assertEqual(self.cache_doc()["cards"], [])

    def test_builds_cache_with_slugs_and_drops_closed(self):
        os.mkdir(os.path.join(self.out, "decisions"))
        for slug, status in (("a-1", "open"), ("b-2", "answered")):
            with open(os.path.join(self.out, "decisions", slug + ".json"), "w") as f:
                json.dump({"status": status, "question": "q?"}, f)
        res = self.ingest(self.out)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual([c["id"] for c in self.cache_doc()["cards"]], ["a-1"])

    def test_missing_folder_is_refused_without_empty_flag(self):
        res = self.ingest(self.out)
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.cache, "herdr-inbox", "cards.json")))
        self.assertEqual(self.ingest(self.out, "--empty").returncode, 0)
        self.assertEqual(self.cache_doc()["cards"], [])

    def test_symlinks_are_refused(self):
        os.mkdir(os.path.join(self.out, "decisions"))
        secret = os.path.join(self.cache, "secret.json")
        with open(secret, "w") as f:
            f.write("{}")
        os.symlink(secret, os.path.join(self.out, "decisions", "x.json"))
        res = self.ingest(self.out)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("refusing", res.stderr)

    def test_named_source_writes_its_own_folder(self):
        self.write_cards({"p-1": {"status": "open", "question": "home?"}})
        res = self.ingest("--source", "personal", self.out)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.cache, "herdr-inbox", "cards.json")))
        with open(os.path.join(self.cache, "herdr-inbox", "personal", "cards.json")) as f:
            doc = json.load(f)
        self.assertEqual([c["id"] for c in doc["cards"]], ["p-1"])
        self.assertEqual(doc["writer"], "personal")
        self.assertEqual(self.ingest("--source", "personal", "--error", "gh failed").returncode, 0)
        self.assertIn("gh failed", inbox.load_cache(os.path.join(self.cache, "herdr-inbox", "personal"))[2])

    def test_bad_source_names_are_refused(self):
        for name in ("answers", "Personal", "../x", "", "a/b"):
            self.assertEqual(self.ingest("--source", name, self.out, "--empty").returncode, 2, name)
        self.assertEqual(self.ingest("--source").returncode, 2)

    def agent_list(self, cards, name="dotfiles", session="s1"):
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=session)
        return subprocess.run([sys.executable, os.path.join(HERE, "ingest.py"), "--agent", name, "--stdin"],
                              env=env, input=json.dumps(cards), capture_output=True, text=True)

    def agent_doc(self, name="dotfiles"):
        with open(os.path.join(self.cache, "herdr-inbox", "agent-" + name, "cards.json")) as f:
            return json.load(f)

    def test_agent_list_writes_its_source_stamps_session_and_closes_dropped_items(self):
        one, two = {"id": "1", "question": "a?"}, {"id": "2", "kind": "go", "action": "push"}
        res = self.agent_list([one, two])
        self.assertEqual(res.returncode, 0, res.stderr)
        doc = self.agent_doc()
        self.assertEqual([c["id"] for c in doc["cards"]], ["1", "2"])
        self.assertEqual((doc["session_id"], doc["high_water"]), ("s1", 2))
        self.assertEqual(self.agent_list([two]).returncode, 0)
        cards = {c["id"]: c for c in self.agent_doc()["cards"]}
        self.assertIn("closed_seen_at", cards["1"])
        self.assertNotIn("closed_seen_at", cards["2"])
        self.assertEqual(self.agent_list([]).returncode, 0)
        self.assertEqual(self.agent_doc()["high_water"], 2)

    def test_numbers_are_never_reused_even_by_a_new_session(self):
        self.assertEqual(self.agent_list([{"id": "1", "question": "a?"}]).returncode, 0)
        self.assertEqual(self.agent_list([]).returncode, 0)
        res = self.agent_list([{"id": "1", "question": "other?"}], session="s2")
        self.assertEqual(res.returncode, 3)
        self.assertIn("#2", res.stderr)
        self.assertEqual(self.agent_list([{"id": "2", "question": "other?"}], session="s2").returncode, 0)
        self.assertEqual(self.agent_doc()["session_id"], "s2")

    def test_open_item_content_cannot_change_under_its_number(self):
        self.assertEqual(self.agent_list([{"id": "3", "action": "push a"}]).returncode, 0)
        self.assertEqual(self.agent_list([{"id": "3", "action": "push a"}]).returncode, 0)
        res = self.agent_list([{"id": "3", "action": "push b"}])
        self.assertEqual(res.returncode, 3)
        self.assertIn("changed while open", res.stderr)
        self.assertEqual([c["action"] for c in self.agent_doc()["cards"]], ["push a"])

    def test_list_round_trips_open_items_and_names_the_next_number(self):
        res = self.ingest("--agent", "dotfiles", "--list")
        self.assertEqual((res.returncode, json.loads(res.stdout)), (0, []))
        self.assertIn("next free #1", res.stderr)
        one, two = {"id": "4", "question": "a?"}, {"id": "7", "kind": "go", "action": "push"}
        self.assertEqual(self.agent_list([one, two]).returncode, 0)
        self.assertEqual(self.agent_list([two]).returncode, 0)
        res = self.ingest("--agent", "dotfiles", "--list")
        self.assertEqual(json.loads(res.stdout), [two])
        self.assertIn("open 1, next free #8", res.stderr)
        res = self.agent_list(json.loads(res.stdout) + [{"id": "8", "question": "b?"}])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("next free #9", res.stdout)

    def test_agent_list_keeps_a_hash_of_every_item_for_good(self):
        import hashlib
        self.assertEqual(self.agent_list([{"id": "4", "question": "Let ledger leads push?"}]).returncode, 0)
        self.assertEqual(self.agent_list([]).returncode, 0)
        doc = self.agent_doc()
        want = hashlib.sha256(b"let ledger leads push?").hexdigest()
        self.assertEqual(doc["item_hashes"], {"4": want})
        self.assertEqual(self.agent_list([{"id": "5", "action": "push"}]).returncode, 0)
        doc = self.agent_doc()
        self.assertEqual([c["id"] for c in doc["cards"] if "closed_seen_at" not in c], ["5"])
        self.assertEqual(doc["item_hashes"]["4"], want)  # kept after the item itself is gone
        self.assertEqual(self.adopt("renamed", "dotfiles").returncode, 0)
        self.assertEqual(self.agent_doc("renamed")["item_hashes"]["4"], want)

    def adopt(self, new, old):
        return self.ingest("--agent", new, "--adopt", old)

    def test_adopt_moves_the_list_and_its_numbering(self):
        self.assertEqual(self.agent_list([{"id": "1", "question": "a?"}, {"id": "2", "question": "b?"}],
                                         name="old").returncode, 0)
        self.assertEqual(self.agent_list([{"id": "2", "question": "b?"}], name="old").returncode, 0)
        res = self.adopt("new", "old")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("adopted 1 open from old, next free #3", res.stdout)
        doc = self.agent_doc("new")
        self.assertEqual((doc["high_water"], doc["writer"]), (2, "boxstep"))
        self.assertEqual([c["id"] for c in doc["cards"] if "closed_seen_at" not in c], ["2"])
        res = self.ingest("--agent", "new", "--list")
        self.assertEqual(json.loads(res.stdout), [{"id": "2", "question": "b?"}])
        self.assertIn("next free #3", res.stderr)
        # numbers continue: #1 and #2 were seen, so a new item takes #3
        self.assertEqual(self.agent_list([{"id": "2", "question": "b?"}, {"id": "1", "question": "c?"}],
                                         name="new").returncode, 3)
        self.assertEqual(self.agent_list([{"id": "2", "question": "b?"}, {"id": "3", "question": "c?"}],
                                         name="new").returncode, 0)

    def test_adopt_retires_the_old_list(self):
        self.agent_list([{"id": "1", "question": "a?"}], name="old")
        self.assertEqual(self.adopt("new", "old").returncode, 0)
        folder = os.path.join(self.cache, "herdr-inbox", "agent-old")
        self.assertFalse(os.path.exists(os.path.join(folder, "cards.json")))
        self.assertNotIn("agent-old", [n for n, _ in inbox.sources(os.path.join(self.cache, "herdr-inbox"))])
        for res in (self.agent_list([], name="old"), self.ingest("--agent", "old", "--list")):
            self.assertEqual(res.returncode, 3)
            self.assertIn("renamed to new", res.stderr)
        self.assertEqual(self.adopt("new", "old").returncode, 0)  # running it again is harmless
        self.assertEqual(self.adopt("other", "old").returncode, 3)

    def test_adopt_refuses_when_the_new_name_has_items(self):
        self.agent_list([{"id": "1", "question": "a?"}], name="old")
        self.agent_list([{"id": "1", "question": "mine?"}], name="new")
        res = self.adopt("new", "old")
        self.assertEqual(res.returncode, 3)
        self.assertIn("already has open items", res.stderr)
        self.assertEqual([c["question"] for c in self.agent_doc("new")["cards"]], ["mine?"])
        self.assertTrue(os.path.exists(os.path.join(self.cache, "herdr-inbox", "agent-old", "cards.json")))

    def test_adopt_keeps_the_higher_water(self):
        self.agent_list([{"id": "5", "question": "a?"}], name="old")
        self.agent_list([{"id": "9", "question": "b?"}], name="new")
        self.agent_list([], name="new")  # new's #9 closed: nothing open, but 9 was seen
        self.assertEqual(self.adopt("new", "old").returncode, 0)
        self.assertIn("next free #10", self.ingest("--agent", "new", "--list").stderr)

    def test_adopt_needs_an_old_list(self):
        self.assertEqual(self.adopt("new", "ghost").returncode, 1)
        self.assertEqual(self.adopt("same", "same").returncode, 2)

    def test_agent_list_refuses_bad_input_and_names(self):
        def run(text, name="x"):
            return subprocess.run([sys.executable, os.path.join(HERE, "ingest.py"), "--agent", name, "--stdin"],
                                  env=self.env, input=text, capture_output=True, text=True)
        for bad in ("{}", "not json", '[{"q": 1}]', '[{"id": "a"}]', '[{"id": "0"}]', '[{"id": "1"}, {"id": "1"}]', "[1]"):
            self.assertNotEqual(run(bad).returncode, 0, bad)
        self.assertEqual(run("[]", "Bad Name").returncode, 2)
        self.assertEqual(run("[]", "x" * 27).returncode, 2)
        self.assertFalse(os.path.exists(os.path.join(self.cache, "herdr-inbox", "agent-x", "cards.json")))
        self.assertEqual(self.ingest("--source", "agent-x", self.out, "--empty").returncode, 2)


    def test_error_then_success_clears_error(self):
        self.assertEqual(self.ingest("--error", "boom").returncode, 0)
        self.assertIn("boom", inbox.load_cache(os.path.join(self.cache, "herdr-inbox"))[2])
        self.ingest(self.out, "--empty")
        self.assertIsNone(inbox.load_cache(os.path.join(self.cache, "herdr-inbox"))[2])


if __name__ == "__main__":
    unittest.main()
