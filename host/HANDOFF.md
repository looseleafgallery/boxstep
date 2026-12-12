# Terminal host handoff

Updated 2026-12-12T04:49Z.

## State

Stage 1 of [`docs/terminal-host.md`](../docs/terminal-host.md): `boxstep-host attach` gives one
shell (`$SHELL`, else `/bin/sh`) that keeps running when the window closes or ctrl-] is typed,
and is found again by the next `attach`. Bytes pass straight through; the host keeps no screen.
How it works and the order to read it in: [`README.md`](README.md).

Nothing else in boxstep uses it yet. `install.sh` does not build or link it, and herdr is still
the surface.

## What it keeps in the store

In `$XDG_STATE_HOME/boxstep` (see `core/CARD.md`): `host.sock`, its socket, there while a host
runs; `host.log`, what a host started by `attach` writes to stderr; `terminal_seq`, the last
terminal id given. `BOXSTEP_HOST_SOCKET` names another socket. A program in a terminal has
`BOXSTEP_TERMINAL`, its terminal's id.

## Known limits, on purpose at this stage

- Output printed while no client is attached is lost, and an attaching client sees a blank
  screen until the program prints. On attach the host sends the program a window-changed signal
  so a full-screen program redraws. Stage 2 (the screen in memory) replaces both.
- One terminal. The host exits when its shell does.
- ctrl-] is taken by the host and cannot be typed to the program. It is a stand-in for a
  leader key.
- The client learns of a size change by looking a few times a second, not by a signal.
- The host's folder is the one the first `attach` ran in, and so is the shell's.
- A crashed host leaves `host.sock` behind; the next host sees that nobody answers and replaces it.

## Tested

- 2026-12-12, Linux x86_64 (glibc), Zig 0.17.1: `zig build test` (10 tests) and
  `python3 -m unittest host/test_host.py` (10 tests): typing and output, the terminal's id in
  the environment, detach and reattach to the same shell process, a closed window, the shell's
  exit, a second window taking over, resize, ids never reused, a second host refused, attach
  with no terminal refused.
- Compiles for aarch64-macos, x86_64-macos, x86_64-linux-musl and aarch64-linux-gnu.
- Not tested: running on macOS at all. The ioctl numbers for macOS in `src/sys.zig` are from its
  headers and have not been exercised.
- 2026-12-12, scripted once, not in the suite: `vi` through the host, detached mid-edit; the
  next attach showed the editor redrawn and `:wq` wrote the file. Not tested: an agent's
  interface through it, or any of it by hand in a real terminal emulator.
