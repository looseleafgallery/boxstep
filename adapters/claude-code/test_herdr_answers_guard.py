"""Tests for herdr-answers-guard.py. Run: python3 -m unittest hooks/test_herdr_answers_guard.py

Each case runs the hook as Claude Code does: JSON on stdin, exit 2 means refused.
HOME points at a temp folder, so nothing touches the real cache.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "herdr-answers-guard.py")


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self.tmp.name)
        self.inbox = os.path.join(self.home, ".cache", "herdr-inbox")
        self.answers = os.path.join(self.inbox, "answers")
        os.makedirs(os.path.join(self.answers, "applied"))
        os.makedirs(os.path.join(self.answers, "failed"))
        with open(os.path.join(self.answers, "c1.json"), "w") as f:
            f.write("{}\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, tool, tool_input, cwd=None, env=None):
        e = {"HOME": self.home, "PATH": os.environ.get("PATH", "")}
        e.update(env or {})
        payload = {"tool_name": tool, "tool_input": tool_input, "cwd": cwd or self.home}
        p = subprocess.run(
            [sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=e
        )
        return p.returncode, p.stderr

    def bash(self, command, cwd=None, env=None):
        return self.run_hook("Bash", {"command": command}, cwd=cwd, env=env)[0]

    # Typing into a session ----------------------------------------------------

    def test_typing_into_a_session_is_refused_however_herdr_is_named(self):
        for command in (
            "herdr agent prompt w2:p11 'go 3'",
            "herdr agent send-keys w2:p11 Enter",
            "herdr pane send-keys w2:p11 Enter",
            "herdr pane send-text w2:p11 'go 3'",
            "herdr pane run w2:p11 'go 3'",
            "$HERDR_BIN_PATH pane run w2:p11 'go 3'",
            "sh -c 'herdr pane run w2:p11 go'",
            "/opt/homebrew/bin/herdr agent prompt w2:p11 'go 3'",
            "$HERDR_BIN_PATH agent prompt w2:p11 'go 3'",
            '"${HERDR_BIN_PATH}" agent send-keys w2:p11 Enter',
            "$H agent prompt w2:p11 'go 3'",
            "\"herdr\" 'agent' \"prompt\" w2:p11 'go 3'",
            "herdr --session main agent prompt w2:p11 'go 3'",
            "cd /tmp && herdr agent prompt w2:p11 'go 3'",
            "X=1 env herdr agent prompt w2:p11 'go 3'",
            "sh -c \"herdr agent prompt w2:p11 'go 3'\"",
            "echo w2:p11 | xargs -I{} herdr agent prompt {} 'go 3'",
            "herdr agent prompt w2:p11 \"$(cat answer.txt)\"",
            "HERDR agent prompt w2:p11 x",
        ):
            code, err = self.run_hook("Bash", {"command": command})
            self.assertEqual(code, 2, command)
            self.assertIn("text typed into a session counts as the operator's; only the operator types there", err, command)

    def test_a_command_that_cannot_be_parsed_and_names_herdr_typing_is_refused(self):
        code, err = self.run_hook("Bash", {"command": "herdr agent prompt w2:p11 'go 3"})
        self.assertEqual(code, 2)
        self.assertIn("cannot parse", err)

    def test_reading_listing_and_focusing_panes_and_talk_about_typing_are_allowed(self):
        for command in (
            "herdr agent list --json",
            "herdr agent read w2:p11",
            "herdr agent focus w2:p11",
            "herdr agent get w2:p11",
            "herdr pane list",
            "herdr pane read w2:p11",
            "herdr workspace run-all",
            "npm run build && herdr pane list",
            "grep -rn 'herdr agent prompt' core/",
            "echo 'never run herdr agent send-keys'",
            "git commit -m 'Refuse herdr agent prompt from a tool call'",
            "herdr agent rename w2:p11 prompter",
            "python3 core/inbox.py --source prompt-notes",
        ):
            self.assertEqual(self.bash(command), 0, command)

    # Refused ----------------------------------------------------------------

    def test_write_tool_refused(self):
        code, err = self.run_hook("Write", {"file_path": self.answers + "/c2.json", "content": "{}"})
        self.assertEqual(code, 2)
        self.assertIn("answers", err)

    def test_edit_tools_refused(self):
        self.assertEqual(self.run_hook("Edit", {"file_path": self.answers + "/c1.json"})[0], 2)
        self.assertEqual(self.run_hook("MultiEdit", {"file_path": self.answers + "/c1.json"})[0], 2)
        self.assertEqual(self.run_hook("Write", {"file_path": self.answers + "/applied/c1.json"})[0], 2)

    def test_write_tool_case_and_dots_refused(self):
        self.assertEqual(self.run_hook("Write", {"file_path": self.inbox + "/x/../ANSWERS/c2.json"})[0], 2)

    def test_write_tool_through_symlink_refused(self):
        link = os.path.join(self.home, "link")
        os.symlink(self.answers, link)
        self.assertEqual(self.run_hook("Write", {"file_path": link + "/c2.json"})[0], 2)

    def test_redirect_refused(self):
        for cmd in (
            "echo '{}' > ~/.cache/herdr-inbox/answers/c2.json",
            "echo x >> $HOME/.cache/herdr-inbox/answers/c1.json",
            "echo x>${HOME}/.cache/herdr-inbox/answers/c2.json",
            "cat <<EOF > ~/.cache/herdr-inbox/answers/c2.json\n{}\nEOF",
            "printf x &> %s/c2.json" % self.answers,
            "echo x > ~/.cache/herdr-inbox/./answers/c2.json",
        ):
            self.assertEqual(self.bash(cmd), 2, cmd)

    def test_cp_tee_touch_refused(self):
        for cmd in (
            "cp /tmp/x.json ~/.cache/herdr-inbox/answers/c2.json",
            "cp /tmp/x.json ~/.cache/herdr-inbox/answers/",
            "echo x | tee ~/.cache/herdr-inbox/answers/c2.json",
            "touch ~/.cache/herdr-inbox/answers/c2.json",
            "rm ~/.cache/herdr-inbox/answers/c1.json",
            "ln -s /tmp/x ~/.cache/herdr-inbox/answers/c2.json",
            "dd if=/tmp/x of=%s/c2.json" % self.answers,
            "sed -i '' s/a/b/ ~/.cache/herdr-inbox/answers/c1.json",
        ):
            self.assertEqual(self.bash(cmd), 2, cmd)

    def test_mv_into_answers_refused(self):
        for cmd in (
            "mv /tmp/x.json ~/.cache/herdr-inbox/answers/c2.json",
            "mv /tmp/x.json ~/.cache/herdr-inbox/answers/",
            "mv ~/.cache/herdr-inbox/answers/applied/c1.json ~/.cache/herdr-inbox/answers/",
            "mv /tmp/x.json ~/.cache/herdr-inbox/answers/applied/",
            "mv ~/.cache/herdr-inbox/answers/*.json ~/.cache/herdr-inbox/answers/applied/",
            "mv -t ~/.cache/herdr-inbox/answers/applied ~/.cache/herdr-inbox/answers/c1.json",
            "mv ~/.cache/herdr-inbox/answers/failed ~/.cache/herdr-inbox/answers/applied/",
        ):
            self.assertEqual(self.bash(cmd), 2, cmd)

    def test_relative_paths_refused(self):
        self.assertEqual(self.bash("cd ~/.cache/herdr-inbox && echo x > answers/c2.json"), 2)
        self.assertEqual(self.bash("cd ~/.cache/herdr-inbox/answers && cp /tmp/x c2.json"), 2)
        self.assertEqual(self.bash("python3 -c 'open(\"c2.json\",\"w\")'", cwd=self.answers), 2)
        self.assertEqual(self.bash("echo x > c2.json", cwd=self.answers), 2)

    def test_interpreter_refused(self):
        cmd = "python3 -c \"import os; open(os.path.expanduser('~/.cache/herdr-inbox/answers/c2.json'),'w')\""
        self.assertEqual(self.bash(cmd), 2)
        self.assertEqual(self.bash("sh -c 'echo x > ~/.cache/herdr-inbox/answers/c2.json'"), 2)
        self.assertEqual(self.bash("D=~/.cache/herdr-inbox; echo x > $D/answers/c2.json"), 2)
        # Only the interpreter rule catches this one: no herdr-inbox/answers path in the text.
        cmd = "python3 -c \"import os; open(os.path.join(os.environ['HOME'], '.cache/herdr-inbox', 'answers', 'x'), 'w')\""
        self.assertEqual(self.bash(cmd), 2)

    def test_unresolvable_redirect_refused_with_its_own_reason(self):
        code, err = self.run_hook("Bash", {"command": 'ls > "$T/x"; grep herdr-inbox-ingest log'})
        self.assertEqual(code, 2)
        self.assertIn("can't resolve", err)
        self.assertNotIn("writes into", err)

    def test_xdg_cache_home(self):
        alt = os.path.join(self.home, "alt")
        os.makedirs(os.path.join(alt, "herdr-inbox", "answers"))
        env = {"XDG_CACHE_HOME": alt}
        self.assertEqual(self.run_hook("Write", {"file_path": alt + "/herdr-inbox/answers/c.json"}, env=env)[0], 2)
        self.assertEqual(self.bash("touch $XDG_CACHE_HOME/herdr-inbox/answers/c.json", env=env), 2)

    def test_bad_input_mentioning_inbox_fails_closed(self):
        p = subprocess.run(
            [sys.executable, HOOK], input="not json herdr-inbox", capture_output=True, text=True,
            env={"HOME": self.home},
        )
        self.assertEqual(p.returncode, 2)

    # Allowed ----------------------------------------------------------------

    def test_reads_allowed(self):
        for cmd in (
            "cat ~/.cache/herdr-inbox/answers/c1.json",
            "ls -la ~/.cache/herdr-inbox/answers/",
            "jq . ~/.cache/herdr-inbox/answers/c1.json",
            "find ~/.cache/herdr-inbox/answers -name '*.json'",
            "cat ~/.cache/herdr-inbox/answers/c1.json 2>/dev/null | jq -r .choice",
            "cat ~/.cache/herdr-inbox/answers/c1.json > /tmp/copy.json",
        ):
            self.assertEqual(self.bash(cmd), 0, cmd)
        self.assertEqual(self.run_hook("Read", {"file_path": self.answers + "/c1.json"})[0], 0)
        self.assertEqual(self.bash("ls", cwd=self.answers), 0)

    def test_move_to_applied_and_failed_allowed(self):
        for cmd in (
            "mv ~/.cache/herdr-inbox/answers/c1.json ~/.cache/herdr-inbox/answers/applied/",
            "mv ~/.cache/herdr-inbox/answers/c1.json ~/.cache/herdr-inbox/answers/applied/c1.json",
            "mv -f %s/c1.json %s/failed" % (self.answers, self.answers),
            "cd ~/.cache/herdr-inbox/answers && mv c1.json applied/",
            "mkdir -p ~/.cache/herdr-inbox/answers/applied",
        ):
            self.assertEqual(self.bash(cmd), 0, cmd)

    def test_named_source_answers_are_guarded(self):
        mine = os.path.join(self.inbox, "personal", "answers")
        os.makedirs(os.path.join(mine, "applied"))
        with open(os.path.join(mine, "p1.json"), "w") as f:
            f.write("{}\n")
        self.assertEqual(self.run_hook("Write", {"file_path": mine + "/p2.json"})[0], 2)
        for cmd in (
            "echo x > ~/.cache/herdr-inbox/personal/answers/p2.json",
            "cp /tmp/x ~/.cache/herdr-inbox/personal/answers/",
            "rm %s/p1.json" % mine,
            # a move must stay inside one source's answers/
            "mv %s/p1.json %s/applied/" % (mine, self.answers),
            "mv %s/c1.json %s/applied/" % (self.answers, mine),
        ):
            self.assertEqual(self.bash(cmd), 2, cmd)
        for cmd in (
            "mv ~/.cache/herdr-inbox/personal/answers/p1.json ~/.cache/herdr-inbox/personal/answers/applied/",
            "mkdir -p ~/.cache/herdr-inbox/personal/answers/failed",
            "cat ~/.cache/herdr-inbox/personal/answers/p1.json",
        ):
            self.assertEqual(self.bash(cmd), 0, cmd)
        self.assertEqual(self.run_hook("Write", {"file_path": self.inbox + "/personal/cards.json"})[0], 0)

    def test_unrelated_calls_allowed(self):
        self.assertEqual(self.bash("echo hi > /tmp/x && cp a b"), 0)
        self.assertEqual(self.bash("herdr-inbox-ingest < /tmp/cards.json"), 0)
        # names that only contain herdr-inbox or answers
        self.assertEqual(self.bash("python3 -c 'print(1)' herdr-inbox-ingest herdr-answers-guard.py"), 0)
        self.assertEqual(self.bash("ls > /tmp/x.txt; grep -v -E '/(herdr-inbox-ingest|herdr-answers-guard.py)' log"), 0)
        self.assertEqual(self.run_hook("Write", {"file_path": self.inbox + "/cards.json"})[0], 0)
        self.assertEqual(self.run_hook("Write", {"file_path": self.home + "/notes/answers/x.md"})[0], 0)


if __name__ == "__main__":
    unittest.main()
