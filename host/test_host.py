"""End-to-end tests for boxstep-host. Run: python3 -m unittest host/test_host.py

Each test runs the real binary in a pseudo-terminal, as a terminal emulator would, with its
socket and state in a scratch folder. They are skipped when the binary has not been built:
`cd host && zig build` makes `host/zig-out/bin/boxstep-host`; BOXSTEP_HOST_BIN names another.
"""
import fcntl
import os
import pty
import select
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.environ.get("BOXSTEP_HOST_BIN") or os.path.join(HERE, "zig-out", "bin", "boxstep-host")
LEADER = b"\x02"  # ctrl-b: the next key is a command to the host
DETACH = LEADER + b"d"


class Window:
    """One `boxstep-host attach`, run in a pseudo-terminal of its own: a stand-in for a window.

    The host draws by sending only what changed, so the bytes that arrive are not the text on
    the screen. `screen()` gives the text: it has the host's own screen model (`boxstep-host
    screen`) read everything the window was sent, as a terminal emulator would.
    """

    def __init__(self, env, rows=24, cols=80):
        self.rows, self.cols = rows, cols
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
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
        self.env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.tmp, "XDG_STATE_HOME": self.tmp,
                    "SHELL": "/bin/sh", "PS1": "ready$ ", "TERM": "xterm-256color"}
        self.sock = os.path.join(self.tmp, "boxstep", "host.sock")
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
            for _ in range(6):
                try:
                    last.type(b"\nexit\n")
                    last.exit_code(wait=0.4)
                    break
                except (AssertionError, OSError):
                    pass
            else:
                os.kill(last.pid, signal.SIGKILL)
                os.waitpid(last.pid, 0)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def window(self, **size):
        made = Window(self.env, **size)
        self.windows.append(made)
        return made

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
        self.assertTrue(rows[-1].startswith(" 1 sh "), rows[-1])
        self.assertIn("c new", rows[-1])
        w.type(LEADER + b"c")
        rows = w.until(" 2 sh ")
        self.assertTrue(rows[-1].startswith(" 1 sh  2 sh "), rows[-1])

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
        self.assertTrue(rows[-1].startswith(" 1 sh  2 sh "), rows[-1])

    # ---- looking back

    def test_lines_that_scrolled_away_can_be_looked_back_at(self):
        w = self.window(rows=10, cols=60)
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
        first = self.window(rows=10, cols=60)
        first.until("ready$")
        first.type(b"i=0; while [ $i -lt 40 ]; do i=$((i + 1)); echo row-$i-; done\n")
        first.until("row-40-")
        self.detach(first)

        second = self.window(rows=10, cols=60)
        second.until("row-40-")
        second.type(LEADER + b"[g")
        second.until("row-1-")


if __name__ == "__main__":
    unittest.main()
