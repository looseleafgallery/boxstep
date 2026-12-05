"""Tests for the Claude Code harness adapter. Run: python3 -m unittest adapters/claude-code/test_adapter.py

The inputs have the keys Claude Code 2.1.337 was measured to send (docs/agent-model.md).
"""
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("claude_code_adapter", os.path.join(HERE, "adapter.py"))
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)

BASE = {"session_id": "s1", "transcript_path": "/t/s1.jsonl", "cwd": "/w", "prompt_id": "p"}


class HookEventsTest(unittest.TestCase):
    def events(self, **more):
        return adapter.hook_events(dict(BASE, **more))

    def test_session_start_carries_source_title_and_role_from_the_agent_type(self):
        (ev,) = self.events(hook_event_name="SessionStart", source="resume", session_title="fix", agent_type="dev")
        self.assertEqual(ev, {"event": "SessionStarted", "session_id": "s1", "harness": "claude-code",
                              "source": "resume", "role": "dev", "title": "fix",
                              "transcript_path": "/t/s1.jsonl"})

    def test_the_title_is_the_role_when_there_is_no_agent_type(self):
        (ev,) = self.events(hook_event_name="SessionStart", source="startup", session_title="dev")
        self.assertEqual((ev["role"], ev["title"]), ("dev", "dev"))

    def test_no_title_and_no_agent_type_is_no_role(self):
        (ev,) = self.events(hook_event_name="SessionStart", source="startup")
        self.assertEqual((ev["role"], ev["title"]), (None, None))

    def test_a_prompt_stands_in_for_a_start_and_carries_the_title_for_a_rename(self):
        started, renamed = self.events(hook_event_name="UserPromptSubmit", session_title="new", prompt="hi")
        self.assertEqual((started["event"], started["source"]), ("SessionStarted", "prompt"))
        self.assertEqual(renamed, {"event": "SessionRenamed", "session_id": "s1", "title": "new"})
        self.assertNotIn("hi", repr((started, renamed)))

    def test_session_end_carries_the_reason(self):
        self.assertEqual(self.events(hook_event_name="SessionEnd", reason="clear"),
                         [{"event": "SessionEnded", "session_id": "s1", "reason": "clear"}])

    def test_other_events_and_input_without_a_session_id_produce_nothing(self):
        self.assertEqual(self.events(hook_event_name="Stop"), [])
        self.assertEqual(adapter.hook_events({"hook_event_name": "SessionStart"}), [])

    def test_a_subagents_hook_input_produces_nothing(self):
        self.assertEqual(self.events(hook_event_name="SessionStart", source="startup", agent_id="a1",
                                     agent_type="general-purpose"), [])

    def test_the_caller_comes_from_the_environment(self):
        self.assertEqual(adapter.caller_session({"CLAUDE_CODE_SESSION_ID": "s9"}), "s9")
        self.assertIsNone(adapter.caller_session({}))


if __name__ == "__main__":
    unittest.main()
