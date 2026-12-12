# Terminal host handoff

Updated 2026-12-12T05:11Z.

## State

Stages 1 and 2 of [`docs/terminal-host.md`](../docs/terminal-host.md).

- Stage 1: `boxstep-host attach` gives one shell (`$SHELL`, else `/bin/sh`) that keeps running
  when the window closes or ctrl-] is typed, and is found again by the next `attach`.
- Stage 2 (2026-12-12T05:11Z): the host keeps the terminal's screen in memory. What the
  program prints goes through a parser (`src/vt.zig`) into a screen model (`src/screen.zig`):
  two grids, the cursor, colours, the scrolling region, the modes a program sets, and up to
  2000 lines of scrollback. A client that attaches is painted that screen (`src/paint.zig`):
  the scrollback first, so it lands in the real terminal's own scrollback, then the screen,
  the cursor and the modes. Output still passes straight through to an attached client. A
  client that leaves resets its terminal's modes and leaves the alternate screen.
  `boxstep-host screen ROWS COLS` prints the screen the bytes on stdin leave, for debugging.

How it works, the order to read it in, and how to add a sequence: [`README.md`](README.md).

Nothing else in boxstep uses the host yet. `install.sh` does not build or link it, and herdr
is still the surface.

## What it keeps in the store

In `$XDG_STATE_HOME/boxstep` (see `core/CARD.md`): `host.sock`, its socket, there while a host
runs; `host.log`, what a host started by `attach` writes to stderr; `terminal_seq`, the last
terminal id given. `BOXSTEP_HOST_SOCKET` names another socket. A program in a terminal has
`BOXSTEP_TERMINAL`, its terminal's id. The screen and the scrollback are in memory only.

## Known limits

- One terminal. The host exits when its shell does.
- ctrl-] is taken by the host and cannot be typed to the program. It is a stand-in for a
  leader key.
- The scrollback is replayed into the attaching terminal each time, so attaching twice from
  the same window leaves two copies in that window's scrollback. It goes when the host draws
  the whole screen itself and has its own way to scroll back (stage 3 and presentation).
- Attaching clears the window it is run in.
- A cell holds one code point. A mark that joins the character before it (an accent sent as
  its own code point, a skin-tone or variation selector) is dropped from the model, so it is
  missing after a repaint; live output is not affected. Emoji made of several code points
  joined together come back as their parts.
- Character widths are a short table (`src/width.zig`), not all of Unicode. Where it
  disagrees with the real terminal, a repainted line can be a column off.
- Not carried across an attach: what the alternate screen held when the program last left it,
  custom tab stops, the saved cursor of the screen not in use, colours set through OSC, an
  underline's style and colour (it comes back as a plain underline), hyperlinks, images.
- A resize does not re-wrap lines: a narrower window cuts them, a wider one does not rejoin.
- The client learns of a size change by looking a few times a second, not by a signal.
- The host's folder is the one the first `attach` ran in, and so is the shell's.
- A crashed host leaves `host.sock` behind; the next host sees that nobody answers and replaces it.

## Tested

- 2026-12-12, Linux x86_64 (glibc), Zig 0.17.1: `zig build test` (59 tests: the message
  framing, the parser, the screen model, painting) and `python3 -m unittest host/test_host.py`
  (15 tests). The painting tests are round trips: draw, paint into a fresh screen model,
  compare everything. The end-to-end ones cover stage 1 (typing and output, the terminal's
  id, detach and reattach to the same shell, a closed window, the shell's exit, a second window
  taking over, resize, ids never reused, a second host refused, attach with no terminal) and
  stage 2 (the screen shown in its colours to a window that attaches, output printed while
  detached, scrollback replayed, a program left on the alternate screen with its cursor hidden,
  a window of another size).
- 2026-12-12, once, not in the suite: the screen model against a reference emulator (`pyte`)
  on output captured from vim (plain, and with syntax colours, splits and wide characters),
  nano, tmux with three panes, less, `ls --color`, `git log --graph`, top, man and an
  interactive bash: every row's text and the cursor agreed on all nine. Colours were not
  compared. The same captures, cut at four points each, painted into a fresh model and then
  continued: both models agreed at the cut and at the end.
- Compiles for aarch64-macos, x86_64-macos, x86_64-linux-musl and aarch64-linux-gnu.
- Not tested: running on macOS at all (the ioctl numbers for macOS in `src/sys.zig` are from
  its headers and unexercised); an agent's interface through the host; any of it by hand in a
  real terminal emulator, which is where a wrong width or a mode `paint` forgets would show.
