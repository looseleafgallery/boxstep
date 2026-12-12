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
import tempfile
import termios
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.environ.get("BOXSTEP_HOST_BIN") or os.path.join(HERE, "zig-out", "bin", "boxstep-host")
DETACH = b"\x1d"


class Window:
    """One `boxstep-host attach`, run in a pseudo-terminal of its own: a stand-in for a window."""

    def __init__(self, env, rows=24, cols=80):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            os.execve(BIN, [BIN, "attach"], env)
        self.seen = b""

    def type(self, text):
        os.write(self.fd, text)

    def until(self, marker, wait=10):
        """Reads until `marker` has been shown, and returns everything shown so far."""
        end = time.time() + wait
        while marker not in self.seen:
            left = end - time.time()
            if left <= 0 or not select.select([self.fd], [], [], left)[0]:
                raise AssertionError("never saw %r in %r" % (marker, self.seen[-400:]))
            try:
                got = os.read(self.fd, 4096)
            except OSError:  # the window's program has exited
                got = b""
            if not got:
                if marker in self.seen:
                    break
                raise AssertionError("the client exited before %r; it showed %r" % (marker, self.seen[-400:]))
            self.seen += got
        return self.seen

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
                    self.seen += os.read(self.fd, 4096)
                except OSError:
                    pass
        raise AssertionError("the client did not exit; it showed %r" % self.seen[-400:])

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
        # end the host by ending its shell
        if os.path.exists(self.sock):
            last = Window(self.env)
            try:
                last.type(b"\nexit\n")
                last.exit_code(wait=3)
            except AssertionError:
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def window(self, **size):
        made = Window(self.env, **size)
        self.windows.append(made)
        return made

    def test_what_is_typed_reaches_the_shell_and_what_it_prints_comes_back(self):
        w = self.window()
        w.until(b"ready$ ")
        w.type(b"echo sum-$((40 + 2))\n")
        w.until(b"sum-42")

    def test_the_shell_is_told_which_terminal_it_is_in(self):
        w = self.window()
        w.until(b"ready$ ")
        w.type(b"echo id-$BOXSTEP_TERMINAL-\n")
        w.until(b"id-1-")

    def test_detaching_leaves_the_shell_running_and_attaching_finds_it_again(self):
        first = self.window()
        first.until(b"ready$ ")
        first.type(b"kept=still-here; echo pid-$$-\n")
        shown = first.until(b"\npid-")
        shown = first.until(b"-\r\n")
        pid = shown.split(b"\npid-")[1].split(b"-")[0]
        first.type(DETACH)
        first.until(b"[boxstep: detached]")
        self.assertEqual(first.exit_code(), 0)
        self.assertTrue(os.path.exists(self.sock))

        second = self.window()
        second.type(b"echo $kept-$$-\n")
        second.until(b"still-here-" + pid + b"-")

    def test_closing_the_window_leaves_the_shell_running(self):
        first = self.window()
        first.until(b"ready$ ")
        first.type(b"kept=survived\n")
        first.until(b"kept=survived")
        first.close()
        self.windows.remove(first)

        second = self.window()
        second.type(b"echo $kept-again\n")
        second.until(b"survived-again")

    def test_when_the_shell_exits_the_client_is_told_and_the_host_goes(self):
        w = self.window()
        w.until(b"ready$ ")
        w.type(b"exit\n")
        w.until(b"[boxstep: the shell exited]")
        self.assertEqual(w.exit_code(), 0)
        for _ in range(50):
            if not os.path.exists(self.sock):
                break
            time.sleep(0.05)
        self.assertFalse(os.path.exists(self.sock))

    def test_a_second_window_takes_over_from_the_first(self):
        first = self.window()
        first.until(b"ready$ ")
        second = self.window()
        first.until(b"[boxstep: another window attached]")
        self.assertEqual(first.exit_code(), 0)
        second.type(b"echo second-$((1 + 1))\n")
        second.until(b"second-2")

    def test_the_shell_sees_the_windows_size(self):
        w = self.window()
        w.until(b"ready$ ")
        fcntl.ioctl(w.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 33, 101, 0, 0))
        time.sleep(0.6)  # the client looks at its size a few times a second
        w.type(b"stty size\n")
        w.until(b"33 101")

    def detach(self, window):
        window.type(DETACH)
        window.until(b"[boxstep: detached]")
        self.assertEqual(window.exit_code(), 0)

    def test_what_was_on_the_screen_is_shown_to_a_window_that_attaches(self):
        first = self.window()
        first.until(b"ready$ ")
        first.type(b"printf '\\033[31mred-%s\\033[m\\n' $((20 + 3))\n")
        first.until(b"red-23")
        self.detach(first)

        second = self.window()
        shown = second.until(b"ready$ ")
        self.assertIn(b"\x1b[0;31mred-23", shown)  # in its colour, and without typing anything

    def test_what_is_printed_while_no_window_is_attached_is_kept(self):
        first = self.window()
        first.until(b"ready$ ")
        first.type(b"(sleep 0.4; echo late-$((6 * 7))) &\n")
        self.detach(first)
        time.sleep(0.8)

        second = self.window()
        second.until(b"late-42")

    def test_lines_that_scrolled_away_are_shown_again_above_the_screen(self):
        first = self.window(rows=10, cols=40)
        first.until(b"ready$ ")
        first.type(b"i=0; while [ $i -lt 60 ]; do i=$((i + 1)); echo row-$i-; done\n")
        first.until(b"row-60-")
        self.detach(first)

        second = self.window(rows=10, cols=40)
        shown = second.until(b"row-60-")
        for n in (1, 2, 30, 59):
            self.assertIn(b"row-%d-\r\n" % n, shown)

    def test_a_full_screen_program_is_shown_as_it_left_its_screen(self):
        first = self.window()
        first.until(b"ready$ ")
        # what an editor does: the other screen, a clear, text at a place, the cursor hidden
        first.type(b"printf '\\033[?1049h\\033[2J\\033[5;7Hfull-%s\\033[?25l\\033[?2004h' $((30 + 3)); sleep 30\n")
        first.until(b"full-33")
        self.detach(first)
        # leaving puts the window's own terminal back as a shell expects it
        self.assertIn(b"\x1b[?1049l", first.seen.split(b"full-33")[-1])
        self.assertIn(b"\x1b[?25h", first.seen.split(b"full-33")[-1])

        second = self.window()
        shown = second.until(b"full-33")
        self.assertIn(b"\x1b[?1049h", shown)
        self.assertIn(b"\x1b[5;1H      full-33", shown)  # on row 5, from column 7
        shown = second.until(b"\x1b[?2004h")
        self.assertNotIn(b"\x1b[?25h", shown.split(b"full-33")[-1])  # the cursor stays hidden
        second.type(b"\x03")  # ctrl-c ends the sleep
        second.type(b"echo back-$((4 + 4))\n")
        second.until(b"back-8")

    def test_a_window_of_another_size_gets_the_screen_cut_to_fit(self):
        first = self.window(rows=24, cols=80)
        first.until(b"ready$ ")
        first.type(b"echo wide-$((1 + 1))-and-a-long-tail-of-text-past-the-thirtieth-column\n")
        first.until(b"wide-2-and")
        self.detach(first)

        second = self.window(rows=12, cols=30)
        shown = second.until(b"wide-2-and-a-long-tail-of-te")
        self.assertNotIn(b"thirtieth", shown)
        second.type(b"stty size\n")
        second.until(b"12 30")

    def test_a_terminal_id_is_not_given_twice(self):
        w = self.window()
        w.until(b"ready$ ")
        w.type(b"exit\n")
        w.exit_code()
        again = self.window()
        again.until(b"ready$ ")
        again.type(b"echo id-$BOXSTEP_TERMINAL-\n")
        again.until(b"id-2-")

    def test_a_second_host_on_the_same_socket_is_refused(self):
        import subprocess
        w = self.window()
        w.until(b"ready$ ")
        out = subprocess.run([BIN, "serve"], env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(out.returncode, 1)
        self.assertIn("already running", out.stderr)
        w.type(b"echo alive-$((2 + 3))\n")
        w.until(b"alive-5")

    def test_attach_outside_a_terminal_is_refused(self):
        import subprocess
        out = subprocess.run([BIN, "attach"], env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=10)
        self.assertEqual(out.returncode, 1)
        self.assertIn("needs a terminal", out.stderr)


if __name__ == "__main__":
    unittest.main()
