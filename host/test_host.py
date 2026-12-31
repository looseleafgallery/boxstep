"""End-to-end tests for boxstep-host. Run: python3 -m unittest host/test_host.py

Each test runs the real binary in a pseudo-terminal, as a terminal emulator would, with its
socket and state in a scratch folder. They are skipped when the binary has not been built:
`cd host && zig build` makes `host/zig-out/bin/boxstep-host`; BOXSTEP_HOST_BIN names another.
"""
import fcntl
import json
import os
import pty
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.environ.get("BOXSTEP_HOST_BIN") or os.path.join(HERE, "zig-out", "bin", "boxstep-host")
ALT = b"\x1b"  # a key with alt held arrives as escape and the key, together
PREFIX = ALT + b"/"  # after it the next key is boxstep's
ALT_RIGHT = b"\x1b[1;3C"
ALT_UP = b"\x1b[1;3A"
ALT_LEFT = b"\x1b[1;3D"
UP, DOWN, RIGHT, LEFT, PAGE_UP, PAGE_DOWN = b"\x1b[A", b"\x1b[B", b"\x1b[C", b"\x1b[D", b"\x1b[5~", b"\x1b[6~"
LOOKING_BACK = " looking back   \u2191\u2193 line   PgUp PgDn page   \u2190 back"
# this checkout's `boxstep`, which the host runs for the threads view and the waiting count
CORE = os.path.join(os.path.dirname(HERE), "core", "boxstep.py")


def edge(left, right):
    """Matches a status row that begins with `left` and ends with `right`, with nothing between
    them but spaces: `right` is its right edge whole, and "" is an empty one."""
    return re.compile("^" + re.escape(left) + (" +" + re.escape(right) if right else "") + "$")


def sgr(fg, bg, bold=False):
    """The bytes that switch to one of boxstep's colors, written `rrggbb`, for a window that shows any."""
    def rgb(code, color):
        return ";%d;2;%s" % (code, ";".join(str(b) for b in bytes.fromhex(color)))
    return ("\x1b[0" + (";1" if bold else "") + rgb(38, fg) + rgb(48, bg) + "m").encode()


BLACK, STRIP, SELECTED = "000000", "1c1c1c", "33415e"  # what boxstep's text is drawn on
GOLD, CYAN, PURPLE, MUTED = "c8a662", "9df0f0", "9e81c9", "8c94a3"
A_COLOR = re.compile(rb"\x1b\[[0-9;]*[34]8;[25];")
A_MOVE = re.compile(rb"\x1b\[\d+;\d+H")


def rings(window):
    """Whether the window was ever sent a bell. The one that ends a title is not one."""
    return b"\x07" in re.sub(rb"\x1b\][^\x07\x1b]*\x07", b"", window.seen)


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
        """The rows of text the window shows now. As in a terminal that knows the marks the host puts
        round what it draws, a frame that has only half arrived is not shown."""
        whole = self.seen
        begun = whole.rfind(b"\x1b[?2026h")
        if begun >= 0 and b"\x1b[?2026l" not in whole[begun:]:
            whole = whole[:begun]
        out = subprocess.run([BIN, "screen", str(self.rows), str(self.cols)], input=whole, capture_output=True)
        return out.stdout.decode("utf-8", "replace").split("\n")[:self.rows]

    def until(self, marker, wait=10):
        """Reads until the window shows `marker`, and returns its rows. A pattern (see `edge`)
        is looked for in the last row, the status row."""
        end = time.time() + wait
        while True:
            rows = self.screen()
            if marker.search(rows[-1]) if hasattr(marker, "search") else marker in "\n".join(rows):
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

    def later(self, wait=0.5):
        """Reads whatever comes in that time, and returns the rows: to show that a key did nothing."""
        end = time.time() + wait
        while (left := end - time.time()) > 0:
            if select.select([self.fd], [], [], left)[0]:
                self.seen += os.read(self.fd, 65536)
        return self.screen()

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

    def shut(self, window):
        """Closes the window, as closing a terminal emulator does. There is no key that leaves."""
        window.close()
        self.windows.remove(window)

    # ---- one terminal

    def test_what_is_typed_reaches_the_shell_and_what_it_prints_comes_back(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo sum-$((40 + 2))\n")
        w.until("sum-42")

    def script(self, name, text):
        path = os.path.join(self.tmp, name)
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_what_a_program_asks_its_terminal_is_answered(self):
        ask = self.script("ask.py", """import os, select, sys, termios, tty
old = termios.tcgetattr(0)
tty.setraw(0)
os.write(1, b"\\x1b[5;9H\\x1b[6n\\x1b[5n\\x1b[c")
got = b""
while not got.endswith(b"c") and select.select([0], [], [], 5)[0]:
    got += os.read(0, 100)
termios.tcsetattr(0, termios.TCSADRAIN, old)
print("got", ascii(got.decode()))
""")
        w = self.window()
        w.until("ready$")
        w.type(b"%s %s\n" % (sys.executable.encode(), ask.encode()))
        w.until(r"got '\x1b[5;9R\x1b[0n\x1b[?62;22c'")

    def test_a_program_that_asks_and_never_reads_does_not_stop_the_host(self):
        flood = self.script("flood.py", """import os, time, tty
tty.setraw(0)
for _ in range(400):
    os.write(1, b"\\x1b[c" * 1000)
os.write(1, b"asked")
time.sleep(60)
""")
        w = self.window()
        w.until("ready$")
        w.type(b"%s %s\n" % (sys.executable.encode(), flood.encode()))
        w.until("asked")
        w.type(b"keys it does not read either" * 200)
        w.type(ALT + b"c")
        w.until("[sh]")
        w.type(b"echo sum-$((40 + 2))\n")
        w.until("sum-42")

    def test_a_paste_longer_than_a_program_takes_at_once_arrives_whole(self):
        slow = self.script("slow.py", """import os, sys, time, tty
tty.setraw(0)
os.write(1, b"ready to read")
time.sleep(1)
got = b""
while not got.endswith(b"!"):
    got += os.read(0, 700)
want = b"".join(b"%06d " % n for n in range(30000)) + b"!"
os.write(1, b"\\r\\nwhole" if got == want else b"\\r\\nbroken at %d of %d" % (len(got), len(want)))
time.sleep(60)
""")
        w = self.window()
        w.until("ready$")
        w.type(b"%s %s\n" % (sys.executable.encode(), slow.encode()))
        w.until("ready to read")
        text = b"".join(b"%06d " % n for n in range(30000)) + b"!"
        for at in range(0, len(text), 512):
            w.type(text[at:at + 512])
        w.until("whole", wait=30)

    @unittest.skipUnless(shutil.which("fish"), "fish is not installed")
    def test_fish_starts_at_once(self):  # it waits ten seconds for a terminal that does not answer
        self.env["SHELL"] = shutil.which("fish")
        w = self.window()
        w.type(b"echo sum-(math 40 + 2)\r")
        rows = w.until("\nsum-42", wait=6)
        self.assertNotIn("Primary Device Attribute", "\n".join(rows))

    def test_a_terminal_has_none_of_the_variables_of_the_pane_the_host_was_started_in(self):
        surf = os.path.join(self.tmp, "adapters", "surf")
        os.makedirs(surf)
        with open(os.path.join(surf, "adapter.py"), "w") as f:
            f.write("NAME = 'surf'\ndef inherited(env):\n    return [n for n in env if n.startswith('SURF_')]\n")
        self.env.update(BOXSTEP_ADAPTERS=os.path.dirname(surf), SURF_PANE="p1", SURF_ENV="1", KEPT="yes")
        w = self.window()
        w.until("ready$")
        w.type(b"echo [$SURF_PANE$SURF_ENV$KEPT]\n")
        w.until("\n[yes]")

    def test_a_host_starts_with_a_boxstep_that_never_answers(self):
        os.unlink(os.path.join(self.bin, "boxstep"))
        with open(os.path.join(self.bin, "boxstep"), "w") as f:
            f.write("#!/bin/sh\nexec sleep 30\n")
        os.chmod(f.name, 0o755)
        w = self.window()
        w.until("ready$", wait=6)
        with open(os.path.join(self.tmp, "boxstep", "host.log")) as f:
            self.assertIn("boxstep inherited --json did not finish, and was killed", f.read())

    def test_the_shell_is_told_which_terminal_it_is_in(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo id-$BOXSTEP_TERMINAL-\n")
        w.until("id-1-")

    def test_ctrl_b_and_every_bare_key_are_the_programs(self):
        # BOX-18 AC3, AC5: ctrl-b is no key of boxstep's, and no bare key is. What ctrl-b once
        # did (d to detach, c for a terminal, t, [, w) is typed into the program like the rest.
        w = self.window()
        w.until("ready$")
        w.type(b"cat -v\n")
        time.sleep(0.3)
        w.type(b"\x02d" + b"\x02c" + b"\x02t" + b"\x02[" + b"\x02w" + b"a\x02\x02b ikq?/1\n")
        rows = w.until("^Bd^Bc^Bt^B[^Bwa^B^Bb ikq?/1")
        self.assertTrue(rows[-1].startswith(" work [sh]") and "sh] sh" not in rows[-1], rows[-1])  # still attached, one terminal
        self.assertEqual(self.ids(), [1])
        self.assertIsNone(self.listed())

    def test_closing_the_window_leaves_the_shell_running(self):
        first = self.window()
        first.until("ready$")
        first.type(b"kept=survived; echo pid-$$-\n")
        rows = first.until("\npid-")
        pid = [r for r in rows if r.startswith("pid-")][0].split("-")[1]
        self.shut(first)
        self.assertTrue(os.path.exists(self.sock))

        second = self.window()
        second.type(b"echo $kept-$$-again\n")
        second.until("survived-%s-again" % pid)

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
        self.shut(first)

        second = self.window()
        second.until("red-23")  # without typing anything
        self.assertIn(b"\x1b[0;31mred-23", second.seen)  # and in its colour

    def test_what_is_printed_while_no_window_is_attached_is_kept(self):
        first = self.window()
        first.until("ready$")
        first.type(b"(sleep 1; echo late-$((6 * 7))) &\n")
        first.until("echo late-$((6 * 7))) &")  # the shell has the line: a window closed sooner may never pass it on
        self.shut(first)
        time.sleep(1.4)

        second = self.window()
        second.until("late-42")

    def test_the_window_gets_its_own_screen_back_when_the_client_leaves(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo in-the-host-$((1 + 1))\n")
        w.until("in-the-host-2")
        self.window()  # another window takes over, so this one is told to leave
        self.assertEqual(w.exit_code(), 0)
        # the host drew on the alternate screen, so none of it is left behind
        self.assertNotIn("in-the-host-2", "\n".join(w.screen()))

    def test_a_full_screen_program_is_shown_as_it_left_its_screen(self):
        first = self.window()
        first.until("ready$")
        # what an editor does: the other screen, a clear, text at a place, the cursor hidden
        first.type(b"printf '\\033[?1049h\\033[2J\\033[5;7Hfull-%s\\033[?25l\\033[?2004h' $((30 + 3)); sleep 30\n")
        first.until("full-33")
        self.assertIn(b"\x1b[?2004h", first.seen)  # what the program switched on, the window's terminal got
        second = self.window()  # takes over, so the first is told to leave
        self.assertEqual(first.exit_code(), 0)
        self.assertIn(b"\x1b[?2004l", first.seen.split(b"\x1b[?2004h")[-1])  # and it is off again on leaving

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
        self.shut(first)

        second = self.window(rows=12, cols=30)
        rows = second.until("wide-2-and-a-long-tail-of-te")
        self.assertNotIn("thirtieth", "\n".join(rows))
        second.type(b"stty size\n")
        second.until("11 30")

    # ---- several terminals

    def test_the_status_line_lists_the_terminals_and_the_keys(self):
        w = self.window()
        rows = w.until(" work [sh]")
        self.assertNotIn("1 sh", rows[-1])  # terminals have no numbers
        self.assertNotIn("^B", rows[-1])  # and the row has no key hint
        w.type(ALT + b"c")
        rows = w.until(" work  sh [sh]")

    def test_a_new_terminal_is_another_shell_and_the_first_is_still_there(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo one-$BOXSTEP_TERMINAL-$((1 + 1))\n")
        w.until("one-1-2")
        w.type(ALT + b"c")
        rows = w.until(" sh [sh]")
        self.assertNotIn("one-1-2", "\n".join(rows))  # a screen of its own
        w.type(b"echo two-$BOXSTEP_TERMINAL-$((2 + 2))\n")
        w.until("two-2-4")

        w.type(ALT + b"q")
        rows = w.until("one-1-2")
        self.assertNotIn("two-2-4", "\n".join(rows))
        w.type(ALT + b"e")
        w.until("two-2-4")
        w.type(PREFIX + b"c")  # BOX-18 AC16: after the prefix too, and it is last in the workspace
        w.until(" work  sh  sh [sh]")
        w.type(b"echo three-$BOXSTEP_TERMINAL-$((3 + 3))\n")
        w.until("three-3-6")

    def test_a_terminal_out_of_view_keeps_running_and_its_output_is_there_on_return(self):
        w = self.window()
        w.until("ready$")
        w.type(b"(sleep 0.5; echo behind-$((5 + 5))) &\n")
        w.type(ALT + b"c")
        w.until(" sh [sh]")
        time.sleep(0.9)
        self.assertNotIn("behind-10", "\n".join(w.screen()))
        w.type(ALT + b"q")
        w.until("behind-10")

    def test_when_a_terminal_closes_the_one_beside_it_comes_into_view(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo first-$((7 + 1))\n")
        w.until("first-8")
        w.type(ALT + b"c")
        w.until(" sh [sh]")
        w.type(b"exit\n")
        rows = w.until("first-8")
        self.assertNotIn(" sh [sh]", rows[-1])
        w.type(b"echo alive-$((8 + 1))\n")
        w.until("alive-9")

    def test_terminals_survive_the_window_closing(self):
        first = self.window()
        first.until("ready$")
        first.type(ALT + b"c")
        first.until(" sh [sh]")
        first.type(b"echo here-$BOXSTEP_TERMINAL-$((9 + 1))\n")
        first.until("here-2-10")
        self.shut(first)

        second = self.window()
        rows = second.until("here-2-10")  # the terminal that was in view still is
        self.assertTrue(rows[-1].startswith(" work  sh [sh]"), rows[-1])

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
        rows = w.until(" api [sh]")  # it comes into view
        self.assertNotIn("+1", rows[-1])  # the row no longer counts the other workspaces
        w.type(b"echo here-$BOXSTEP_WORKSPACE-$(basename $PWD)\n")
        w.until("here-api-api")
        # asking again goes to it and makes nothing
        self.ctl("view", "1")
        w.until(" work [sh]")
        self.assertEqual(self.ctl("workspace", "api", other), {"workspace": "api", "terminal": 2, "created": False})
        w.until(" api [sh]")

    def test_terminals_are_stepped_through_inside_their_workspace(self):
        w = self.window()
        w.until("ready$")
        other = os.path.join(self.tmp, "api")
        os.mkdir(other)
        w.type(ALT + b"c")
        w.until(" work  sh [sh]")
        self.ctl("workspace", "api", other)
        w.until(" api [sh]")
        w.type(ALT + b"c")  # a new shell is in the workspace in view
        w.until(" api  sh [sh]")
        w.type(b"echo mark-$BOXSTEP_TERMINAL-$((1 + 1))\n")
        w.until("mark-4-2")
        w.type(ALT + b"e")  # round to api's first, not on to another workspace
        w.type(b"echo mark-$BOXSTEP_TERMINAL-$((2 + 1))\n")
        w.until("mark-3-3")
        self.ctl("workspace", "work", self.work)  # a workspace comes back at the terminal last in view there
        w.until(" work  sh [sh]")
        w.type(b"echo mark-$BOXSTEP_TERMINAL-$((3 + 1))\n")
        w.until("mark-2-4")
        self.ctl("workspace", "api", other)
        w.until(" api [sh] sh")
        w.type(ALT + b"q")  # and round the other way
        w.type(b"echo mark-$BOXSTEP_TERMINAL-$((4 + 1))\n")
        w.until("mark-4-5")

    def test_a_workspace_goes_when_its_last_terminal_closes(self):
        w = self.window()
        w.until("ready$")
        other = os.path.join(self.tmp, "api")
        os.mkdir(other)
        self.ctl("workspace", "api", other)
        w.until(" api [sh]")
        w.type(b"exit\n")
        rows = w.until(" work [sh]")
        self.assertNotIn("+1", rows[-1])
        self.assertEqual([ws["name"] for ws in self.ctl("list")["workspaces"]], ["work"])

    def test_a_call_can_open_a_terminal_running_a_program_and_bring_one_into_view(self):
        w = self.window()
        w.until("ready$")
        made = self.ctl("open", "work", "--", "sh", "-c", "echo ran-$BOXSTEP_WORKSPACE-$((5 + 5)); exec cat")
        self.assertEqual(made, {"terminal": 2})
        rows = w.until("ran-work-10")
        self.assertTrue(rows[-1].startswith(" work  sh [sh]"), rows[-1])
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
        for said, shown in (("working", "[○ sh]"), ("blocked", "[● sh]"), ("idle", "[sh]")):
            self.assertEqual(self.ctl("status", "1", "s1", said), {})
            self.assertEqual(self.status(), (said, False))
            w.until(" work %s" % shown)  # a mark, and no word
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
        w.until(" work [? sh]")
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
        w.until(" work [○? sh]")
        self.assertEqual(self.status(), ("working", True))
        self.ctl("status", "1", "s1", "blocked")
        w.type(b"\x1b")  # esc declines
        w.until(" work [? sh]")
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

    def test_an_agent_paused_in_a_workspace_out_of_view_is_counted_wherever_the_operator_is(self):
        w = self.agent()
        self.ctl("status", "1", "s1", "blocked")
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        self.ctl("workspace", "other", other)
        w.until(edge(" other [sh]", "1"))
        self.ctl("status", "1", "s1", "working")
        w.type(b"echo x-$((2 + 3))\n")
        w.until("x-5")
        w.until(edge(" other [sh]", ""))
        w.type(b"exit\n")
        w.until(edge(" work [○ sh]", ""))
        self.leave(w)

    # ---- calls that do what a key does, for the rest of boxstep

    def ids(self, workspace=0):
        return [t["id"] for t in self.ctl("list")["workspaces"][workspace]["terminals"]]

    def test_a_terminal_opened_hidden_runs_out_of_view(self):
        w = self.window()
        w.until("ready$")
        made = self.ctl("open", "work", "hidden", "--", "sh", "-c", "echo secret-$((3 * 3)); sleep 30")
        self.assertEqual(made, {"terminal": 2})
        w.until(" work [sh] sh")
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
        w.until(" work [sh]")
        self.assertEqual(self.ctl("list")["view"], 1)
        self.ctl("workspace", "other", other)
        w.until(" other [sh]")
        w.type(b"exit\n")
        w.until(" work [sh]")

    def test_closing_a_terminal_hangs_up_on_its_program_and_the_terminal_goes(self):
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"c")
        w.until(" sh [sh]")
        w.type(b"sleep 300\n")
        self.assertEqual(self.ctl("close", "2"), {})
        w.until(edge(" work [sh]", ""))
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
        w.until(" sh [sh]")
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
        w.until(" [sh] sh")
        end = time.time() + 5
        while "deaf" not in self.ctl("read", "2")["text"] and time.time() < end:  # its trap is set
            time.sleep(0.05)
        self.assertEqual(surface.close(env, "2"), "2 was told to end and is still running")
        pid = [t["pid"] for t in self.ctl("list")["workspaces"][0]["terminals"] if t["id"] == 2][0]
        os.killpg(pid, signal.SIGKILL)
        w.until(edge(" work [sh]", ""))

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
        w.until(" dev-site [sh]")
        # a second agent of that name in that folder joins the workspace
        pane, why = surface.start_agent(env, "sh", [], site, "dev-site")
        self.assertEqual((pane, why), ("3", None))
        w.until(" dev-site  sh [sh]")
        # and one in another folder is told where the name is taken
        pane, why = surface.start_agent(env, "sh", [], self.work, "dev-site")
        self.assertIsNone(pane)
        self.assertIn("the workspace dev-site is in %s" % os.path.realpath(site), why)
        w.type(b"exit\n")
        w.until(" dev-site [sh]")
        w.type(b"exit\n")
        w.until(" work [sh]")

    def test_the_view_in_a_plain_terminal_shows_this_hosts_world(self):
        w = self.window()
        w.until("ready$")
        self.ctl("workspace", "notes", self.work, "hidden", "--", "sh", "-c", "exec sleep 60")
        plain = {k: v for k, v in self.env.items() if not k.startswith(("BOXSTEP_", "HERDR_"))}
        listed = lambda: json.loads(subprocess.run([sys.executable, CORE, "agents", "--json"], env=dict(
            plain, BOXSTEP_HOST_BIN=BIN), capture_output=True, text=True, timeout=20).stdout)
        doc = listed()
        self.assertEqual((doc["surface"], [(t["pane"], t["workspace"]) for t in doc["terminals"]]),
                         ("boxstep", [("1", "work"), ("2", "notes")]))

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
        w.type(ALT + b"c")
        w.until(" sh [sh]")
        w.type(b"printf '\\033[?1049h\\033[2;3H\\033[1;32mfull-screen\\033[m'; cat\n")  # as an editor would be
        w.until("full-screen")
        before = self.ctl("list")
        shown = w.until(edge(" work  ○ sh [sh]", ""))  # the store has answered: nothing is ready

        self.assertEqual(self.ctl("upgrade"), {"upgraded": True, "version": subprocess.run(
            [BIN, "version"], capture_output=True, text=True).stdout.strip()})
        self.assertEqual(self.ctl("list"), before)  # the same terminals, programs, workspaces, session and status
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "boxstep", "host.resume")))
        w.type(b"typed-after")  # the window is still attached, and its keys still arrive
        rows = w.until("typed-after")
        self.assertEqual(rows[1], shown[1] + "typed-after")  # the alternate screen came across, cursor and all
        self.assertEqual(rows[-1], shown[-1])  # what the store last said came across too: no `?`
        w.type(b"\x03")
        w.until("^C")
        w.type(b"printf '\\033[?1049l'; exit\n")
        w.until(" work [○ sh]")  # back on its workspace's other terminal, not the other workspace's
        w.type(b"echo $KEPT-$((2 * 21))\n")  # the same shell, not a new one
        w.until("still-here-42")
        text = self.ctl("read", "1")["text"]
        self.assertIn("old-1\nold-2\nold-3", text)  # its scrollback too
        self.assertIn("in-other", self.ctl("read", "2")["text"])  # the one opened out of view
        w.type(ALT + b"c")  # and the host goes on as a host
        w.until(" sh [sh]")
        w.type(b"exit\n")
        w.until("still-here-42")

    def test_an_upgrade_with_no_window_attached_is_found_as_it_was_left(self):
        w = self.window()
        w.until("ready$")
        w.type(b"echo before-$((3 + 4))\n")
        w.until("before-7")
        self.shut(w)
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

    def test_the_installer_run_in_a_terminal_here_upgrades_the_host_under_it(self):
        repo, tools = os.path.join(self.tmp, "repo"), os.path.join(self.tmp, "tools")
        shutil.copytree(os.path.dirname(HERE), repo, ignore=shutil.ignore_patterns(".*", "zig-out", "__pycache__", "docs"))
        os.mkdir(tools)  # a stand-in for `zig build`, which gives the binary under test
        with open(os.path.join(tools, "zig"), "w") as f:
            f.write("#!/bin/sh\nmkdir -p zig-out/bin && cp '%s' zig-out/bin/boxstep-host\n" % BIN)
        os.chmod(os.path.join(tools, "zig"), 0o755)
        w = self.window(rows=30, cols=120)
        w.until("ready$")
        # herdr is looked for on PATH and in HOME: neither has it here
        w.type(b"KEPT=still-here; PATH=%s:/usr/bin:/bin bash %s/install.sh; echo code-$?\n" % (tools.encode(), repo.encode()))
        shown = "\n".join(w.until("code-0"))
        self.assertRegex(shown, r"upgraded +the running host is now \d+\.\d+\.\d+, with its terminals kept")
        self.assertEqual(os.path.realpath(os.path.join(self.tmp, ".local", "bin", "boxstep-host")),
                         os.path.realpath(os.path.join(repo, "host", "zig-out", "bin", "boxstep-host")))
        w.type(b"echo $KEPT-$((2 * 21))\n")
        w.until("still-here-42")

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
        self.assertTrue(rows[-1].startswith(" api [sh]"), rows[-1])

    # ---- the lists, a thread's card, and what waits on the operator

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

    def listed(self):
        """The list the host draws over the terminal in view, as `ctl list` says: its name, or None."""
        return self.ctl("list")["list"]

    def card(self):
        """The thread whose card is drawn, as `ctl list` says: `dev#1`, or None."""
        return self.ctl("list")["card"]

    def test_the_row_counts_what_is_ready_the_same_in_every_workspace(self):
        self.store()
        w = self.window(rows=24, cols=80)
        w.until("ready$")
        w.type(ALT + b"c")
        rows = w.until(edge(" work  sh [sh]", "3"))
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        self.ctl("workspace", "other", other)
        w.type(ALT + b"c")
        rows = w.until(edge(" other  sh [sh]", "3"))

    def test_the_count_follows_the_store_with_no_key_pressed(self):
        self.store()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        n = self.propose("s1", {"question": "One more thing?"})
        w.until(edge(" work [sh]", "4"), wait=5)
        self.boxstep("drop", n, stdin="", session="s1")
        w.until(edge(" work [sh]", "3"), wait=5)

    def test_with_nothing_ready_and_nothing_pinned_the_right_edge_is_empty(self):
        w = self.window()
        w.until("ready$")
        rows = w.until(edge(" work [sh]", ""))  # the host has asked an empty store
        self.assertNotIn("waiting", rows[-1])
        self.hook("s1", "dev", "SessionStart", source="startup")
        go = self.propose("s1", {"kind": "go", "action": "push it"})
        held = self.propose("s1", {"question": "Held?"})
        w.until(edge(" work [sh]", "2"))
        self.hook("s1", "dev", "UserPromptSubmit", prompt="go %s" % go)
        self.boxstep("blocked", held, "--by", go, session="s1")
        w.until(edge(" work [sh]", ""))  # one ruled and one blocked: nothing is ready

    def test_alt_i_shows_the_threads_list_from_any_workspace(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"i")
        rows = w.until("Ship the first thing?")
        self.assertIn("Scale the ops thing?", "\n".join(rows))
        w.until(edge(" threads", "3"))
        w.type(ALT + b"i")
        w.until(" work [sh]")
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        self.ctl("workspace", "other", other)
        w.until(" other [sh]")
        w.type(ALT + b"i")
        w.until("Ship the first thing?")

    def test_leaving_the_threads_list_returns_to_the_terminal_it_was_drawn_over(self):
        self.store()
        w = self.window()
        w.until("ready$")
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        self.ctl("workspace", "other", other)
        w.type(ALT + b"c")
        w.until(" other  sh [sh]")
        w.type(b"echo mark-$BOXSTEP_TERMINAL-$((3 + 4))\n")
        w.until("mark-3-7")
        before = w.until(edge(" other  sh [sh]", "3"))
        for leave in (LEFT, b"\x1b", ALT + b"i", PREFIX + b"i", ALT + b"b"):  # BOX-14 AC28; BOX-18 AC9; BOX-17 AC15
            w.type(ALT + b"i")
            w.until("Ship the first thing?")
            w.type(leave)
            rows = self.until_gone(w, "Ship the first thing?")
            self.assertEqual(rows[:-1], before[:-1])
            self.assertEqual(rows[-1], before[-1])
            self.assertEqual(self.ctl("list")["view"], 3)
            self.assertIsNone(self.listed())

    def test_a_list_is_drawn_by_the_host_and_no_terminal_runs_it(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"c")
        w.until(" sh [sh]")
        for _ in range(3):
            w.type(ALT + b"e")
            w.type(ALT + b"i")
            w.until("Ship the first thing?")
            self.assertEqual(self.listed(), "threads")
            self.assertEqual(self.ids(), [1, 2])  # no terminal was opened for it
            w.type(ALT + b"i")
            self.until_gone(w, "Ship the first thing?")
            self.assertIsNone(self.listed())
        w.type(ALT + b"i" + ALT + b"?")  # the keys page is drawn over a list as over a terminal
        w.until("hold alt (option)")
        w.type(b"k")  # any key leaves it, for the list, and is no key of the list's
        rows = self.until_gone(w, "hold alt (option)")
        self.assertIn(" > dev #1", "\n".join(rows))
        self.assertEqual((self.listed(), self.ready()["pins"]), ("threads", 0))

    def test_going_anywhere_else_from_a_list_or_a_card_leaves_it(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"i")
        w.until("Ship the first thing?")
        w.type(ALT + b"c")  # BOX-17 AC27: a new shell from any screen
        rows = w.until(" work  sh [sh]")
        self.assertNotIn("Ship the first thing?", "\n".join(rows))
        self.assertIsNone(self.listed())
        self.assertEqual(self.ids(), [1, 2])
        w.type(ALT + b"i")
        w.until("Ship the first thing?")
        w.type(RIGHT)
        w.until("<1m ago")
        w.type(ALT + b"c")  # and from a card
        rows = w.until(" work  sh  sh [sh]")
        self.assertNotIn("Ship the first thing?", "\n".join(rows))
        self.assertEqual((self.listed(), self.card()), (None, None))
        self.assertEqual(self.ids(), [1, 2, 3])  # no terminal was opened for the card

    def test_right_on_a_thread_opens_its_card_and_leaving_it_comes_back_to_its_row(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"i")
        rows = w.until("Ship the first thing?")
        self.assertIn(" > dev #1", "\n".join(rows))  # BOX-14 AC24: a list opens on its first row
        w.type(DOWN)
        w.until(" > dev #2")
        w.type(RIGHT)  # AC27
        rows = w.until("\n Ship the second thing?")
        self.assertRegex(rows[0], r"^ dev #2   ask +asked <1m ago$")  # BOX-15 AC1
        shown = "\n".join(rows)
        self.assertIn("Ship the second thing?", shown)
        self.assertNotIn("Ship the first thing?", shown)
        self.assertNotIn("Scale the ops thing?", shown)
        self.assertEqual((self.card(), self.listed(), self.ids()), ("dev#2", None, [1]))
        self.assertRegex(rows[-1], edge(" threads", "3"))
        self.assertEqual(rows[-2], " ← back   k pin")  # AC28: its agent has no terminal here to type into
        w.type(LEFT)
        rows = w.until(" > dev #2")  # the list is as he left it (AC29)
        self.assertIn("Ship the first thing?", "\n".join(rows))
        self.assertEqual((self.listed(), self.card()), ("threads", None))
        w.type(b"\r")  # enter does what right does
        w.until("<1m ago")
        w.type(b"\x1b")  # and escape what left does
        w.until(" > dev #2")

    def test_ctrl_b_is_no_key_of_a_lists_or_a_cards_and_reaches_no_program(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(b"cat -v\n")
        time.sleep(0.3)
        w.type(ALT + b"i")
        w.until("Ship the first thing?")
        w.type(b"\x02")
        w.type(RIGHT)
        w.until("<1m ago")
        w.type(b"\x02arrived\r")
        time.sleep(0.3)
        self.assertEqual(self.card(), "dev#1")
        w.type(ALT + b"b")
        rows = w.until(" work [sh]")
        self.assertNotIn("arrived", "\n".join(rows))
        self.assertNotIn("^B", "\n".join(rows))

    def test_looking_back_is_not_started_over_a_list(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(b"echo under-$((2 + 9))\n")
        w.until("under-11")
        w.type(ALT + b"i")
        w.until("Ship the first thing?")
        w.type(ALT_UP)
        time.sleep(0.3)
        self.assertNotIn("looking back", w.screen()[-1])
        w.type(LEFT)
        rows = w.until("under-11")
        self.assertTrue(rows[-1].startswith(" work [sh]"), rows[-1])

    def host_log(self):
        try:
            with open(os.path.join(self.tmp, "boxstep", "host.log")) as f:
                return f.read()
        except FileNotFoundError:
            return ""

    def counted(self, ready="exec %s overview --json" % CORE):
        """Puts a `boxstep` first on the PATH that notes each `boxstep overview` the host starts,
        then runs `ready` (by default this checkout's). Returns how many have started so far."""
        wrap = os.path.join(self.tmp, "counted")
        os.mkdir(wrap)
        runs = os.path.join(self.tmp, "runs")
        with open(os.path.join(wrap, "boxstep"), "w") as f:
            f.write('#!/bin/sh\nif [ "$1" = overview ]; then echo x >> %s; %s; fi\nexec %s "$@"\n' % (runs, ready, CORE))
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
        """Waits until `more` further runs of `boxstep overview` have started: every run before the
        last of them has finished."""
        goal = started() + more
        end = time.time() + wait
        while started() < goal:
            if time.time() > end:
                self.fail("only %d runs of boxstep overview started, not %d" % (started(), goal))
            time.sleep(0.05)

    def test_a_count_that_cannot_be_read_from_an_index_of_another_version_is_shown_and_logged(self):
        self.store()
        started = self.counted()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        path = os.path.join(self.tmp, "boxstep", "index.json")
        with open(path) as f:
            doc = json.load(f)
        doc["version"] = 99
        with open(path, "w") as f:
            json.dump(doc, f)
        w.until(edge(" work [sh]", "?"), wait=5)
        why = "boxstep overview --json exited 1: ValueError: index.json is not a version 1 index"
        self.logged(why)
        self.after_runs(started, 2, wait=10)  # one more run failed the same way, and has ended
        log = self.host_log()
        self.assertEqual(log.count("boxstep overview"), 1, "host.log ends:\n" + log[-400:])

    def test_a_count_that_does_not_finish_is_killed_shown_and_logged_once(self):
        self.store()
        started = self.counted("echo half a count; exec sleep 60")
        w = self.window()
        w.until("ready$")
        w.until(edge(" work [sh]", "?"))  # not known is never shown as nothing ready
        why = "boxstep overview --json did not finish, and was killed: half a count"
        self.logged(why)
        self.after_runs(started, 2, wait=40)  # a second run timed out the same way, and has ended
        log = self.host_log()
        self.assertEqual(log.count("boxstep overview"), 1, "host.log ends:\n" + log[-400:])
        self.assertTrue(w.screen()[-1].endswith(" ?"), w.screen()[-1])

    def test_a_count_that_cannot_be_read_from_a_broken_log_line_is_shown_and_logged(self):
        self.store()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        path = os.path.join(self.tmp, "boxstep", "threads", "dev", "events.jsonl")
        with open(path) as f:
            lines = f.readlines()
        lines[1] = "{not json\n"  # a line in the middle, which is an error and not skipped
        with open(path, "w") as f:
            f.writelines(lines)
        w.until(edge(" work [sh]", "?"), wait=5)
        end = time.time() + 5
        while "boxstep overview" not in self.host_log() and time.time() < end:
            time.sleep(0.05)
        self.assertIn("boxstep overview --json exited 1: ", self.host_log())

    def test_with_no_boxstep_a_list_says_it_is_not_known_and_never_that_there_is_nothing(self):
        self.env["PATH"] = "/usr/bin:/bin"  # no boxstep there
        w = self.window()
        w.until("ready$")
        w.type(b"echo stay-$((5 + 6))\n")
        w.until("stay-11")
        w.type(ALT + b"i")
        rows = w.until("not known: host.log says why")
        self.assertNotIn("no threads", "\n".join(rows))
        self.assertTrue(rows[-1].endswith(" ?"), rows[-1])
        w.type(RIGHT)  # there is no row to go into
        w.type(LEFT)
        w.until("stay-11")
        self.assertEqual((self.ctl("list")["view"], self.listed()), (1, None))

    def test_a_card_that_cannot_be_read_says_so_and_is_read_when_it_can_be(self):
        self.store()
        self.env["PATH"] = self.bin + ":/usr/bin:/bin"  # the only boxstep there is this test's
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"i")
        w.until("Ship the first thing?")
        os.remove(os.path.join(self.bin, "boxstep"))  # gone since the host last asked it
        w.type(RIGHT)
        rows = w.until("not known: host.log says why")
        self.assertRegex(rows[0], r"^ dev #1   ask ")  # what the list knew of it is still known
        self.assertEqual(rows[-2], " ← back   k pin")
        self.logged("boxstep card dev 1 --json could not be run (exit 127)")
        os.symlink(CORE, os.path.join(self.bin, "boxstep"))
        self.assertIn("Ship the first thing?", "\n".join(self.until_gone(w, "not known")))

    def test_a_pinned_outcome_whose_card_cannot_start_is_not_seen(self):
        self.hook("s1", "dev", "SessionStart", source="startup")
        n = self.propose("s1", {"kind": "go", "action": "Delete the stale test fixtures"})
        self.boxstep("pin", "dev", n)
        self.hook("s1", "dev", "UserPromptSubmit", prompt="go %s" % n)
        self.boxstep("outcome", n, stdin="deleted", session="s1")
        mine = os.path.join(self.tmp, "mine")
        os.mkdir(mine)
        os.symlink(CORE, os.path.join(mine, "boxstep"))
        self.env["PATH"] = mine + ":/usr/bin:/bin"
        w = self.window()
        w.until(edge(" work [sh]", "◆1"))
        w.type(ALT + b"i")
        w.until(" > dev #1")
        os.remove(os.path.join(mine, "boxstep"))  # gone since the host last asked it
        w.type(RIGHT)
        w.until("not known: host.log says why")
        w.type(LEFT)
        w.until(" threads")
        os.symlink(CORE, os.path.join(mine, "boxstep"))
        time.sleep(2.5)  # long enough for a change to have been made, had one been asked for
        self.assertEqual(self.ready()["pins"], 1)  # BOX-14 AC12: he has not opened it

    def test_the_count_a_list_and_a_card_survive_an_upgrade(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(b"echo under-$((4 + 5))\n")
        w.until("under-9")
        w.type(ALT + b"i")
        w.until("Ship the first thing?")
        w.until(edge(" threads", "3"))
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)
        self.assertEqual(self.listed(), "threads")
        rows = w.until(edge(" threads", "3"))
        self.assertIn("Ship the first thing?", "\n".join(rows))
        w.type(RIGHT)
        w.until("<1m ago")
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)
        self.assertEqual((self.card(), self.ctl("list")["view"]), ("dev#1", 1))
        w.until("Ship the first thing?")
        w.type(LEFT)  # and the list he came from is where it goes back to
        w.until(" > dev #1")
        self.assertEqual(self.listed(), "threads")
        w.type(LEFT)
        w.until("under-9")
        w.until(edge(" work [sh]", "3"))

    def test_the_count_is_still_there_after_detaching_and_attaching_again(self):
        self.store()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        self.shut(w)
        self.propose("s1", {"question": "Asked while nobody looked?"})
        again = self.window()
        again.until(edge(" work [sh]", "4"), wait=5)

    # ---- the status row: where you are, and what is ready for you (BOX-12)

    def ready(self):
        return json.loads(self.boxstep("ready", "--json"))

    def dev(self, **size):
        """A window whose first terminal holds a session the store knows as the agent `dev`."""
        self.hook("s1", "dev", "SessionStart", source="startup")
        w = self.window(**size)
        w.until("ready$")
        self.assertEqual(self.ctl("agent", "1", "s1"), {})
        w.until(edge(" work [dev]", ""))
        return w

    def test_an_agents_terminal_has_its_name_and_a_mark_and_alt_q_and_e_step_through_them(self):
        w = self.dev()  # AC1: named for the agent, with no number
        self.ctl("status", "1", "s1", "working")
        w.until(edge(" work [○ dev]", ""))  # AC3: a mark, no word
        self.ctl("open", "work", "hidden")
        w.until(edge(" work [○ dev] sh", ""))  # AC2: the one in view in brackets
        w.type(ALT + b"e")
        w.until(edge(" work  ○ dev [sh]", ""))  # nothing moved sideways
        self.assertEqual(self.ctl("list")["view"], 2)
        w.type(ALT + b"e")  # round to the first
        w.until(edge(" work [○ dev] sh", ""))
        w.type(ALT + b"q")  # and back round the other way
        w.until(edge(" work  ○ dev [sh]", ""))
        w.type(PREFIX + b"q")  # the prefix, then the key with no alt
        w.until(edge(" work [○ dev] sh", ""))
        self.ctl("status", "1", "s1", "blocked")
        w.until(edge(" work [● dev] sh", "1"))  # paused: ready for him, and counted
        self.assertFalse(rings(w))  # AC27: nothing rings

    def test_keys_that_are_not_boxsteps_reach_the_program(self):
        w = self.window()
        w.until("ready$")
        w.type(b"cat -v\n")
        time.sleep(0.3)
        w.type(b"a")
        w.type(ALT + b"p")  # Claude Code's
        w.type(b"b")
        w.type(ALT_RIGHT)  # nothing is on show, so right is the program's
        w.type(b"c")
        w.type(ALT)  # escape by itself
        w.until("a^[pb^[[1;3Cc^[")
        w.type(ALT + b"n")  # boxstep's, with nothing to show: it goes nowhere
        w.type(PREFIX + b"z")  # the prefix is spent on a key that is not boxstep's
        w.type(b"d\n")
        rows = w.until("a^[pb^[[1;3Cc^[d")
        self.assertNotIn("^[n", "\n".join(rows))
        self.assertNotIn("z", "\n".join(rows[1:-1]))
        self.assertNotIn("^[/", "\n".join(rows))

    def test_the_right_edge_is_a_mark_for_what_is_pinned_and_two_numbers(self):
        self.store()  # dev#1 and dev#2 ask, and ops#1
        w = self.window()
        w.until(edge(" work [sh]", "3"))  # AC7: nothing pinned, one number
        self.assertEqual(self.boxstep("pin", "dev", "3"), "dev #3 pinned\n")  # ruled, so not ready
        w.until(edge(" work [sh]", "◆  3"), wait=5)  # AC8: the mark alone, AC9: the rest
        self.boxstep("pin", "ops")
        w.until(edge(" work [sh]", "◆1  2"), wait=5)  # AC5: an agent's pin pins its thread that asks
        self.boxstep("unpin", "ops")
        self.boxstep("unpin", "dev", "3")
        w.until(edge(" work [sh]", "3"), wait=5)

    def test_alt_n_steps_through_what_is_ready_pinned_first_and_folds_after_the_last(self):
        self.store()
        self.boxstep("pin", "ops")
        w = self.window()
        w.until("ready$")
        self.ctl("agent", "1", "s1")
        self.ctl("status", "1", "s1", "blocked")
        w.until(edge(" work [● dev]", "◆1  3"))
        before = self.ready()
        w.type(ALT + b"n")  # AC11, AC13: a thread reads as its agent, number and state, then its title
        w.until(edge(" work [● dev]", "◆ ops #1 asked  Scale the ops thing?  1/4"))
        w.type(ALT + b"n")  # AC12: then the rest, the one ready longest first
        w.until(edge(" work [● dev]", "dev #1 asked  Ship the first thing?  2/4"))
        w.type(PREFIX + b"n")
        w.until(edge(" work [● dev]", "dev #2 asked  Ship the second thing?  3/4"))
        w.type(ALT + b"n")  # an agent reads as its name and its word
        w.until(edge(" work [● dev]", "dev paused  4/4"))
        w.type(ALT + b"n")  # after the last, the count again
        w.until(edge(" work [● dev]", "◆1  3"))
        self.assertEqual(self.ready(), before)  # AC16: stepping changed nothing

    def test_a_pinned_thread_that_is_ruled_is_in_the_overview_and_not_in_the_count(self):
        self.store()
        self.assertEqual(self.boxstep("pin", "dev", "3"), "dev #3 pinned\n")  # the ruled one
        w = self.window()
        w.until(edge(" work [sh]", "\u25c6  3"))  # something is pinned, and none of the three ready things is it
        w.type(ALT + b"n")  # and it is not stepped to
        w.until(edge(" work [sh]", "dev #1 asked  Ship the first thing?  1/3"))

    def test_any_other_key_folds_the_row_and_still_does_what_it_does(self):
        self.store()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        w.type(ALT + b"n")
        w.until(edge(" work [sh]", "dev #1 asked  Ship the first thing?  1/3"))
        w.type(b"echo typed-$((3 + 3))\n")
        w.until("typed-6")
        w.until(edge(" work [sh]", "3"))
        w.type(ALT + b"n")
        w.until(edge(" work [sh]", "dev #1 asked  Ship the first thing?  1/3"))
        w.type(ALT + b"c")  # a key of boxstep's own folds it too, and opens its shell
        w.until(edge(" work  sh [sh]", "3"))

    def test_alt_right_goes_to_the_thing_on_show(self):
        self.store()
        w = self.window()
        w.until("ready$")
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        self.ctl("workspace", "other", other, "hidden")
        self.ctl("agent", "2", "o1")
        self.ctl("status", "2", "o1", "blocked")
        w.until(edge(" work [sh]", "4"))
        w.type(ALT + b"n" + ALT + b"n" + ALT + b"n" + ALT + b"n")
        w.until(edge(" work [sh]", "ops paused  4/4"))
        w.type(ALT_RIGHT)  # AC14: an agent's terminal comes into view, wherever it is
        w.until(edge(" other [● ops]", "4"))
        self.assertEqual(self.ctl("list")["view"], 2)
        w.type(ALT + b"n")
        w.until(edge(" other [● ops]", "dev #1 asked  Ship the first thing?  1/4"))
        w.type(ALT + b"f")  # as some emulators send option+right. A thread opens: its card
        rows = w.until("\n Ship the first thing?")
        self.assertRegex(rows[0], r"^ dev #1   ask ")
        self.assertEqual((self.card(), self.ctl("list")["view"]), ("dev#1", 2))
        w.type(LEFT)  # and out of it is where he was
        w.until(edge(" other [\u25cf ops]", "4"))
        self.assertIsNone(self.card())

    def test_alt_k_pins_and_unpins_the_agent_in_view_and_a_pin_stands(self):
        w = self.dev()
        self.assertEqual(self.ready()["pins"], 0)  # AC17: nothing is pinned until he pins it
        w.type(ALT + b"k")
        w.until(edge(" work [dev]", "◆"), wait=5)  # AC18, AC8: pinned, and nothing of it ready
        self.assertEqual(self.ready()["pins"], 1)
        self.propose("s1", {"question": "Ship it?"})
        w.until(edge(" work [● dev]", "◆1"), wait=5)  # its thread that asks is a pinned thing
        self.ctl("open", "work")
        w.until(edge(" work  ● dev [sh]", "◆1"))
        w.type(ALT + b"k")  # a shell has no agent: the key does nothing
        time.sleep(0.5)
        self.assertEqual(self.ready()["pins"], 1)
        w.type(b"exit\n")
        w.until(edge(" work [● dev]", "◆1"))
        self.hook("s1", "dev", "UserPromptSubmit", prompt="go 1")
        w.until(edge(" work [dev]", "◆"), wait=5)  # AC19: ruled, and the agent is pinned still
        w.type(PREFIX + b"k")  # the same key ends it
        w.until(edge(" work [dev]", ""), wait=5)
        self.assertEqual(self.ready()["pins"], 0)
        self.assertFalse(rings(w))

    def test_a_change_the_store_refuses_is_said_in_words_that_fit_and_the_reason_is_logged(self):
        self.env["CLAUDE_CODE_SESSION_ID"] = "s1"  # a host started from inside a session: no pin
        w = self.dev(rows=10, cols=60)
        w.type(ALT + b"k")
        w.until(edge(" work [dev]", "boxstep refused that change: host.log says why"), wait=5)
        self.logged("boxstep pin exited 3: refused, nothing written: a pin is the operator's")
        self.assertEqual(self.ready()["pins"], 0)
        w.type(b" ")  # the next key takes the sentence away
        w.until(edge(" work [dev]", ""))

    def test_pins_are_the_stores_so_a_new_host_shows_them(self):
        w = self.dev()
        w.type(ALT + b"k")
        w.until(edge(" work [dev]", "◆"), wait=5)
        w.type(b"exit\n")  # the last terminal: the host ends
        self.assertEqual(w.exit_code(), 0)
        again = self.window()
        again.until(edge(" work [sh]", "◆"))  # AC21

    def test_a_pinned_threads_pin_ends_when_its_outcome_has_been_on_show(self):
        self.hook("s1", "dev", "SessionStart", source="startup")
        n = self.propose("s1", {"kind": "go", "action": "Delete the stale test fixtures"})
        self.boxstep("pin", "dev", n)
        w = self.window()
        w.until(edge(" work [sh]", "◆1"))
        self.hook("s1", "dev", "UserPromptSubmit", prompt="go %s" % n)
        w.until(edge(" work [sh]", "◆"), wait=5)  # ruled: pinned, and nothing for him to do
        self.boxstep("outcome", n, stdin="deleted", session="s1")
        w.until(edge(" work [sh]", "◆1"), wait=5)  # AC4: its outcome, not yet seen
        w.type(ALT + b"n")
        w.until(edge(" work [sh]", "◆ dev #1 done  Delete the stale test fixtures  1/1"))
        self.assertEqual(self.ready()["pins"], 1)  # on show is not yet seen
        w.type(ALT + b"n")  # AC20: stepping on is seeing it, and one line says so
        w.until("dev #1 is done. You have seen it, so its pin has ended.")
        w.type(b" ")
        w.until(edge(" work [sh]", ""), wait=5)
        self.assertEqual(self.ready()["pins"], 0)

    def test_an_agent_that_finishes_out_of_view_is_ready_until_its_terminal_is_in_view(self):
        w = self.dev()
        self.ctl("status", "1", "s1", "working")
        self.ctl("status", "1", "s1", "idle")
        w.until(edge(" work [dev]", ""))  # AC22: finished in view, with a window open: idle at once
        self.ctl("open", "work")
        w.until(edge(" work  dev [sh]", ""))
        self.ctl("status", "1", "s1", "working")
        w.until(edge(" work  ○ dev [sh]", ""))
        self.ctl("status", "1", "s1", "idle")
        w.until(edge(" work  ● dev [sh]", "1"))  # finished out of view: ready, and counted
        w.type(ALT + b"n")
        w.until(edge(" work  ● dev [sh]", "dev ready  1/1"))
        w.type(ALT_RIGHT)
        w.until(edge(" work [dev] sh", ""))  # he looked: idle
        self.ctl("status", "1", "s1", "working")
        w.type(ALT + b"e")
        w.until(edge(" work  ○ dev [sh]", ""))
        self.shut(w)
        self.ctl("status", "1", "s1", "idle")  # with no window open he is not looking
        again = self.window()
        again.until(edge(" work  ● dev [sh]", "1"))
        self.shut(again)
        self.ctl("view", "1")  # nor does a call that changes the view while nobody looks
        last = self.window()
        last.until(edge(" work [dev] sh", ""))  # attached with it in view: now he has

    def test_an_agent_that_stops_with_a_thread_open_is_counted_once_as_its_thread(self):
        w = self.dev()
        self.ctl("open", "work")
        self.ctl("status", "1", "s1", "working")
        w.until(edge(" work  ○ dev [sh]", ""))
        self.propose("s1", {"question": "Ship it?"})
        w.until(edge(" work  ○ dev [sh]", "1"), wait=5)  # working, and its thread is counted
        self.ctl("status", "1", "s1", "idle")
        w.until(edge(" work  ● dev [sh]", "1"))  # asked: the same mark, and still one thing
        w.type(ALT + b"n")
        w.until(edge(" work  ● dev [sh]", "dev #1 asked  Ship it?  1/1"))

    def test_what_is_ready_and_who_was_looked_at_survive_an_upgrade(self):
        w = self.dev()
        self.ctl("open", "work")
        self.ctl("status", "1", "s1", "working")
        self.ctl("status", "1", "s1", "idle")
        w.type(ALT + b"k")  # a shell is in view: nothing
        self.boxstep("pin", "dev")
        shown = w.until(edge(" work  ● dev [sh]", "◆1"), wait=5)
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)
        w.type(b"echo after-$((4 + 4))\n")
        rows = w.until("after-8")
        self.assertEqual(rows[-1], shown[-1])  # the same row, and never `?` on the way
        w.type(ALT + b"q")
        w.until(edge(" work [dev] sh", "◆"))

    def test_a_narrow_window_cuts_the_names_and_keeps_the_marks_and_the_right_edge(self):
        self.store()
        w = self.window(rows=10, cols=20)
        w.until("ready$")
        self.ctl("agent", "1", "s1")
        self.ctl("status", "1", "s1", "blocked")
        self.ctl("open", "work", "hidden")
        self.ctl("open", "work", "hidden")
        w.until(edge(" work [● d] s  s", "4"))  # AC23, AC24: names to one letter, the mark kept
        w.resize(10, 32)
        w.until(edge(" work [● dev] sh  sh", "4"))
        w.type(ALT + b"n")
        # AC25: no room for the title, and the left gives way for the thing and its place only
        w.until(edge(" work [● d] s", "dev #1 asked  1/4"))

    # ---- the keys: one map, alt held or after the prefix (BOX-18)

    def gone(self, ids, wait=5):
        """Waits until the host's terminals are these: one hung up on takes a moment to end."""
        end = time.time() + wait
        while [t["id"] for ws in self.ctl("list")["workspaces"] for t in ws["terminals"]] != ids and time.time() < end:
            time.sleep(0.05)
        self.assertEqual([t["id"] for ws in self.ctl("list")["workspaces"] for t in ws["terminals"]], ids)

    def test_alt_b_goes_back_to_the_terminal_before_and_again_returns(self):
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"b")  # BOX-17 AC18: with nowhere to go back to, the key does nothing
        w.type(b"echo one-$BOXSTEP_TERMINAL-$((1 + 1))\n")
        w.until("one-1-2")
        w.type(ALT + b"c")
        w.until(edge(" work  sh [sh]", ""))
        w.type(ALT + b"b")  # BOX-18 AC12
        w.until(edge(" work [sh] sh", ""))
        w.type(ALT + b"b")  # BOX-17 AC13: pressed again it returns
        w.until(edge(" work  sh [sh]", ""))
        self.ctl("open", "work")  # however he reached it: here a call brought a third into view
        w.until(edge(" work  sh  sh [sh]", ""))
        w.type(PREFIX + b"b")
        w.until(edge(" work  sh [sh] sh", ""))
        w.type(ALT + b"b")
        w.until(edge(" work  sh  sh [sh]", ""))
        self.assertEqual(self.ctl("close", "2"), {})  # BOX-17 AC17: a closed terminal is never where back lands
        w.until(edge(" work  sh [sh]", ""))
        w.type(ALT + b"b")  # it is the one he was on before that
        w.until(edge(" work [sh] sh", ""))
        w.type(ALT + b"b")
        w.type(b"echo still-$BOXSTEP_TERMINAL-$((2 + 2))\n")
        w.until("still-3-4")

    def test_back_from_a_list_is_the_terminal_he_left_and_a_list_is_never_where_back_lands(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"c")
        w.until(edge(" work  sh [sh]", "3"))
        w.type(ALT + b"i")
        w.until("Ship the first thing?")
        w.type(ALT + b"b")  # BOX-17 AC15
        w.until(edge(" work  sh [sh]", "3"))
        self.assertIsNone(self.listed())
        w.type(ALT + b"b")  # BOX-17 AC14: reading the list did not change where back goes
        w.until(edge(" work [sh] sh", "3"))
        w.type(ALT + b"b")
        w.until(edge(" work  sh [sh]", "3"))
        w.type(ALT + b"i")
        w.until("Ship the first thing?")
        w.type(RIGHT)
        w.until("\n Ship the first thing?")
        w.type(ALT + b"b")  # from a card too: the terminal he left, and not the list
        w.until(edge(" work  sh [sh]", "3"))
        self.assertEqual((self.listed(), self.card()), (None, None))
        w.type(ALT + b"b")
        w.until(edge(" work [sh] sh", "3"))
        self.gone([1, 2])

    def test_alt_1_shows_the_agents_list_and_it_is_the_way_to_another_workspace(self):
        self.store()
        w = self.window()
        w.until("ready$")
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        self.ctl("workspace", "other", other, "hidden")
        self.ctl("agent", "2", "o1")
        w.until(edge(" work [sh]", "3"))
        w.type(ALT + b"1")  # BOX-18 AC10
        w.until("no agent")
        w.until(edge(" agents", "3"))
        self.assertEqual((self.listed(), self.ctl("list")["view"]), ("agents", 1))
        w.type(ALT + b"1")  # pressed again there, it leaves to the terminal
        w.until(edge(" work [sh]", "3"))
        self.assertIsNone(self.listed())
        w.type(PREFIX + b"1")
        w.until("no agent")
        w.type(ALT + b"i")  # the other list takes its place: there is one at most
        w.until("Ship the first thing?")
        self.assertEqual(self.listed(), "threads")
        w.type(ALT + b"1")
        rows = w.until("no agent")
        self.assertIn(" > dev ", "\n".join(rows))
        w.type(DOWN + b"\r")  # the list's own keys: down to ops, and into its view
        w.until(" > go to agent")
        w.type(b"\r")  # BOX-13 AC6: and once more is its terminal
        w.until(edge(" other [\u25cf ops]", "3"))
        self.assertIsNone(self.listed())
        w.type(ALT + b"b")  # and back is the terminal he left for the list
        w.until(edge(" work [sh]", "3"))
        self.gone([1, 2])

    def test_live_keybindings_update_hints_and_preserve_last_good_map(self):
        from pathlib import Path
        self.hook("s1", "dev", "SessionStart", source="startup")
        self.propose("s1", {"question": "Which key?"})
        path = Path(self.tmp) / ".config/boxstep/keybindings.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("global:\n  threads: alt+j\n  prefix: alt+m\n  close: none\n"
                        "list:\n  find: f\ncard:\n  discuss: u\n  drop: none\n")
        w = self.window()
        w.until(edge(" work [sh]", "1"))
        w.type(ALT + b"m")
        w.until("? keys   j threads")
        w.type(b"?")
        rows = w.until("press alt+m first")
        self.assertNotIn("x close", "\n".join(rows))
        w.type(LEFT)
        w.until("ready$")
        w.type(b"cat > /dev/null\n")
        self.assertEqual(self.ctl("agent", "1", "s1"), {})
        w.until(edge(" work [● dev]", "1"))
        path.write_text("global:\n  threads: alt+a\n")
        w.until("global collision")
        w.type(ALT + b"j")
        w.until("f find")
        w.type(b"ff")
        w.until("find: f_")
        w.type(LEFT)
        w.until(" > dev #1")
        w.type(RIGHT)
        rows = w.until("u discuss")
        self.assertNotIn("d drop", rows[-2])
        w.type(b"u")
        w.until("discuss dev #1:")
        w.type(UP)
        w.until("u discuss")
        path.unlink()
        w.until("c discuss   d drop")
        w.type(LEFT)
        w.until("/ find")

    def test_after_the_prefix_a_line_names_the_keys_that_move_him_until_the_next_key(self):
        w = self.window(rows=12, cols=60)
        w.until("ready$")
        w.until(edge(" work [sh]", ""))
        w.type(PREFIX)  # BOX-18 AC2. BOX-17 AC20: a first run, with nothing ready and nowhere back
        rows = w.until("? keys")
        self.assertEqual(rows[-1], " ? keys   i threads   1 agents")
        w.type(b"z")  # not a key of boxstep's: the prefix is spent and the key is dropped
        w.until(edge(" work [sh]", ""))
        self.store()
        w.type(ALT + b"c")
        w.until(edge(" work  sh [sh]", "3"), wait=5)
        w.type(PREFIX)
        rows = w.until("? keys")
        self.assertEqual(rows[-1], " ? keys   i threads   1 agents   n next   b back")  # whole at 60 columns
        w.type(b"b")  # the key after it acts as if alt were held
        w.until(edge(" work [sh] sh", "3"))
        w.type(b"echo typed-$((5 + 5))\n")
        rows = w.until("typed-10")
        self.assertIn("ready$ echo typed-", "\n".join(rows))  # no z before it

    def test_over_a_drawn_screen_the_line_after_the_prefix_takes_the_footers_place(self):  # BOX-17 AC21
        self.hook("s1", "dev", "SessionStart", source="startup")
        self.propose("s1", {"question": "Which key?"})
        w = self.window(rows=12, cols=60)
        w.until(edge(" work [sh]", "1"))
        line = " ? keys   i threads   1 agents   n next   b back"  # back is the terminal under the list
        w.type(ALT + b"i")
        before = w.until("/ find")
        w.type(PREFIX)
        rows = w.until("? keys")
        self.assertEqual((rows[:-2], rows[-2], rows[-1]), (before[:-2], line, before[-1]))
        w.type(b"z")
        self.assertEqual(self.until_gone(w, "? keys"), before)
        w.type(b"?")  # BOX-16 AC20: a bare `?` is no key
        self.assertEqual(w.later(), before)
        w.type(PREFIX + b"?")  # BOX-16 AC19: the page, from a list, and back to it as it was
        rows = w.until("hold alt (option)")
        self.assertEqual(rows[-2], " ← back")
        w.type(PREFIX)
        w.until(line)
        w.type(b"z")
        w.until("\n ← back")
        w.type(b"z")
        self.assertEqual(self.until_gone(w, "hold alt (option)"), before)
        w.type(RIGHT)
        w.until("\n Which key?")
        before = w.until("\n ← back   k pin")
        self.assertEqual(self.card(), "dev#1")
        w.type(PREFIX)
        rows = w.until("? keys")
        self.assertEqual((rows[:-2], rows[-2], rows[-1]), (before[:-2], line, before[-1]))
        w.type(b"?")
        w.until("hold alt (option)")
        w.type(b"?")
        self.assertEqual(self.until_gone(w, "hold alt (option)"), before)

    def test_the_line_after_the_prefix_leaves_what_he_is_typing_on_a_card_as_it_was(self):
        w = self.asking(self.ASK)
        w.until("→ answer")
        w.type(RIGHT + b"b, per token")
        before = w.until("b, per token")
        w.type(PREFIX)
        rows = w.until("? keys")
        self.assertNotIn("b, per token", "\n".join(rows))
        w.type(b"z")  # spent, and not typed on the line
        self.assertEqual(self.until_gone(w, "? keys"), before)
        w.type(b"!")
        w.until("b, per token!")

    KEYS_PAGE = [
        " keys",
        "\u2500" * 60,
        " hold alt (option), or press alt+/ first",
        " i threads      k pin",
        " 1 agents       c shell",
        " n next         a agent",
        " b back         s restart",  # BOX-22 AC22, AC23
        " q e terminals  x close",
        " v up           r rename",
        " \u2192 go to        \u2191 look back",
        " \u2190 back",
    ]

    def test_the_keys_page_is_as_drawn_and_any_key_leaves_it(self):
        w = self.window(rows=12, cols=60)
        w.until("ready$")
        w.type(b"echo under-$((6 + 6))\n")
        w.until("under-12")
        before = w.until(edge(" work [sh]", ""))
        w.type(PREFIX + b"?")  # BOX-18 AC21
        rows = w.until("hold alt (option)")
        self.assertEqual(rows[:-1], self.KEYS_PAGE)  # AC26, AC27: as drawn, whole at 60 by 12
        self.assertEqual(rows[-1], before[-1])  # the status row is under it
        w.type(b"x")  # BOX-16 AC22: any key leaves it, and is not the program's
        self.assertEqual(self.until_gone(w, "hold alt (option)"), before)  # BOX-16 AC19: the same screen, as it was
        w.type(ALT + b"?")  # with alt held it is alt+shift+/
        w.until("hold alt (option)")
        w.type(ALT + b"?")
        self.until_gone(w, "hold alt (option)")
        w.type(PREFIX + b"?")
        w.until("hold alt (option)")
        w.type(LEFT)
        self.assertEqual(self.until_gone(w, "hold alt (option)"), before)
        w.type(ALT + b"?")
        w.until("hold alt (option)")
        w.type(ALT + b"c")  # a key of boxstep's leaves it and does what it does
        w.until(edge(" work  sh [sh]", ""))
        w.type(b"echo typed-$((7 + 7))\n")
        w.until("typed-14")

    def test_alt_left_is_the_programs(self):
        w = self.window()
        w.until("ready$")
        w.type(b"cat -v\n")
        time.sleep(0.3)
        w.type(b"a")
        w.type(b"b")
        w.type(ALT_LEFT)  # BOX-18 AC7: alt+left is not a key of boxstep's
        w.type(b"c\n")
        rows = w.until("ab^[[1;3Dc")
        self.assertEqual(self.ids(), [1])
        self.assertTrue(rows[-1].startswith(" work [sh]") and "sh] sh" not in rows[-1], rows[-1])

    # ---- closing a terminal and renaming a shell (BOX-17)

    CLOSE_SHELL = ["┌────────────────────────────┐",
                   "│                            │",
                   "│  close sh?                 │",
                   "│                            │",
                   "│  [ back ]      close       │",
                   "│                            │",
                   "│  ←→ choose   enter select  │",
                   "└────────────────────────────┘"]

    def test_close_asks_in_a_box_that_opens_on_back_and_no_key_reaches_the_program(self):
        w = self.window(rows=12, cols=60)
        w.until("ready$")
        w.type(b"cat -v\n")
        time.sleep(0.3)
        w.type(ALT + b"x")
        rows = w.until("close sh?")
        found = [row.strip() for row in rows[:-1] if row.strip()[:1] in "┌│└" and row.strip()]
        self.assertEqual(found, self.CLOSE_SHELL)  # AC28, AC29: whole at 60 by 12, no second line for a shell
        self.assertTrue(rows[0].startswith("ready$ cat -v"))  # it covers only the lines under it
        self.assertTrue(rows[-1].startswith(" work [sh]"))
        for key in (b"y", b"x", b"c", ALT + b"c", ALT + b"i", ALT + b"x", ALT + b"/", b"?", UP, DOWN, b" ",
                    b"\x1b[200~\rpasted\r\x1b[201~"):
            w.type(key)
        rows = w.later()
        self.assertIn("[ back ]      close", "\n".join(rows))
        self.assertEqual((self.ids(), self.listed()), ([1], None))
        w.type(RIGHT)
        w.until("back      [ close ]")
        w.type(b"\t")
        w.until("[ back ]      close")
        w.type(LEFT)
        w.until("back      [ close ]")
        w.type(b"\x1b")  # escape is back, whatever is chosen
        self.until_gone(w, "close sh?")
        w.type(PREFIX + b"x")
        w.until("[ back ]      close")  # it opens on back again
        w.type(b"\r")
        self.until_gone(w, "close sh?")
        w.type(b"mine\n")
        rows = w.until("mine")
        self.assertEqual([row for row in rows[1:-1] if row], ["mine", "mine"])  # and not one of those keys came
        self.assertEqual(self.ids(), [1])

    def test_after_a_close_the_terminal_before_it_on_the_row_is_in_view(self):
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"c")
        w.until(edge(" work  sh [sh]", ""))
        w.type(ALT + b"c")
        w.until(edge(" work  sh  sh [sh]", ""))
        w.type(ALT + b"q")
        w.until(edge(" work  sh [sh] sh", ""))
        w.type(ALT + b"x" + RIGHT + b"\r")
        w.until(edge(" work [sh] sh", ""))  # AC30: before it, though he came from the one after
        self.gone([1, 3])
        w.type(ALT + b"b")  # AC17: where back goes is still the one he came from
        w.until(edge(" work  sh [sh]", ""))
        w.type(ALT + b"b")
        w.until(edge(" work [sh] sh", ""))
        w.type(ALT + b"x" + RIGHT + b"\r")  # with none before it, the one after
        w.until(edge(" work [sh]", ""))
        self.gone([3])
        w.type(ALT + b"b")  # AC17, AC18
        w.type(b"echo on-$BOXSTEP_TERMINAL-$((3 + 3))\n")
        w.until("on-3-6")

    def test_a_program_that_exits_leaves_him_where_a_close_does(self):
        w = self.window()
        w.until("ready$")
        for want in (" work  sh [sh]", " work  sh  sh [sh]"):
            w.type(ALT + b"c")
            w.until(edge(want, ""))
        w.type(ALT + b"q")
        w.until(edge(" work  sh [sh] sh", ""))
        w.type(b"exit\n")
        w.until(edge(" work [sh] sh", ""))
        self.gone([1, 3])

    def test_a_workspace_goes_with_its_last_terminal_and_he_is_where_back_goes_or_on_the_agents_list(self):
        self.store()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        for name in ("api", "site", "far"):
            os.mkdir(os.path.join(self.tmp, name))
        for name in ("api", "site"):
            self.ctl("workspace", name, os.path.join(self.tmp, name))
            w.until(edge(" %s [sh]" % name, "3"))
        self.ctl("workspace", "far", os.path.join(self.tmp, "far"), "hidden")  # one he has not been to
        w.type(ALT + b"1" + ALT + b"b" + ALT + b"b")
        w.until(edge(" api [sh]", "3"))
        w.type(ALT + b"b")
        w.until(edge(" site [sh]", "3"))
        w.type(ALT + b"x" + RIGHT + b"\r")
        w.until(edge(" api [sh]", "3"))  # AC32: where back goes, and not the nearest
        self.gone([1, 2, 4])
        self.assertEqual([ws["name"] for ws in self.ctl("list")["workspaces"]], ["work", "api", "far"])
        w.type(ALT + b"x" + RIGHT + b"\r")
        w.until(edge(" work [sh]", "3"))  # and the one before that
        self.gone([1, 4])
        w.type(ALT + b"x" + RIGHT + b"\r")
        rows = w.until(edge(" agents", "3"))  # with nowhere to go back to, the agents list
        self.assertEqual(self.listed(), "agents")
        self.assertNotIn("work", "\n".join(rows[:-1]))
        self.gone([4])
        w.type(LEFT)
        w.until(edge(" far [sh]", "3"))

    def test_an_agent_whose_terminal_he_closed_stays_in_the_list_with_no_session(self):
        w = self.dev()
        w.type(ALT + b"c")
        w.until(edge(" work  dev [sh]", ""))
        w.type(ALT + b"q")
        w.until(edge(" work [dev] sh", ""))
        w.type(ALT + b"x")
        rows = w.until("close dev?")
        self.assertIn("│  its session ends          │", "\n".join(rows))  # AC28
        w.type(b"\t\r")
        w.until(edge(" work [sh]", ""))
        self.gone([2])
        self.hook("s1", "dev", "SessionEnd", reason="other")  # what its harness says when it is hung up on
        w.type(ALT + b"1")
        rows = w.until("no session")  # AC31
        self.assertRegex("\n".join(rows), r"(?m)^ [> ] dev +no session")

    def test_closing_the_last_terminal_of_all_asks_the_same_and_ends_boxstep(self):
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"x")
        w.until("close sh?")
        w.type(RIGHT + b"\r")
        w.exit_code()
        self.windows.remove(w)
        end = time.time() + 5
        while os.path.exists(self.sock) and time.time() < end:
            time.sleep(0.05)
        self.assertFalse(os.path.exists(self.sock))

    def test_a_program_that_will_not_hang_up_is_out_of_sight_at_once_and_is_killed(self):
        w = self.window()
        w.until("ready$")
        deaf = self.script("deaf.py", "import signal, time\nsignal.signal(signal.SIGHUP, signal.SIG_IGN)\nprint('deaf now', flush=True)\ntime.sleep(60)\n")
        self.ctl("open", "work", "--", sys.executable, deaf)
        w.until("deaf now")
        w.type(ALT + b"x" + RIGHT + b"\r")
        rows = w.until(edge(" work [sh]", ""), wait=3)
        self.assertNotIn("python", rows[-1].lower())
        self.assertEqual(self.ids(), [1, 2])  # it runs still
        w.type(ALT + b"e" + ALT + b"b")  # and no key of his goes to it
        w.type(b"echo on-$BOXSTEP_TERMINAL-$((3 + 3))\n")
        w.until("on-1-6")
        end = time.time() + 9
        while self.ids() != [1] and time.time() < end:
            time.sleep(0.1)
        self.assertEqual(self.ids(), [1])

    def test_close_and_rename_do_nothing_outside_a_terminal(self):
        self.store()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        w.type(ALT + b"i")
        w.until("Ship the first thing?")
        before = w.later()
        w.type(ALT + b"x" + ALT + b"r")  # AC33
        self.assertEqual(w.later(), before)
        w.type(RIGHT)
        w.until("\n Ship the first thing?")
        before = w.later()
        w.type(ALT + b"x" + ALT + b"r")
        self.assertEqual(w.later(), before)
        self.assertEqual(self.ids(), [1])

    def test_a_terminal_that_ends_under_the_box_takes_the_box_with_it(self):
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"c")
        w.until(edge(" work  sh [sh]", ""))
        w.type(ALT + b"x" + RIGHT)
        w.until("[ close ]")
        self.assertEqual(self.ctl("close", "2"), {})
        w.until(edge(" work [sh]", ""))
        self.until_gone(w, "close sh?")
        w.type(b"\r")
        time.sleep(0.3)
        self.assertEqual(self.ids(), [1])

    def test_a_shell_is_renamed_on_the_status_row(self):
        w = self.dev(rows=12, cols=60)
        w.type(ALT + b"r")  # AC37: an agent's terminal has the agent's name
        self.assertTrue(w.later()[-1].startswith(" work [dev]"))
        w.type(ALT + b"c")
        w.until(edge(" work  dev [sh]", ""))
        w.type(ALT + b"r")
        rows = w.until("rename sh:")
        self.assertEqual(rows[-1], " rename sh:       enter rename    ↑ back")  # AC34: it starts empty
        w.type(b"lgs" + LEFT + LEFT + b"o" + RIGHT + RIGHT + b"X\x7f")
        w.until(" rename sh:  logs     enter rename    ↑ back")
        w.type(b"\r")
        w.until(edge(" work  dev [logs]", ""))  # AC35
        self.assertEqual(self.ctl("list")["workspaces"][0]["terminals"][1]["name"], "logs")
        for leave in (b"\r", b"  \r", b"new" + UP, b"new\x1b"):  # AC35, AC36: the old name stays
            w.type(PREFIX + b"r")
            rows = w.until("rename logs:")
            self.assertNotIn("new", rows[-1])
            w.type(leave[:-1] if leave.endswith(b"\x1b") else leave)
            if leave.endswith(b"\x1b"):
                w.until("new")
                w.type(b"\x1b")
            w.until(edge(" work  dev [logs]", ""))
        w.type(b"echo typed-$((7 + 7))\n")
        rows = w.until("typed-14")
        self.assertIn("ready$ echo typed", "\n".join(rows))  # nothing of all that reached the shell
        w.type(ALT + b"v")
        w.until(" > logs →")  # AC35: the `terminals` section
        w.type(RIGHT)
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)
        w.until(edge(" work  dev [logs]", ""))

    def test_the_line_a_shell_is_renamed_on_takes_a_name_and_no_more(self):
        w = self.window(rows=12, cols=60)
        w.until("ready$")
        w.type(ALT + b"r")
        w.until("rename sh:")
        w.type(b"\x1b[200~web\r\x03logs\x1b[201~")  # a paste is text on it, and never its enter
        w.until("rename sh:  web logs")
        w.type(b"\x7f" * 20 + b"n" * 40 + b"\r")
        w.until(edge(" work [" + "n" * 24 + "]", ""))
        w.type(ALT + b"r" + b"m" * 40)
        rows = w.until("mmm")
        self.assertEqual(rows[-1], " rename " + "n" * 24 + ":  " + "m" * 24)  # AC58, AC59: the keys gave way whole
        w.type(ALT + b"c")  # a key of boxstep's leaves the line, and does what it does
        w.until(edge(" work  " + "n" * 24 + " [sh]", ""))

    def test_the_prefixs_line_takes_the_rename_lines_place_until_the_next_key(self):
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"r" + b"lo")
        w.until("rename sh:  lo")
        w.type(PREFIX)
        rows = w.until("? keys")
        self.assertEqual(rows[-1], " ? keys   i threads   1 agents")
        w.type(b"z")  # no key of boxstep's
        w.until("rename sh:  lo")
        w.type(b"g\r")
        w.until(edge(" work [log]", ""))

    def test_what_is_pasted_is_the_programs_even_an_escape_and_a_letter_of_the_map(self):
        w = self.window()
        w.until("ready$")
        w.type(b"cat -v\n")
        time.sleep(0.3)
        w.type(b"\x1b[200~a" + ALT + b"c" + b"b" + PREFIX + b"c\x1b[201~" + b"\n")  # as an emulator sends a paste
        w.until("^[[200~a^[cb^[/c^[[201~")
        w.type(b"\x1b[200~d" + ALT + b"c")  # one that arrives in pieces, its end mark split too
        time.sleep(0.2)
        w.type(ALT + b"i" + b"e\x1b[20")
        time.sleep(0.2)
        w.type(b"1~\n")
        rows = w.until("^[[200~d^[c^[ie^[[201~")
        self.assertEqual(self.ids(), [1])  # no shell was opened, and no list
        self.assertIsNone(self.listed())
        self.assertTrue(rows[-1].startswith(" work [sh]") and "sh] sh" not in rows[-1], rows[-1])
        w.type(ALT + b"c")  # and after the paste the keys are boxstep's again
        w.until(" work  sh [sh]")

    def test_the_agents_list_and_where_back_goes_survive_an_upgrade(self):
        self.store()
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"c")
        w.until(edge(" work  sh [sh]", "3"))
        w.type(ALT + b"1")
        w.until("no agent")
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)
        found = self.ctl("list")
        self.assertEqual((found["list"], found["card"], found["view"]), ("agents", None, 2))
        w.type(ALT + b"1")  # still the agents list: its key leaves it
        w.until(edge(" work  sh [sh]", "3"))
        w.type(ALT + b"b")  # and back still goes to the terminal before
        w.until(edge(" work [sh] sh", "3"))

    # ---- the lists: threads and agents, one list (BOX-14)

    def backdate(self, handle, event, number, seconds):
        """Moves one event of a thread's log into the past, as if it had happened then."""
        path = os.path.join(self.tmp, "boxstep", "threads", handle, "events.jsonl")
        with open(path) as f:
            events = [json.loads(line) for line in f.read().splitlines()]
        found = [e for e in events if e["event"] == event and e["thread"] == number]
        self.assertEqual(len(found), 1, (event, number))
        found[0]["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))
        with open(path, "w") as f:
            f.write("".join(json.dumps(e) + "\n" for e in events))

    def aged(self):
        """`store()`, with each thread's time one that reads the same for the length of a test."""
        self.store()
        self.backdate("dev", "ThreadProposed", "1", 3 * 3600 + 90)
        self.backdate("dev", "ThreadProposed", "2", 14 * 60 + 20)
        self.backdate("ops", "ThreadProposed", "1", 9 * 60 + 20)
        self.backdate("dev", "ThreadRuled", "3", 6 * 60 + 20)
        self.backdate("dev", "ThreadProposed", "4", 2 * 3600 + 90)

    def body(self, rows):
        """A list as drawn: the window's rows but the footer's and the status row, to its last line."""
        rows = rows[:-2]
        while rows and not rows[-1]:
            rows = rows[:-1]
        return rows

    def test_the_threads_list_is_its_name_a_rule_and_sections_of_rows_oldest_first(self):
        self.aged()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        w.type(ALT + b"i")
        rows = w.until("held up")
        self.assertEqual(self.body(rows), [
            " threads",  # AC1, AC2: its name and nothing else; the one count is the status row's
            "─" * 80,
            " ready for you",  # AC6, AC19: every thread that asks, the one that has asked longest first
            " > dev #1   ask  Ship the first thing?    asked 3h",  # AC14, AC23, AC24
            "   dev #2   ask  Ship the second thing?   asked 14m",
            "   ops #1   ask  Scale the ops thing?     asked 9m",
            "",
            " ruled, not done",
            "   dev #3   go   merge the ruled thing    ruled 6m",
            "",
            " held up",  # one that waits on another thread; the row reads as the others do
            "   dev #4   ask  Ship the blocked thing?  asked 2h",
        ])
        self.assertEqual(rows[-2], " ↑↓ move   → open   ← back   k pin   / find")  # BOX-16 AC1, AC4, AC10
        self.assertRegex(rows[-1], edge(" threads", "3"))
        shown = "\n".join(rows).lower().replace("ship the blocked thing?", "")  # a title is the agent's own words
        for word in ("waiting", "blocked", "needs"):  # AC45
            self.assertNotIn(word, shown)
        w.type(UP)  # AC25: the first row stops it
        w.type(DOWN + DOWN + DOWN)  # and section names and blank lines are no stops
        w.until(" > dev #3")
        w.type(DOWN + DOWN + DOWN)  # nor is there anything after the last row
        rows = w.until(" > dev #4")
        w.type(ALT + b"n")  # AC21: the status row steps in the list's order, from the top down
        w.until(edge(" threads", "dev #1 asked  Ship the first thing?  1/3"))
        w.type(ALT + b"n")
        w.until(edge(" threads", "dev #2 asked  Ship the second thing?  2/3"))
        w.type(ALT + b"n")
        w.until(edge(" threads", "ops #1 asked  Scale the ops thing?  3/3"))
        w.type(ALT_RIGHT)  # and going to the thing on show is going into its row
        rows = w.until("\n Scale the ops thing?")
        self.assertRegex(rows[0], r"^ ops #1   ask ")
        w.type(LEFT)
        w.until(" > ops #1")
        self.assertFalse(rings(w))  # AC46

    def test_what_is_pinned_is_on_top_once_and_k_pins_the_row_under_the_cursor(self):
        self.aged()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        w.type(ALT + b"i")
        w.until(" > dev #1")
        w.type(DOWN + DOWN)
        w.until(" > ops #1")
        w.type(b"k")  # AC13: the bare key, the moment the list is open
        rows = w.until("◆ pinned")
        self.assertEqual(self.body(rows)[2:8], [
            " ◆ pinned",  # AC9
            " > ops #1   ask  Scale the ops thing?     asked 9m",  # AC26: the cursor went with it
            "",
            " ready for you",
            "   dev #1   ask  Ship the first thing?    asked 3h",  # AC10: and it is in no other section
            "   dev #2   ask  Ship the second thing?   asked 14m",
        ])
        self.assertEqual(rows[-2], " ↑↓ move   → open   ← back   k unpin   / find")  # BOX-16 AC5
        w.until(edge(" threads", "◆1  2"))  # and no sentence says so
        self.assertEqual(self.ready()["pins"], 1)
        time.sleep(1.1)  # a pin's time is kept to the second
        self.boxstep("pin", "dev", "3")  # AC20: pinned rows go in the order pinned, whatever their state
        rows = self.until_gone(w, "ruled, not done")
        self.assertEqual(self.body(rows)[2:5], [
            " ◆ pinned",
            " > ops #1   ask  Scale the ops thing?     asked 9m",
            "   dev #3   go   merge the ruled thing    ruled 6m",
        ])
        self.assertNotIn("ruled, not done", "\n".join(rows))  # AC3: a section with no rows is not shown
        w.type(ALT + b"k")  # with alt held it is the same key, on the same row
        w.until(edge(" threads", "◆  3"), wait=5)
        rows = self.body(w.until(" > ops #1"))
        self.assertEqual(rows[2:4], [" ◆ pinned", "   dev #3   go   merge the ruled thing    ruled 6m"])
        self.assertEqual(rows[8], " > ops #1   ask  Scale the ops thing?     asked 9m")
        self.assertFalse(rings(w))

    def test_k_on_a_thread_pinned_only_through_its_agent_ends_the_agents_pin(self):
        self.store()
        self.boxstep("pin", "ops")
        w = self.window()
        w.until(edge(" work [sh]", "◆1  2"))
        w.type(ALT + b"i")
        rows = w.until(" > ops #1")  # pinned, so on top: the first row
        self.assertIn("◆ pinned", "\n".join(rows))
        w.type(b"k")
        w.until(edge(" threads", "3"), wait=5)
        self.assertEqual(self.ready()["pins"], 0)
        self.assertNotIn("◆ pinned", "\n".join(w.screen()))

    def test_a_pinned_outcome_is_on_top_until_it_is_opened_and_then_it_closed_today(self):
        self.hook("s1", "dev", "SessionStart", source="startup")
        n = self.propose("s1", {"kind": "go", "action": "Delete the stale test fixtures"})
        m = self.propose("s1", {"question": "Keep it?"})
        self.boxstep("pin", "dev", n)
        self.hook("s1", "dev", "UserPromptSubmit", prompt="go %s" % n)
        self.boxstep("outcome", n, stdin="deleted", session="s1")
        self.boxstep("drop", m, stdin="", session="s1")
        w = self.window()
        w.until(edge(" work [sh]", "◆1"))
        w.type(ALT + b"i")
        rows = w.until("closed today")
        self.assertEqual(self.body(rows)[2:], [
            " ◆ pinned",
            " > dev #1   go   Delete the stale test fixtures  done <1m",
            "",
            " closed today",
            "   dev #2   ask  Keep it?                        dropped <1m",
        ])
        w.type(RIGHT)  # AC12: opening it is seeing it, so its pin ends
        rows = w.until("ago")
        self.assertEqual(self.card(), "dev#1")
        w.until("dev #1 is done. You have seen it, so its pin has ended.")  # BOX-15 AC38
        rows = self.until_gone(w, "◆", wait=5)
        self.assertEqual(rows[-2], " dev #1 is done. You have seen it, so its pin has ended.")  # BOX-16 AC23: in the footer's place
        self.assertRegex(rows[-1], edge(" threads", ""))  # and nowhere else
        self.assertEqual(self.ready()["pins"], 0)
        w.type(UP)  # until the next key
        self.assertEqual(self.until_gone(w, "its pin has ended")[-2], " ← back")
        w.type(LEFT)
        w.until(edge(" threads", ""), wait=5)
        rows = w.until(" > dev #1")
        self.assertEqual(rows[-2], " ↑↓ move   → open   ← back   / find")  # BOX-16 AC6: a closed thread can't be pinned
        w.type(b"k")
        self.assertEqual((w.later(), self.ready()["pins"]), (rows, 0))
        self.assertEqual(self.body(rows)[2:], [
            " closed today",
            " > dev #1   go   Delete the stale test fixtures  done <1m",
            "   dev #2   ask  Keep it?                        dropped <1m",
        ])

    def test_find_narrows_as_he_types_and_left_clears_it_before_it_leaves_the_list(self):
        self.aged()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        w.type(ALT + b"i")
        rows = w.until(" > dev #1")
        self.assertNotIn("find:", "\n".join(rows))  # AC30: it does not open already typing
        w.type(b"/")  # AC31
        w.until(" find: _")
        w.type(b"SHIP")
        rows = w.until(" find: SHIP_")
        self.assertEqual(rows[-2], " type to find   ↑↓ move   → open   ← clear")  # BOX-16 AC8
        self.assertEqual(self.body(rows)[2:], [
            " find: SHIP_",
            "",
            " ready for you",  # AC32: by its title, and the sections stay
            " > dev #1   ask  Ship the first thing?    asked 3h",
            "   dev #2   ask  Ship the second thing?   asked 14m",
            "",
            " held up",
            "   dev #4   ask  Ship the blocked thing?  asked 2h",
        ])
        w.type(b"k/")  # while he types, the list's letters are letters
        rows = w.until(" find: SHIPk/_")
        self.assertEqual(self.body(rows)[4], " nothing matches")  # AC37
        self.assertEqual(rows[-2], " type to find   ← clear")
        w.type(b"\x7f\x7f")
        w.until(" find: SHIP_")
        w.type(DOWN)  # AC33
        w.until(" > dev #2")
        w.type(RIGHT)
        w.until("ago")
        self.assertEqual(self.card(), "dev#2")
        w.type(LEFT)  # AC36: back from the row, the list is still narrowed and the cursor is on it
        rows = w.until(" > dev #2")
        self.assertEqual(self.body(rows)[2], " find: SHIP")
        self.assertEqual(rows[-2], " ↑↓ move   → open   ← clear   k pin   / find")  # left clears first
        self.assertNotIn("ops #1", "\n".join(rows))
        w.type(LEFT)  # AC35: left clears what was typed
        rows = w.until("ops #1")
        self.assertNotIn("find:", "\n".join(rows))
        self.assertIn(" > dev #2", "\n".join(rows))
        self.assertEqual(self.listed(), "threads")
        w.type(LEFT)  # and a second left leaves the list
        w.until(edge(" work [sh]", "3"))
        self.assertEqual(self.ready()["pins"], 0)
        w.type(ALT + b"i" + b"/")
        w.until(" find: _")
        w.type(b"ops")  # by its agent
        rows = w.until(" > ops #1")
        self.assertNotIn("dev #", "\n".join(rows))
        w.type(b"\x1b")  # escape does what left does
        w.until("dev #1")

    def test_what_is_pasted_into_a_list_is_text_to_find_or_nothing_and_never_its_keys(self):
        self.store()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        w.type(ALT + b"i")
        w.until(" > dev #1")
        w.type(b"\x1b[200~k/k" + ALT + b"c\x1b[201~")  # as an emulator sends a paste
        w.type(DOWN)
        rows = w.until(" > dev #2")
        self.assertNotIn("find:", "\n".join(rows))
        self.assertEqual(self.ready()["pins"], 0)
        self.assertEqual(self.ids(), [1])
        w.type(b"/\x1b[200~o\x1b[201~" + b"\x1b[200~ps\x1b[20")  # and one whose end mark comes in pieces
        time.sleep(0.2)
        w.type(b"1~")
        rows = w.until(" find: ops_")
        self.assertIn(" > ops #1", "\n".join(rows))
        w.type(LEFT + LEFT)
        rows = w.until(edge(" work [sh]", "3"))
        self.assertEqual([r for r in rows[:-1] if r.strip()], ["ready$"])  # none of it reached the shell

    def test_a_paste_is_never_keys_over_the_keys_page_or_after_the_prefix(self):
        self.store()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        w.type(ALT + b"i")
        w.until(" > dev #1")
        w.type(ALT + b"?")
        w.until("hold alt (option)")
        w.type(b"\x1b[200~k\rgo 3\r\x1b[201~")  # a paste is no key: the page stays, and nothing of it acts
        time.sleep(0.5)
        self.assertIn("hold alt (option)", "\n".join(w.screen()))
        w.type(b" ")
        self.until_gone(w, "hold alt (option)")
        w.type(PREFIX + b"\x1b[200~k\rgo 3\r\x1b[201~")  # nor after the prefix, which it spends
        time.sleep(0.5)
        w.type(DOWN)
        rows = w.until(" > dev #2")
        self.assertEqual((self.listed(), self.card(), self.ready()["pins"]), ("threads", None, 0))
        self.assertNotIn("find:", "\n".join(rows))
        w.type(LEFT)
        w.until(edge(" work [sh]", "3"))
        w.type(b"cat -v\n")
        time.sleep(0.3)
        w.type(PREFIX + b"\x1b[200~i\x1b[201~\n")  # over a terminal it is the program's, prefix or not
        w.until("^[[200~i^[[201~")
        self.assertIsNone(self.listed())

    def test_k_waits_for_the_store_to_say_how_the_last_change_came_out(self):
        self.store()
        slow = os.path.join(self.tmp, "slow")
        os.mkdir(slow)
        with open(os.path.join(slow, "boxstep"), "w") as f:
            f.write('#!/bin/sh\nif [ "$1" = overview ]; then sleep 1; fi\nexec %s "$@"\n' % CORE)
        os.chmod(os.path.join(slow, "boxstep"), 0o755)
        self.env["PATH"] = slow + ":" + self.env["PATH"]
        w = self.window()
        w.until(edge(" work [sh]", "3"), wait=15)
        w.type(ALT + b"i")
        w.until(" > dev #1")
        w.type(b"k")
        time.sleep(0.6)  # the pin is made, and the list still shows the row as it was
        self.assertEqual(self.ready()["pins"], 1)
        w.type(b"k")  # a guess: nothing is asked of the store, and nothing is said (BOX-14 AC13)
        rows = w.until("◆ pinned", wait=15)
        self.assertNotIn("refused", "\n".join(w.screen()))
        self.assertEqual(self.ready()["pins"], 1)
        w.type(b"k")  # and once the list shows the pin, k ends it
        self.until_gone(w, "◆ pinned", wait=15)
        self.assertEqual(self.ready()["pins"], 0)

    def test_coming_back_from_a_thread_that_was_ruled_the_cursor_is_on_the_next_that_asks(self):
        self.store()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        w.type(ALT + b"i")
        w.until(" > dev #1")
        w.type(RIGHT)
        w.until("ago")
        self.assertEqual(self.card(), "dev#1")
        self.hook("s1", "dev", "UserPromptSubmit", prompt="1: ship it")  # ruled while its card is open
        w.until(edge(" threads", "2"), wait=5)
        w.type(LEFT)
        rows = w.until(" > dev #2")  # AC26: the row that took its place
        self.assertIn("   dev #1   ask  Ship the first thing?", "\n".join(rows))  # ruled, not done
        w.type(RIGHT)
        w.until("ago")
        self.assertEqual(self.card(), "dev#2")
        w.type(LEFT)
        w.until(" > dev #2")  # AC29: one he only read is where he comes back to

    def test_the_agents_list_has_every_agent_and_every_workspace_with_none(self):
        self.aged()
        self.hook("q1", "qa", "SessionStart", source="startup")
        w = self.window()
        w.until("ready$")
        self.ctl("agent", "1", "s1")
        self.ctl("status", "1", "s1", "working")
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        self.ctl("workspace", "other", other, "hidden")
        w.until(edge(" work [○ dev]", "3"))
        w.type(ALT + b"1")
        rows = w.until("no agent")
        self.assertEqual(self.body(rows), [
            " agents",
            "─" * 80,
            " ready for you",
            " > ops   not here  asked 9m",  # AC16; its session is in no terminal of this host
            "",
            " the rest",  # AC7: whatever its word
            "   dev             working <1m   work   here",  # AC17, and AC18: its threads are the other list's
            "   qa    not here",
            "",
            " no agent",  # AC8
            "   other",
            "",
            "   new agent →",  # BOX-17 AC42
        ])
        w.type(RIGHT)  # BOX-13 AC1: an agent's view opens, with a terminal here or without
        w.until(" > #1")
        w.type(LEFT)
        w.until(" > ops ")
        self.ctl("status", "1", "s1", "blocked")
        rows = w.until("paused")
        self.assertEqual(self.body(rows)[2:5], [
            " ready for you",  # AC6, AC18: paused, with threads that ask, is one row
            " > ops   not here  asked 9m",
            "   dev             paused <1m   work   here",
        ])
        self.assertRegex(rows[-1], edge(" agents", "4"))
        w.type(DOWN + b"k")  # AC13: the agent under the cursor
        rows = w.until("◆ pinned", wait=5)
        self.assertEqual(self.body(rows)[2:4], [" ◆ pinned", " > dev             paused <1m   work   here"])
        w.type(b"k")
        self.until_gone(w, "◆ pinned")
        w.type(b"/")
        w.type(b"oth")  # AC32: by its workspace, or its name
        rows = w.until(" find: oth_")
        self.assertEqual(self.body(rows)[4:], [" no agent", " > other"])
        w.type(b"\r")  # AC27: a workspace with no agent shows its terminal
        w.until(edge(" other [sh]", "4"))
        self.assertIsNone(self.listed())
        w.type(ALT + b"b")
        w.until(edge(" work [● dev]", "4"))

    def test_a_turn_that_ends_under_a_list_leaves_the_agent_ready_until_the_list_is_left(self):
        w = self.dev()
        self.ctl("status", "1", "s1", "working")
        w.until(edge(" work [○ dev]", ""))
        w.type(ALT + b"1")
        w.until("working")
        self.ctl("status", "1", "s1", "idle")  # BOX-12 AC22: under a list its terminal is not in view
        rows = w.until(edge(" agents", "1"))
        self.assertEqual(self.body(rows)[2:], [" ready for you", " > dev     ready <1m   work   here", "", "   new agent →"])
        w.type(LEFT)
        w.until(edge(" work [dev]", ""))  # now he has looked

    def test_a_turn_that_ends_under_a_card_is_not_looked_at_when_a_list_is_opened_from_the_card(self):
        self.hook("o1", "ops", "SessionStart", source="startup")
        self.propose("o1", {"question": "Scale the ops thing?"})
        self.hook("s1", "dev", "SessionStart", source="startup")
        w = self.window()
        w.until("ready$")
        self.assertEqual(self.ctl("agent", "1", "s1"), {})
        self.ctl("status", "1", "s1", "working")
        w.until(edge(" work [○ dev]", "1"))
        w.type(ALT + b"i")
        w.until(" > ops #1")
        w.type(RIGHT)
        w.until("ago")
        self.assertEqual(self.card(), "ops#1")
        self.ctl("status", "1", "s1", "idle")  # its turn ends under the card
        w.until(edge(" threads", "2"), wait=5)
        w.type(ALT + b"1")  # BOX-12 AC22: the list is drawn over a terminal he has still not looked at
        rows = w.until(" agents")
        time.sleep(0.5)
        rows = w.screen()
        self.assertRegex(rows[-1], edge(" agents", "2"))
        self.assertIn("ready <1m", "\n".join(rows))
        self.assertEqual((self.listed(), self.card()), ("agents", None))
        w.type(LEFT)
        w.until(edge(" work [dev]", "1"))  # now he has

    def test_a_list_opened_before_the_store_has_answered_is_on_its_first_row_when_it_does(self):
        self.store()
        slow = os.path.join(self.tmp, "slow")
        os.mkdir(slow)
        with open(os.path.join(slow, "boxstep"), "w") as f:
            f.write('#!/bin/sh\nif [ "$1" = overview ]; then sleep 1.5; fi\nexec %s "$@"\n' % CORE)
        os.chmod(os.path.join(slow, "boxstep"), 0o755)
        self.env["PATH"] = slow + ":" + self.env["PATH"]
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"1")
        rows = w.until(" > work")  # all the host knows by itself: a workspace with no agent
        self.assertNotIn("ready for you", "\n".join(rows))
        w.until(" > dev ")  # BOX-14 AC24: its rows came after it opened, and it is on the first of them

    def test_empty_lists_say_so_in_a_sections_words(self):
        w = self.window()
        w.until("ready$")
        w.until(edge(" work [sh]", ""))
        w.type(ALT + b"i")
        rows = w.until("no threads")
        self.assertEqual(self.body(rows), [" threads", "─" * 80, " no threads"])  # AC43, AC44
        self.assertEqual(rows[-2], " ← back")  # BOX-16 AC7
        w.type(DOWN + RIGHT + b"k/x" + ALT + b"n")  # and no key has anything to act on
        self.assertEqual(w.later(), rows)  # BOX-16 AC4, AC25: nothing, and no word about it
        w.type(ALT + b"1")
        rows = w.until("no agent")
        self.assertEqual(self.body(rows), [" agents", "─" * 80, " no agent", " > work", "", "   new agent →"])
        self.assertEqual(rows[-2], " ↑↓ move   → open   ← back   / find")  # BOX-16 AC6
        w.type(b"k")
        self.assertEqual(w.later(), rows)

    def test_a_short_narrow_window_cuts_the_title_and_says_more_below_above_the_footer(self):
        self.aged()
        w = self.window(rows=10, cols=40)
        w.until(edge(" work [sh]", "3"))
        w.type(ALT + b"i")
        rows = w.until("more below")
        self.assertEqual(rows, [
            " threads",
            "─" * 40,
            " ready for you",
            " > dev #1   ask  Ship the fi…  asked 3h",  # AC41: the title is cut, the time stays
            "   dev #2   ask  Ship the se…  asked 14m",
            "   ops #1   ask  Scale the o…  asked 9m",
            "",
            " more below",  # AC39: the list's own last line
            " ↑↓ move   → open   ← back   k pin",  # AC40: the footer's row. BOX-16 AC16: `/ find` left off whole
            rows[-1],
        ])
        w.type(DOWN + DOWN + DOWN)  # AC38: it moves only as far as it must
        rows = w.until(" > dev #3")
        self.assertEqual(rows[2:8], [
            "   dev #2   ask  Ship the se…  asked 14m",
            "   ops #1   ask  Scale the o…  asked 9m",
            "",
            " ruled, not done",
            " > dev #3   go   merge the r…  ruled 6m",
            " more below",
        ])

    # ---- a thread's card, drawn by the host (BOX-15)

    def asking(self, card, session="s1", **size):
        """A window on the card of one thread of dev's, whose session is in the terminal under it:
        a program that keeps every line typed there (`arrived`). `card` is what dev proposes."""
        self.hook(session, "dev", "SessionStart", source="startup")
        self.propose(session, card)
        self.kept = os.path.join(self.tmp, "kept")
        w = self.window(**size)
        w.until("ready$")
        w.type(b"cat > %s\n" % self.kept.encode())
        self.assertEqual(self.ctl("agent", "1", session), {})
        w.until(edge(" work [● dev]", "1"))
        w.type(ALT + b"i")
        w.until(" > dev #1")
        w.type(RIGHT)
        w.until("ago")
        w.until("back")
        self.assertEqual(self.card(), "dev#1")
        return w

    def arrived(self, wait=0.0):
        """The lines typed into the agent's terminal, as its program read them."""
        end = time.time() + wait
        while True:
            lines = []
            if os.path.exists(self.kept):
                with open(self.kept) as f:
                    lines = f.read().split("\n")[:-1]
            if lines or time.time() >= end:
                return lines
            time.sleep(0.05)

    GO = {"kind": "go", "action": "Merge PR 212 once CI is green", "context": "On a go: I merge it into main.\n\nNot checked: the deploy."}
    ASK = {"question": "Which key should the rate limit use?", "options": [
        {"key": "a", "label": "The API token."}, {"key": "b", "label": "The account."}], "recommendation": "b"}

    def test_a_go_takes_two_keys_and_the_card_says_what_was_sent_and_then_what_was_recorded(self):
        w = self.asking(self.GO)
        rows = w.until("→ answer")
        self.assertEqual([r for r in rows[2:-2] if r], [" Merge PR 212 once CI is green", " On a go: I merge it into main.", " Not checked: the deploy."])  # AC2
        self.assertEqual(rows[-2], " → answer   ← back   c discuss   d drop   k pin")
        w.type(b"g")  # AC13: not before the question is asked
        w.type(RIGHT)
        rows = w.until("go dev #1?")
        self.assertEqual(rows[-2], " go dev #1?    g go    n no    ↑ back")  # AC11
        w.type(b"y \r" + LEFT)
        time.sleep(0.3)
        self.assertEqual(self.arrived(), [])  # AC13
        w.type(UP)  # AC17
        w.until("→ answer")
        w.type(b"\r")
        w.until("go dev #1?")
        w.type(b"g")  # AC12
        rows = w.until("sent       go 1@1")  # R1: until the agent's hook records it
        self.assertEqual(self.arrived(wait=5), ["go 1@1"])  # AC22
        self.assertEqual(rows[-2], " ← back   k pin")  # AC32
        self.assertEqual((self.card(), self.listed()), ("dev#1", None))  # AC31: the card stays
        self.hook("s1", "dev", "UserPromptSubmit", prompt="go 1@1")
        rows = w.until("recorded   go 1@1")
        self.assertRegex(rows[0], r"^ dev #1   go +you ruled <1m ago$")
        self.assertNotIn("sent ", "\n".join(rows))
        w.until(edge(" threads", ""))  # AC32: no message
        w.type(RIGHT + b"cdgn")  # AC36: only the pin and back are left
        time.sleep(0.3)
        self.assertEqual(self.arrived(), ["go 1@1"])
        w.type(b"k")  # AC33: tell me when it is done
        w.until("k unpin")
        self.assertEqual(self.ready()["pins"], 1)
        w.type(LEFT)
        w.until("◆ pinned")
        self.boxstep("outcome", "1", stdin="merged", session="s1")
        w.until("done <1m")
        w.type(RIGHT)
        rows = w.until("outcome    merged")  # R1: the outcome is on the card
        rows = w.until("You have seen it, so its pin has ended.")  # AC38
        self.assertEqual(rows[-2], " dev #1 is done. You have seen it, so its pin has ended.")  # BOX-16 AC23
        self.until_gone(w, "◆")
        w.type(UP)
        rows = self.until_gone(w, "its pin has ended")
        self.assertEqual(rows[-2], " ← back")  # AC37
        self.assertEqual(self.ready()["pins"], 0)

    def test_n_is_a_no(self):
        w = self.asking(self.GO)
        w.until("→ answer")
        w.type(RIGHT + b"n")
        w.until("sent       no 1@1")
        self.assertEqual(self.arrived(wait=5), ["no 1@1"])

    def test_an_ask_is_answered_on_a_line_that_keeps_what_was_typed(self):
        w = self.asking(self.ASK)
        rows = w.until("→ answer")
        shown = "\n".join(rows)
        self.assertIn(" a   The API token.\n b   The account.\n\n recommendation: b", shown)
        w.type(RIGHT)
        rows = w.until("enter send")
        self.assertEqual(rows[-2], " dev #1:           enter send   ↑ back")  # AC14
        self.assertTrue(w.seen.rstrip(b"\x1b[?2026l").endswith(b"\x1b[?25h") or b"\x1b[4 q" in w.seen)  # a cursor, and a steady one
        w.type(b"\r")  # AC15: an empty line sends nothing
        w.type("b, but cap it per tokén".encode())
        w.until("tokén")
        w.type(LEFT + b"-" + RIGHT)  # AC16
        w.until("toké-n")
        w.type(b"\x1b")  # AC17
        w.until("→ answer")
        w.type(LEFT)  # AC18, R1: kept while he is away from the card too
        w.until(" > dev #1")
        w.type(RIGHT)
        w.until("→ answer")
        w.type(RIGHT)
        w.until("toké-n")
        self.assertEqual(self.arrived(), [])
        w.type(b"\r")
        rows = w.until("sent       1@1: b, but cap it per toké-n")
        self.assertEqual(self.arrived(wait=5), ["1@1: b, but cap it per toké-n"])
        self.hook("s1", "dev", "UserPromptSubmit", prompt=self.arrived()[0])
        w.until("recorded   1@1: b, but cap it per toké-n")

    def test_nothing_is_offered_before_the_end_of_a_long_card(self):
        w = self.asking(dict(self.GO, context="\n".join("line %d of what it says" % n for n in range(1, 41))))
        rows = w.until("↓ more")  # AC7
        self.assertEqual(rows[-2], " ↓ more   ← back   k pin")
        w.type(b"cdgn")  # AC9
        time.sleep(0.3)
        self.assertEqual(w.screen()[-2], " ↓ more   ← back   k pin")
        w.type(DOWN)  # AC6
        w.until("line 19 of what it says")
        w.type(UP)
        self.until_gone(w, "line 19 of")
        w.type(RIGHT)
        w.until("line 37 of what it says")
        w.type(RIGHT)
        rows = w.until("line 40 of what it says")
        self.assertEqual(rows[-2], " → answer   ← back   c discuss   d drop   k pin")  # AC8
        self.assertEqual(self.arrived(), [])

    def test_a_discuss_is_typed_and_its_reply_is_read_in_the_agents_terminal(self):
        w = self.asking(self.ASK)
        w.until("→ answer")
        w.type(b"c")
        rows = w.until("discuss dev #1:")
        self.assertEqual(rows[-2], " discuss dev #1:           enter asks it to explain again   ↑ back")  # AC23
        w.type(b"\r")  # AC24
        w.until(" work [")  # AC26
        self.assertEqual((self.card(), self.listed(), self.ctl("list")["view"]), (None, None, 1))
        self.assertEqual(self.arrived(wait=5), ["discuss #1: explain it again from scratch, as if I had not seen it."])
        self.hook("s1", "dev", "UserPromptSubmit", prompt=self.arrived()[0])
        self.assertEqual(self.ready()["threads"][0]["state"], "asked")  # AC27
        w.type(ALT + b"i")
        w.until(" > dev #1")
        w.type(RIGHT)
        w.until("→ answer")
        w.type(b"cwhy not a?")
        rows = w.until("why not a?")
        self.assertEqual(rows[-2], " discuss dev #1:  why not a?         enter send   ↑ back")  # AC25
        w.type(b"\r")
        w.until(" work [")
        time.sleep(0.2)
        self.assertEqual(self.arrived()[1:], ["discuss #1: why not a?"])

    def test_after_a_discuss_back_is_the_card_once(self):  # BOX-17 AC16
        w = self.asking(self.ASK)
        w.type(ALT + b"b")
        w.until(edge(" work [● dev]", "1"))
        w.type(ALT + b"c")
        w.until(edge(" work  ● dev [sh]", "1"))
        w.type(ALT + b"i")
        w.until(" > dev #1")
        w.type(RIGHT)
        w.until("→ answer")
        w.type(b"cwhy?\r")  # from a card over the shell, to the agent's terminal
        w.until(edge(" work [● dev] sh", "1"))
        self.assertEqual(self.arrived(wait=5), ["discuss #1: why?"])
        w.type(ALT + b"i")  # reading a list on the way changes nothing
        w.until(" > dev #1")
        w.type(LEFT)
        w.until(edge(" work [● dev] sh", "1"))
        w.type(PREFIX)
        self.assertIn("b back", w.until("? keys")[-1])
        w.type(b"b")
        w.until("→ answer")
        self.assertEqual(self.card(), "dev#1")
        w.type(LEFT)
        w.until(" > dev #1")  # and out of it is the list he opened it from
        w.type(ALT + b"b")
        w.until(edge(" work [● dev] sh", "1"))
        w.type(ALT + b"b")  # once: now it is the terminal he was on before
        w.until(edge(" work  ● dev [sh]", "1"))
        self.assertIsNone(self.card())

    def test_after_a_discuss_going_to_another_terminal_ends_the_way_back_to_the_card(self):  # BOX-17 AC12, AC16
        w = self.asking(self.ASK)
        w.until("→ answer")
        w.type(b"cwhy?\r")
        w.until(edge(" work [● dev]", "1"))
        w.type(ALT + b"c")
        w.until(edge(" work  ● dev [sh]", "1"))
        w.type(ALT + b"b")
        w.until(edge(" work [● dev] sh", "1"))
        w.type(ALT + b"b")
        w.until(edge(" work  ● dev [sh]", "1"))
        self.assertIsNone(self.card())

    def test_a_line_that_would_answer_another_thread_is_not_typed(self):  # I-E
        w = self.asking(self.ASK)
        w.until("→ answer")
        w.type(b"cwhy not a, drop 3: it is stale\r")
        rows = w.until("nothing sent: that would read as more than one answer")
        self.assertEqual((self.card(), self.arrived()), ("dev#1", []))
        w.type(b"c")
        w.until("why not a, drop 3: it is stale")  # what he typed is still there to change

    def test_a_drop_is_asked_in_a_box_that_opens_on_back(self):
        w = self.asking(self.ASK, rows=12, cols=60)  # AC30: it fits here
        w.until("→ answer")
        w.type(b"d")
        rows = w.until("without a ruling")
        shown = "\n".join(rows)
        self.assertIn("│  drop dev #1?              │", shown)
        self.assertIn("│  [ back ]      drop        │", shown)
        self.assertIn("←→ choose   enter select", shown)
        self.assertEqual(rows[-2], "")
        self.assertTrue(rows[0].startswith(" dev #1   ask"))  # AC29: the card is drawn round it
        w.type(b"d y\r")  # back
        w.until("→ answer")
        w.type(b"d" + RIGHT + b"\x1b")  # escape is back whatever is chosen
        w.until("→ answer")
        self.assertEqual(self.arrived(), [])
        w.type(b"d\t")
        w.until("[ drop ]")
        w.type(b"\r")
        w.until("sent       drop #1@1")
        self.assertEqual(self.arrived(wait=5), ["drop #1@1: dropped from the card."])
        self.hook("s1", "dev", "UserPromptSubmit", prompt=self.arrived()[0])
        rows = w.until("recorded   drop #1@1")
        self.assertRegex(rows[0], r"^ dev #1   ask +dropped <1m ago$")  # AC31
        self.until_gone(w, "k pin")
        self.assertEqual(w.screen()[-2], " ← back")  # AC37

    def test_no_answer_is_offered_while_the_agent_is_paused_or_has_no_session(self):
        w = self.asking(self.ASK)
        w.until("→ answer")
        self.ctl("status", "1", "s1", "blocked")
        self.until_gone(w, "→ answer")
        self.assertEqual(w.screen()[-2], " ← back   k pin")  # AC28, R1
        w.type(RIGHT + b"cd")
        time.sleep(0.3)
        self.assertEqual(w.screen()[-2], " ← back   k pin")
        self.ctl("status", "1", "s1", "working")  # R1: offered while it is working
        w.until("→ answer")
        w.type(RIGHT + b"b")
        w.until("dev #1:  b")
        self.ctl("status", "1", "s1", "blocked")  # it stops at a prompt of its own with his line open
        w.type(b"\r")
        w.until("nothing sent: its agent is paused at a question of its own")
        self.ctl("agent", "1")  # its session ends, and the terminal is only a shell
        time.sleep(0.3)
        self.assertEqual(w.screen()[-2], " ← back   k pin")
        self.assertEqual(self.arrived(), [])  # I-D

    def test_a_line_is_not_typed_into_a_terminal_whose_session_has_ended(self):  # I-D
        w = self.asking(self.GO)
        w.until("→ answer")
        w.type(RIGHT)
        w.until("go dev #1?")
        self.ctl("agent", "1")
        w.type(b"g")
        w.until("nothing sent: no terminal here holds its agent's session")
        self.assertEqual(self.arrived(), [])

    def test_a_revised_thread_is_read_again_from_its_top_with_what_was_typed_kept(self):
        long = "\n".join("line %d" % n for n in range(1, 41))
        w = self.asking(dict(self.ASK, context=long))
        w.until("↓ more")
        w.type(RIGHT + RIGHT)
        w.until("→ answer")
        w.type(RIGHT + b"half an ans")
        w.until("half an ans")
        self.boxstep("propose", "--thread", "1", stdin=json.dumps(dict(self.ASK, question="Which key, then?", context=long)), session="s1")
        rows = w.until("Which key, then?")  # R1
        w.until("dev #1 was revised: this is version 2")
        self.assertEqual(rows[-2], " ↓ more   ← back")
        w.type(b"wer, quick\r")  # what was meant for the line is no key of the card's, and sends nothing
        rows = w.until("k pin")
        self.assertEqual(rows[2], " Which key, then?")
        self.assertEqual((self.arrived(), self.ready()["pins"]), ([], 0))
        w.type(RIGHT + RIGHT)
        rows = w.until("→ answer")
        self.assertIn(" version    2", "\n".join(rows))
        w.type(RIGHT)
        w.until("half an ans")
        w.type(b"\r")
        self.assertEqual(self.arrived(wait=5), ["1@2: half an ans"])

    def test_an_answer_names_the_version_on_screen_and_is_refused_when_it_is_old(self):  # I-C
        w = self.asking(self.GO)
        w.until("→ answer")
        w.type(RIGHT)
        w.until("go dev #1?")
        self.boxstep("propose", "--thread", "1", stdin=json.dumps(dict(self.GO, action="Merge PR 213")), session="s1")
        w.type(b"g")
        w.until("Merge PR 213")
        time.sleep(0.5)
        self.assertEqual(self.arrived(), [])  # refused by the core, or no longer a line to answer on

    def test_after_a_ruling_the_cursor_is_on_the_next_that_asks_before_the_agent_has_recorded_it(self):
        w = self.asking(self.GO)
        self.propose("s1", {"question": "And after that?"})
        w.until(edge(" threads", "2"), wait=5)
        w.type(RIGHT + b"g" + LEFT)  # as fast as he can type
        w.until(" > dev #2")  # AC35
        self.assertEqual(self.arrived(wait=5), ["go 1@1"])
        w.type(UP)
        w.until(" > dev #1")
        w.type(RIGHT)  # and the card still says it was sent, and does not ask again
        rows = w.until("sent       go 1@1")
        self.assertEqual(rows[-2], " ← back   k pin")

    def test_an_answer_the_agent_never_records_is_offered_again(self):  # R1
        w = self.asking(self.GO)
        w.until("→ answer")
        w.type(RIGHT + b"g")
        w.until("sent       go 1@1")
        rows = w.until("→ answer", wait=12)
        self.assertIn("sent       go 1@1", "\n".join(rows))
        w.type(RIGHT + b"n")
        w.until("sent       no 1@1")
        self.assertEqual(self.arrived(), ["go 1@1", "no 1@1"])

    def test_what_is_pasted_on_a_card_is_text_for_its_line_or_nothing(self):  # I-A
        w = self.asking(self.ASK)
        w.until("→ answer")
        w.type(b"\x1b[200~\rgcd\r\x1b[201~")
        time.sleep(0.3)
        self.assertEqual(w.screen()[-2], " → answer   ← back   c discuss   d drop   k pin")
        w.type(RIGHT)
        w.until("enter send")
        w.type(b"\x1b[200~two\rlines\n\x1b[201~")
        w.until("two lines")
        self.assertEqual(self.arrived(), [])
        w.type(b"\r")
        self.assertEqual(self.arrived(wait=5), ["1@1: two lines"])

    def test_text_sent_by_another_program_is_no_key_of_the_cards(self):  # I-A
        w = self.asking(self.GO)
        w.until("→ answer")
        w.type(RIGHT)
        w.until("go dev #1?")
        self.ctl("send", "1", "g\n")  # into the terminal under the card
        time.sleep(0.4)
        self.assertEqual(self.arrived(), ["g"])
        self.assertEqual(w.screen()[-2], " go dev #1?    g go    n no    ↑ back")

    def test_what_is_added_to_a_thread_is_on_its_open_card_and_nothing_rings_or_blinks(self):  # AC40
        w = self.asking(self.GO)
        w.until("→ answer")
        self.boxstep("context", "1", stdin="CI went green.", session="s1")
        rows = w.until("CI went green.", wait=6)
        self.assertIn(" added <1m ago\n CI went green.", "\n".join(rows))
        self.assertFalse(rings(w))
        self.assertIsNone(re.search(rb"\x1b\[(?:\d+;)*5(?:;\d+)*m", re.sub(rb";[34]8;5;\d+", b"", w.seen)))

    def test_what_a_thread_holds_up_and_what_holds_it_are_facts_on_the_card(self):
        w = self.asking(self.GO)
        held = self.propose("s1", {"question": "And after that?"})
        self.boxstep("blocked", held, "--by", "1", session="s1")
        w.until("holds up   dev #2", wait=6)  # AC3: with no change to the thread itself
        w.type(LEFT)
        w.until(" > dev #1")
        w.type(DOWN + RIGHT)
        rows = w.until("held by    dev #1")
        self.assertEqual(rows[-2], " ← back   k pin")  # AC9: only a thread that asks is answered

    def test_control_characters_in_a_thread_reach_no_window(self):  # D9
        w = self.asking({"question": "Clear\x1b[2J it\u202e?", "context": "a\x07b\u2066c"})
        rows = w.until("abc")
        self.assertIn(" Clear[2J it?", rows[2])
        self.assertNotIn(b"\x1b[2J it", w.seen)
        self.assertFalse(rings(w))
        for char in ("\u202e", "\u2066"):
            self.assertNotIn(char.encode(), w.seen)

    def test_a_card_in_a_wide_window_and_a_narrow_one_has_every_word(self):  # AC4
        text = "every word of this is on the screen whatever the width of the window that it is read in, and none is cut at its edge"
        w = self.asking(dict(self.GO, context=text), rows=30, cols=140)
        rows = w.until("→ answer")
        self.assertTrue(rows[0].endswith("asked <1m ago"))
        self.assertGreater(len(rows[0]), 130)
        self.assertLessEqual(max(len(r) for r in rows[2:-2]), 78)
        rows = self.window(rows=30, cols=40).until("→ answer")
        self.assertIn(text, " ".join(" ".join(rows[2:-2]).split()))

    def test_left_from_a_card_opened_off_the_status_row_is_the_terminal(self):  # AC34
        w = self.asking(self.GO)
        w.type(ALT + b"b")
        w.until(" work [")
        w.type(ALT + b"n")
        w.until("dev #1 asked")
        w.type(ALT_RIGHT)
        w.until("→ answer")
        w.type(LEFT)
        w.until(edge(" work [● dev]", "1"))
        self.assertEqual((self.card(), self.listed()), (None, None))

    def test_the_terminal_under_a_card_can_close_and_the_card_stays(self):
        w = self.asking(self.GO)
        self.ctl("open", "work", "hidden")
        self.ctl("close", "1")
        self.gone([2])
        self.assertEqual((self.card(), self.ctl("list")["view"]), ("dev#1", 2))
        self.until_gone(w, "→ answer")  # and its agent went with it
        w.type(ALT + b"b")
        w.until(" work [sh]")

    # ---- an agent's view: one agent, the way in, and its open threads (BOX-13)

    def dev_view(self, **size):
        """`aged()`, dev's session in the first terminal, working on a task, and its view opened
        from the agents list."""
        self.aged()
        w = self.window(**size)
        w.until("ready$")
        w.type(b"printf '\\033]2;Add rate limiting\\007'\n")  # its task: the title its program set
        time.sleep(0.3)
        self.assertEqual(self.ctl("agent", "1", "s1"), {})
        self.ctl("status", "1", "s1", "working")
        w.until(edge(" work [○ dev]", "3"))
        w.type(ALT + b"1")
        w.until(" > ops ")
        w.type(DOWN + RIGHT)  # AC1
        w.until(" > go to agent")
        return w

    def test_right_on_an_agent_is_its_view_and_right_again_is_its_terminal(self):
        w = self.dev_view()
        rows = w.until("held up")
        self.assertEqual(self.body(rows), [
            " dev" + " " * 71 + "work",  # AC4: its name, and its workspace at the right
            "─" * 80,
            " > go to agent →        Add rate limiting        working <1m",  # AC5, AC6: the way in, and the cursor on it
            "",
            " ready for you",  # AC9, AC10: its threads that ask, oldest first
            "   #1              ask  Ship the first thing?    asked 3h",  # AC12: the number alone
            "   #2              ask  Ship the second thing?   asked 14m",
            "",
            " ruled, not done",
            "   #3              go   merge the ruled thing    ruled 6m",
            "",
            " held up",  # as the threads list has it
            "   #4              ask  Ship the blocked thing?  asked 2h",
        ])  # AC20: and nothing of its screen
        self.assertEqual(rows[-2], " ↑↓ move   → open   ← back   k pin   s restart")  # BOX-16 AC9: no find
        self.assertRegex(rows[-1], edge(" dev", "3"))  # AC3: the status row is under it
        found = self.ctl("list")
        self.assertEqual((found["list"], found["agent"], found["view"]), ("agent", "dev", 1))
        w.type(b"\t2/x" + ALT + b"v")  # AC14, AC19: no tabs, no find, and no up from here
        w.type(DOWN)
        rows = w.until(" > #1")
        self.assertNotIn("find:", "\n".join(rows))
        view_row = rows[6]
        w.type(UP + UP)  # the first row stops it
        w.until(" > go to agent")
        w.type(RIGHT)  # AC7: right, right from the agents list is its terminal
        w.until(edge(" work [○ dev]", "3"))
        self.assertIsNone(self.listed())
        w.type(ALT + b"v")  # AC2: up from its terminal, on the first row
        w.until(" > go to agent")
        self.assertEqual(self.ctl("list")["agent"], "dev")
        w.type(LEFT)  # AC16: up again is the agents list, on its row
        rows = w.until(" > dev ")
        self.assertEqual((self.listed(), rows[0]), ("agents", " agents"))
        w.type(ALT + b"i")  # AC12: the threads list's row, without the agent's name
        rows = w.until(" > dev #1")
        self.assertEqual(view_row.split(), rows[4].split()[1:])
        self.assertFalse(rings(w))

    def test_left_from_the_view_keeps_what_was_typed_to_find_in_the_agents_list(self):
        self.store()
        w = self.window()
        w.until("ready$")
        self.assertEqual(self.ctl("agent", "1", "s1"), {})
        w.until(edge(" work [● dev]", "3"))
        w.type(ALT + b"1")
        w.until(" > dev ")
        w.type(b"/")
        w.type(b"op")
        w.until(" find: op_")
        w.type(b"\r")
        rows = w.until(" > #1")  # ops has no terminal here: no way in, and the cursor on its first thread
        self.assertEqual(self.body(rows), [
            " ops" + " " * 67 + "not here",
            "─" * 80,
            " ready for you",
            " > #1   ask  Scale the ops thing?  asked <1m",
        ])
        w.type(b"\x1b")  # AC16: escape is left
        rows = w.until(" > ops ")
        self.assertIn(" find: op", rows)
        self.assertNotIn(" dev ", "\n".join(self.body(rows)))  # still narrowed
        w.type(LEFT)  # which now clears what was typed
        rows = self.until_gone(w, "find:")
        self.assertIn(" > ops ", "\n".join(rows))
        w.type(LEFT)
        w.until(edge(" work [● dev]", "3"))

    def test_a_thread_opens_from_the_view_and_left_comes_back_to_its_row_or_the_next_that_asks(self):
        w = self.dev_view()
        w.type(DOWN)
        w.until(" > #1")
        w.type(RIGHT)  # AC15
        w.until("ago")
        self.assertEqual(self.card(), "dev#1")
        w.type(LEFT)
        w.until(" > #1")
        self.assertEqual((self.listed(), self.card()), ("agent", None))
        w.type(RIGHT)
        w.until("ago")
        self.assertEqual(self.card(), "dev#1")
        self.hook("s1", "dev", "UserPromptSubmit", prompt="1: ship it")  # ruled while its card is open
        w.until(edge(" threads", "2"), wait=5)
        w.type(LEFT)
        w.until(" > #2")  # the agent's next thread that asks
        rows = w.until("ruled <1m")
        self.assertEqual(self.body(rows)[4:10], [
            " ready for you",
            " > #2              ask  Ship the second thing?   asked 14m",
            "",
            " ruled, not done",
            "   #3              go   merge the ruled thing    ruled 6m",
            "   #1              ask  Ship the first thing?    ruled <1m",
        ])
        w.type(RIGHT)
        w.until("ago")
        self.assertEqual(self.card(), "dev#2")
        self.hook("s1", "dev", "UserPromptSubmit", prompt="2: ship that too")
        w.until(edge(" threads", "1"), wait=5)
        w.type(LEFT)
        rows = w.until(" > go to agent")  # with none left that asks, the first row
        self.assertNotIn("ready for you", "\n".join(rows))
        w.type(ALT + b"b")  # BOX-17 AC15: back from the view is the terminal he left
        w.until(edge(" work [○ dev]", "1"))

    def test_k_on_the_first_row_pins_the_agent_and_on_a_threads_row_the_thread(self):
        w = self.dev_view()
        w.type(b"k")  # AC17: on the way in, the agent
        w.until(edge(" dev", "◆2  1"), wait=5)  # its two threads that ask are pinned through it
        self.assertEqual(self.ready()["pins"], 1)
        w.type(b"k")
        w.until(edge(" dev", "3"), wait=5)
        w.type(DOWN + DOWN)
        w.until(" > #2")
        w.type(b"k")  # on a thread's row, that thread
        w.until(edge(" dev", "◆1  2"), wait=5)
        rows = self.body(w.until(" > #2"))
        self.assertEqual([row[:5] for row in rows[5:7]], ["   #1", " > #2"])  # a pin moves no row here
        self.assertNotIn("◆", "\n".join(rows))
        w.type(ALT + b"k")  # with alt held it is the same key
        w.until(edge(" dev", "3"), wait=5)
        self.assertEqual(self.ready()["pins"], 0)

    def test_the_view_of_an_agent_with_no_terminal_here_says_what_it_lacks_and_shows_no_closed_thread(self):
        self.hook("s1", "dev", "SessionStart", source="startup")
        n = self.propose("s1", {"kind": "go", "action": "Delete the stale test fixtures"})
        m = self.propose("s1", {"question": "Keep it?"})
        k = self.propose("s1", {"question": "Which key?"})
        self.boxstep("pin", "dev", n)
        self.hook("s1", "dev", "UserPromptSubmit", prompt="go %s" % n)
        self.boxstep("outcome", n, stdin="deleted", session="s1")
        self.boxstep("drop", m, stdin="", session="s1")
        self.backdate("dev", "ThreadProposed", k, 9 * 60 + 20)
        w = self.window()
        w.until(edge(" work [sh]", "◆1  1"))
        w.type(ALT + b"1")
        w.until(" > dev ")
        w.type(RIGHT)
        rows = w.until(" > #3")
        self.assertEqual(self.body(rows), [
            " dev" + " " * 67 + "not here",  # its session is in no terminal of this host
            "─" * 80,
            " ready for you",
            " > #3   ask  Which key?                      asked 9m",
            "   #1   go   Delete the stale test fixtures  done <1m",  # AC10: an outcome not yet seen follows
        ])  # AC11: the one that was dropped is not here
        self.hook("s1", "dev", "SessionEnd", reason="other")
        rows = w.until("no session")
        self.assertEqual(rows[0], " dev" + " " * 65 + "no session")  # AC4
        self.assertRegex(rows[2], r"^ > start agent → +asked 9m$")  # BOX-17 AC38, and a list he has not touched stays on its first row
        w.type(DOWN + DOWN + RIGHT)  # opening the outcome is seeing it, as in the threads list
        w.until("ago")
        self.assertEqual(self.card(), "dev#1")
        w.until("dev #1 is done. You have seen it, so its pin has ended.")
        w.type(LEFT)
        w.until(" > #3")
        rows = w.until(edge(" dev", "1"), wait=5)
        self.assertEqual(self.body(rows)[2:], ["   start agent →                    asked 9m", "", " ready for you", " > #3              ask  Which key?  asked 9m"])

    # ---- starting an agent again (BOX-17 AC38 to AC41)

    def harness(self, body=None, role="dev"):
        """A stand-in for `claude` on the PATH, and a role for it. It tells boxstep of its session, as
        the real one's hooks do, says where it is, and ends its session when it is hung up on.
        INVARIANT: the PATH here has no folder a real one could be in: a test must never start it."""
        with open(os.path.join(self.bin, "python3"), "w") as f:
            f.write('#!/bin/sh\nexec "%s" "$@"\n' % sys.executable)
        os.chmod(os.path.join(self.bin, "python3"), 0o755)
        self.env["PATH"] = self.bin + ":/usr/bin:/bin"
        self.assertIsNone(shutil.which("claude", path="/usr/bin:/bin"))
        agents = os.path.join(self.tmp, ".claude", "agents")
        os.makedirs(agents, exist_ok=True)
        open(os.path.join(agents, role + ".md"), "w").close()
        path = os.path.join(self.bin, "claude")
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + (body or """
hook() { echo "{\\"hook_event_name\\": \\"$1\\", \\"session_id\\": \\"new$$\\", \\"agent_type\\": \\"$ROLE\\", \\"cwd\\": \\"$PWD\\", $2}" | boxstep hook claude-code; }
ROLE=$2
hook SessionStart '"source": "startup"'
trap 'hook SessionEnd "\\"reason\\": \\"other\\""; exit' HUP EXIT
echo "up-$*-in-$BOXSTEP_WORKSPACE-$(basename "$PWD")-for-$BOXSTEP_AGENT"
while read line; do [ "$line" = exit ] && exit; echo "heard-$line"; done
"""))
        os.chmod(path, 0o755)

    def idle(self, session, role, folder, workspace=None):
        """An agent whose session has ended: it ran in `folder`, and in a workspace when one is named."""
        os.makedirs(folder, exist_ok=True)
        env = dict(self.env, **({"BOXSTEP_TERMINAL": "99", "BOXSTEP_WORKSPACE": workspace,
                                 "BOXSTEP_WORKSPACE_FOLDER": folder, "BOXSTEP_HOST_BIN": "/nonexistent"} if workspace else {}))
        for event in ({"hook_event_name": "SessionStart", "source": "startup"}, {"hook_event_name": "SessionEnd", "reason": "other"}):
            subprocess.run([sys.executable, CORE, "hook", "claude-code"], env=env, text=True, timeout=30, check=True,
                           input=json.dumps(dict(event, session_id=session, agent_type=role, cwd=folder)))

    def agents_view(self, w, *keys):
        w.type(ALT + b"1")
        w.until(" agents")
        w.until(" no session")
        for key in keys:
            w.type(key)

    def test_right_right_from_the_agents_list_starts_an_agent_that_has_no_session(self):
        self.harness()
        api = os.path.join(self.tmp, "api")
        self.idle("s1", "dev", api, "api")
        w = self.window()
        w.until("ready$")
        self.agents_view(w, RIGHT)
        rows = w.until("start agent")
        self.assertEqual(self.body(rows), [
            " dev" + " " * 59 + "api   no session",
            "─" * 80,
            " > start agent →     no session",  # AC38
        ])
        self.assertEqual(rows[-2], " ↑↓ move   → open   ← back   k pin   s start")
        w.type(RIGHT)  # AC39, AC41
        w.until("up---agent dev --name dev-in-api-api-for-dev")
        w.until(edge(" api [dev]", ""))  # AC40: its workspace had gone, and is made again
        self.assertEqual([(ws["name"], len(ws["terminals"])) for ws in self.ctl("list")["workspaces"]], [("work", 1), ("api", 1)])
        w.type(b"hello\n")
        w.until("heard-hello")
        w.type(ALT + b"v")
        rows = w.until(" > go to agent →")  # AC39: the row then
        self.assertNotIn("start agent", "\n".join(rows))
        w.type(RIGHT)
        w.until(edge(" api [dev]", ""))
        w.type(b"exit\n")  # and once more, when it has ended
        self.gone([1])
        self.agents_view(w, RIGHT)
        w.until(" > start agent →")
        w.type(b"\r")  # enter is right
        w.until(edge(" api [dev]", ""))
        self.gone([1, 3])

    def test_an_agent_is_started_in_its_workspace_when_that_is_there(self):
        self.harness()
        self.idle("s1", "dev", self.work, "work")
        w = self.window()
        w.until("ready$")
        self.agents_view(w, RIGHT)
        w.until(" > start agent →")
        w.type(RIGHT)
        w.until(edge(" work  sh [dev]", ""))
        self.assertEqual([ws["name"] for ws in self.ctl("list")["workspaces"]], ["work"])

    def test_an_agent_that_was_in_no_workspace_goes_by_the_folder_it_ran_in(self):
        self.harness()
        other = os.path.join(self.tmp, "deep", "work")  # the name of the first workspace, and another folder
        self.idle("s1", "dev", other)
        w = self.window()
        w.until("ready$")
        self.agents_view(w, RIGHT)
        w.until(" > start agent →")
        w.type(RIGHT)
        w.until("-in-work-2-work-for-dev")
        w.until(edge(" work-2 [dev]", ""))

    def test_the_one_he_started_is_the_one_that_runs_and_not_another_of_its_role(self):
        self.harness()
        for sid in ("s1", "s2"):
            self.hook(sid, "dev", "SessionStart", source="startup", cwd=self.work)
        for sid in ("s1", "s2"):
            self.hook(sid, "dev", "SessionEnd", reason="other")
        w = self.window()
        w.until("ready$")
        self.agents_view(w, b"/dev.2\r")
        w.until(" > start agent →")
        w.type(RIGHT)
        w.until(edge(" work  sh [dev.2]", ""))
        w.until("-for-dev.2")
        time.sleep(1)  # the store has answered since
        w.until(edge(" work  sh [dev.2]", ""))
        live = {a["handle"]: a["session"] for a in json.loads(self.boxstep("overview", "--json"))["agents"]}
        self.assertIsNone(live["dev"])
        self.assertTrue(live["dev.2"].startswith("new"))

    def test_one_that_does_not_start_leaves_him_where_he_was_with_the_reason(self):
        said = "no such model: " + "it is not one of those this account can use, " * 2
        self.harness("echo first; echo '%s'; exit 1" % said)  # longer than a row
        self.idle("s1", "dev", self.work, "gone")
        self.idle("o1", "ops", self.work)
        w = self.window()
        w.until("ready$")
        self.agents_view(w, b"/dev\r")
        w.until(" > start agent →")
        w.type(RIGHT)
        rows = w.until("dev did not start: no such model")
        self.assertIn(" > start agent →", "\n".join(rows))
        self.assertEqual((self.listed(), [ws["name"] for ws in self.ctl("list")["workspaces"]]), ("agent", ["work"]))
        w.type(LEFT)
        w.until("find: dev")
        w.type(LEFT)
        w.until(" no session")
        w.type(b"/ops\r")
        w.until(" > start agent →")
        w.type(RIGHT)  # what the core refuses says why in its words
        w.until("ops did not start: no harness here has a role called ops")
        self.assertEqual(self.listed(), "agent")
        self.gone([1])

    def test_a_program_that_is_not_there_says_so(self):
        self.harness()
        os.unlink(os.path.join(self.bin, "claude"))
        self.idle("s1", "dev", self.work)
        w = self.window()
        w.until("ready$")
        self.agents_view(w, RIGHT)
        w.until(" > start agent →")
        w.type(RIGHT)
        w.until("dev did not start: claude could not be run")

    def test_pressing_twice_starts_one_and_leaving_before_it_is_up_does_not_bring_him_to_it(self):
        self.harness()
        self.idle("s1", "dev", self.work)
        w = self.window()
        w.until("ready$")
        self.agents_view(w, RIGHT)
        w.until(" > start agent →")
        w.type(RIGHT + b"\r")
        w.type(LEFT)
        w.until(" agents")
        self.gone([1, 2])
        rows = w.later(1.2)
        self.assertEqual((self.listed(), rows[0]), ("agents", " agents"))
        self.gone([1, 2])

    def test_an_upgrade_while_an_agent_is_starting_keeps_whose_terminal_it_is(self):
        self.harness("sleep 60")  # one that has not said what its session is
        self.idle("s1", "dev", self.work)
        w = self.window()
        w.until("ready$")
        self.agents_view(w, RIGHT)
        w.until(" > start agent →")
        w.type(RIGHT)
        w.until(edge(" work  sh [dev]", ""))
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)
        w.type(ALT + b"v")
        w.until(" > go to agent →")
        w.type(RIGHT)
        w.until(edge(" work  sh [dev]", ""))
        w.until(edge(" work  sh [● dev]", "1"))

    # ---- a new session for an agent (BOX-22)

    def session_of(self, handle):
        return {a["handle"]: a["session"] for a in json.loads(self.boxstep("overview", "--json"))["agents"]}[handle]

    def another(self, handle, before, wait=10):
        """Waits until a session that is not `before` runs in an agent, and returns it."""
        end = time.time() + wait
        while self.session_of(handle) in (None, before):
            self.assertLess(time.time(), end, "no new session in %s: %s" % (handle, self.boxstep("overview", "--json")))
            time.sleep(0.1)
        return self.session_of(handle)

    def running(self, body=None, **size):
        """A window with a shell, `dev` started from its view and in view, and a shell after it."""
        self.harness(body)
        self.idle("s1", "dev", self.work, "work")
        w = self.window(**size)
        w.until("ready$")
        self.agents_view(w, RIGHT)
        w.until(" > start agent →")
        w.type(RIGHT)
        w.until("-for-dev")
        w.until(edge(" work  sh [dev]", ""))
        self.ctl("open", "work", "hidden")
        w.until(edge(" work  sh [dev] sh", ""))
        return w

    BOX = [
        "┌───────────────────────────────────┐",
        "│                                   │",
        "│  restart dev?                     │",
        "│  it is working now                │",
        "│  a new session; its threads stay  │",
        "│                                   │",
        "│  [ back ]      restart            │",
        "│                                   │",
        "│  ←→ choose   enter select         │",
        "└───────────────────────────────────┘",
    ]

    def box(self, rows):
        """The box in the middle of a window, without what is drawn round it."""
        return [found.group() for found in (re.search("[┌│└].*[┐│┘]", row) for row in rows) if found]

    def test_operator_requests_consultation_from_agent_view(self):
        from core.test_exchange import scenario
        from pathlib import Path
        env, _ = scenario(self, self.tmp)
        self.env["BOXSTEP_ADAPTERS"] = env["BOXSTEP_ADAPTERS"]
        self.env["SNAPSHOT"] = env["SNAPSHOT"]
        grant = Path(self.tmp) / ".config/boxstep/consultation-request.json"
        grant.write_text('{"lab":["atlas"]}')
        w = self.window(rows=36)
        w.until("ready$")
        w.type(ALT + b"1")
        w.until(" > atlas")
        w.type(RIGHT)
        w.until("request consultation")
        w.type(DOWN + RIGHT)
        w.until("Teammate number")
        w.type(b"1\r")
        w.until("Question (Enter cancels)")
        w.type(b"Review latest commit?\r")
        w.until("Send?")
        w.type(b"y\r")
        w.until("Queued for delta")
        w.type(b"\r")
        w.until("ready$")
        row = json.loads(self.boxstep("overview", "--json"))["consultations"][0]
        self.assertEqual((row["requester"], row["recipient"], row["delivery"]), ("atlas", "delta", "queued"))
        self.assertEqual(json.loads(self.boxstep("exchange", row["key"], "--json"))["messages"][0]["text"],
                         "[Operator request] Review latest commit?")

    def test_consultation_and_desktop_show_same_result(self):
        from core.test_exchange import DESKTOP, scenario, check_desktop
        if not DESKTOP.exists():
            self.skipTest("build the Go desktop prototype first")
        env, key = scenario(self, self.tmp)
        self.env["BOXSTEP_ADAPTERS"] = env["BOXSTEP_ADAPTERS"]
        self.env["SNAPSHOT"] = env["SNAPSHOT"]
        w = self.window(rows=36)
        w.until("ready$")
        w.type(ALT + b"1")
        w.until(" > atlas")
        w.type(RIGHT)
        w.until("consultations")
        w.type(DOWN + RIGHT)
        w.until("Thirty days.")
        w.until("notes/window.md")
        check_desktop(self, env, key)
        w.type(b"gdk" + LEFT)
        w.until("consultations")
        w.type(LEFT)
        w.until(" > atlas")
        self.assertEqual(len(json.loads(self.boxstep("ready", "--json"))["threads"]), 1)

    def test_read_only_desktop_stall_and_exit_leave_the_tui_attached(self):
        import urllib.request
        desktop = os.path.join(os.path.dirname(HERE), ".boxstep-bin", "desktop")
        if not os.access(desktop, os.X_OK):
            self.skipTest("build the Go desktop prototype first")
        w = self.running()
        sid = self.session_of("dev")
        self.propose(sid, {"question": "Which key?"})
        socket_id = os.stat(self.sock).st_ino
        with subprocess.Popen([desktop, "--live"], env=self.env, stdout=subprocess.PIPE, text=True) as app:
            try:
                self.assertTrue(select.select([app.stdout], [], [], 10)[0])
                url = app.stdout.readline().strip()
                self.assertTrue(url.startswith("http://127.0.0.1:"))
                local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with local.open(url, timeout=10) as response:
                    self.assertIn(b"Which key?", response.read())
                app.send_signal(signal.SIGSTOP)
                w.type(b"still-here\r")
                w.until("heard-still-here")
            finally:
                app.kill()
        w.type(b"after-exit\r")
        w.until("heard-after-exit")
        self.assertEqual(os.stat(self.sock).st_ino, socket_id)
        self.assertEqual(self.session_of("dev"), sid)

    def test_a_restart_from_its_row_is_the_same_agent_in_the_same_place_with_a_new_session(self):
        w = self.running()
        first = self.session_of("dev")
        self.propose(first, {"question": "Which key?"})
        self.boxstep("pin", "dev")
        w.type(ALT + b"1")
        rows = w.until("◆ pinned")
        self.assertRegex("\n".join(rows), r"(?m)^ > dev ")
        self.assertEqual(rows[-2], " ↑↓ move   → open   ← back   k unpin   s restart   / find")  # AC6, AC7
        before = w.until("asked")
        w.type(b"s")
        rows = w.until("restart dev?")
        self.assertEqual(self.box(rows), self.BOX[:3] + self.BOX[4:])  # AC10, AC12; AC11: not working, no line
        self.assertEqual(rows[0], " agents")  # the screen stays drawn round it
        w.type(b"zs" + ALT + b"s" + b"\r")  # AC13: no other key does anything, and it opens on back
        self.assertEqual(self.until_gone(w, "restart dev?"), before)  # AC20
        self.assertEqual(self.session_of("dev"), first)
        w.type(b"s")
        w.until("restart dev?")
        w.type(b"\x1b")  # escape is back
        self.until_gone(w, "restart dev?")
        w.type(ALT + b"s")  # AC4
        w.until("restart dev?")
        w.type(RIGHT)
        w.until("[ restart ]")
        w.type(b"\r")
        second = self.another("dev", first)
        self.gone([1, 4, 3])  # AC16: a new terminal in the old one's place
        rows = w.later(1)
        self.assertEqual((self.listed(), rows[0]), ("agents", " agents"))  # AC18
        self.assertRegex("\n".join(rows), r"(?m)^ > dev +.*asked")
        self.assertNotIn("start", rows[-1])  # AC19
        facts = json.loads(self.boxstep("overview", "--json"))
        self.assertEqual([(a["handle"], a["session"], a["pinned_at"] is not None) for a in facts["agents"]], [("dev", second, True)])  # AC17
        self.assertEqual([(t["title"], t["state"]) for t in facts["threads"]], [("Which key?", "asked")])
        w.type(RIGHT)
        w.until(" > go to agent →")
        w.type(RIGHT)
        w.until("up---agent dev --name dev-in-work-work-for-dev")  # AC15
        w.until(edge(" work  sh [● dev] sh", "◆1"))

    def test_a_restart_from_its_terminal_says_what_it_is_doing_and_shows_the_new_session(self):
        w = self.running(rows=12, cols=60)
        first = self.session_of("dev")
        w.type(b"one\n")
        w.until("heard-one")
        self.ctl("status", "2", first, "working")
        w.until(edge(" work  sh [○ dev] sh", ""))
        w.type(ALT + b"s")
        rows = w.until("restart dev?")
        self.assertEqual(self.box(rows), self.BOX)  # AC11, AC14: whole at 60 by 12
        self.ctl("status", "2", first, "blocked")
        w.until("it is paused now")
        w.type(b"two\r")  # AC13: none of it is the program's, and enter is back
        self.until_gone(w, "restart dev?")
        self.assertNotIn("two", "\n".join(w.later()))
        w.type(b"y")  # what he types may have answered it: the host only guesses
        w.type(PREFIX + b"s")  # AC3: after the prefix too
        w.until("it may be working")
        w.type(b"\t\r")
        second = self.another("dev", first)
        w.until(edge(" work  sh [dev] sh", ""))
        rows = w.until("-for-dev")  # AC18
        self.assertNotIn("heard-one", "\n".join(rows))
        self.gone([1, 4, 3])
        w.type(b"three\n")
        w.until("heard-three")
        self.assertEqual(self.session_of("dev"), second)
        w.type(ALT + b"q")
        w.until(edge(" work [sh] dev  sh", ""))
        w.type(ALT + b"b")  # back still knows the terminal
        w.until(edge(" work  sh [dev] sh", ""))

    def test_a_restarted_agent_waits_for_its_own_first_hook(self):
        w = self.running()
        self.harness('echo "Trust this folder?"; read answer')
        w.type(ALT + b"s")
        w.until("restart dev?")
        w.type(RIGHT + b"\r")
        w.until("Trust this folder?")
        w.until(edge(" work  sh [dev] sh", ""))
        w.until(edge(" work  sh [● dev] sh", "1"))
        w.type(b"no\n")
        w.until("dev ended and did not start again")
        self.gone([1, 3])
        self.assertNotIn("●", w.later(0.3)[-1])

    def test_an_agent_waiting_for_its_first_hook_can_be_found_from_its_row(self):
        self.harness('echo "Trust this folder?"; read answer')
        self.idle("s1", "dev", self.work, "work")
        w = self.window()
        w.until("ready$")
        self.agents_view(w)
        w.until("s start")
        w.type(b"s")
        w.until("s restart")
        self.assertNotIn("waiting", "\n".join(w.later(0.5)))
        rows = w.until("waiting")
        self.assertIn("ready for you", "\n".join(rows))
        self.assertTrue(rows[-1].endswith(" 1"), rows[-1])
        w.type(ALT + b"n")
        w.until("dev waiting  1/1")
        w.type(ALT_RIGHT)
        w.until("Trust this folder?")
        w.until(edge(" work  sh [● dev]", "1"))
        self.ctl("agent", "2", "new")
        w.until(edge(" work  sh [dev]", ""))
        self.ctl("status", "2", "new", "working")
        w.until(edge(" work  sh [○ dev]", ""))
        self.ctl("agent", "2")
        w.until(edge(" work  sh [dev]", ""))
        self.assertNotIn("●", w.later(0.3)[-1])

    def test_s_on_an_agent_with_no_session_starts_it_and_he_stays_on_its_row(self):
        self.harness()
        self.idle("s1", "dev", os.path.join(self.tmp, "api"), "api")
        self.idle("q1", "ops", self.work)
        w = self.window()
        w.until("ready$")
        self.agents_view(w)
        rows = w.until("s start")
        self.assertRegex("\n".join(rows), r"(?m)^ > dev +no session")
        self.assertTrue(rows[-2].endswith("k pin   s start   / find"), rows[-2])  # AC6
        w.type(b"s")  # AC8: it asks nothing
        self.another("dev", None)
        rows = w.until("s restart")
        self.assertEqual([(ws["name"], len(ws["terminals"])) for ws in self.ctl("list")["workspaces"]], [("work", 1), ("api", 1)])
        rows = w.later(1)
        self.assertEqual((self.listed(), self.ctl("list")["view"]), ("agents", 1))  # AC9
        self.assertRegex("\n".join(rows), r"(?m)^ > dev ")

    def test_in_an_agents_view_the_key_is_the_agents_on_its_own_row_and_no_other(self):
        w = self.running()
        first = self.session_of("dev")
        self.propose(first, {"question": "Which key?"})
        w.type(ALT + b"v")
        w.until("Which key?")
        rows = w.until("s restart")
        self.assertEqual(rows[-2], " ↑↓ move   → open   ← back   k pin   s restart")
        w.type(DOWN)
        rows = self.until_gone(w, "s restart")  # AC2: a thread's row
        w.type(b"s" + ALT + b"s")
        self.assertEqual(w.later()[:-1], rows[:-1])
        w.type(DOWN)
        rows = self.until_gone(w, "k pin")  # and a shell's
        w.type(b"s" + ALT + b"s")
        self.assertEqual(w.later()[:-1], rows[:-1])
        w.type(b"\x1b[A\x1b[A" + b"s")
        w.until("restart dev?")
        w.type(LEFT + b"\r")
        self.another("dev", first)
        rows = w.until("s restart")
        self.assertEqual(self.listed(), "agent")
        self.assertIn(" > go to agent →", "\n".join(rows))

    def test_the_key_does_nothing_where_there_is_no_agent_of_this_host(self):
        self.harness()
        self.store()  # its two agents run in no terminal of this host
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        before = w.later()
        w.type(ALT + b"s")  # AC3: a shell
        self.assertEqual(w.later(), before)
        w.type(ALT + b"i")
        w.until("Ship the first thing?")
        before = w.later()
        w.type(b"s" + ALT + b"s")  # AC5: the threads list, and a card
        self.assertEqual(w.later(), before)
        w.type(RIGHT)
        w.until("\n Ship the first thing?")
        before = w.later()
        w.type(b"s" + ALT + b"s")
        self.assertEqual(w.later(), before)
        w.type(ALT + b"1")
        w.until("new agent →")
        for _ in range(4):  # dev and ops, which are not here, the workspace, and the way to a new agent
            before = w.later()
            self.assertNotIn(" s ", before[-2])
            w.type(b"s" + ALT + b"s")
            self.assertEqual(w.later(), before)
            w.type(DOWN)
        self.assertEqual(self.ids(), [1])

    def test_a_restart_that_is_refused_ends_nothing_and_says_so(self):
        w = self.running()
        first = self.session_of("dev")
        os.unlink(os.path.join(self.tmp, ".claude", "agents", "dev.md"))
        w.type(ALT + b"s")
        w.until("restart dev?")
        w.type(RIGHT + b"\r")
        rows = w.until("dev goes on, not restarted: no harness here has a role called dev")  # AC21
        self.assertIn("dev goes on", rows[-1])  # in a terminal, the status row
        w.type(b"still\n")
        rows = w.until("heard-still")
        self.assertNotIn("dev goes on", rows[-1])  # until the next key
        w.type(ALT + b"1")
        w.until("s restart")
        w.type(b"s")
        w.until("restart dev?")
        w.type(RIGHT + b"\r")
        rows = w.until("dev goes on, not restarted")
        self.assertIn("dev goes on", rows[-2])  # on a drawn screen, the footer's place
        self.assertNotIn("dev goes on", rows[-1])
        w.type(DOWN)
        w.until("← back")
        self.assertEqual(self.session_of("dev"), first)
        self.gone([1, 2, 3])

    def test_a_restart_whose_new_program_fails_says_the_session_has_ended(self):
        w = self.running()
        w.type(ALT + b"1")
        w.until("s restart")
        self.harness("echo 'no such model'; exit 1")
        w.type(b"s")
        w.until("restart dev?")
        w.type(RIGHT + b"\r")
        rows = w.until("dev ended and did not start again: no such model")
        self.assertIn("dev ended", rows[-2])
        self.gone([1, 3])
        w.type(b"\x1b[A")
        rows = w.until("s start")
        self.assertRegex("\n".join(rows), r"(?m)^ > dev +no session")

    SLOW = """
hook() { echo "{\\"hook_event_name\\": \\"$1\\", \\"session_id\\": \\"new$$\\", \\"agent_type\\": \\"$2\\", \\"cwd\\": \\"$PWD\\", \\"source\\": \\"startup\\"}" | CLAUDE_PID=$$ boxstep hook claude-code; }
hook SessionStart $2
trap '%s' HUP
echo "up-$$-for-$BOXSTEP_AGENT"
while :; do sleep 0.1; done
"""

    def test_an_agent_he_ran_in_a_shell_is_waited_for_when_it_outlives_the_shell(self):
        self.harness(self.SLOW % "sleep 1.5; exit")  # and it never says that its session ended
        w = self.window()
        w.until("ready$")
        self.ctl("open", "work", "hidden")
        w.type(b"claude --agent dev --name dev\n")
        w.until("up-")
        w.until(edge(" work [dev] sh", ""))
        first = self.session_of("dev")
        w.type(ALT + b"s")
        w.until("restart dev?")
        w.type(RIGHT + b"\r")
        w.until("-for-dev")
        self.assertNotEqual(self.another("dev", first), first)
        w.until(edge(" work [dev] sh", ""))
        self.assertEqual([a["handle"] for a in json.loads(self.boxstep("overview", "--json"))["agents"]], ["dev"])  # and not dev.2

    def test_one_that_will_not_hang_up_is_killed_and_an_upgrade_waits_for_the_restart(self):
        w = self.running(self.SLOW % ":")
        first = self.session_of("dev")
        w.type(ALT + b"s")
        w.until("restart dev?")
        w.type(RIGHT + b"\r")
        self.until_gone(w, "restart dev?")
        time.sleep(0.5)
        w.type(ALT + b"s")  # it is on its way: a second press does nothing
        self.assertNotIn("restart dev?", "\n".join(w.later()))
        out = subprocess.run([BIN, "ctl", "upgrade"], env=self.env, capture_output=True, text=True, timeout=20)
        self.assertTrue(json.loads(out.stdout)["upgraded"], out.stderr)
        self.another("dev", first)
        self.gone([1, 4, 3])
        w.until(edge(" work  sh [dev] sh", ""))

    def test_closing_it_on_its_way_ends_the_restart(self):
        w = self.running(self.SLOW % ":")
        w.type(ALT + b"s")
        w.until("restart dev?")
        w.type(RIGHT + b"\r")
        self.until_gone(w, "restart dev?")
        time.sleep(0.5)
        w.type(ALT + b"x" + RIGHT + b"\r")
        w.until(edge(" work [sh] sh", ""))
        self.gone([1, 3], wait=9)
        time.sleep(0.5)
        self.gone([1, 3])

    # ---- a new agent, a new shell, a new workspace (BOX-17 AC42 to AC49)

    def newcomers(self, *folders, **size):
        """Two roles, folders in the home folder, and a window with two workspaces: work, and errands."""
        self.harness(role="qa")
        self.harness(role="dev")
        for folder in folders:
            os.makedirs(os.path.join(self.tmp, folder))
        os.makedirs(os.path.join(self.tmp, "errands"), exist_ok=True)
        w = self.window(**size)
        w.until("ready$")
        self.ctl("workspace", "errands", os.path.join(self.tmp, "errands"), "hidden")
        return w

    def test_the_agents_list_ends_with_the_way_to_a_new_agent_and_find_reaches_it(self):
        w = self.newcomers()
        w.type(ALT + b"1")
        rows = w.until("new agent →")
        self.assertEqual(self.body(rows)[2:], [" no agent", " > work", "   errands", "", "   new agent →"])  # AC42
        w.type(b"/new")
        rows = w.until("find: new_")
        self.assertEqual(self.body(rows)[2:], [" find: new_", "", " > new agent →"])  # AC43
        w.type(b"\r")
        rows = w.until(" > dev")
        self.assertEqual(self.body(rows), [" new agent", "─" * 80, " role", " > dev", "   qa", "", "   shell"])  # AC44
        self.assertEqual(rows[-2], " ↑↓ move   → open   ← back   / find")
        self.assertRegex(rows[-1], edge(" new agent", ""))
        self.assertEqual(self.listed(), "roles")
        w.type(b"/sh")
        self.assertEqual(self.body(w.until("find: sh_"))[2:], [" find: sh_", "", " > shell"])
        w.type(LEFT)
        w.until(" > shell")
        w.type(LEFT)  # AC48, BOX-18 AC11: out to the row he went in by, as he left it
        rows = w.until(" agents")
        self.assertEqual(self.body(rows)[2:], [" find: new", "", " > new agent →"])

    def test_roster_launch_and_restart_use_member_handle_and_native_role(self):
        w = self.newcomers()
        folder = os.path.join(self.tmp, ".config", "boxstep")
        os.makedirs(folder)
        with open(os.path.join(folder, "identities.yaml"), "w") as f:
            json.dump({"identities": {"one": {"name": "One", "email": "one@example.org"}}}, f)
        self.boxstep("roster", "set", "member", "claude-code:dev", "--identity", "one")
        w.type(ALT + b"a")
        w.until(" > dev")
        w.type(DOWN + DOWN)
        w.until(" > @member")
        w.type(RIGHT)
        w.until("start @member in")
        w.type(RIGHT)
        w.until("up---agent dev --name member-work")
        initial = json.loads(self.boxstep("binding", "member", "--json"))
        self.assertEqual(initial["binding"]["role"], "dev")
        self.assertEqual(json.loads(self.boxstep("identity", "status", "member"))["observed"]["ref"], "one")
        self.boxstep("roster", "remove", "member")
        w.type(ALT + b"s")
        w.until("restart member?")
        w.type(RIGHT + b"\r")
        self.another("member", initial["session"])
        self.assertEqual(json.loads(self.boxstep("binding", "member", "--json"))["observed"], initial["binding"])

    def test_git_identity_picker_overrides_workspace_default(self):
        w = self.newcomers()

        folder = os.path.join(self.tmp, ".config", "boxstep")
        os.makedirs(folder)
        with open(os.path.join(folder, "identities.yaml"), "w") as f:
            json.dump({"identities": {"one": {"name": "One", "email": "one@example.org"},
                                      "two": {"name": "Two", "email": "two@example.org"}},
                       "workspaces": {self.work: "one"}}, f)
        w.type(ALT + b"a")
        w.until(" > dev")
        w.type(RIGHT)
        w.until("Git identity")
        w.type(LEFT)
        w.until(" > dev")
        w.type(RIGHT + DOWN + DOWN + RIGHT)
        w.until("start dev in")
        w.type(RIGHT)
        w.until("up---agent dev --name dev-work")
        status = json.loads(self.boxstep("identity", "status", "dev"))
        self.assertEqual(status["observed"]["ref"], "two")
        self.assertEqual(status["binding"], status["observed"])

        # BOX-35: the picker choice and identity survive a real terminal restart.
        initial = json.loads(self.boxstep("binding", "dev", "--json"))
        self.assertEqual(initial["binding"]["harness"], "claude-code")
        self.assertEqual(initial["binding"], initial["observed"])
        w.type(ALT + b"s")
        w.until("restart dev?")
        w.type(RIGHT + b"\r")
        second = self.another("dev", initial["session"])
        w.until("-for-dev")
        restarted = json.loads(self.boxstep("binding", "dev", "--json"))
        self.assertEqual(restarted["session"], second)
        self.assertEqual(restarted["observed"], initial["binding"])
        self.assertEqual(json.loads(self.boxstep("identity", "status", "dev"))["observed"], status["binding"])

        with open(os.path.join(self.tmp, ".claude", "agents", "dev.md"), "w") as f:
            f.write("Updated role")
        w.type(ALT + b"s")
        w.until("restart dev?")
        w.type(RIGHT + b"\r")
        w.until("dev goes on, not restarted: binding changed")
        self.assertEqual(self.session_of("dev"), second)

    def test_codex_launch_binding_and_restart(self):
        from pathlib import Path
        self.harness()
        home = Path(self.tmp)
        roles = home / ".config/boxstep/codex"
        roles.mkdir(parents=True)
        (roles / "audit.md").write_text("Audit the plan.")
        (home / ".codex").mkdir()
        shutil.copyfile(Path(HERE).parent / "adapters/codex/hooks.json", home / ".codex/hooks.json")
        program = Path(self.bin) / "codex"
        program.write_text(r'''#!/bin/sh
set -e
export CODEX_THREAD_ID="test-$$"
hook() {
    printf '{"session_id":"%s","hook_event_name":"%s","source":"startup","cwd":"%s"}' "$CODEX_THREAD_ID" "$1" "$PWD" | boxstep hook codex
}
trap 'hook SessionEnd' EXIT
hook SessionStart | python3 -c 'import json, sys; print(json.load(sys.stdin)["hookSpecificOutput"]["additionalContext"])'
echo "attached-$(boxstep whoami)"
while read line; do [ "$line" != exit ] || exit 0; done
''')
        program.chmod(0o755)
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"a")
        w.until(" > audit")
        w.type(RIGHT)
        w.until("start audit in")
        w.type(RIGHT)
        w.until("Audit the plan.")
        w.until("attached-audit")
        initial = json.loads(self.boxstep("binding", "audit", "--json"))
        self.assertEqual(initial["binding"]["harness"], "codex")
        self.assertTrue(initial["session"].startswith("codex-test-"))
        w.type(ALT + b"s")
        w.until("restart audit?")
        w.type(RIGHT + b"\r")
        self.another("audit", initial["session"])
        restarted = json.loads(self.boxstep("binding", "audit", "--json"))
        self.assertEqual(restarted["observed"], initial["binding"])

    def test_a_role_is_started_in_the_workspace_he_picks_with_the_one_he_is_in_first(self):
        w = self.newcomers()
        w.type(ALT + b"a")  # AC49
        w.until(" > dev")
        w.type(DOWN + RIGHT)
        rows = w.until("start qa in")
        self.assertEqual(self.body(rows), [  # AC45, AC46
            " start qa in", "─" * 80, " workspaces", " > work      ~/work        here", "   errands   ~/errands", "", "   another folder →"])
        self.assertEqual(rows[-2], " ↑↓ move   → start   ← back   / find")  # AC48
        w.type(LEFT)
        w.until(" > qa")  # AC48: on the role's row
        w.type(RIGHT)
        w.until("start qa in")
        w.type(DOWN + RIGHT)
        w.until("up---agent qa --name qa-errands-in-errands-errands-for-")
        w.until(edge(" errands  sh [qa]", ""))
        self.gone([1, 2, 3])
        self.assertIsNone(self.listed())
        self.assertEqual([a["handle"] for a in json.loads(self.boxstep("overview", "--json"))["agents"]], ["qa"])

    def test_a_new_agent_is_new_though_one_of_its_role_is_idle_with_a_thread_open(self):
        w = self.newcomers()
        self.hook("s1", "dev", "SessionStart", source="startup")
        self.propose("s1", {"question": "Which key?"})
        self.hook("s1", "dev", "SessionEnd", reason="other")
        w.type(ALT + b"a")
        w.until(" > dev")
        w.type(RIGHT)
        w.until("start dev in")
        w.type(RIGHT)
        w.until(edge(" work  sh [dev.2]", "1"))
        live = {a["handle"]: a["session"] for a in json.loads(self.boxstep("overview", "--json"))["agents"]}
        self.assertIsNone(live["dev"])
        self.assertTrue(live["dev.2"].startswith("new"))

    def test_the_key_leaves_the_lists_and_left_after_it_is_the_terminal(self):
        w = self.newcomers()
        w.type(ALT + b"1")
        w.until("new agent →")
        w.type(ALT + b"a")
        w.until(" > dev")
        w.type(ALT + b"a")  # BOX-18 AC11
        w.until("ready$")
        self.assertIsNone(self.listed())
        w.type(ALT + b"a")
        w.until(" > dev")
        w.type(LEFT)
        w.until("ready$")
        self.assertIsNone(self.listed())
        w.type(ALT + b"a")
        w.until(" > dev")
        w.type(RIGHT)
        w.until("start dev in")
        w.type(ALT + b"a")
        w.until("ready$")
        self.assertIsNone(self.listed())
        w.type(ALT + b"/a")  # and after the prefix
        w.until(" > dev")

    def test_a_folder_is_walked_to_and_a_workspace_is_made_for_it(self):
        w = self.newcomers("code/api/deep", "code/Web app", "code/.git", "notes")
        open(os.path.join(self.tmp, "code", "a file"), "w").close()
        os.symlink(os.path.join(self.tmp, "notes"), os.path.join(self.tmp, "code", "linked"))
        w.type(ALT + b"a")
        w.until(" > dev")
        w.type(RIGHT)
        w.until("another folder →")
        w.type(DOWN + DOWN + RIGHT)
        rows = w.until("   work →")  # AC47
        self.assertEqual(rows[0], " start dev in" + " " * 65 + "~")
        self.assertEqual(self.body(rows)[2:], [" > start dev here →", "", " folders", "   bin →", "   boxstep →", "   code →",
                                               "   errands →", "   notes →", "   work →"])
        self.assertEqual(rows[-2], " ↑↓ move   → start   ← back   / find")
        w.type(DOWN * 3)
        self.assertEqual(w.until(" > code →")[-2], " ↑↓ move   → open   ← back   / find")
        w.type(RIGHT)
        rows = w.until("   Web app →")
        self.assertEqual(rows[0], " start dev in" + " " * 60 + "~/code")
        self.assertEqual(self.body(rows)[2:], [" > start dev here →", "", " folders", "   api →", "   linked →", "   Web app →"])
        w.type(LEFT)
        w.until(" > code →")  # AC48: on the folder he was in
        w.type(LEFT)
        w.until(" > another folder →")
        w.type(RIGHT)
        w.until("   code →")
        w.type(b"/code\r")
        w.until("   Web app →")
        w.type(b"/web\r")
        rows = w.until("~/code/Web app")
        self.assertEqual(self.body(rows)[2:], [" > start dev here →"])
        w.type(RIGHT)
        w.until("--name dev-Web-app-in-Web-app-Web app-for-")
        w.until(edge(" Web-app [dev]", ""))
        self.assertEqual([ws["name"] for ws in self.ctl("list")["workspaces"]], ["work", "errands", "Web-app"])

    def test_a_folder_that_is_a_workspaces_joins_it(self):
        w = self.newcomers()
        w.type(ALT + b"a")
        w.until(" > dev")
        w.type(RIGHT)
        w.until("another folder →")
        w.type(DOWN + DOWN + RIGHT)
        w.until("   errands →")
        w.type(b"/errands\r")
        w.until("~/errands")
        w.type(RIGHT)
        w.until(edge(" errands  sh [dev]", ""))
        self.assertEqual([ws["name"] for ws in self.ctl("list")["workspaces"]], ["work", "errands"])

    def test_a_shell_is_started_the_same_way(self):
        w = self.newcomers("notes")
        w.type(ALT + b"a")
        w.until(" > dev")
        w.type(b"/shell\r")
        w.until("start a shell in")
        w.type(DOWN + DOWN + RIGHT)
        w.until("   notes →")
        w.until(" > start a shell here →")
        w.type(b"/notes\r")
        w.until("~/notes")
        w.type(RIGHT)
        w.until(edge(" notes [sh]", ""))
        w.type(b"echo in-$(basename $PWD)-$BOXSTEP_WORKSPACE-$BOXSTEP_AGENT-\n")
        w.until("in-notes-notes--")

    def test_a_new_agent_that_does_not_start_leaves_him_on_the_list_with_the_reason(self):
        w = self.newcomers()
        self.harness("echo 'no such model'; exit 1")
        w.type(ALT + b"a")
        w.until(" > dev")
        w.type(RIGHT)
        w.until("start dev in")
        w.type(RIGHT)
        rows = w.until("dev did not start: no such model")
        self.assertIn(" > work ", "\n".join(rows))
        self.assertEqual(self.listed(), "places")
        self.gone([1, 2])

    def test_with_no_roles_known_the_list_says_so_and_still_has_the_shell(self):
        self.env["PATH"] = "/usr/bin:/bin"  # no boxstep there
        w = self.window()
        w.until("ready$")
        w.type(ALT + b"a")
        rows = w.until("roles not known: host.log says why")
        self.assertEqual(self.body(rows)[2:], [" > shell"])
        self.logged("boxstep roles could not be run (exit 127)")

    def test_the_folders_are_in_reach_in_a_small_window_and_a_folder_that_cannot_be_read_is_said(self):
        w = self.newcomers(*["many/f%02d" % n for n in range(40)], rows=12, cols=60)
        shut = os.path.join(self.tmp, "many", "f39")
        w.type(ALT + b"a")
        w.until(" > dev")
        w.type(RIGHT)
        w.until("another folder →")
        w.type(DOWN + DOWN + RIGHT)
        w.until("   many →")
        w.type(b"/many\r")
        w.until("more below")
        w.type(DOWN * 40)
        rows = w.until(" > f39 →")
        self.assertEqual(rows[-2], " ↑↓ move   → open   ← back   / find")
        os.chmod(shut, 0o300)  # it can be entered and not read
        self.addCleanup(lambda: os.path.isdir(shut) and os.chmod(shut, 0o700))
        w.type(RIGHT)
        rows = w.until("~/many/f39 can't be read")
        self.assertIn(" > start dev here →", "\n".join(rows))
        os.chmod(shut, 0o700)

    def test_an_upgrade_where_a_new_agent_starts_is_the_list_of_roles(self):
        w = self.newcomers()
        w.type(ALT + b"a")
        w.until(" > dev")
        w.type(RIGHT)
        w.until("start dev in")
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)
        rows = w.until(" > dev")
        self.assertEqual((self.listed(), rows[0]), ("roles", " new agent"))

    def test_the_shells_of_its_workspace_are_rows_of_the_view_and_up_from_one_lands_on_its_row(self):
        w = self.dev()
        w.type(ALT + b"c")
        w.until(edge(" work  dev [sh]", ""))
        w.type(ALT + b"v")  # BOX-17 AC8, AC9: reached another way, it is the workspace's first agent
        rows = w.until("terminals")
        self.assertEqual(self.body(rows), [
            " dev" + " " * 71 + "work",
            "─" * 80,
            "   go to agent →",
            "",
            " terminals",  # BOX-17 AC5: last, a row for each terminal of the workspace that holds no agent
            " > sh →",
        ])
        w.type(b"k")  # BOX-17 AC7: nothing to pin
        w.type(RIGHT)  # BOX-17 AC6
        w.until(edge(" work  dev [sh]", ""))
        self.assertEqual((self.listed(), self.ctl("list")["view"]), (None, 2))
        w.type(ALT + b"v")  # BOX-17 AC11: up and back in is the same terminal
        w.until(" > sh →")
        w.type(UP + RIGHT)
        w.until(edge(" work [dev] sh", ""))
        self.assertEqual(self.ready()["pins"], 0)
        # a second agent in the workspace: up goes out through the view he went in by
        self.hook("q1", "qa", "SessionStart", source="startup")
        self.assertEqual(self.ctl("open", "work", "hidden")["terminal"], 3)
        self.assertEqual(self.ctl("agent", "3", "q1"), {})
        w.until(edge(" work [dev] sh  qa", ""), wait=5)
        w.type(ALT + b"1")
        w.until(" > dev ")
        w.type(DOWN + RIGHT)
        rows = w.until(" > go to agent")
        self.assertEqual(rows[0], " qa" + " " * 72 + "work")
        w.type(DOWN + RIGHT)
        w.until(edge(" work  dev [sh] qa", ""))
        w.type(ALT + b"v")
        rows = w.until(" > sh →")
        self.assertEqual(rows[0], " qa" + " " * 72 + "work")

    def test_up_from_a_shell_in_a_workspace_with_no_agent_is_its_row_in_the_agents_list(self):
        self.store()
        w = self.window()
        w.until(edge(" work [sh]", "3"))
        w.type(PREFIX + b"v")  # BOX-17 AC10
        rows = w.until("no agent")
        self.assertEqual(self.body(rows)[-4:], [" no agent", " > work", "", "   new agent →"])
        self.assertEqual(self.listed(), "agents")
        w.type(RIGHT)
        w.until(edge(" work [sh]", "3"))

    def test_an_agents_view_survives_an_upgrade(self):
        w = self.dev_view()
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)
        found = self.ctl("list")
        self.assertEqual((found["list"], found["agent"], found["view"]), ("agent", "dev", 1))
        rows = w.until("go to agent")
        self.assertEqual(rows[0], " dev" + " " * 71 + "work")
        w.type(RIGHT)  # it opens afresh, on the way in
        w.until(edge(" work [○ dev]", "3"))

    def test_a_short_narrow_view_cuts_the_title_and_says_more_below(self):
        w = self.dev_view(rows=10, cols=40)
        rows = w.until("more below")  # AC18
        self.assertEqual(rows, [
            " dev" + " " * 31 + "work",
            "─" * 40,
            " > go to agent →        Ad…  working <1m",
            "",
            " ready for you",
            "   #1              ask  Sh…  asked 3h",
            "   #2              ask  Sh…  asked 14m",
            " more below",
            " ↑↓ move   → open   ← back   k pin",
            rows[-1],
        ])
        w.type(DOWN + DOWN + DOWN)  # it moves only as far as it must
        rows = w.until(" > #3")
        self.assertEqual(rows[2:8], [
            "   #1              ask  Sh…  asked 3h",
            "   #2              ask  Sh…  asked 14m",
            "",
            " ruled, not done",
            " > #3              go   me…  ruled 6m",
            " more below",
        ])

    # ---- looking back

    def test_lines_that_scrolled_away_can_be_looked_back_at(self):
        w = self.window(rows=10, cols=100)  # nine rows for the terminal: a page is four lines
        w.until("ready$")
        w.type(b"i=0; while [ $i -lt 60 ]; do i=$((i + 1)); echo row-$i-; done\n")
        rows = w.until("row-60-")
        self.assertEqual(rows[0], "row-53-")
        live = rows[:-1]

        w.type(ALT_UP)  # BOX-18 AC20: starts looking back, a page up
        rows = w.until(LOOKING_BACK)
        self.assertEqual(rows[-1], LOOKING_BACK)  # BOX-17 AC51: the line takes the row's place
        self.assertEqual(rows[0], "row-49-")
        w.type(PREFIX + UP)  # pressed again, another page; after the prefix it is the arrow alone
        w.until("row-45-")
        w.type(UP)  # BOX-18 AC22: up and down a line
        self.assertEqual(w.until("row-44-")[0], "row-44-")
        w.type(DOWN)
        self.assertEqual(self.until_gone(w, "row-44-")[0], "row-45-")
        w.type(PAGE_UP)
        self.assertEqual(w.until("row-41-")[0], "row-41-")
        w.type(PAGE_DOWN)
        self.assertEqual(self.until_gone(w, "row-41-")[0], "row-45-")
        # BOX-18 AC24: the letters that once moved the view, and enter, do nothing, and none
        # of them reaches the shell
        w.type(b"kjudgGq\recho not-typed")
        w.type(RIGHT)
        time.sleep(0.4)
        rows = w.until(LOOKING_BACK)
        self.assertEqual(rows[0], "row-45-")
        w.type(PAGE_UP * 40)  # BOX-17 AC55: the oldest line stops it
        rows = w.until("row-1-")
        self.assertTrue(rows[0].startswith("ready$ i=0;"), rows[0])
        self.assertEqual(rows[-1], LOOKING_BACK)
        w.type(LEFT)  # left leaves, and the terminal shows its newest lines
        rows = w.until(edge(" work [sh]", ""))
        self.assertEqual(rows[:-1], live)
        self.assertNotIn("not-typed", "\n".join(rows))
        w.type(b"echo typed-$((2 + 2))\n")
        w.until("typed-4")

    def test_escape_leaves_looking_back_and_so_does_reaching_the_newest_line(self):
        w = self.window(rows=10, cols=100)
        w.until("ready$")
        w.type(ALT_UP)  # nothing has scrolled away: there is nothing to look back at
        w.type(b"i=0; while [ $i -lt 30 ]; do i=$((i + 1)); echo row-$i-; done\n")
        rows = w.until("row-30-")  # so the keys were the shell's
        self.assertTrue(rows[-1].startswith(" work [sh]") and "sh] sh" not in rows[-1], rows[-1])
        w.type(ALT_UP)
        w.until(LOOKING_BACK)
        w.type(b"\x1b")  # BOX-18 AC22: escape does what left does
        w.until(edge(" work [sh]", ""))
        w.type(ALT_UP + UP)
        w.until(LOOKING_BACK)
        w.type(DOWN + DOWN + DOWN + DOWN + DOWN)  # BOX-17 AC54: the newest line leaves by itself
        w.until(edge(" work [sh]", ""))
        w.type(b"echo typed-$((3 + 3))\n")
        w.until("typed-6")
        w.type(ALT_UP)
        w.until(LOOKING_BACK)
        w.type(ALT + b"c")  # BOX-17 AC56: going to another terminal ends it
        w.until(edge(" work  sh [sh]", ""))

    def test_looking_back_finds_the_lines_of_a_window_that_closed(self):
        first = self.window(rows=10, cols=100)
        first.until("ready$")
        first.type(b"i=0; while [ $i -lt 40 ]; do i=$((i + 1)); echo row-$i-; done\n")
        first.until("row-40-")
        self.shut(first)

        second = self.window(rows=10, cols=100)
        second.until("row-40-")
        second.type(ALT_UP + PAGE_UP * 20)
        second.until("row-1-")

    # ---- how it looks: BOX-19

    def sent(self, w, *wanted):
        """That the window was sent each of these runs of bytes, wherever they were drawn."""
        seen = A_MOVE.sub(b"", w.seen)
        self.assertEqual([one for one in wanted if one not in seen], [])

    def test_the_status_row_and_the_lists_are_in_the_palette(self):
        self.env["COLORTERM"] = "truecolor"
        self.store()
        self.boxstep("pin", "dev", "1")
        w = self.window()
        w.until("ready$")
        self.ctl("agent", "1", "s1")
        self.ctl("open", "work", "hidden")
        self.ctl("status", "1", "s1", "working")
        row = edge(" work [○ dev] sh", "◆1  2")
        w.until(row)
        self.shut(w)
        w = self.window()  # a new window is drawn whole
        w.until(row)
        lavender = sgr("e1d5ff", SELECTED, bold=True)
        self.sent(w, sgr("acb9d9", STRIP, bold=True) + b"work", lavender + b"[",
                   sgr(CYAN, SELECTED) + "○ ".encode() + lavender + b"dev]" + sgr(MUTED, STRIP) + b" sh",
                   sgr(PURPLE, STRIP, bold=True) + "◆1".encode() + sgr(GOLD, STRIP, bold=True) + b"  2")
        w.type(ALT + b"i")
        w.until("/ find")
        self.sent(w, sgr("73d0ff", BLACK, bold=True) + b"threads", sgr("3a4150", BLACK) + "──".encode(),
                   sgr(PURPLE, BLACK, bold=True) + "◆ pinned".encode(), lavender + b"> dev #1",
                   sgr(GOLD, BLACK, bold=True) + b"ready for you", sgr("78a9ff", BLACK) + "↑↓ move".encode(),
                  # the footer is on the list's background, not the window's own
                  sgr("acb9d9", BLACK) + b"   " + sgr("78a9ff", BLACK) + "→ open".encode())

    def test_a_program_keeps_its_colors_and_boxstep_adds_none_of_its_own(self):  # AC23
        self.env["COLORTERM"] = "truecolor"
        w = self.window()
        w.until("ready$")
        w.type(b"printf 'plain-%s \\033[31mred-%s\\033[m\\n' $((1 + 1)) $((2 + 2))\n")
        w.until("red-4")
        self.shut(w)
        w = self.window()  # a new window is drawn whole, from the top
        w.until(edge(" work [sh]", ""))
        self.sent(w, b"plain-2 \x1b[0;31mred-4\x1b[0m")
        self.assertGreater(A_COLOR.search(w.seen).start(), w.seen.index(b"red-4"))  # the first is the status row's

    def test_a_window_that_shows_no_such_colors_reads_the_same_without(self):  # AC21, AC22
        self.store()
        rows = []
        for env in ({"COLORTERM": "truecolor"}, {}, {"TERM": "xterm"}, {"COLORTERM": "truecolor", "NO_COLOR": "1"}):
            w = Window({**self.env, **env}, cwd=self.work)
            self.windows.append(w)
            w.until("ready$")
            w.until(edge(" work [sh]", "3"))
            w.type(ALT + b"i")
            w.until("/ find")
            rows.append(w.screen())
            if len(rows) == 1:
                self.sent(w, sgr(GOLD, BLACK, bold=True) + b"ready for you")
            elif len(rows) == 2:
                self.sent(w, b"\x1b[0;1;38;5;179;48;5;16mready for you")
            else:
                self.assertEqual(A_COLOR.findall(w.seen), [])
                self.sent(w, b"\x1b[0;2m" + "─".encode() * 80 + b"ready for you", b"\x1b[0;1m> dev #1",
                          b"\x1b[0;7m", b"\x1b[0;1;7mwork", b"\x1b[0;1m[sh]")
            w.type(ALT + b"i")
            w.until(edge(" work [sh]", "3"))
            self.shut(w)
        self.assertEqual(rows[1:], rows[:1] * 3)

    def test_an_upgrade_keeps_the_colors_the_window_can_show(self):
        w = Window({**self.env, "TERM": "xterm"}, cwd=self.work)
        self.windows.append(w)
        w.until("ready$")
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)
        w.type(ALT + b"/?")
        w.until("hold alt")
        self.assertEqual(A_COLOR.findall(w.seen), [])

    def test_a_client_that_does_not_say_gets_what_the_host_was_started_from(self):
        first = self.window()  # its environment, with the 256 numbered colors, is the host's
        first.until("ready$")
        old = socket.socket(socket.AF_UNIX)
        self.addCleanup(old.close)
        old.settimeout(5)
        old.connect(self.sock)
        old.sendall(b"r" + struct.pack("<IHH", 4, 24, 80))  # all a client up to 0.13.0 says at first
        seen = b""
        while b"48;5;234m" not in seen:
            got = old.recv(65536)
            self.assertTrue(got)
            seen += got

    def test_a_guess_is_marked_in_the_agents_list_and_in_its_view(self):  # AC9
        w = self.dev()
        self.ctl("status", "1", "s1", "working")
        w.until(edge(" work [○ dev]", ""))
        w.type(b"\x1b")
        w.until(edge(" work [? dev]", ""))
        w.type(ALT + b"1")
        w.until(" idle? <1m ")
        w.type(ALT + b"1" + ALT + b"v")
        w.until("go to agent")
        w.until(" idle? <1m")
        self.ctl("status", "1", "s1", "idle")
        w.until(" idle <1m")

    # ---- his own colors: BOX-20

    def style(self, text):
        """Saves the style file, or removes it for None."""
        path = os.path.join(self.tmp, ".config", "boxstep", "style")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if text is None:
            os.unlink(path)
        else:
            with open(path, "w") as f:
                f.write(text)
        return path

    def until_sent(self, w, *wanted, wait=10):
        """Reads until the window has been sent each of these runs of bytes from now on."""
        begun, end = len(w.seen), time.time() + wait
        while missing := [one for one in wanted if one not in A_MOVE.sub(b"", w.seen[begun:])]:
            left = end - time.time()
            if left <= 0 or not select.select([w.fd], [], [], left)[0]:
                raise AssertionError("never sent %r" % missing)
            w.seen += os.read(w.fd, 65536)

    def host_log(self):
        with open(os.path.join(self.tmp, "boxstep", "host.log")) as f:
            return f.read()

    def test_a_saved_style_file_colors_every_place_of_a_meaning_and_no_file_is_the_default(self):
        # AC3, AC4, AC5, AC6, AC11
        self.env["COLORTERM"] = "truecolor"
        self.store()
        w = self.window()
        w.until("ready$")
        w.until(edge(" work [sh]", "3"))
        w.type(ALT + b"i")
        before = w.until("/ find")
        w.later()
        self.sent(w, sgr(GOLD, STRIP, bold=True) + b"3", sgr(GOLD, BLACK, bold=True) + b"ready for you")
        for text, ready in (("ready = #87d787\n", "87d787"), ("ready = #112233 # saved again\n", "112233"), (None, GOLD)):
            self.style(text)
            self.until_sent(w, sgr(ready, STRIP, bold=True) + b"3", sgr(ready, BLACK, bold=True) + b"ready for you")
            self.assertEqual(w.screen(), before)
        self.style("here = #010203\nstrip = #040506\n")
        self.until_sent(w, sgr("e1d5ff", "010203", bold=True) + b"> dev #1", sgr(GOLD, "040506", bold=True) + b"3")

    def test_a_window_is_drawn_in_his_colors_from_its_first_frame(self):  # AC11
        self.env["COLORTERM"] = "truecolor"
        self.style("strip_name = #87d787\n")
        w = self.window()
        w.until(edge(" work [sh]", ""))
        name = sgr("87d787", STRIP, bold=True) + b"work"
        self.sent(w, name)
        self.assertNotIn(sgr("acb9d9", STRIP, bold=True), w.seen)
        self.shut(w)
        self.style("strip_name = #112233\n")  # saved while no window is open
        w = self.window()
        w.until(edge(" work [sh]", ""))
        self.sent(w, sgr("112233", STRIP, bold=True) + b"work")
        self.assertNotIn(sgr("87d787", STRIP, bold=True), w.seen)
        begun = len(w.seen)
        self.assertEqual(self.ctl("upgrade")["upgraded"], True)
        w.type(ALT + b"/?")
        w.until("hold alt")
        self.assertIn(sgr("112233", STRIP, bold=True), w.seen[begun:])
        self.assertNotIn(sgr("acb9d9", STRIP, bold=True), w.seen[begun:])

    def test_a_line_that_cannot_be_read_is_named_and_the_others_apply(self):  # AC8, AC9, AC12
        self.env["COLORTERM"] = "truecolor"
        path = self.style("# mine\nstrip_name = #87d787\nredy = #87d787\n")
        said = "skipped line 3 of ~/.config/boxstep/style: no such name"
        w = self.window()  # it starts all the same
        w.until(said)
        self.sent(w, sgr("87d787", STRIP, bold=True) + b"work")
        w.type(b"x")  # until the next key, which is still the program's
        w.until(edge(" work [sh]", ""))
        w.until("ready$ x")
        self.style("strip_name = green\nstrip = #040506\n")
        self.until_sent(w, sgr("acb9d9", "040506", bold=True) + b"work")
        w.until("skipped line 1 of ~/.config/boxstep/style: not a color as #rrggbb")
        self.style("strip_name = #87d787\n")  # right again: the sentence goes with no key
        w.until(edge(" work [sh]", ""))
        self.style("a\nb\nstrip = #040506\nc = #000000\n")
        w.until("skipped lines 1, 2, 4 of ~/.config/boxstep/style: host.log says why")
        log = self.host_log()
        self.assertEqual(log.count(said + "\n"), 1)
        for line, why in ((1, "not name = #rrggbb"), (2, "not name = #rrggbb"), (4, "no such name")):
            self.assertIn("skipped line %d of ~/.config/boxstep/style: %s\n" % (line, why), log)
        os.unlink(path)
        w.until(edge(" work [sh]", ""))

    def test_a_style_that_is_no_file_does_not_stop_the_host(self):
        path = os.path.join(self.tmp, "conf", "boxstep", "style")
        self.env.update(COLORTERM="truecolor", XDG_CONFIG_HOME=os.path.join(self.tmp, "conf"))
        self.style("strip_name = #87d787\n")  # not the one that is read when XDG_CONFIG_HOME names another
        os.makedirs(path)
        w = self.window()
        w.until("~/conf/boxstep/style can't be read")
        self.sent(w, sgr("acb9d9", STRIP, bold=True) + b"work")
        os.rmdir(path)
        w.until(edge(" work [sh]", ""))
        os.mkfifo(path)  # one that no one writes to
        w.later(1)
        w.type(b"echo sum-$((40 + 2))\n")
        w.until("sum-42")

    def test_the_file_changes_nothing_in_a_window_with_no_color_and_the_nearest_in_one_with_256(self):  # AC7
        self.style("strip_name = #87d787\nstrip = #040506\nready = #ff0000\n")
        w = Window({**self.env, "TERM": "xterm"}, cwd=self.work)
        self.windows.append(w)
        w.until(edge(" work [sh]", ""))
        self.assertEqual(A_COLOR.findall(w.seen), [])
        self.sent(w, b"\x1b[0;1;7mwork")
        w.later()
        begun = len(w.seen)
        self.style("strip_name = #112233\n")
        w.later(1.2)
        self.assertEqual(w.seen[begun:], b"")
        self.style("strip_name = #87d787\n")
        w = self.window()  # one with the 256 numbered colors
        w.until(edge(" work [sh]", ""))
        self.sent(w, b"\x1b[0;1;38;5;114;48;5;234mwork")


if __name__ == "__main__":
    unittest.main()
