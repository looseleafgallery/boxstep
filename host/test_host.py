"""End-to-end tests for boxstep-host. Run: python3 -m unittest host/test_host.py

Each test runs the real binary in a pseudo-terminal, as a terminal emulator would, with its
socket and state in a scratch folder. They are skipped when the binary has not been built:
`cd host && zig build` makes `host/zig-out/bin/boxstep-host`; BOXSTEP_HOST_BIN names another.
"""
import fcntl
import json
import os
import pty
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.environ.get("BOXSTEP_HOST_BIN") or os.path.join(HERE, "zig-out", "bin", "boxstep-host")
LEADER = b"\x02"  # ctrl-b: the next key is a command to the host
DETACH = LEADER + b"d"
# this checkout's `boxstep`, which the host runs for the threads view and the waiting count
CORE = os.path.join(os.path.dirname(HERE), "core", "boxstep.py")


class Window:
    """One `boxstep-host attach`, run in a pseudo-terminal of its own: a stand-in for a window.

    The host draws by sending only what changed, so the bytes that arrive are not the text on
    the screen. `screen()` gives the text: it has the host's own screen model (`boxstep-host
    screen`) read everything the window was sent, as a terminal emulator would.
    """

    def __init__(self, env, rows=24, cols=80, cwd=None):
        self.rows, self.cols = rows, cols
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            if cwd:
                os.chdir(cwd)
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            os.execve(BIN, [BIN, "attach"], env)
        self.seen = b""

    def type(self, text):
        os.write(self.fd, text)

    def resize(self, rows, cols):
        self.rows, self.cols = rows, cols
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def screen(self):
        """The rows of text the window shows now."""
        out = subprocess.run([BIN, "screen", str(self.rows), str(self.cols)], input=self.seen, capture_output=True)
        return out.stdout.decode("utf-8", "replace").split("\n")[:self.rows]

    def until(self, marker, wait=10):
        """Reads until the window shows `marker`, and returns its rows."""
        end = time.time() + wait
        while True:
            rows = self.screen()
            if marker in "\n".join(rows):
                return rows
            left = end - time.time()
            if left <= 0 or not select.select([self.fd], [], [], left)[0]:
                raise AssertionError("never showed %r; the window shows:\n%s" % (marker, "\n".join(rows)))
            try:
                got = os.read(self.fd, 65536)
            except OSError:  # the window's program has exited
                got = b""
            if not got:
                raise AssertionError("the client exited before %r; the window shows:\n%s" % (marker, "\n".join(rows)))
            self.seen += got

    def exit_code(self, wait=10):
        end = time.time() + wait
        while time.time() < end:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                os.close(self.fd)
                return os.waitstatus_to_exitcode(status)
            # keep reading, so the client is never stuck writing to a full terminal
            if select.select([self.fd], [], [], 0.05)[0]:
                try:
                    self.seen += os.read(self.fd, 65536)
                except OSError:
                    pass
        raise AssertionError("the client did not exit; the window shows:\n%s" % "\n".join(self.screen()))

    def close(self):
        """Closes the window without a word, as closing a terminal emulator does."""
        os.close(self.fd)
        os.waitpid(self.pid, 0)


@unittest.skipUnless(os.access(BIN, os.X_OK), "boxstep-host is not built: cd host && zig build")
class HostTest(unittest.TestCase):
    def setUp(self):
        # a short path: a socket's path has a small limit
        self.tmp = tempfile.mkdtemp(prefix="bxh", dir="/tmp")
        # `boxstep` on the PATH is this checkout's, so the host never runs another
        self.bin = os.path.join(self.tmp, "bin")
        os.mkdir(self.bin)
        os.symlink(CORE, os.path.join(self.bin, "boxstep"))
        self.env = {"PATH": self.bin + ":" + os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.tmp,
                    "XDG_STATE_HOME": self.tmp, "SHELL": "/bin/sh", "PS1": "ready$ ", "TERM": "xterm-256color"}
        self.sock = os.path.join(self.tmp, "boxstep", "host.sock")
        # the folder the first window is opened in: the first workspace is named for it
        self.work = os.path.join(self.tmp, "work")
        os.mkdir(self.work)
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            try:
                os.kill(window.pid, signal.SIGKILL)
                os.waitpid(window.pid, 0)
            except (OSError, ChildProcessError):
                pass
        # end the host by ending its shells, one exit for each terminal it may hold
        if os.path.exists(self.sock):
            last = Window(self.env)
            for _ in range(8):
                try:
                    last.type(b"\nexit\n")
                    last.exit_code(wait=0.4)
                    break
                except (AssertionError, OSError):
                    pass
            else:
                os.kill(last.pid, signal.SIGKILL)
                os.waitpid(last.pid, 0)
        # a program that does not take `exit`, such as the threads view, is hung up on instead
        if os.path.exists(self.sock):
            found = self.ctl("list")
            for t in [t for ws in found["workspaces"] for t in ws["terminals"]] if isinstance(found, dict) else []:
                try:
                    os.killpg(t["pid"], signal.SIGKILL)
                except OSError:
                    pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def window(self, **size):
        made = Window(self.env, cwd=self.work, **size)
        self.windows.append(made)
        return made

    def ctl(self, *words):
        """One call to the host. Returns its answer, or the words it refused with."""
        out = subprocess.run([BIN, "ctl", *words], env=self.env, capture_output=True, text=True, timeout=10)
        return json.loads(out.stdout) if out.returncode == 0 else out.stderr.strip()

    def detach(self, window):
        window.type(DETACH)
        self.assertEqual(window.exit_code(), 0)
        self.assertIn("[boxstep: detached]", "\n".join(window.screen()))

    # ---- one terminal

    def test_what_is_typed_reaches_the_shell_and_what_it_prints_comes_back(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo sum-$((40 + 2))\n")
        w.until("sum-42")

    def test_the_shell_is_told_which_terminal_it_is_in(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo id-$BOXSTEP_TERMINAL-\n")
        w.until("id-1-")

    def test_detaching_leaves_the_shell_running_and_attaching_finds_it_again(self):
        first = self.window()
        first.until("ready$")
        first.type(b"kept=still-here; echo pid-$$-\n")
        rows = first.until("\npid-")
        pid = [r for r in rows if r.startswith("pid-")][0].split("-")[1]
        self.detach(first)
        self.assertTrue(os.path.exists(self.sock))

        second = self.window()
        second.type(b"echo $kept-$$-\n")
        second.until("still-here-%s-" % pid)

    def test_closing_the_window_leaves_the_shell_running(self):
        first = self.window()
        first.until("ready$")
        first.type(b"kept=survived\n")
        first.until("kept=survived")
        first.close()
        self.windows.remove(first)

        second = self.window()
        second.type(b"echo $kept-again\n")
        second.until("survived-again")

    def test_when_the_last_shell_exits_the_client_is_told_and_the_host_goes(self):
        w = self.window()
        w.until("ready$")
        w.type(b"exit\n")
        self.assertEqual(w.exit_code(), 0)
        self.assertIn("[boxstep: the last terminal closed]", "\n".join(w.screen()))
        for _ in range(50):
            if not os.path.exists(self.sock):
                break
            time.sleep(0.05)
        self.assertFalse(os.path.exists(self.sock))

    def test_a_second_window_takes_over_from_the_first(self):
        first = self.window()
        first.until("ready$")
        second = self.window()
        self.assertEqual(first.exit_code(), 0)
        self.assertIn("[boxstep: another window attached]", "\n".join(first.screen()))
        second.type(b"echo second-$((1 + 1))\n")
        second.until("second-2")

    def test_the_shell_sees_the_windows_size_less_the_status_line(self):
        w = self.window()
        w.until("ready$")
        w.resize(33, 101)
        time.sleep(0.6)  # the client looks at its size a few times a second
        w.type(b"stty size\n")
        w.until("32 101")

    def test_a_terminal_id_is_not_given_twice(self):
        w = self.window()
        w.until("ready$")
        w.type(b"exit\n")
        w.exit_code()
        again = self.window()
        again.until("ready$")
        again.type(b"echo id-$BOXSTEP_TERMINAL-\n")
        again.until("id-2-")

    def test_a_second_host_on_the_same_socket_is_refused(self):
        w = self.window()
        w.until("ready$")
        out = subprocess.run([BIN, "serve"], env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(out.returncode, 1)
        self.assertIn("already running", out.stderr)
        w.type(b"echo alive-$((2 + 3))\n")
        w.until("alive-5")

    def test_attach_outside_a_terminal_is_refused(self):
        out = subprocess.run([BIN, "attach"], env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=10)
        self.assertEqual(out.returncode, 1)
        self.assertIn("needs a terminal", out.stderr)

    # ---- the screen is the host's

    def test_what_was_on_the_screen_is_shown_to_a_window_that_attaches(self):
        first = self.window()
        first.until("ready$")
        first.type(b"printf '\\033[31mred-%s\\033[m\\n' $((20 + 3))\n")
        first.until("red-23")
        self.detach(first)

        second = self.window()
        second.until("red-23")  # without typing anything
        self.assertIn(b"\x1b[0;31mred-23", second.seen)  # and in its colour

    def test_what_is_printed_while_no_window_is_attached_is_kept(self):
        first = self.window()
        first.until("ready$")
        first.type(b"(sleep 0.4; echo late-$((6 * 7))) &\n")
        self.detach(first)
        time.sleep(0.8)

        second = self.window()
        second.until("late-42")

    def test_the_window_gets_its_own_screen_back_when_the_client_leaves(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo in-the-host-$((1 + 1))\n")
        w.until("in-the-host-2")
        self.detach(w)
        # the host drew on the alternate screen, so none of it is left behind
        self.assertNotIn("in-the-host-2", "\n".join(w.screen()))

    def test_a_full_screen_program_is_shown_as_it_left_its_screen(self):
        first = self.window()
        first.until("ready$")
        # what an editor does: the other screen, a clear, text at a place, the cursor hidden
        first.type(b"printf '\\033[?1049h\\033[2J\\033[5;7Hfull-%s\\033[?25l\\033[?2004h' $((30 + 3)); sleep 30\n")
        first.until("full-33")
        self.assertIn(b"\x1b[?2004h", first.seen)  # what the program switched on, the window's terminal got
        self.detach(first)
        self.assertIn(b"\x1b[?2004l", first.seen.split(b"\x1b[?2004h")[-1])  # and it is off again on leaving

        second = self.window()
        rows = second.until("full-33")
        self.assertEqual(rows[4], "      full-33")  # on row 5, from column 7
        self.assertNotIn("ready$", "\n".join(rows[:-1]))  # the shell's own screen is under it, not on it
        self.assertIn(b"\x1b[?2004h", second.seen)
        self.assertFalse(second.seen.rstrip(b"\x1b[?2026l").endswith(b"\x1b[?25h"))  # the cursor stays hidden
        second.type(b"\x03")  # ctrl-c ends the sleep
        second.type(b"echo back-$((4 + 4))\n")
        second.until("back-8")

    def test_a_window_of_another_size_gets_the_screen_cut_to_fit(self):
        first = self.window(rows=24, cols=80)
        first.until("ready$")
        first.type(b"echo wide-$((1 + 1))-and-a-long-tail-of-text-past-the-thirtieth-column\n")
        first.until("wide-2-and")
        self.detach(first)

        second = self.window(rows=12, cols=30)
        rows = second.until("wide-2-and-a-long-tail-of-te")
        self.assertNotIn("thirtieth", "\n".join(rows))
        second.type(b"stty size\n")
        second.until("11 30")

    # ---- several terminals

    def test_the_status_line_lists_the_terminals_and_the_keys(self):
        w = self.window()
        rows = w.until("^B")
        self.assertTrue(rows[-1].startswith(" work  1 sh "), rows[-1])
        self.assertIn("c new", rows[-1])
        w.type(LEADER + b"c")
        rows = w.until(" 2 sh ")
        self.assertTrue(rows[-1].startswith(" work  1 sh  2 sh "), rows[-1])

    def test_a_new_terminal_is_another_shell_and_the_first_is_still_there(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo one-$BOXSTEP_TERMINAL-$((1 + 1))\n")
        w.until("one-1-2")
        w.type(LEADER + b"c")
        rows = w.until(" 2 sh ")
        self.assertNotIn("one-1-2", "\n".join(rows))  # a screen of its own
        w.type(b"echo two-$BOXSTEP_TERMINAL-$((2 + 2))\n")
        w.until("two-2-4")

        w.type(LEADER + b"p")
        rows = w.until("one-1-2")
        self.assertNotIn("two-2-4", "\n".join(rows))
        w.type(LEADER + b"n")
        w.until("two-2-4")
        w.type(LEADER + b"1")
        w.until("one-1-2")
        w.type(LEADER + b"9")  # there is no ninth: nothing happens
        w.type(b"echo still-$BOXSTEP_TERMINAL-$((3 + 3))\n")
        w.until("still-1-6")

    def test_a_terminal_out_of_view_keeps_running_and_its_output_is_there_on_return(self):
        w = self.window()
        w.until("ready$")
        w.type(b"(sleep 0.5; echo behind-$((5 + 5))) &\n")
        w.type(LEADER + b"c")
        w.until(" 2 sh ")
        time.sleep(0.9)
        self.assertNotIn("behind-10", "\n".join(w.screen()))
        w.type(LEADER + b"1")
        w.until("behind-10")

    def test_when_a_terminal_closes_the_one_beside_it_comes_into_view(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo first-$((7 + 1))\n")
        w.until("first-8")
        w.type(LEADER + b"c")
        w.until(" 2 sh ")
        w.type(b"exit\n")
        rows = w.until("first-8")
        self.assertNotIn(" 2 sh ", rows[-1])
        w.type(b"echo alive-$((8 + 1))\n")
        w.until("alive-9")

    def test_the_leader_twice_types_it_and_a_key_that_is_no_command_does_nothing(self):
        w = self.window()
        w.until("ready$")
        w.type(b"cat -v\n")
        time.sleep(0.3)
        w.type(LEADER + b"z" + b"a" + LEADER + LEADER + b"b\n")
        w.until("a^Bb")
        self.assertNotIn("z", "\n".join(w.screen()[:-1]).replace("ready$ cat -v", ""))
        w.type(b"\x04")  # the end of cat's input
        w.type(b"echo after-$((6 + 6))\n")
        w.until("after-12")

    def test_terminals_survive_a_detach(self):
        first = self.window()
        first.until("ready$")
        first.type(LEADER + b"c")
        first.until(" 2 sh ")
        first.type(b"echo here-$BOXSTEP_TERMINAL-$((9 + 1))\n")
        first.until("here-2-10")
        self.detach(first)

        second = self.window()
        rows = second.until("here-2-10")  # the terminal that was in view still is
        self.assertTrue(rows[-1].startswith(" work  1 sh  2 sh "), rows[-1])

    # ---- workspaces

    def test_the_first_workspace_is_the_folder_the_window_was_opened_in(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo in-$BOXSTEP_WORKSPACE-$(basename $BOXSTEP_WORKSPACE_FOLDER)-$(basename $PWD)\n")
        w.until("in-work-work-work")
        found = self.ctl("list")
        self.assertEqual([ws["name"] for ws in found["workspaces"]], ["work"])
        self.assertEqual(found["workspaces"][0]["folder"], os.path.realpath(self.work))
        self.assertEqual([t["id"] for t in found["workspaces"][0]["terminals"]], [1])
        self.assertEqual(found["view"], 1)

    def test_a_workspace_is_made_by_a_call_with_a_shell_in_its_folder(self):
        w = self.window()
        w.until("ready$")
        other = os.path.join(self.tmp, "api")
        os.mkdir(other)
        made = self.ctl("workspace", "api", other)
        self.assertEqual(made, {"workspace": "api", "terminal": 2, "created": True})
        rows = w.until(" api  1 sh ")  # it comes into view
        self.assertIn("+1", rows[-1])  # and the status line says there is another
        w.type(b"echo here-$BOXSTEP_WORKSPACE-$(basename $PWD)\n")
        w.until("here-api-api")
        # asking again goes to it and makes nothing
        w.type(LEADER + b"w")
        w.until(" work  1 sh ")
        self.assertEqual(self.ctl("workspace", "api", other), {"workspace": "api", "terminal": 2, "created": False})
        w.until(" api  1 sh ")

    def test_terminals_are_numbered_and_stepped_through_inside_their_workspace(self):
        w = self.window()
        w.until("ready$")
        other = os.path.join(self.tmp, "api")
        os.mkdir(other)
        w.type(LEADER + b"c")
        w.until(" work  1 sh  2 sh ")
        self.ctl("workspace", "api", other)
        w.until(" api  1 sh ")
        w.type(LEADER + b"c")
        w.until(" api  1 sh  2 sh ")
        w.type(b"echo mark-$BOXSTEP_TERMINAL-$((1 + 1))\n")
        w.until("mark-4-2")
        w.type(LEADER + b"n")  # round to api's first, not on to another workspace
        w.type(b"echo mark-$BOXSTEP_TERMINAL-$((2 + 1))\n")
        w.until("mark-3-3")
        w.type(LEADER + b"W")  # the workspace before, at the terminal that was last in view there
        w.until(" work  1 sh  2 sh ")
        w.type(b"echo mark-$BOXSTEP_TERMINAL-$((3 + 1))\n")
        w.until("mark-2-4")
        w.type(LEADER + b"w" + LEADER + b"2")
        w.type(b"echo mark-$BOXSTEP_TERMINAL-$((4 + 1))\n")
        w.until("mark-4-5")

    def test_a_workspace_goes_when_its_last_terminal_closes(self):
        w = self.window()
        w.until("ready$")
        other = os.path.join(self.tmp, "api")
        os.mkdir(other)
        self.ctl("workspace", "api", other)
        w.until(" api  1 sh ")
        w.type(b"exit\n")
        rows = w.until(" work  1 sh ")
        self.assertNotIn("+1", rows[-1])
        self.assertEqual([ws["name"] for ws in self.ctl("list")["workspaces"]], ["work"])

    def test_a_call_can_open_a_terminal_running_a_program_and_bring_one_into_view(self):
        w = self.window()
        w.until("ready$")
        made = self.ctl("open", "work", "--", "sh", "-c", "echo ran-$BOXSTEP_WORKSPACE-$((5 + 5)); exec cat")
        self.assertEqual(made, {"terminal": 2})
        rows = w.until("ran-work-10")
        self.assertTrue(rows[-1].startswith(" work  1 sh  2 sh "), rows[-1])
        self.assertEqual(self.ctl("view", "1"), {})
        w.type(b"echo first-$((6 + 6))\n")
        w.until("first-12")
        found = self.ctl("list")
        self.assertEqual(found["view"], 1)
        self.assertEqual([t["name"] for t in found["workspaces"][0]["terminals"]], ["sh", "sh"])
        self.ctl("view", "2")
        w.type(b"\x04")  # the end of cat's input closes that terminal
        w.until("first-12")

    def test_a_call_notes_the_agent_session_a_terminal_holds(self):
        w = self.window()
        w.until("ready$")
        self.assertEqual(self.ctl("agent", "1", "session-abc"), {})
        self.assertEqual(self.ctl("list")["workspaces"][0]["terminals"][0]["session"], "session-abc")
        self.assertEqual(self.ctl("agent", "1"), {})
        self.assertIsNone(self.ctl("list")["workspaces"][0]["terminals"][0]["session"])

    # ---- what an agent is doing

    def status(self, terminal=0, workspace=0):
        t = self.ctl("list")["workspaces"][workspace]["terminals"][terminal]
        return t["status"], t["guessed"]

    def agent(self):
        """A window whose terminal holds a session, with a program in it that swallows keys."""
        w = self.window()
        w.until("ready$")
        w.type(b"cat > /dev/null\n")
        self.assertEqual(self.ctl("agent", "1", "s1"), {})
        return w

    def leave(self, w):
        w.type(b"\x03")
        w.until("^C")  # a ctrl-c throws away what was typed with it
        w.type(b"echo left-$((1 + 1))\n")
        w.until("left-2")

    def test_a_status_is_kept_listed_and_shown_on_the_status_line(self):
        w = self.agent()
        self.assertEqual(self.status(), ("unknown", False))
        self.assertNotIn("unknown", w.screen()[-1])
        for said in ("working", "blocked", "idle"):
            self.assertEqual(self.ctl("status", "1", "s1", said), {})
            self.assertEqual(self.status(), (said, False))
            w.until(" 1 sh %s " % said)
        self.leave(w)

    def test_a_status_for_another_session_or_no_such_status_is_refused(self):
        w = self.agent()
        self.assertIn("does not hold that session", self.ctl("status", "1", "other", "working"))
        self.assertIn("working, blocked, idle or unknown", self.ctl("status", "1", "s1", "dancing"))
        self.assertIn("no terminal with that id", self.ctl("status", "9", "s1", "idle"))
        self.assertEqual(self.status(), ("unknown", False))
        self.leave(w)

    def test_esc_to_a_working_agent_is_a_guess_that_it_is_idle_until_a_hook_says(self):
        w = self.agent()
        self.ctl("status", "1", "s1", "working")
        w.type(b"abc")  # typing while it works says nothing
        w.until("abc")
        self.assertEqual(self.status(), ("working", False))
        w.type(b"\x1b")
        w.until(" 1 sh idle? ")
        self.assertEqual(self.status(), ("idle", True))
        self.ctl("status", "1", "s1", "working")  # the next hook is believed over the guess
        self.assertEqual(self.status(), ("working", False))
        self.leave(w)

    def test_a_key_to_a_blocked_agent_is_a_guess_that_its_question_was_answered(self):
        w = self.agent()
        self.ctl("status", "1", "s1", "blocked")
        w.type(b"\x1b[B")  # an arrow only moves between the answers
        w.until("^[[B")
        self.assertEqual(self.status(), ("blocked", False))
        w.type(b"\r")
        w.until(" 1 sh working? ")
        self.assertEqual(self.status(), ("working", True))
        self.ctl("status", "1", "s1", "blocked")
        w.type(b"\x1b")  # esc declines
        w.until(" 1 sh idle? ")
        self.leave(w)

    def test_keys_to_a_terminal_with_no_agent_guess_nothing(self):
        w = self.window()
        w.until("ready$")
        w.type(b"cat > /dev/null\n")
        w.type(b"\x1b")
        self.assertEqual(self.status(), ("unknown", False))
        self.leave(w)

    def test_a_new_session_in_a_terminal_starts_with_no_status(self):
        w = self.agent()
        self.ctl("status", "1", "s1", "working")
        self.ctl("agent", "1", "s2")
        self.assertEqual(self.status(), ("unknown", False))
        self.leave(w)

    def test_an_agent_blocked_in_a_workspace_out_of_view_is_counted_on_the_status_line(self):
        w = self.agent()
        self.ctl("status", "1", "s1", "blocked")
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        self.ctl("workspace", "other", other)
        w.until(" other  1 sh  +1 (1 blocked)")
        self.ctl("status", "1", "s1", "idle")
        w.type(b"echo x-$((2 + 3))\n")
        w.until("x-5")
        self.assertNotIn("blocked", w.screen()[-1])
        w.type(b"exit\n")
        w.until(" work ")
        self.leave(w)

    # ---- calls that do what a key does, for the rest of boxstep

    def ids(self, workspace=0):
        return [t["id"] for t in self.ctl("list")["workspaces"][workspace]["terminals"]]

    def test_a_terminal_opened_hidden_runs_out_of_view(self):
        w = self.window()
        w.until("ready$")
        made = self.ctl("open", "work", "hidden", "--", "sh", "-c", "echo secret-$((3 * 3)); sleep 30")
        self.assertEqual(made, {"terminal": 2})
        w.until(" work  1 sh  2 sh")
        self.assertNotIn("secret-9", "\n".join(w.screen()))
        self.assertEqual(self.ctl("list")["view"], 1)
        self.assertIn("secret-9", self.ctl("read", "2")["text"])
        self.assertEqual(self.ctl("close", "2"), {})
        w.type(b"echo back-$((5 + 5))\n")
        w.until("back-10")

    def test_a_workspace_made_hidden_is_there_and_not_in_view(self):
        w = self.window()
        w.until("ready$")
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        made = self.ctl("workspace", "other", other, "hidden")
        self.assertEqual((made["workspace"], made["created"]), ("other", True))
        w.until(" work  1 sh  +1")
        self.assertEqual(self.ctl("list")["view"], 1)
        w.type(LEADER + b"w")
        w.until(" other  1 sh")
        w.type(b"exit\n")
        w.until(" work  1 sh")

    def test_closing_a_terminal_hangs_up_on_its_program_and_the_terminal_goes(self):
        w = self.window()
        w.until("ready$")
        w.type(LEADER + b"c")
        w.until(" 2 sh")
        w.type(b"sleep 300\n")
        self.assertEqual(self.ctl("close", "2"), {})
        w.until(" work  1 sh   ")
        self.assertEqual(self.ids(), [1])
        self.assertIn("no terminal with that id", self.ctl("close", "2"))

    def test_text_sent_to_a_terminal_is_typed_there(self):
        w = self.window()
        w.until("ready$")
        self.assertEqual(self.ctl("send", "1", "echo sent-$((6 * 7))"), {})
        w.until("echo sent-$((6 * 7))")
        self.assertNotIn("sent-42", "\n".join(w.screen()))  # nothing was added: no enter
        self.assertEqual(self.ctl("send", "1", "\r"), {})
        w.until("sent-42")

    def test_reading_a_terminal_gives_its_last_lines_scrollback_first(self):
        w = self.window(rows=6, cols=40)
        w.until("ready$")
        w.type(b"for i in 1 2 3 4 5 6 7 8 9; do echo line-$i; done\n")
        w.until("line-9")
        text = self.ctl("read", "1")["text"]
        lines = text.split("\n")
        at = lines.index("line-1")  # after the command, which is wider than the window
        self.assertEqual(lines[at:at + 9], ["line-%d" % i for i in range(1, 10)])
        self.assertEqual(lines[-2:], ["ready$", ""])  # ends at the last row written
        self.assertEqual(self.ctl("read", "1", "3")["text"], "line-8\nline-9\nready$\n")
        self.assertIn("is a number", self.ctl("read", "1", "many"))

    # ---- the surface adapter the Python core uses, against the real host

    def surface(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "boxstep_surface", os.path.join(os.path.dirname(HERE), "adapters", "boxstep", "adapter.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        # as a program in terminal 1 would see it
        return mod, dict(self.env, BOXSTEP_HOST_BIN=BIN, BOXSTEP_TERMINAL="1", BOXSTEP_WORKSPACE="work",
                         BOXSTEP_WORKSPACE_FOLDER=self.work)

    def test_the_adapter_opens_goes_to_reads_and_closes_terminals(self):
        w = self.window()
        w.until("ready$")
        surface, env = self.surface()
        pane, why = surface.open_terminal(env)
        self.assertEqual((pane, why), ("2", None))
        w.until(" 1 sh  2 sh")
        self.assertEqual(self.ctl("list")["view"], 2)  # shown
        made, why = surface.open_terminal_beside(env, "1")
        self.assertEqual((made, why), ({"pane": "3", "id": "3"}, None))
        self.assertEqual(self.ctl("list")["view"], 2)  # not shown
        self.assertEqual(surface.terminal_ids(env), ["1", "2", "3"])
        self.assertIsNone(surface.focus(env, "3"))
        w.type(b"echo here-$BOXSTEP_TERMINAL-$((2 + 2))\n")
        w.until("here-3-4")
        text, why = surface.read(env, "3")
        self.assertIn("here-3-4", text)
        self.assertIsNone(surface.close(env, "3"))
        self.assertIsNone(surface.close(env, "2"))
        self.assertEqual(surface.terminal_ids(env), ["1"])
        self.assertIn("no terminal with that id", surface.focus(env, "9"))
        self.assertIn("no terminal with that id", surface.read(env, "9")[1])

    def test_the_adapter_says_when_a_terminal_will_not_close(self):
        w = self.window()
        w.until("ready$")
        surface, env = self.surface()
        self.ctl("open", "work", "hidden", "--", "sh", "-c", "trap '' HUP; echo deaf; while :; do sleep 1; done")
        w.until(" 2 sh")
        end = time.time() + 5
        while "deaf" not in self.ctl("read", "2")["text"] and time.time() < end:  # its trap is set
            time.sleep(0.05)
        self.assertEqual(surface.close(env, "2"), "2 was told to end and is still running")
        pid = [t["pid"] for t in self.ctl("list")["workspaces"][0]["terminals"] if t["id"] == 2][0]
        os.killpg(pid, signal.SIGKILL)
        w.until(" work  1 sh   ")

    def test_the_adapter_delivers_a_line_to_an_agent_and_not_to_one_that_is_blocked(self):
        w = self.window()
        w.until("ready$")
        surface, env = self.surface()
        self.ctl("agent", "1", "s1")
        self.assertIsNone(surface.deliver(env, "1", "echo got-$((8 * 8))"))
        w.until("got-64")
        self.ctl("status", "1", "s1", "blocked")
        self.assertEqual(surface.deliver(env, "1", "echo no"), "the agent in 1 is waiting on a prompt of its own: answer that first")

    def test_the_adapter_starts_an_agent_in_a_workspace_of_its_own_and_shows_it(self):
        w = self.window()
        w.until("ready$")
        surface, env = self.surface()
        site = os.path.join(self.tmp, "site")
        os.mkdir(site)
        pane, why = surface.start_agent(env, "sh", ["-c", "echo agent-in-$BOXSTEP_WORKSPACE-$(basename $PWD); exec sh"], site, "dev-site")
        self.assertEqual((pane, why), ("2", None))
        w.until("agent-in-dev-site-site")
        w.until(" dev-site  1 sh  +1")
        # a second agent of that name in that folder joins the workspace
        pane, why = surface.start_agent(env, "sh", [], site, "dev-site")
        self.assertEqual((pane, why), ("3", None))
        w.until(" dev-site  1 sh  2 sh  +1")
        # and one in another folder is told where the name is taken
        pane, why = surface.start_agent(env, "sh", [], self.work, "dev-site")
        self.assertIsNone(pane)
        self.assertIn("the workspace dev-site is in %s" % os.path.realpath(site), why)
        w.type(b"exit\n")
        w.until(" dev-site  1 sh  +1")
        w.type(b"exit\n")
        w.until(" work  1 sh")

    def test_an_agent_that_cannot_be_run_is_said_and_nothing_is_shown(self):
        w = self.window()
        w.until("ready$")
        surface, env = self.surface()
        pane, why = surface.start_agent(env, "no-such-program-here", [], self.work, "dev")
        self.assertEqual((pane, why), (None, "dev did not start: no-such-program-here ended at once"))
        self.assertEqual(self.ctl("list")["view"], 1)
        self.assertEqual(len(self.ctl("list")["workspaces"]), 1)

    # ---- a host replaced by a new one, with its terminals kept

    def test_an_upgrade_keeps_every_terminal_its_screen_and_the_window(self):
        w = self.window(rows=8, cols=90)
        w.until("ready$")
        w.type(b"KEPT=still-here; for i in 1 2 3 4 5 6 7 8 9; do echo old-$i; done\n")
        w.until("old-9")
        self.ctl("agent", "1", "s1")
        self.ctl("status", "1", "s1", "working")
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        self.ctl("workspace", "other", other, "hidden", "--", "sh", "-c", "echo in-other; exec sh")
        w.type(LEADER + b"c")
        w.until(" 2 sh")
        w.type(b"printf '\\033[?1049h\\033[2;3H\\033[1;32mfull-screen\\033[m'; cat\n")  # as an editor would be
        w.until("full-screen")
        before = self.ctl("list")
        shown = w.until("full-screen")

        self.assertEqual(self.ctl("upgrade"), {"upgraded": True, "version": subprocess.run(
            [BIN, "version"], capture_output=True, text=True).stdout.strip()})
        self.assertEqual(self.ctl("list"), before)  # the same terminals, programs, workspaces, session and status
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "boxstep", "host.resume")))
        w.type(b"typed-after")  # the window is still attached, and its keys still arrive
        rows = w.until("typed-after")
        self.assertEqual(rows[1], shown[1] + "typed-after")  # the alternate screen came across, cursor and all
        self.assertEqual(rows[-1], shown[-1])
        w.type(b"\x03")
        w.until("^C")
        w.type(b"printf '\\033[?1049l'; exit\n")
        w.until(" work  1 sh working  +1")  # back on its workspace's other terminal, not the other workspace's
        w.type(b"echo $KEPT-$((2 * 21))\n")  # the same shell, not a new one
        w.until("still-here-42")
        text = self.ctl("read", "1")["text"]
        self.assertIn("old-1\nold-2\nold-3", text)  # its scrollback too
        self.assertIn("in-other", self.ctl("read", "2")["text"])  # the one opened out of view
        w.type(LEADER + b"c")  # and the host goes on as a host
        w.until(" 2 sh")
        w.type(b"exit\n")
        w.until("still-here-42")

    def test_an_upgrade_with_no_window_attached_is_found_as_it_was_left(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo before-$((3 + 4))\n")
        w.until("before-7")
        self.detach(w)
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)  # and again, from the new one
        back = self.window()
        back.until("before-7")
        back.type(b"echo after-$((5 + 4))\n")
        back.until("after-9")

    def test_an_upgrade_to_something_that_cannot_take_over_changes_nothing(self):
        w = self.window()
        w.until("ready$")
        self.assertIn("not a program this host can run", self.ctl("upgrade", os.path.join(self.tmp, "nothing")))
        self.assertIn("not a program this host can run", self.ctl("upgrade", "boxstep-host"))
        false = shutil.which("false")
        self.assertIn("could not read what this host wrote: nothing was changed", self.ctl("upgrade", false))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "boxstep", "host.resume")))
        w.type(b"echo fine-$((6 + 6))\n")
        w.until("fine-12")
        self.assertEqual(self.ids(), [1])

    def test_calls_the_host_cannot_do_are_refused_with_the_reason(self):
        w = self.window()
        w.until("ready$")
        self.assertIn("no workspace of that name", self.ctl("open", "nowhere"))
        self.assertIn("no terminal with that id", self.ctl("view", "99"))
        self.assertIn("must be a full path to one that exists", self.ctl("workspace", "x", os.path.join(self.tmp, "missing")))
        self.assertIn("letters, digits", self.ctl("workspace", "two words", self.work))
        self.assertIn("does not know that call", self.ctl("dance"))
        w.type(b"echo fine-$((7 + 7))\n")  # and none of it disturbed the window
        w.until("fine-14")

    def test_a_call_with_no_host_says_so_and_starts_none(self):
        self.assertEqual(self.ctl("list"), "boxstep-host: no host is running")
        self.assertFalse(os.path.exists(self.sock))

    def test_making_a_workspace_starts_a_host_that_a_window_then_finds(self):
        made = self.ctl("workspace", "api", self.work, "--", "sh", "-c", "echo started-$((8 + 8)); exec sh")
        self.assertEqual(made, {"workspace": "api", "terminal": 1, "created": True})
        w = self.window()
        rows = w.until("started-16")
        self.assertTrue(rows[-1].startswith(" api  1 sh "), rows[-1])

    # ---- the threads view and what waits on the operator

    def boxstep(self, *args, stdin=None, session=None):
        env = dict(self.env, **({"CLAUDE_CODE_SESSION_ID": session} if session else {}))
        out = subprocess.run([sys.executable, CORE, *args], input=stdin, capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def hook(self, session, role, event, **more):
        self.boxstep("hook", "claude-code", stdin=json.dumps(dict(
            {"hook_event_name": event, "session_id": session, "agent_type": role}, **more)))

    def propose(self, session, card):
        return self.boxstep("propose", stdin=json.dumps(card), session=session).split("#")[1].strip()

    def store(self):
        """Two instances: dev with two threads waiting, one ruled and one blocked on another
        thread, and ops with one waiting. Three wait on the operator."""
        self.hook("s1", "dev", "SessionStart", source="startup")
        self.hook("o1", "ops", "SessionStart", source="startup")
        self.propose("s1", {"question": "Ship the first thing?"})
        self.propose("s1", {"question": "Ship the second thing?"})
        ruled = self.propose("s1", {"kind": "go", "action": "merge the ruled thing"})
        self.hook("s1", "dev", "UserPromptSubmit", prompt="go %s" % ruled)
        blocked = self.propose("s1", {"question": "Ship the blocked thing?"})
        self.boxstep("blocked", blocked, "--by", "1", session="s1")
        self.propose("o1", {"question": "Scale the ops thing?"})

    def until_gone(self, window, marker, wait=10):
        """Reads until the window no longer shows `marker` anywhere, and returns its rows."""
        end = time.time() + wait
        while marker in "\n".join(window.screen()):
            if time.time() > end:
                raise AssertionError("still shows %r:\n%s" % (marker, "\n".join(window.screen())))
            if select.select([window.fd], [], [], 0.1)[0]:
                window.seen += os.read(window.fd, 65536)
        return window.screen()

    def threads_view(self):
        """The id of the terminal running the threads view, as `ctl list` says, or None."""
        return self.ctl("list")["threads"]

    def test_the_status_line_counts_what_waits_on_you_in_every_workspace(self):
        self.store()
        w = self.window(rows=24, cols=80)
        w.until("ready$")
        w.type(LEADER + b"c")
        rows = w.until(" 3 waiting")
        self.assertTrue(rows[-1].startswith(" work  1 sh  2 sh "), rows[-1])
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        self.ctl("workspace", "other", other)
        w.type(LEADER + b"c")
        rows = w.until(" other  1 sh  2 sh ")
        self.assertIn(" 3 waiting", rows[-1])

    def test_the_count_follows_the_store_with_no_key_pressed(self):
        self.store()
        w = self.window()
        w.until(" 3 waiting")
        n = self.propose("s1", {"question": "One more thing?"})
        w.until(" 4 waiting", wait=5)
        self.boxstep("drop", n, stdin="", session="s1")
        w.until(" 3 waiting", wait=5)

    def test_with_nothing_waiting_the_status_line_says_nothing_of_waiting(self):
        w = self.window()
        w.until("ready$")
        time.sleep(2.5)  # the host has asked an empty store at least once
        self.assertNotIn("waiting", w.screen()[-1])
        self.hook("s1", "dev", "SessionStart", source="startup")
        go = self.propose("s1", {"kind": "go", "action": "push it"})
        held = self.propose("s1", {"question": "Held?"})
        w.until(" 2 waiting")
        self.hook("s1", "dev", "UserPromptSubmit", prompt="go %s" % go)
        self.boxstep("blocked", held, "--by", go, session="s1")
        rows = self.until_gone(w, "waiting")  # one ruled and one blocked: nothing waits
        self.assertTrue(rows[-1].startswith(" work  1 sh "), rows[-1])

    def test_ctrl_b_t_shows_the_threads_view_from_any_workspace(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(LEADER + b"t")
        rows = w.until("Ship the first thing?")
        self.assertIn("Scale the ops thing?", "\n".join(rows))
        self.assertTrue(rows[-1].startswith(" threads  3 waiting "), rows[-1])
        w.type(LEADER + b"t")
        w.until(" work  1 sh ")
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        self.ctl("workspace", "other", other)
        w.until(" other  1 sh ")
        w.type(LEADER + b"t")
        w.until("Ship the first thing?")

    def test_leaving_the_threads_view_returns_to_the_terminal_it_opened_over(self):
        self.store()
        w = self.window()
        w.until("ready$")
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        self.ctl("workspace", "other", other)
        w.type(LEADER + b"c")
        w.until(" other  1 sh  2 sh ")
        w.type(b"echo mark-$BOXSTEP_TERMINAL-$((3 + 4))\n")
        w.until("mark-3-7")
        before = w.until("3 waiting")
        for leave in (b"q", LEADER + b"t"):
            w.type(LEADER + b"t")
            w.until("Ship the first thing?")
            w.type(leave)
            rows = self.until_gone(w, "Ship the first thing?")
            self.assertEqual(rows[:-1], before[:-1])
            self.assertEqual(rows[-1], before[-1])
            self.assertEqual(self.ctl("list")["view"], 3)

    def test_there_is_never_more_than_one_threads_view(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(LEADER + b"c")
        w.until(" 1 sh  2 sh ")
        for key in (b"1", b"2", b"1"):
            w.type(LEADER + key)
            w.type(LEADER + b"t")
            w.until("Ship the first thing?")
            views = [t for ws in self.ctl("list")["workspaces"] for t in ws["terminals"] if t["name"] == "boxstep"]
            self.assertLessEqual(len(views), 1, views)
            self.assertEqual(self.threads_view(), self.ctl("list")["view"])
            w.type(LEADER + b"t")
            self.until_gone(w, "Ship the first thing?")
        w.type(LEADER + b"t")
        w.until("Ship the first thing?")
        w.type(b"q")
        self.until_gone(w, "Ship the first thing?")
        end = time.time() + 5
        while self.ids() != [1, 2] and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(self.ids(), [1, 2])
        self.assertIsNone(self.threads_view())

    def test_going_anywhere_else_from_the_threads_view_closes_it(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(LEADER + b"t")
        w.until("Ship the first thing?")
        w.type(LEADER + b"c")
        rows = w.until(" work  1 sh  2 sh ")
        self.assertNotIn("Ship the first thing?", "\n".join(rows))
        self.assertIsNone(self.threads_view())
        end = time.time() + 5
        while self.ids() != [1, 3] and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(self.ids(), [1, 3])

    def test_the_threads_views_own_keys_work_in_the_host(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(LEADER + b"t")
        w.until("Ship the first thing?")
        # The rows, as the view ranks them: dev#1 (it holds up dev#4), then dev#2, then ops#1.
        # j j k lands on the second row only when both keys arrive: without j it would be the
        # first, without k the third.
        w.type(b"jjk\r")
        rows = w.until("a answers it from here")
        self.assertTrue(rows[0].startswith(":threads  dev#2"), rows[0])
        shown = "\n".join(rows)
        self.assertIn("Ship the second thing?", shown)
        self.assertNotIn("Ship the first thing?", shown)
        self.assertNotIn("Scale the ops thing?", shown)
        # ctrl-b ctrl-b leaves no leader waiting: the q after it reaches the view and quits it.
        # Were the second ctrl-b taken as the leader, q would be a host command, and do nothing.
        w.type(LEADER + LEADER + b"q")
        self.until_gone(w, "a answers it from here")
        self.assertIsNone(self.threads_view())

    def test_ctrl_b_twice_types_a_ctrl_b_into_the_threads_views_terminal(self):
        # The view ignores a ctrl-b, so a stand-in for it shows what its terminal receives.
        stand_in = os.path.join(self.tmp, "stand-in")
        os.mkdir(stand_in)
        with open(os.path.join(stand_in, "boxstep"), "w") as f:
            f.write('#!/bin/sh\nif [ "$1" = ui ]; then exec cat -v; fi\nexec %s "$@"\n' % CORE)
        os.chmod(os.path.join(stand_in, "boxstep"), 0o755)
        self.env["PATH"] = stand_in + ":/usr/bin:/bin"
        w = self.window()
        w.until("ready$")
        w.type(LEADER + b"t")
        end = time.time() + 5
        while self.threads_view() is None and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(self.threads_view(), self.ctl("list")["view"])
        w.type(LEADER + LEADER + b"arrived\r")
        w.until("^Barrived")
        self.assertEqual(self.threads_view(), self.ctl("list")["view"])  # and the host did nothing with it

    def test_looking_back_is_not_started_over_the_threads_view(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(b"echo under-$((2 + 9))\n")
        w.until("under-11")
        w.type(LEADER + b"t")
        w.until("Ship the first thing?")
        w.type(LEADER + b"[")
        time.sleep(0.3)
        self.assertNotIn("looking back", w.screen()[-1])
        w.type(b"q")  # reaches the view, which quits
        rows = w.until("under-11")
        self.assertTrue(rows[-1].startswith(" work  1 sh "), rows[-1])

    def host_log(self):
        try:
            with open(os.path.join(self.tmp, "boxstep", "host.log")) as f:
                return f.read()
        except FileNotFoundError:
            return ""

    def counted(self, waiting="exec %s waiting" % CORE):
        """Puts a `boxstep` first on the PATH that notes each `boxstep waiting` the host starts,
        then runs `waiting` (by default this checkout's). Returns how many have started so far."""
        wrap = os.path.join(self.tmp, "counted")
        os.mkdir(wrap)
        runs = os.path.join(self.tmp, "runs")
        with open(os.path.join(wrap, "boxstep"), "w") as f:
            f.write('#!/bin/sh\nif [ "$1" = waiting ]; then echo x >> %s; %s; fi\nexec %s "$@"\n' % (runs, waiting, CORE))
        os.chmod(os.path.join(wrap, "boxstep"), 0o755)
        self.env["PATH"] = wrap + ":" + self.env["PATH"]

        def started():
            try:
                with open(runs) as f:
                    return len(f.readlines())
            except FileNotFoundError:
                return 0
        return started

    def logged(self, line, wait=10):
        """Waits until host.log has `line`."""
        end = time.time() + wait
        while line not in self.host_log():
            if time.time() > end:
                self.fail("host.log never had %r; it ends:\n%s" % (line, self.host_log()[-400:]))
            time.sleep(0.05)

    def after_runs(self, started, more, wait):
        """Waits until `more` further runs of `boxstep waiting` have started: every run before the
        last of them has finished."""
        goal = started() + more
        end = time.time() + wait
        while started() < goal:
            if time.time() > end:
                self.fail("only %d runs of boxstep waiting started, not %d" % (started(), goal))
            time.sleep(0.05)

    def test_a_count_that_cannot_be_read_from_an_index_of_another_version_is_shown_and_logged(self):
        self.store()
        started = self.counted()
        w = self.window()
        w.until(" 3 waiting")
        path = os.path.join(self.tmp, "boxstep", "index.json")
        with open(path) as f:
            doc = json.load(f)
        doc["version"] = 99
        with open(path, "w") as f:
            json.dump(doc, f)
        rows = w.until(" ? waiting", wait=5)
        self.assertNotIn("3 waiting", rows[-1])
        why = "boxstep waiting exited 1: ValueError: index.json is not a version 1 index"
        self.logged(why)
        self.after_runs(started, 2, wait=10)  # one more run failed the same way, and has ended
        log = self.host_log()
        self.assertEqual(log.count("boxstep waiting"), 1, "host.log ends:\n" + log[-400:])

    def test_a_count_that_does_not_finish_is_killed_shown_and_logged_once(self):
        self.store()
        started = self.counted("echo half a count; exec sleep 60")
        w = self.window()
        w.until("ready$")
        rows = w.until(" ? waiting", wait=15)  # after the 10 s the host gives one run
        self.assertNotIn("3 waiting", rows[-1])
        why = "boxstep waiting did not finish, and was killed: half a count"
        self.logged(why)
        self.after_runs(started, 2, wait=30)  # a second run timed out the same way, and has ended
        log = self.host_log()
        self.assertEqual(log.count("boxstep waiting"), 1, "host.log ends:\n" + log[-400:])
        self.assertIn(" ? waiting", w.screen()[-1])

    def test_a_count_that_cannot_be_read_from_a_broken_log_line_is_shown_and_logged(self):
        self.store()
        w = self.window()
        w.until(" 3 waiting")
        path = os.path.join(self.tmp, "boxstep", "threads", "dev", "events.jsonl")
        with open(path) as f:
            lines = f.readlines()
        lines[1] = "{not json\n"  # a line in the middle, which is an error and not skipped
        with open(path, "w") as f:
            f.writelines(lines)
        w.until(" ? waiting", wait=5)
        end = time.time() + 5
        while "boxstep waiting" not in self.host_log() and time.time() < end:
            time.sleep(0.05)
        self.assertIn("boxstep waiting exited 1: ", self.host_log())

    def test_when_the_threads_view_cannot_start_the_operator_is_told_and_stays_put(self):
        self.env["PATH"] = "/usr/bin:/bin"  # no boxstep there
        w = self.window()
        w.until("ready$")
        w.type(b"echo stay-$((5 + 6))\n")
        w.until("stay-11")
        w.type(LEADER + b"t")
        rows = w.until("needs boxstep")
        self.assertIn("stay-11", "\n".join(rows[:-1]))
        self.assertIn("the threads view needs boxstep on the host's PATH", rows[-1])
        self.assertEqual(self.ctl("list")["view"], 1)
        self.assertIsNone(self.threads_view())
        w.type(b"echo on-$((6 + 6))\n")  # the next key clears it
        rows = w.until("on-12")
        self.assertNotIn("needs boxstep", rows[-1])

    def test_a_threads_view_that_fails_says_so_and_returns_to_where_it_opened(self):
        broken = os.path.join(self.tmp, "broken")
        os.mkdir(broken)
        with open(os.path.join(broken, "boxstep"), "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(os.path.join(broken, "boxstep"), 0o755)
        self.env["PATH"] = broken + ":/usr/bin:/bin"
        w = self.window()
        w.until("ready$")
        w.type(b"echo stay-$((7 + 7))\n")
        w.until("stay-14")
        w.type(LEADER + b"t")
        rows = w.until("ended with an error")
        self.assertIn("stay-14", "\n".join(rows[:-1]))
        self.assertEqual(self.ctl("list")["view"], 1)
        w.until(" ? waiting")  # a boxstep that fails gives no count, and does not look like none

    def test_the_count_and_the_threads_view_survive_an_upgrade(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(b"echo under-$((4 + 5))\n")
        w.until("under-9")
        w.type(LEADER + b"t")
        rows = w.until("Ship the first thing?")
        w.until(" threads  3 waiting")
        view = self.threads_view()
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)
        self.assertEqual(self.threads_view(), view)
        rows = w.until(" threads  3 waiting")
        self.assertIn("Ship the first thing?", "\n".join(rows))
        w.type(b"q")
        rows = w.until("under-9")
        self.assertIn(" 3 waiting", rows[-1])
        self.assertTrue(rows[-1].startswith(" work  1 sh "), rows[-1])
        w.type(LEADER + b"t")
        w.until("Ship the first thing?")
        w.type(LEADER + b"t")
        w.until("under-9")

    def test_a_threads_view_killed_from_outside_leaves_no_view_and_the_terminal_in_view_again(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(b"echo stay-$((8 + 9))\n")
        w.until("stay-17")
        w.type(LEADER + b"t")
        w.until("Ship the first thing?")
        pid = [t for ws in self.ctl("list")["workspaces"] for t in ws["terminals"] if t["id"] == self.threads_view()][0]["pid"]
        os.killpg(pid, signal.SIGKILL)
        rows = self.until_gone(w, "Ship the first thing?")
        self.assertIn("stay-17", "\n".join(rows))
        self.assertIsNone(self.threads_view())
        self.assertEqual(self.ids(), [1])
        w.type(LEADER + b"t")  # and the key still works afterwards
        w.until("Ship the first thing?")

    def test_the_count_is_still_there_after_detaching_and_attaching_again(self):
        self.store()
        w = self.window()
        w.until(" 3 waiting")
        self.detach(w)
        self.propose("s1", {"question": "Asked while nobody looked?"})
        again = self.window()
        again.until(" 4 waiting", wait=5)

    # ---- looking back

    def test_lines_that_scrolled_away_can_be_looked_back_at(self):
        w = self.window(rows=10, cols=100)
        w.until("ready$")
        w.type(b"i=0; while [ $i -lt 60 ]; do i=$((i + 1)); echo row-$i-; done\n")
        rows = w.until("row-60-")
        self.assertNotIn("row-30-", "\n".join(rows))

        w.type(LEADER + b"[" + b"k" * 25)
        rows = w.until("looking back 25 lines")
        self.assertIn("row-30-", "\n".join(rows))
        w.type(b"g")
        rows = w.until("row-1-")
        self.assertTrue(rows[0].startswith("ready$ i=0;"), rows[0])  # the oldest line kept
        w.type(b"echo not-typed\n".replace(b"\n", b""))  # keys here move the view; none reach the shell
        w.type(b"G")
        w.until("looking back 0 lines")
        w.type(b"q")
        rows = w.until("^B")
        self.assertIn("row-60-", "\n".join(rows))
        self.assertNotIn("not-typed", "\n".join(rows))
        w.type(b"echo typed-$((2 + 2))\n")
        w.until("typed-4")

    def test_looking_back_survives_a_detach_of_its_lines(self):
        first = self.window(rows=10, cols=100)
        first.until("ready$")
        first.type(b"i=0; while [ $i -lt 40 ]; do i=$((i + 1)); echo row-$i-; done\n")
        first.until("row-40-")
        self.detach(first)

        second = self.window(rows=10, cols=100)
        second.until("row-40-")
        second.type(LEADER + b"[g")
        second.until("row-1-")


if __name__ == "__main__":
    unittest.main()
