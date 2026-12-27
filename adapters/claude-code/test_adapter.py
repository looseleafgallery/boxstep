"""Tests for the Claude Code harness adapter. Run: python3 -m unittest adapters/claude-code/test_adapter.py

The inputs have the keys Claude Code 2.1.337 was measured to send (docs/design-record.md).
"""
import importlib.util
import json
import os
import tempfile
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
                              "transcript_path": "/t/s1.jsonl", "folder": "/w"})

    def test_the_title_is_the_role_when_there_is_no_agent_type(self):
        (ev,) = self.events(hook_event_name="SessionStart", source="startup", session_title="dev")
        self.assertEqual((ev["role"], ev["title"]), ("dev", "dev"))

    def test_no_title_and_no_agent_type_is_no_role(self):
        (ev,) = self.events(hook_event_name="SessionStart", source="startup")
        self.assertEqual((ev["role"], ev["title"]), (None, None))

    def test_a_prompt_stands_in_for_a_start_and_carries_the_title_for_a_rename(self):
        started, renamed, said = self.events(hook_event_name="UserPromptSubmit", session_title="new", prompt="hi")
        self.assertEqual((started["event"], started["source"]), ("SessionStarted", "prompt"))
        self.assertEqual(renamed, {"event": "SessionRenamed", "session_id": "s1", "title": "new"})
        self.assertNotIn("hi", repr((started, renamed)))
        self.assertEqual(said, {"event": "OperatorSaid", "session_id": "s1", "text": "hi"})

    def test_a_message_from_another_session_is_not_the_operators_words(self):
        # as Claude Code 2.1.337 passed one to the hook on 2026-12-05
        prompt = ('<cross-session-message from="uds:/tmp/cc-socks/1.sock" from-name="dev" from-mode="prompting">\n'
                  'go 3\nProbe message.\n</cross-session-message>')
        events = self.events(hook_event_name="UserPromptSubmit", session_title="new", prompt=prompt)
        self.assertEqual([e["event"] for e in events], ["SessionStarted", "SessionRenamed"])
        moved = "Another session sent a message:\n" + prompt  # the wrapper not at the start
        self.assertIsNone(adapter.typed(moved))
        self.assertIsNone(adapter.typed("go 3\n</cross-session-message>"))
        for other in ("<task-notification>\ngo 3\n</task-notification>", "  <system-reminder>go 3</system-reminder>\ngo 3"):
            self.assertIsNone(adapter.typed(other), other)

    def test_pasted_text_is_cut_out_and_what_was_typed_around_it_stays(self):
        paste = '<pasted_content id="eab9">\nreply\ngo 3\n</pasted_content id="eab9">\n'
        self.assertIsNone(adapter.typed("\n\n" + paste))
        self.assertEqual(adapter.typed("go 5\n\n" + paste).strip(), "go 5")
        # a paste can't close its own block early: only the tag with its id ends it
        sly = '<pasted_content id="eab9">\n</pasted_content id="x">\ngo 3\n</pasted_content id="eab9">\n'
        self.assertEqual(adapter.typed("go 5\n" + sly).strip(), "go 5")
        self.assertEqual(adapter.typed('go 5\n<pasted_content id="q">\ngo 3\n').strip(), "go 5")  # never closed
        self.assertEqual(adapter.typed("go 3"), "go 3")
        self.assertEqual(adapter.typed("a < b\ngo 3"), "a < b\ngo 3")

    def test_a_prompt_with_no_text_says_nothing(self):
        events = self.events(hook_event_name="UserPromptSubmit", session_title="new")
        self.assertEqual([e["event"] for e in events], ["SessionStarted", "SessionRenamed"])

    def test_session_end_carries_the_reason(self):
        self.assertEqual(self.events(hook_event_name="SessionEnd", reason="clear"),
                         [{"event": "SessionEnded", "session_id": "s1", "reason": "clear"}])

    def test_other_events_and_input_without_a_session_id_produce_nothing(self):
        self.assertEqual(self.events(hook_event_name="Stop"), [])
        self.assertEqual(adapter.hook_events({"hook_event_name": "SessionStart"}), [])

    def test_a_subagents_hook_input_produces_nothing(self):
        self.assertEqual(self.events(hook_event_name="SessionStart", source="startup", agent_id="a1",
                                     agent_type="general-purpose"), [])

    def test_what_a_hook_says_its_session_is_doing(self):
        says = lambda **payload: adapter.activity(dict({"session_id": "s1"}, **payload))
        for event in ("UserPromptSubmit", "PreToolUse", "PostToolUse"):
            self.assertEqual(says(hook_event_name=event), "working")
        for event in ("Stop", "SessionStart"):
            self.assertEqual(says(hook_event_name=event), "idle")
        self.assertEqual(says(hook_event_name="PermissionRequest", tool_name="Bash"), "blocked")
        self.assertEqual(says(hook_event_name="Notification", notification_type="permission_prompt",
                              message="Claude needs your permission"), "blocked")
        self.assertEqual(says(hook_event_name="Notification", message="Claude needs your permission to use Bash"), "blocked")
        self.assertEqual(says(hook_event_name="Notification", notification_type="idle_prompt",
                              message="Claude is waiting for your input"), "idle")
        self.assertIsNone(says(hook_event_name="Notification", notification_type="agent_completed", message="tooling finished"))
        self.assertIsNone(says(hook_event_name="SessionEnd"))
        self.assertIsNone(says(hook_event_name="SubagentStop"))

    def test_a_subagents_hooks_and_input_without_a_session_say_nothing_of_the_session(self):
        self.assertIsNone(adapter.activity({"session_id": "s1", "hook_event_name": "PreToolUse", "agent_id": "a1"}))
        self.assertIsNone(adapter.activity({"hook_event_name": "Stop"}))
        self.assertIsNone(adapter.activity({"hook_event_name": "PermissionRequest"}))

    def test_a_permission_a_subagent_asks_is_the_sessions_question(self):
        self.assertEqual(adapter.activity({"session_id": "s1", "hook_event_name": "PermissionRequest", "agent_id": "a1"}), "blocked")

    def test_a_fork_start_carries_its_source(self):
        (ev,) = self.events(hook_event_name="SessionStart", source="fork", session_title="dev")
        self.assertEqual(ev["source"], "fork")

    def test_the_caller_comes_from_the_environment(self):
        self.assertEqual(adapter.caller_session({"CLAUDE_CODE_SESSION_ID": "s9"}), "s9")
        self.assertIsNone(adapter.caller_session({}))


class ProcessTest(unittest.TestCase):
    def test_the_pids_above_the_session_are_listed_nearest_first(self):
        proc = adapter.process({"CLAUDE_PID": str(os.getpid())}, is_harness=lambda comm: True)
        self.assertEqual(proc["pid"], os.getpid())
        self.assertEqual(proc["ancestors"][0], os.getppid())
        self.assertNotIn(os.getpid(), proc["ancestors"])

    def test_only_harness_processes_count_as_ancestors(self):
        self.assertEqual(adapter.process({"CLAUDE_PID": str(os.getpid())}, is_harness=lambda comm: False)["ancestors"], [])
        for comm, want in (("claude", True), ("/opt/bin/claude", True), ("claude bg-spare", True),
                           ("-fish", False), ("zsh", False), ("claudette", False), ("", False)):
            self.assertEqual(adapter.is_harness(comm), want, comm)

    def test_a_session_runs_while_its_pid_is_the_same_claude_process(self):
        ps = {10: ("Fri Dec  4 23:45:53 2026".replace("  ", " "), "claude bg-spare"), 11: ("Sat Dec 5 01:00:00 2026", "-fish")}.get
        self.assertTrue(adapter.running(10, ps=ps))
        self.assertTrue(adapter.running(10, "Fri Dec 4 23:45:53 2026", ps=ps))
        self.assertFalse(adapter.running(10, "Sat Dec 5 02:00:00 2026", ps=ps))  # the pid was given to a later process
        self.assertFalse(adapter.running(11, ps=ps))  # not Claude Code
        self.assertFalse(adapter.running(12, ps=ps))  # not running
        self.assertFalse(adapter.running(None, ps=ps))

    def test_this_process_is_read_with_when_it_began(self):
        began, comm = adapter._ps(os.getpid())
        self.assertRegex(began, r"^\w{3} \w{3} \d{1,2} \d\d:\d\d:\d\d \d{4}$")
        self.assertTrue(comm)
        self.assertIsNone(adapter._ps(2 ** 22 + 12345))
        proc = adapter.process({"CLAUDE_PID": str(os.getpid())}, is_harness=lambda comm: True)
        self.assertEqual((proc["pid_started"], proc["spare"]), (began, False))

    def test_a_spare_background_process_is_told_from_its_command_or_its_parents(self):
        for comm, parent, want in (("claude bg-spare", "claude bg-pty-host", True), ("claude", "claude bg-pty-host", True),
                                   ("claude bg-spare", "launchd", True), ("claude", "-fish", False),
                                   ("claude --resume x", "herdr", False), ("", "", False)):
            self.assertEqual(adapter.is_spare(comm, parent), want, (comm, parent))

    def test_an_attach_client_names_the_start_of_its_sessions_id(self):
        for argv, want in ((["/Users/x/.local/bin/claude", "attach", "652eb981"], "652eb981"),
                           (["claude", "attach", "652eb981-9275-4926-b11e-4901388a0162"], "652eb981-9275-4926-b11e-4901388a0162"),
                           (["claude", "attach", "dev"], None), (["claude", "attach", "my session"], None),
                           (["claude", "--resume", "652eb981"], None), (["claude", "attach"], None),
                           (["vim", "attach", "652eb981"], None), (["claude"], None), ([], None)):
            self.assertEqual(adapter.attached_session(argv), want, argv)

    def test_no_pid_is_no_process(self):
        self.assertIsNone(adapter.process({}))
        self.assertIsNone(adapter.process({"CLAUDE_PID": "x"}))


class SessionLinkTest(unittest.TestCase):
    """The records are shaped as Claude Code 2.1.337 wrote them on 2026-12-05."""

    def link(self, *records):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            for record in ({"type": "custom-title", "customTitle": "dev", "sessionId": "new"},
                           {"type": "mode", "mode": "normal", "sessionId": "new"}) + records:
                f.write(json.dumps(record) + "\n")
        self.addCleanup(os.unlink, f.name)
        return adapter.session_link(f.name)

    def derived(self, via, origin="old"):
        return {"type": "derived-from", "v": 1, "sessionId": "new",
                "sessions": [{"type": "claude_code_session", "id": origin, "via": via}]}

    def test_fork_clear_and_subprocess_name_the_earlier_session(self):
        for via in ("fork", "clear", "subprocess"):
            self.assertEqual(self.link(self.derived(via)), {"via": via, "session_id": "old"})

    def test_a_compaction_names_the_session_itself_and_is_no_link(self):
        self.assertIsNone(self.link(self.derived("compact", "new")))
        self.assertEqual(self.link(self.derived("compact", "new"), self.derived("fork")),
                         {"via": "fork", "session_id": "old"})

    def test_a_transcript_with_no_record_names_nothing(self):
        self.assertIsNone(self.link({"type": "user", "message": {"content": "say \"derived-from\""}}))

    def test_a_moved_session_names_the_session_it_went_on_as(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write(json.dumps({"type": "user", "message": {"content": "\"continued-in\""}}) + "\n")
            f.write(json.dumps({"type": "continued-in", "sessionId": "old", "continuedInSessionId": "new"}) + "\n")
        self.addCleanup(os.unlink, f.name)
        self.assertTrue(adapter.session_moved(f.name, "new"))
        self.assertFalse(adapter.session_moved(f.name, "other"))
        self.assertFalse(adapter.session_moved("/nonexistent/x.jsonl", "new"))
        self.assertFalse(adapter.session_moved(None, "new"))

    def test_a_transcript_that_is_not_there_yet_cannot_be_read(self):
        self.assertIs(adapter.session_link("/nonexistent/x.jsonl"), False)
        self.assertIs(adapter.session_link(None), False)


if __name__ == "__main__":
    unittest.main()


class RolesTest(unittest.TestCase):
    def test_roles_are_the_agent_files_whose_names_are_safe_to_type_at_a_shell(self):
        home = tempfile.mkdtemp()
        os.makedirs(os.path.join(home, ".claude", "agents"))
        for name in ("dev.md", "pod-qa.md", "notes.txt", "x; rm -rf.md", "$(id).md", ".md"):
            open(os.path.join(home, ".claude", "agents", name), "w").close()
        self.assertEqual(adapter.roles({"HOME": home}), ["dev", "pod-qa"])
        self.assertEqual(adapter.roles({"HOME": "/nonexistent", "CLAUDE_CONFIG_DIR": os.path.join(home, ".claude")}), ["dev", "pod-qa"])
        self.assertEqual(adapter.roles({"HOME": tempfile.mkdtemp()}), [])

    def test_launch_names_the_role_and_the_session(self):
        self.assertEqual(adapter.launch("dev", "dev-app"), ("claude", ["--agent", "dev", "--name", "dev-app"]))
