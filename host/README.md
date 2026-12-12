# boxstep-host

boxstep's own terminal host, and the client that attaches to it. One binary, written in Zig.
The design is in [`docs/terminal-host.md`](../docs/terminal-host.md); this is stages 1 and 2
of it: one shell that keeps running when the window closes, and a host that knows what that
shell's screen shows, so a window that attaches sees it.

    boxstep-host attach              look through this terminal at the host, starting one if needed
    boxstep-host serve               run the host in the foreground, for debugging
    boxstep-host screen ROWS COLS    print the screen that the output on stdin leaves
    boxstep-host version

In `attach`, ctrl-] detaches and leaves the shell running. Run `attach` again, from any
terminal, and you are back in the same shell, with the screen as it was and what was printed
in between.

`screen` is for looking at the model on its own:

    printf 'one\r\n\033[5Ctwo\033[1;1HX' | boxstep-host screen 3 20

## Build and test

Zig 0.17.1. With Zig installed, or with `pip install ziglang==0.17.1` and `python3 -m ziglang`
in place of `zig`:

    cd host
    zig build                 # makes zig-out/bin/boxstep-host
    zig build test            # unit tests, inside the Zig files
    cd .. && python3 -m unittest host/test_host.py    # the real binary, driven in a pseudo-terminal

`host/test_host.py` is skipped when the binary has not been built. It builds for Linux and
macOS; only Linux has been run.

## How it works

Three ideas carry stage 1, and a fourth stage 2.

**A pseudo-terminal (PTY)** is a pair of file descriptors the kernel joins back to back. A
program on one end, the slave, believes it is on a terminal: it can ask for the size, switch
echo off, receive ctrl-c as a signal. Whoever holds the other end, the master, reads what the
program prints and writes what it should read as typing. A terminal emulator holds a master.
So does this host.

**The host outlives the window** because it is not the window's child in any way that matters.
`attach` forks it into a session of its own, with no terminal, so the hang-up that closing a
window sends never reaches it. The shell is the host's child, on the host's PTY.

**The client is a pipe with one job on each side.** It puts your terminal in raw mode, so keys
arrive as they are pressed and nothing is echoed twice, and then copies: keys to the host,
bytes from the host to the screen. Your real terminal emulator still does the drawing.

**The host keeps its own copy of the screen.** Everything the program prints also goes through
a parser into a grid of cells in the host's memory: the same work a terminal emulator does,
without the pixels. So the host knows what the terminal shows whether or not anyone is looking.
When a client attaches, the host writes out the bytes that make a blank terminal look like
that grid ("painting"), and then goes back to passing the program's bytes through. The three
pieces are a pipeline: `vt.zig` finds where each escape sequence begins and ends, `screen.zig`
does what each one says to the grid, `paint.zig` turns a grid back into escape sequences.

What happens on `attach`, in order:

1. The client connects to the socket (`host.sock` in boxstep's state folder). If nobody
   answers it starts a host and tries again for two seconds.
2. It sends its window's size. The host starts the shell on a new PTY of that size on the
   first size it is told, so the shell never draws for the wrong size. When the shell is
   already running, the host fits the screen to the new size and paints it into the client:
   first the lines that have scrolled away, so they land in your terminal's own scrollback,
   then the screen, then the cursor and the settings the program had switched on.
3. The client goes raw and both sides sit in `poll`: the client on your keys and the socket,
   the host on the socket, the PTY and the listener.
4. Keys travel as `input` messages; the host writes them to the PTY. Output travels back as
   `output` messages; the client writes them to your screen.
5. A few times a second the client compares its window's size to the last it sent, and sends
   a `resize` when it changed. The host sets the PTY's size and the kernel tells the program.
6. ctrl-] makes the host say `bye` ("detached") and hang up. The client switches off what
   the program may have switched on (the alternate screen, mouse reports), puts your terminal
   back as it was and exits. A closed window just looks like a hang-up from the client.
7. When the shell exits the host says `bye` ("the shell exited"), removes its socket and exits
   with the shell's code.

## Reading order

| File | What it is | Lines to look for |
|---|---|---|
| `src/proto.zig` | The messages on the socket: one byte of kind, four of length, then the payload | `Decoder`: bytes arrive in any pieces, so it collects until a whole message is there |
| `src/pty.zig` | Starting a program on a PTY | `spawn`: `posix_openpt`, `fork`, `setsid`, open the slave, make it the controlling terminal, `dup2` onto 0, 1 and 2, `execve` |
| `src/loop.zig` | The host: one thread around `poll` | `serve`'s loop; `promote`: a connection becomes the client only when it speaks; `onTerminal` and `repaint` |
| `src/client.zig` | The client | `rawMode` and `restore`, `startHost` (the double fork), `attach`'s loop |
| `src/vt.zig` | The parser: bytes into "print this", "run this control code", "this sequence with these numbers" | The comment at the top lists the five kinds. `step` is the state machine; `inCsi` collects a sequence's numbers |
| `src/screen.zig` | The screen model: two grids of cells, the cursor, the scrollback, the modes | `print` (the delayed wrap at the last column), `index` and `scrollUp` (how a line reaches the scrollback), `csiDispatch` (the table of what each sequence does) |
| `src/paint.zig` | A screen model back into bytes | `paint`, in its four numbered steps, and the round-trip tests under it |
| `src/width.zig` | How many columns a character takes | |
| `src/sys.zig` | Paths and the few libc calls the rest needs | Why `Termios` is its own type, and why the ioctl numbers are written out |
| `src/main.zig` | The command line | |

## Adding a sequence the host does not know

The usual way the model grows. A program draws wrong after an attach, and the cause is a
sequence `screen.zig` ignores.

1. Find it: capture the program's output (`script -q out.raw`, or a pipe) and look at it with
   `boxstep-host screen ROWS COLS < out.raw`.
2. Write the test first, in `screen.zig`, in the style of the ones there: feed the bytes,
   expect the rows.
3. Add the case to `csiDispatch`, `escDispatch` or `setMode`. If it is a setting the terminal
   keeps (a mode), add a field to `Modes` and a line to `paint`, and to the round-trip test
   "modes, the title, ..." in `paint.zig`. A setting the model tracks and `paint` forgets is the
   bug this design is most open to.

## Patterns to follow when adding to it

- **One thread, one `poll`.** Anything new the host must wait on is another entry in the poll
  list and a function that handles it. No threads, no locks.
- **Every write finishes.** Use `sys.writeAll`; a bare `write` may take part of what it is given.
- **Everything on the socket is a framed message.** A new thing to say is a new `Kind` in
  `proto.zig`, with a test there. Unknown kinds are skipped, so old and new can talk.
- **Memory is asked for in few places.** Buffers for messages and paths are fixed and live in
  the structs that use them. The allocator is used for the screen's grids (at start and on a
  resize), for each line kept in the scrollback, and for the bytes of one paint. Running out is
  handled where it happens: a line is not kept, a paint is skipped. Nothing aborts.
- **What the model tracks, `paint` restores,** and a round-trip test in `paint.zig` proves it:
  draw, paint into a fresh screen, compare.
- **libc through `std.c`,** and through an `extern` in `sys.zig` where the standard library has
  no name for a call or has the wrong shape for it. Say why next to the `extern`.
- **A behaviour gets an end-to-end test** in `test_host.py`, named for what the operator would
  see. A pure function gets a `test` block beside it.
