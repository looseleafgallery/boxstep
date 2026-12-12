"""Tests for the hook measuring tool. Run: python3 -m unittest adapters/claude-code/test_measure_hooks.py"""
import importlib.util
import io
import json
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("measure_hooks", os.path.join(HERE, "measure-hooks.py"))
measure = importlib.util.module_from_spec(spec)
spec.loader.exec_module(measure)


def line(event, at, **more):
    return dict({"at": "2026-12-11T10:00:%02dZ" % at, "event": event, "session_id": "s1"}, **more)


class RecordTest(unittest.TestCase):
    def test_a_prompt_and_a_tools_input_are_never_kept(self):
        kept = measure.record({"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash",
                               "tool_input": {"command": "secret"}, "prompt": "secret"}, "t")
        self.assertEqual(kept, {"at": "t", "event": "PreToolUse", "session_id": "s1", "tool_name": "Bash",
                                "keys": ["hook_event_name", "prompt", "session_id", "tool_input", "tool_name"]})
        self.assertNotIn("secret", json.dumps(kept))

    def test_a_notifications_words_are_kept_cut_short(self):
        kept = measure.record({"hook_event_name": "Notification", "session_id": "s1", "message": "x" * 500}, "t")
        self.assertEqual(len(kept["message"]), measure.MESSAGE_MAX)

    def test_a_message_on_any_other_event_is_not_kept(self):
        self.assertNotIn("message", measure.record({"hook_event_name": "Stop", "message": "m"}, "t"))

    def test_a_subagents_event_is_marked(self):
        self.assertTrue(measure.record({"hook_event_name": "PreToolUse", "agent_id": "a1"}, "t")["subagent"])


class ActivityTest(unittest.TestCase):
    def test_what_each_event_says(self):
        for event, says in (("UserPromptSubmit", "working"), ("PreToolUse", "working"), ("PostToolUse", "working"),
                            ("Stop", "idle"), ("SessionStart", "idle"), ("SessionEnd", "ended"),
                            ("SubagentStop", None), ("PreCompact", None)):
            self.assertEqual(measure.activity({"event": event}), says, event)

    def test_a_permission_notice_is_blocked_by_its_type_or_its_words(self):
        self.assertEqual(measure.activity({"event": "Notification", "notification_type": "permission_prompt"}), "blocked")
        self.assertEqual(measure.activity({"event": "Notification", "message": "Claude needs your permission to use Bash"}), "blocked")

    def test_an_idle_notice_is_idle_and_any_other_says_nothing(self):
        self.assertEqual(measure.activity({"event": "Notification", "notification_type": "idle_prompt"}), "idle")
        self.assertEqual(measure.activity({"event": "Notification", "message": "Claude is waiting for your input"}), "idle")
        self.assertIsNone(measure.activity({"event": "Notification", "message": "auth succeeded"}))

    def test_a_subagents_tool_call_says_nothing_of_the_session(self):
        self.assertIsNone(measure.activity({"event": "PreToolUse", "subagent": True}))


class SpansTest(unittest.TestCase):
    def test_a_turn_with_a_permission_question(self):
        lines = [line("UserPromptSubmit", 0), line("PreToolUse", 2),
                 line("Notification", 3, notification_type="permission_prompt"),
                 line("PostToolUse", 13), line("Stop", 20)]
        self.assertEqual(measure.spans(lines), [
            ("working", 3.0, "UserPromptSubmit", "Notification"),
            ("blocked", 10.0, "Notification", "PostToolUse"),
            ("working", 7.0, "PostToolUse", "Stop"),
            ("idle", 0.0, "Stop", None)])

    def test_no_events_that_say_anything_give_no_spans(self):
        self.assertEqual(measure.spans([line("SubagentStop", 0)]), [])


class SummaryTest(unittest.TestCase):
    def test_it_counts_blocked_times_and_work_that_began_while_idle(self):
        text = measure.summary({"s1": [
            line("UserPromptSubmit", 0), line("Notification", 3, notification_type="permission_prompt", message="needs permission"),
            line("PostToolUse", 13), line("Stop", 20), line("PreToolUse", 30)]})
        self.assertIn("blocked:  1 time(s)", text)
        self.assertIn("for 10s, ended by PostToolUse", text)
        self.assertIn("work that began while idle, with no prompt: 1 time(s)", text)
        self.assertIn("notification x1  type=permission_prompt  'needs permission'", text)
        self.assertIn("last state: working", text)

    def test_a_block_nothing_ended_is_said(self):
        text = measure.summary({"s1": [line("UserPromptSubmit", 0), line("Notification", 3, message="permission")]})
        self.assertIn("ended by nothing: still blocked at the last event", text)

    def test_work_after_a_prompt_or_a_block_is_not_counted_as_begun_while_idle(self):
        text = measure.summary({"s1": [
            line("SessionStart", 0), line("UserPromptSubmit", 1),
            line("Notification", 3, notification_type="permission_prompt"), line("PostToolUse", 5), line("Stop", 9)]})
        self.assertIn("with no prompt: 0 time(s)", text)

    def test_an_unknown_event_is_named(self):
        self.assertIn("doesn't know: PreCompact", measure.summary({"s1": [line("PreCompact", 0)]}))

    def test_an_empty_log(self):
        self.assertEqual(measure.summary({}), "nothing logged yet\n")


class MainTest(unittest.TestCase):
    def run_hook(self, text, log):
        out = io.StringIO()
        code = measure.main(["measure-hooks.py"], env={"BOXSTEP_MEASURE_LOG": log}, stdin=io.StringIO(text), stdout=out)
        return code, out.getvalue()

    def test_the_hook_appends_a_line_exits_0_and_prints_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "deep", "hooks.jsonl")
            for event in ("UserPromptSubmit", "Stop"):
                self.assertEqual(self.run_hook(json.dumps({"hook_event_name": event, "session_id": "s1"}), log), (0, ""))
            self.assertEqual([l["event"] for l in measure.read_log(log)["s1"]], ["UserPromptSubmit", "Stop"])

    def test_input_that_isnt_json_is_ignored_with_exit_0(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "hooks.jsonl")
            self.assertEqual(self.run_hook("not json", log), (0, ""))
            self.assertFalse(os.path.exists(log))

    def test_the_log_is_under_the_state_folder_unless_named(self):
        self.assertEqual(measure.log_path({"XDG_STATE_HOME": "/s"}), "/s/boxstep/measure/hooks.jsonl")
        self.assertEqual(measure.log_path({"HOME": "/h"}), "/h/.local/state/boxstep/measure/hooks.jsonl")
        self.assertEqual(measure.log_path({"BOXSTEP_MEASURE_LOG": "/x"}), "/x")

    def test_a_line_cut_short_is_left_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "hooks.jsonl")
            with open(log, "w") as f:
                f.write(json.dumps(line("Stop", 0)) + "\n{\"at\": \"2026")
            self.assertEqual(len(measure.read_log(log)["s1"]), 1)

    def test_settings_name_every_measured_event_and_this_file(self):
        doc = json.loads(measure.settings("/repo/measure-hooks.py"))
        self.assertEqual(sorted(doc["hooks"]), sorted(measure.EVENTS))
        self.assertEqual(doc["hooks"]["Stop"][0]["hooks"][0]["command"], "python3 /repo/measure-hooks.py")


if __name__ == "__main__":
    unittest.main()
