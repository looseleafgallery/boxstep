# Terminal host handoff

Updated 2026-12-12T14:19Z.

## State

Stages 1 to 4 of [`docs/terminal-host.md`](../docs/terminal-host.md).

- Stage 1: `boxstep-host attach` gives a shell (`$SHELL`, else `/bin/sh`) that keeps running
  when the window closes or is detached, and is found again by the next `attach`.
- Stage 2: the host keeps each terminal's screen in memory. What a program prints goes
  through a parser (`src/vt.zig`) into a screen model (`src/screen.zig`): two grids, the
  cursor, colours, the scrolling region, the modes a program sets, and up to 2000 lines of
  scrollback. `boxstep-host screen ROWS COLS` prints the screen the bytes on stdin leave.
- Stage 3 (2026-12-12T05:33Z): several terminals, and the host draws the client's whole
  screen. A program's bytes no longer reach the client. The host puts together a frame (the
  terminal in view, the status line on the last row) and `src/render.zig` sends the client
  the difference from what it last sent. The client draws on its terminal's alternate
  screen and gives the window back as it was on leaving. ctrl-b is the leader key: `c` a new
  terminal, `n` `p` and `1` to `9` to move between them, `[` to look back through the
  scrollback, `d` to detach, ctrl-b again to type one. The status line lists the terminals by
  number and name (the title a program set, else the shell's name), marks the one in view,
  and shows the keys when there is room. `src/paint.zig`, stage 2's way of showing a screen
  to a client that attaches, is gone: a newly attached client is the renderer's ordinary
  case of a terminal it knows nothing about.

- Stage 4 (2026-12-12T14:19Z): workspaces. Every terminal is in one workspace, a name and a folder. The
  host's first is the folder it was started in. The status line shows the workspace in view:
  its name, then its terminals, numbered inside it. ctrl-b `c`, `n`, `p` and `1` to `9` stay
  inside the workspace; ctrl-b `w` and `W` go to the next workspace and the one before, each
  at the terminal last seen there. A terminal starts in its workspace's folder with
  `BOXSTEP_WORKSPACE` and `BOXSTEP_WORKSPACE_FOLDER` set. A workspace goes with its last
  terminal. `boxstep-host ctl` (`src/ctl.zig`, `call` in `src/loop.zig`) makes one call to a
  running host and prints JSON: `list`, `workspace`, `open`, `view`, `agent`. The socket now
  takes two kinds of connection, told apart by the first message.
  `adapters/boxstep/adapter.py` is the host as a surface for the Python core. It answers only
  for a caller that is itself in one of the host's terminals (`BOXSTEP_TERMINAL` is set), so
  herdr is untouched for everything run outside the host. A session started in a host
  terminal is placed there, its workspace is recorded in `index.json`, its instance points at
  it, the host is told which terminal holds it (`ctl agent`), and `boxstep agents --json`
  run in the host lists the host's agents and terminals, each with its workspace.

How it works, the order to read it in, and how to add to it: [`README.md`](README.md).

`install.sh` does not build or link the host, and herdr is still the surface for everything
outside it.

## Next

- An agent's activity. The adapter reports every agent's status as `unknown`. The plan: the
  hooks tell the host what an agent is doing (prompt, tool, permission question, stop), as
  `measure-hooks.py` showed they can, and the host covers the one gap, an interruption, by
  marking an agent "probably idle" when it carries esc to one that is working or a key to one
  that is blocked. Its own pull request.
- Then stage 5: the rest of what the herdr adapter does (`focus`, `close`, `deliver`, `read`,
  `open_terminal`, `open_terminal_beside`, `start_agent`), each a `ctl` call and a function
  in `adapters/boxstep/adapter.py`.

## What it keeps in the store

In `$XDG_STATE_HOME/boxstep` (see `core/CARD.md`): `host.sock`, its socket, there while a host
runs; `host.log`, what a host started by `attach` writes to stderr; `terminal_seq`, the last
terminal id given. `BOXSTEP_HOST_SOCKET` names another socket. A program in a terminal has
`BOXSTEP_TERMINAL`, its terminal's id, and its workspace's name and folder. Screens,
scrollback and the workspaces themselves are in memory only: what outlasts a host is the
`workspaces` record the Python core keeps in `index.json` for workspaces an agent started in.

## Decided here, open to change

The operator has not ruled on these; they were picked to have something to try, and the
presentation phase is where they get looked at properly.

- The leader key is ctrl-b and the commands are the letters above. They are constants in
  `src/loop.zig` (`leader_key`, `command`).
- What the status line says and how it looks (`statusLine`).
- A terminal's number is its place in the order opened, so it changes when one before it
  closes. Its id (`BOXSTEP_TERMINAL`) never changes.
- A new terminal starts in its workspace's folder, not the folder the one in view has moved to.
- The first workspace is named for the folder's last part (`home` when that is no name), and
  a name is letters, digits, `-`, `_` and `.`.
- The keys for workspaces (`w`, `W`), and that the status line shows only the workspace in
  view, with `+N` for how many others there are.
- A workspace is not kept when its last terminal closes, and nothing reopens one from the
  store's record yet.
- An instance is in the workspace its session last started in. A session started outside any
  workspace leaves its instance's workspace as it was.

## Known limits

- The `workspaces` record in `index.json` is never trimmed, and no command lists or reopens
  them: `boxstep agents --json` shows a workspace only through its rows.
- The index still has herdr's linked terminals, and its version is still 1. Both change at
  the cut-over.
- `boxstep ui --here`, new terminals and new agents from the view still go through herdr:
  the host adapter has no `open_terminal`, `start_agent`, `focus` or `read` yet, so the view
  run inside the host lists its agents but cannot go to one.
- A call's answer is one message: `list` is refused when its JSON passes 64 KB.
- What the real terminal would do with a sequence the model does not keep is lost, since the
  program's bytes no longer reach it: the clipboard (OSC 52), hyperlinks, images, colours set
  through OSC, the bell, an underline's style and colour (drawn as a plain underline).
- A cell holds one code point. A mark that joins the character before it (an accent sent as
  its own code point, a skin-tone or variation selector) is dropped. Emoji made of several
  code points joined together show as their parts.
- Character widths are a short table (`src/width.zig`), not all of Unicode. Where it
  disagrees with the real terminal a line can be a column off until it is next redrawn.
- A resize does not re-wrap lines: a narrower window cuts them, a wider one does not rejoin.
- Looking back: a key that arrives split across two reads (an arrow's escape, then the rest)
  leaves the view. No search, no copying. The view holds its place by counting from the
  oldest line kept, so once the scrollback is full it drifts as new lines arrive.
- The leader key inside a paste is still the leader key.
- The host waits for a slow client: while a client is not reading, programs' output piles up
  in their PTYs.
- The client learns of a size change by looking a few times a second, not by a signal.
- A crashed host leaves `host.sock` behind; the next host sees that nobody answers and replaces it.

## Tested

- 2026-12-12, Linux x86_64 (glibc), Zig 0.17.1: `zig build test` (59 tests: the message
  framing, the parser, the screen model, the renderer, the JSON strings) and
  `python3 -m unittest host/test_host.py` (32 tests). The renderer's tests feed what it
  writes into a second screen model standing in for the real terminal and require every
  cell, the cursor and the modes to match the frame, after a first draw and after each
  change. The end-to-end tests read the window through `boxstep-host screen`, and cover one
  terminal (typing, ids, detach and reattach, a closed window, exit, a second window, resize,
  a second host refused), the host's screen (shown on attach in its colours, output printed
  while detached, the window's own screen back on leaving, a program on the alternate screen
  with its cursor hidden, a window of another size), several terminals (the status line, new,
  next, previous, by number, one out of view still running, one closing, the leader typed
  twice, surviving a detach), looking back, and workspaces (the first one, one made by a
  call, numbers and stepping inside one, one going with its last terminal, a terminal opened
  with a program, a session noted and listed, calls refused, no host, a call starting one).
  `adapters/boxstep/test_adapter.py` (9 tests) runs the adapter against a stand-in host, and
  `core/test_index.py` covers the record in the index and a hook run with the host's
  environment against a stand-in host.
- 2026-12-12, once, not in the suite: vim (syntax colours, splits, wide characters), nano,
  less and tmux with three panes run inside the host under `script`, and what the window was
  sent compared with what the program wrote, both read by a reference emulator (`pyte`):
  every row's text matched, live and again in a second window after a detach, and the
  cursor matched after the reattach. Colours were not compared.
- 2026-12-12, once, not in the suite: a real host, a workspace made by `ctl workspace` with a
  script as its program, and that script running the real `boxstep hook claude-code` with a
  SessionStart on stdin, then `boxstep agents --json`. The session was placed in terminal 1,
  the workspace recorded, `ctl list` showed the session, and the row came back live with its
  workspace and `surface` `boxstep`.
- Stage 2's check of the screen model alone against `pyte` on nine captures still stands;
  the model has not changed.
- Compiles for aarch64-macos, x86_64-macos, x86_64-linux-musl and aarch64-linux-gnu.
- Not tested: running on macOS at all (the ioctl numbers for macOS in `src/sys.zig` are from
  its headers and unexercised); a real agent session started in a host terminal, hooks and all (the pieces
  are tested with stand-ins on either side, never the two real ones together); any of it by hand in a
  real terminal emulator, which is where a wrong width, a flicker or a slow redraw would show.
