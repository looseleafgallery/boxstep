# Terminal host handoff

Updated 2026-12-31T15:10Z.

- **BOX-25**. The host marks a launched agent as waiting after five seconds without a first session. The deadline uses the monotonic clock and survives upgrades between hosts that carry it. A session clears the mark for that launch. See the first_hook and upgrade_while_an_agent tests in test_host.py.

- **BOX-43**. The terminal host reloads keybindings.yaml with its style settings. See host/src/keybindings.example.yaml for defaults and host/README.md for collision and reload behavior.

- **BOX-39**. Operator requests use a temporary terminal and a separate workspace grant. See README and core/CARD.md for delivery and approval semantics.

- **BOX-38**. Alt+A accepts @member rows from bound discovery. Skip the one-off identity picker for those rows. See test_roster_launch_and_restart_use_member_handle_and_native_role.

- **BOX-37**. The Codex picker and restart test uses a disposable interactive stand-in. Host code is unchanged.

- **BOX-36**. Host 0.18.0 adds read-only consultation rows under each participant. The card job reads exchange detail separately from thread facts. See docs/consultations.md.

- **BOX-32**. The side-by-side test pauses and kills the desktop reader while the TUI stays attached. Build `.boxstep-bin/desktop` from `./cmd/boxstep-desktop` to enable it.

**BOX-35 (0.17.0)**: request bound role and launch plans. Copy the selected
fingerprint into New before the roles response can be replaced. It is transient,
like the folder choice. The core wraps the argv so only that child carries its
receipt. The BOX-31 picker test now also exercises restart and definition drift.

## State

**BOX-31 (0.16.0)**: the roles list doubles as a Git identity picker when profiles
are configured. Left returns to the role. A shell skips the step. The host passes only the
selected name to the CLI, and still waits for a valid launch before ending an old writer.
The transient picker is reset on host upgrade. Build the helper before host tests.

Stages 1 to 5 and 7 of [`docs/terminal-host.md`](../docs/terminal-host.md).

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
  `adapters/boxstep/adapter.py` is the host as a surface for the Python core. A caller
  inside herdr is never shown the host's world, nor the reverse. A session started in a host
  terminal is placed there, its workspace is recorded in `index.json`, its instance points at
  it, the host is told which terminal holds it (`ctl agent`), and `boxstep agents --json`
  run in the host lists the host's agents and terminals, each with its workspace.

- An agent's activity (2026-12-12T14:33Z). Each hook of a session in a host terminal tells the host what
  the session is doing: `boxstep hook` asks the harness adapter (`activity` in
  `adapters/claude-code/adapter.py`: working, blocked, idle) and passes it on through
  `adapters/boxstep/adapter.py` as `ctl status ID SESSION STATUS`. The host keeps it on the
  terminal (`Status` in `src/loop.zig`), lists it, and names it on the status line after the
  terminal's name. No hook fires when the operator interrupts, so the host guesses from the
  keys it carries (`Term.guess`): esc alone to an agent working or blocked makes it `idle`,
  enter or a printed key to one blocked makes it `working`. A guess is marked (`guessed` in
  the list, `?` on the status line and in `observed`), and the next hook replaces it. The
  status line also counts agents blocked in workspaces out of view. For this the hook has to
  be registered for PreToolUse, PostToolUse, Notification and Stop as well
  (`adapters/claude-code/HANDOFF.md`).

- Stage 5 (2026-12-12T14:59Z): parity with the herdr adapter. New calls: `close ID` (a hang-up to the
  terminal's process group, as closing a window gives), `read ID [LINES]` (`readBack` in
  `src/loop.zig`: the end of the scrollback, then the screen, as text), `send ID TEXT` (the
  bytes, typed), and the word `hidden` on `open` and `workspace` (open without bringing into
  view). `adapters/boxstep/adapter.py` now has every function the herdr adapter has that the
  core calls: `focus`, `close`, `deliver`, `read`, `terminal_ids`, `open_terminal`,
  `open_terminal_beside`, `start_agent`. So `boxstep ui` run in a host terminal works whole:
  go to an agent or a terminal, read its screen, close it, answer a thread, open a terminal
  beside an agent, start an agent. Where it differs from herdr, because the model does:
  a new terminal opens in the caller's workspace, not a place of its own; a terminal beside
  an agent is one more in the agent's workspace; a new agent gets a workspace named as herdr's
  was labelled, and joins the workspace when one of that name is already in that folder.

- Stage 7 (2026-12-12T16:15Z): terminals survive an upgrade of the host. `boxstep-host ctl upgrade`, run
  from the new program, tells the running host to become it. The host writes what it knows to
  `host.resume` (`src/handover.zig`; each screen as the bytes that redraw it, `src/carry.zig`,
  which is stage 2's `paint.zig` back for a new use), has the new program read that file in a
  trial run (`serve check`), and then `exec`s it (`serve resume`) with the PTYs, the socket
  and the client's connection left open. Shells, screens, scrollback, workspaces, sessions,
  statuses and an attached window all carry on; the caller's answer comes from the new host.
  If the trial fails the upgrade is refused and nothing changes. `boxstep-host version` is
  now 0.2.0.
- The loop waits with `select`, not `poll` (2026-12-12T16:24Z): `sys.wait` in `src/sys.zig`, used by the
  host's loop, the client's and `writeAll`. The operator's first run of `attach` showed the
  status line and an empty screen that took no keys. The likeliest cause is that on macOS
  `poll` reports only sockets as readable, never a PTY or a terminal, so the host never
  read the shell and the client never read the keyboard. Not confirmed on a Mac: the change
  was made and tested on Linux, where both calls work. A terminal's size is now also set from
  the child's end of the PTY, since macOS can refuse it on a master whose slave is not open.
- Fixed with it: when a terminal closed and its neighbours in the host's list were another
  workspace's, the view jumped to that workspace though its own had terminals left.
- The threads view and the waiting count (2026-12-12T17:05Z), ahead of the cut-over by the operator's
  order of work. ctrl-b `t` runs `boxstep ui --kind threads` in a new terminal of the
  workspace in view, flagged `is_threads` (`toggleThreads` in `src/loop.zig`): it has no
  number on the status line, is never where a workspace opens, and its status line is
  ` threads `, the count and `^B t back`. It is open only while in view: its `q` ends it and
  the host goes back to the terminal it opened over (`back`); ctrl-b `t` again, or going
  anywhere else, hangs up on it (`closeThreads`). `ctl list` names it as `threads`. When
  `boxstep` is not on the host's PATH, or the view exits with an error, the status line
  says so until the next key (`say`). The count: while a window is attached the host runs
  `boxstep waiting` every two seconds (`startCount`, `onCount`, `tick`), its output in a pipe
  that is a third fixed slot in the poll list, and shows `<n> waiting` after the terminals
  when it is above 0. That is the stand-in for a `WaitingChanged` event; the host reads no
  store file. The count, the view and the terminal it opened over are written at the end of
  `host.resume`, so they survive an upgrade, and a host of 0.2.0 can still be taken over
  from. `boxstep-host version` is now 0.3.0.
  Round 2 (2026-12-12T17:22Z): a count that can't be read (`boxstep waiting` exits non-zero, can't be
  run, prints something else, or takes over 10 s) shows `? waiting`, never the same as
  nothing waiting, and its reason goes to stderr, which is `host.log`, once for each new
  reason (`count_failed`, `count_why`; `-2` in `host.resume`). ctrl-b `[` does nothing over
  the threads view, so its `q` always reaches the view.
  Round 3 (2026-12-12T17:47Z): a run that times out goes the same way as any other failure (`endCount`):
  `boxstep waiting did not finish, and was killed: <last line>`, once for each new reason.

- The status row of BOX-12 (2026-12-14T19:36Z), the first of the presentation tickets. The row is the
  workspace, its terminals by name with the one in view in brackets, a mark before an agent's
  name (`●` ready for you, `○` working, `?` for a guess) and no word, and at the right edge a
  count of what is ready, with `◆` for what is pinned (`src/row.zig`, `statusLine`). Gone:
  terminal numbers, `+N`, `(N blocked)`, `<n> waiting` and the key hint. Keys with alt held, or
  after alt+`/` (`src/keys.zig`, `held`): `n` steps the right edge through what is ready, right
  goes to it, `k` pins the agent in view, `q` and `e` step the terminals. ctrl-b still does
  all it did. The host asks `boxstep ready --json` where it asked `boxstep waiting`, as a job
  that is never waited for inside the loop (`start`, `hear`, `ended`, `tick`), and asks
  `boxstep pin|unpin|seen` for the operator's changes, one at a time; an upgrade waits for a
  change in flight. Per terminal it keeps `looked` (ready against idle) and `since`, and
  `host.resume` now ends in pairs of a name and a value (`term.<id>.since`, `term.<id>.looked`,
  `ready`, the store's last answer), so later versions add names. `boxstep-host version` is
  0.4.0. Not built: a thread on
  show opens the threads view as built, since there is no card yet (BOX-15).

- The lists of BOX-14 (2026-12-15T20:07Z). The host draws both lists itself; it no longer runs `boxstep ui`
  for them. `src/list.zig` is the one list: a name, a rule, sections of rows, a cursor kept by
  what its row is, find, a long list's `more below`, a narrow one's cut title. It does not
  know what it lists: `threadsModel` and `agentsModel` in `loop.zig` fill it from what
  `boxstep overview --json` last said and from the host's own terminals and workspaces, and
  sort each section with `Thing.before`, the status row's order. The threads list has
  `◆ pinned`, `ready for you`, `ruled, not done`, `held up` (a thread that waits on another,
  the operator's ruling; its row reads `asked`) and `closed today`. The agents list has
  `◆ pinned`, `ready for you`, `the rest` and `no agent`. A list is drawn over the terminal
  in view, which stays the one in view (`Host.listed`, `list_state`); `Host.over` says what
  is drawn over a terminal, and `bring` marks a terminal looked at only when nothing is. In a
  list the bare keys are boxstep's (`listKey`): the arrows, enter, escape, `k` to pin the row
  (alt+`k` does the same there; on a thread pinned only through its agent it ends the agent's
  pin, the operator's ruling) and `/` to find. A paste into a list is text for find, or
  nothing. Right on an agent goes to its terminal, on a workspace to its terminal, and on a
  thread opens its card: `boxstep ui --kind threads --thread <handle>#<n>` in a terminal
  (`openCard`, `Term.card`, `Host.card`), a stand-in until BOX-15 draws the card. Leaving the
  card comes back to the list with the cursor on its row, or on the next row that asks when
  that thread stopped asking meanwhile (`list.zig`, `came_from`). alt+right on a thread the
  status row shows opens the same card. `ctl list` says `list` and `card` where it said
  `threads` and `agents`. `host.resume` gains `card`, `card_from` and `on`, and `list` now
  names the list that is drawn; a host of 0.5.0 with a list open is taken over from by drawing
  that list and hanging up on the terminal it ran in (`leftover`). Where the cursor was is not
  carried across an upgrade. `boxstep-host version` is 0.6.0. Not built here: `holds N`
  (AC15, the operator will come back to it), the row `new agent →` (BOX-17), an agent's own
  view (BOX-13: right on an agent is its terminal, and nothing comes back from there to the
  list but opening it again).
  The status row's order and what it counts are as BOX-12 built them, from
  `boxstep overview --json`: every thread and agent, as facts, of which the row counts and
  steps the rows that are `ready`. The order is total (`Thing.before`): pinned, then the time,
  a thread before an agent of the same time, then whose and which. A thread's time is since it
  came into its state, so one asked again or no longer held up is stepped as new.
- The agent's view of BOX-13 (2026-12-21T15:19Z). Right on an agent in the agents list no longer goes
  to its terminal: it draws that agent's view, and right again there is the terminal. The view
  is the list (`src/list.zig`, which gained the right of its first line and a row for a
  terminal) with other rows: `List.agent`, `Host.viewed` (the agent, as its row in the agents
  list names it) and `viewModel` in `loop.zig`. Its first row is `go to agent →` with the
  terminal's title and the agent's word, the same word and time as its row in the list
  (`doingOf`); then its threads in `ready for you` (those that ask, oldest first, then an
  outcome pinned and not yet seen), `ruled, not done` and `held up`, with `#<n>` where the
  threads list has the agent too, none that closed, and a pin moving no row; then
  `terminals`, a row for each shell of its workspace (BOX-17 AC5 to AC7, built here by the
  operator's ruling). alt+`v` goes up from a terminal (`goUp`): from an agent's to its view,
  from a shell to the view he came to it through (`Term.via`) or else the workspace's first
  agent's, on the shell's row, and with no agent there to the workspace's row in the agents
  list (BOX-17 AC8 to AC10). Left from the view is the agents list on the agent's row, with
  what was typed to find kept (`leaveView`); a card opened from the view comes back to it
  (`card_from`). `k` on the first row pins the agent. There is no find. The status row says
  the agent's name. `ctl list` says `"list": "agent"` and `"agent"`; `host.resume` gains
  `viewed` and `viewed_term`. `boxstep-host version` is 0.7.0. Not built here: `holds N`.
  `core/ui.py`'s own agent view, with its tabs, is untouched: it is what `boxstep ui` shows.
- A new agent, of BOX-17 (2026-12-23T15:58Z), 0.12.0, AC42 to AC49. The agents list ends with `new agent →`, and it
  and alt+`a` open `List.roles` (`rolesModel`): the roles of `boxstep roles`, asked at each opening
  with the last answer shown meanwhile, and a shell. Right is `List.places` (`placesModel`): the
  workspaces, or a folder he walks to (`walk`, `leavePlace`). `Host.new` holds what he chose and
  where he is. The folders are read by a child of the host's own (`Job.Kind.folders`,
  `sys.printFolders`), not by the host: macOS can hold a program that opens Desktop, Documents
  or Downloads until the operator has answered it, and the host may not wait. On the way up no row
  is drawn until they are read, so the cursor is never on `start here` when he meant the folder.
  `startNew` starts it: a shell at once, an agent as `startAgent` does (`Starting.in` is the
  workspace he picked). Until the store names it, its terminal has its role's name (`Term.meant`
  of tag `role`, `term.<id>.role` in `host.resume`), and its program has `BOXSTEP_NEW_AGENT`, by which
  the store makes it a new agent even when one of its role is idle. A row that is a name alone no longer widens a
  list's columns.
- Starting an agent again, of BOX-17 (2026-12-23T15:35Z), 0.11.0, AC38 to AC41. The first row of the view of an
  agent with no session is `start agent →` (`viewModel`). Right on it runs `boxstep launch`
  (`startAgent`, `Job.Kind.launch`) and opens what that says, hidden (`openAgent`, `workspaceFor`);
  `tick` shows it after `start_wait`, 0.4 s, if he is still on that view (`Host.starting`, one at a
  time). `Term.meant` is the agent a terminal was started for, given to its program as
  `BOXSTEP_AGENT`: by it the terminal is the agent's before the store has named the session
  (`isAgents`, `agentOf`, `termOf`), and `host.resume` carries it as `term.<id>.meant`. A program that
  ends within 15 s with no session heard of is said on the status row, with the last line it
  printed (`sayNotStarted`, `lastShown`). An agent that reads `not here` can't be started: the store
  says it runs elsewhere.
- Closing and renaming, of BOX-17 (2026-12-22T23:38Z), 0.10.0. alt+`x` asks in the box of `box.zig` over the
  terminal in view (`Host.closing`, AC28 to AC33), and alt+`r` opens a line on the status row to
  rename a shell on (`Host.naming`, `row.zig`'s `typing`, AC34 to AC37). At most one of them is
  open, and it goes when another terminal comes into view. While the box asks, no key but its own
  does anything, boxstep's own included; a key of boxstep's leaves the rename line and acts.
  A terminal he closes is hung up on and left at once (`hangUp`, `Term.leaving`); its program is
  killed when it has not ended after 5 seconds (`Term.kill_at`, `tick`). Where he goes when a
  terminal closes is one rule, `nextTo`, whether he closed it or its program ended: the one before
  it on the row (it was the one after), else the one after, else where back goes, else the agents
  list. Back goes by each terminal's last visit (`Term.visited`), where the host kept one terminal
  before: after a close it still has somewhere to go. After a discuss, back is the card, once
  (`Host.discussed`, AC16). `host.resume` gains `term.<id>.visited` and no longer writes `before`,
  which is still read from an older host.
  Decided while building: closing the last terminal of all asks the same question and ends
  boxstep, as the ticket suggests; a name is at most 24 columns and 32 bytes.
- The footers of BOX-16 (2026-12-22T00:32Z), 0.9.0. The lists and the agent's view now name their keys on the
  row above the status row, as the card and the keys page did: `list.zig`'s `footer`, for the
  row under the cursor, drawn by `row.zig`'s `entries`. `Model.can_find` says a list has a find
  line, and `/` does nothing in one with no rows. Two lines take the footer's place until the
  next key (`footerLine` in `loop.zig`): the keys after the prefix (BOX-17 AC21), and that a pin
  has ended (`notice_ended`). Anything else said stays on the status row. In a terminal, while
  looking back, and in a window of four rows or fewer, there is no such row (`footerRow`), and
  both are on the status row as before. Decided while building: a
  list still narrowed when he is not typing says `← clear`, for that is what left does there;
  `↑↓ move` is named whenever there is a row, as the ticket draws it, one row included; page up,
  page down, enter and escape act and are not named. Not built, as the ticket leaves it open:
  a section's name can be the last line above `more below`.
- A restart (2026-12-23T16:43Z, BOX-22), 0.13.0. `restart` is the key, `renewal` says what it would do for an
  agent (the footer and the key both go by it), and `Asking` is the one box, for a close or a
  restart. `boxstep launch --again` is asked first; then the old program is hung up on and what
  is to run waits in `Term.again`. When the program ends the terminal is not closed: `tick` waits for
  `Again.group`, the processes that were in front in it, and `renew` puts the new program in the
  same `Term`. INVARIANTs there: the id is new, since the store ends a session by its terminal's
  id; and not before the old processes are gone, or the store finds the old session running and
  places the new one as another agent. For the same reason an upgrade waits (`renewing`): the
  new session's first hook asks this host for its terminals, and seen without that hold it was
  placed as `dev.2`. A sentence that an agent did not start now takes the footer's place where there
  is one (`notice_footed`). An agent he ran in a shell gets the terminal, and the shell is gone.
- What a program asks its terminal (2026-12-21T23:20Z), 0.8.1. The host answered nothing, so fish 4 waited ten
  seconds in every new terminal; the tests only ran `/bin/sh`. `screen.zig` (`answer`) now keeps
  the reply to `ESC [ c`, `ESC [ 5 n` and `ESC [ 6 n`, and `onTerminal` types it back.
  All that is typed to a program goes through `Term.give`, which never waits: what the program
  does not take is owed to it (`Term.owed`) and goes as it reads. Before, a key to a program that
  read nothing, once its queue of about a thousand bytes was full, stopped the whole host.
  The
  secondary attributes, the version and the kitty keyboard query are not answered; a program that
  asks those asks `ESC [ c` last, so as not to wait. And a host started inside another surface no
  longer hands its terminals that surface's variables (`leaveOuter`, `boxstep inherited --json`).
  The session id of a harness it was started from is kept: dropping it would let a host an agent
  started answer for the operator.
- The card of BOX-15 (2026-12-21T21:25Z). The host draws a thread's card itself; `Host.card` is a
  `Carded` and no longer a terminal. `src/card.zig` is the screen: its text wrapped, where he
  is in it, what is open at its end, its footer, and what each key does (`key` gives back an
  `Act`). It is made of `src/line.zig` (a line to type on), `src/box.zig` (a box with two
  buttons) and `src/wrap.zig`, and none of them know the host or the store. `row.zig` has
  `entries`, the one way a line of keys is drawn. In `loop.zig`,
  `cardModel` and `cardParts` fill the card from `boxstep card`; `answer` runs `boxstep line`,
  and `typeLine` is the only place that types for the operator. The runs of `boxstep` are one
  array with a slot for each kind (`Host.jobs`): the overview, a change, the card, a line.
  Decided while building: the line and its enter are one write (measured on one real Claude
  Code session with short lines; a long one was not tried); `sent` is a fact and never a lock
  (`Sent`, `settleSent`); a line made after he left the card still goes, unless he is in that
  very terminal; when a new version or a ruling closes the line he is typing on, letters do
  nothing until he presses an arrow, enter or escape. A host up to 0.7.0 with a card open is
  taken over from by hanging up on the terminal it ran in and drawing the list he came from.
  `ctl list` gives `card` as `<handle>#<n>`. `boxstep-host version` is 0.8.0. The host no
  longer runs `boxstep ui --thread`, and the core no longer has it.
- The look of BOX-19 (2026-12-23T18:21Z). `src/look.zig` holds the six meanings, the palette and the weights
  used with no color. Whatever draws gives a cell a meaning (`Attr.look`), and `draw` in
  `loop.zig` turns meanings into colors once, last, for the window that is attached
  (`look.paint`): so no screen knows a color, and a palette of the operator's own (BOX-20) is one
  other value of `look.Palette`. A client says what its terminal can show in a message of its own,
  `colors`, before its size; an upgrade carries it. A client of a host up to 0.13.0 never says, and
  gets what the host itself was started from. In the agents list and an agent's view a guessed
  word keeps its `?` (`Doing.said`). `boxstep-host version` is 0.14.0.
  Chosen here, not in the ticket: the numbered colors where a terminal can't show the exact ones;
  `NO_COLOR` for none; bold for here, as in the mock; a card's `recorded`, `sent` and `reason` look
  like what was just said, its `held by` like `holds up`, its `outcome` like text; a line in the
  status row's place (after the prefix, looking back, a rename) is all strip text, keys too.
  Not built: `*` and `o` where a terminal can't draw `●` and `○`; a window with a light background.
- The host's clock (2026-12-27T16:41Z): `now` in `loop.zig` stands still while a Mac sleeps, as it always has on
  Linux. Before, a run of `boxstep` that the machine slept through was killed on waking as one that
  had taken over 10 s, the row showed `?` until the next answer, and `host.log` got a line.
  `boxstep-host version` is 0.15.1.
- The style file of BOX-20 (2026-12-27T15:02Z). `~/.config/boxstep/style` (or under `$XDG_CONFIG_HOME`) is the
  operator's `look.Palette`: `src/style.zig` reads it, and the fields' names are the file's.
  `Host.readStyle` compares what the file holds with what it last held, when a window attaches
  (before its first frame) and every 500 ms while one is: a stand-in for a `StyleSaved` event. It
  reads the file and not its time, so a link, a rename over it and a change of who may read it need
  no case of their own. Nothing is carried by an upgrade: the next host reads the file.
  `boxstep-host version` is 0.15.0.
  Chosen here, where the ticket is open or silent: the ticket's own suggestions for where the file is
  and for a line on the screen until the next key; that line goes as well when the file is saved
  again, gives way to anything else said there, and is in `host.log` whatever happens to it; text after
  a color that is no comment makes the line one that can't be read (the mock let it be); the last of
  two lines with one name counts; skipped lines are named in a window with no color too.
- The keys of BOX-18 (2026-12-15T01:24Z). `src/keys.zig` is the whole map: `held` reads a key with alt
  held or after alt+`/`, `bare` a key inside a screen the host draws (enter is right, escape
  is left, for every such screen). ctrl-b is gone: `leader`, `command`, the detach key, `w`
  and `W`, `1` to `9`. In their place, with alt: `i` the threads list and `1` the agents list
  (one `Term.list`, one at a time, `toggleList`; both are still `boxstep ui` in a terminal,
  and the agents list is the way to another workspace), `b` back (`Host.on`, the terminal the
  operator is on, and `Host.before`, the one before it; `view` keeps both, so a list is never
  where back lands), `c` a shell, up to look back (`lookBack`, `scrollBy`: half a window a
  page, the oldest line stops it, the newest leaves), `?` the keys page (`src/page.zig`,
  drawn over the terminal in view; any key leaves). After the prefix the row is a line of the
  keys that move him, and while looking back it is BOX-17 AC51's line (`row.zig`, `line`).
  `a`, `x`, `r` and `v` are in the map and do nothing: their screens are BOX-17's and
  BOX-13's. `ctl list` has `agents` beside `threads`. `host.resume` gains two names, `list`
  (which list is open) and `before`; the old `threads` and `back` fields carry the list's
  terminal and the one it opened over, so a host of 0.4.0 can be taken over from.
  `boxstep-host version` is 0.5.0.

How it works, the order to read it in, and how to add to it: [`README.md`](README.md).

`install.sh` (2026-12-22T23:05Z) runs `zig build`, links `~/.local/bin/boxstep-host` to
`host/zig-out/bin/boxstep-host`, and calls `ctl upgrade`. It upgrades only when that link is this
checkout's, so a run from another checkout never replaces the host in use. A build that fails, or
an upgrade the host refuses, is an error, and the running host carries on as it was. herdr is
still the surface for everything outside the host.

## Next

- Stage 6, the cut-over: the herdr adapter and its plugins go; the index drops herdr's linked
  terminals and becomes version 2. `core/inbox.py` and `core/ingest.py` still call herdr
  themselves (root `HANDOFF.md`), which has to end first. It should wait until the operator has used the
  host for real work.

## What it keeps in the store

In `$XDG_STATE_HOME/boxstep` (see `core/CARD.md`): `host.sock`, its socket, there while a host
runs; `host.log`, what a host started by `attach` writes to stderr; `terminal_seq`, the last
terminal id given; `host.resume`, for the moment of an upgrade, readable by its owner only
since it holds what the screens show. `BOXSTEP_HOST_SOCKET` names another socket. A program in a terminal has
`BOXSTEP_TERMINAL`, its terminal's id, and its workspace's name and folder. Screens,
scrollback and the workspaces themselves are in memory only: what outlasts a host is the
`workspaces` record the Python core keeps in `index.json` for workspaces an agent started in.

## Decided here, open to change

The operator has not ruled on these; they were picked to have something to try, and the
presentation phase is where they get looked at properly.

- Ruled since by the designer's tickets (BOX-12, BOX-18) and no longer open: what the status
  row says, the words for an agent, the keys. The items below that they replace stay
  only until the ticket that removes them.
- Picked while building BOX-18, where the tickets leave it open: `a` is taken and does nothing
  until built, not left to the program; a key of boxstep's pressed while looking back or
  on the keys page leaves that and acts (the prefix and alt+up do not leave looking back);
  alt+`?` opens the keys page as the prefix's `?` does; a page of looking back is half a
  window; the row no longer says how many lines back.
- What the status line says and how it looks (`statusLine`).
- A terminal's number is its place in the order opened, so it changes when one before it
  closes. Its id (`BOXSTEP_TERMINAL`) never changes.
- A new terminal starts in its workspace's folder, not the folder the one in view has moved to.
- The first workspace is named for the folder's last part (`home` when that is no name), and
  a name is letters, digits, `-`, `_` and `.`.
- The two guesses, and that they change the status and do not only mark it stale. Answering
  a permission question with "no" by a digit or enter is guessed as `working`, which is wrong
  until the idle notification about a minute later; approving a long tool call is guessed
  right, where the hooks alone would say `blocked` until the tool ends.
- The words on the status line for an agent (`working`, `blocked`, `idle`, with `?`), and
  `(N blocked)` for workspaces out of view.
- Where things open (stage 5, above): a new terminal in the caller's workspace, and an agent
  of a name already in use joining that workspace. A name the host can't take has its other
  characters made `-`.
- That the status row shows only the workspace in view.
- That leaving a list closes it, so it starts afresh each time rather than staying
  open out of view.
- Two seconds between counts, and only while a window is attached.
- A workspace is not kept when its last terminal closes, and nothing reopens one from the
  store's record yet.
- An instance is in the workspace its session last started in. A session started outside any
  workspace leaves its instance's workspace as it was.

## Known limits

- A key with alt held is the host's only when escape and the key arrive in one read. Typed
  fast enough to arrive together, escape and then a letter of the map (`keys.zig`, `letter`)
  or `/` is taken as that key; split across two reads, alt and a key goes to the program as
  escape and the key. No timer is used, so a bare escape is never late.
- No key moves between workspaces: the agents list does (alt+`1`, enter on an agent and
  again on its first row, or enter on a workspace with no agent in it under `no agent`).
- No key leaves the host: closing the window does.
- alt+`b`, `c`, `i`, `1`, `a`, `x`, `r`, `v`, `?` and alt+up no longer reach the program in a
  terminal (a shell's alt+`b`, word back, among them). Which of them Claude Code uses was not
  checked.
- An agent's terminal is named for its agent only once the store knows its session; until the
  next answer from the store it shows its program's name, and the row can change width then.
- A just-stopped agent is not counted as `ready` until the store has answered once more, so
  the count does not go up and back when it turns out to have asked.
- While a thing is on show the row's list is frozen: what became ready meanwhile shows when
  the row folds. A list that is drawn then is not asked for again either, until the row folds.
- A list's times are whole minutes, hours and days, and `<1m` under a minute; they change when
  the store is next heard from, every two seconds.
- An agent whose session is in no terminal of this host reads `not here`. Its view has its
  threads and no way in: there is no terminal to show, and it is not started twice.
- Between a close and its harness's word to the store that the session ended, that agent reads
  `not here`, and then `no session`. A harness killed after the 5 seconds says nothing, so its
  agent reads `not here`, and can't be started again, until the store finds out by itself.
- The drawing in BOX-17 has the agent's last task on `start agent →`. It is not there: the store
  keeps no task.
- An upgrade while he chooses where a new agent starts draws the list of roles again.
- A folder whose name starts with `.`, and one that does not exist yet, can't be chosen, as the
  ticket has it. Nothing above the home folder can be walked to.
- An open close box, a rename line, the way back to a card after a discuss, and the 5 seconds a
  closing program has are not carried across an upgrade: a program still closing then is back on
  the row until it ends.
- Which view a shell was reached through (`Term.via`) is not carried across an upgrade: up
  from it then goes to its workspace's first agent.
- alt+`1` from an agent's view opens the agents list afresh, on its first row; left is the way
  to the agent's own row.
- A list keeps its cursor and what was typed to find only while the operator is in a card he
  opened from it. Opened again by its key, or after an upgrade, it starts on its first row.
- With bracketed paste off in the emulator a paste into a list arrives as typing: the host
  asks for it to be on while a list is drawn, and can do no more. A paste is otherwise never
  keys, whatever is drawn and whether the prefix was pressed, but its start mark has to arrive
  in one read: one split across two is read as keys (its end mark may be split).
- An agent that has just stopped reads `ready` in the agents list at once, and is counted on
  the row only when the store has answered once more, since it may turn out to have asked.
- alt+`k`, and `k` in a list, do nothing while an earlier change is being made and until the
  store has answered after it (`Host.unheard`): about a quarter of a second.
- `nothing sent: <why>` can be longer than a narrow window and ends in `…` there.
- An answer sent while the agent's prompt box holds a draft is added to that draft, so its hook
  records nothing. The card then offers the answer again after 5 seconds of a quiet agent.
- What a program has not yet taken of what was typed to it is lost at an upgrade, and past 16 MB.
- What was typed on a card and not sent, and what was sent and not yet recorded, are not
  carried across an upgrade.
- A host started from inside an agent's session passes that session on to `boxstep line`, which
  then refuses, as it does `boxstep pin`. Start the host from a shell of your own.
- The row follows the store by asking every two seconds, a Python process each time, as the
  count did; `boxstep overview --json` replays every instance's log.

- The `workspaces` record in `index.json` is never trimmed, and no command lists or reopens
  them: `boxstep agents --json` shows a workspace only through its rows.
- The index still has herdr's linked terminals, and its version is still 1. Both change at
  the cut-over.
- `boxstep ui` in a plain terminal shows the host's world while one runs, else herdr's
  (2026-12-22T23:14Z). It never shows both, and going to an agent there changes what the host's window
  shows: with no window attached there is nothing to see until `boxstep-host attach`.
- `close` is a hang-up. A program that ignores one keeps its terminal; the adapter waits two
  seconds and then says the terminal is still running. Nothing kills it harder.
- `start_agent` takes "still running after 0.4 seconds" for "started". A program that fails
  later than that is shown, with its own words on its screen.
- `deliver` types the line, waits 50 ms and sends enter as a second call, so that an agent's
  interface does not take line and enter together for a paste. Not tried on a real agent.
  It refuses when the agent's status is `blocked` by a hook, not when that is a guess.
- `read` gives at most about 24 KB, dropping the oldest lines first.
- A guess needs the key to arrive alone: an esc sent in the same read as other keys is not
  seen as one. A key typed into the agent's own prompt box while it is blocked on nothing
  the host knows of changes nothing, since only `working` and `blocked` are guessed from.
- A session the index already knew before it was in a host terminal is not told to the host
  until its next start, so its status calls are refused until then.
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
- A paste is the program's whole, whatever it holds, when the program in view asked for
  bracketed paste (`pasted` in `src/loop.zig`). Where it did not, or the paste's opening mark
  arrives split across two reads, escape and a letter of the map inside it is still that key.
- The host waits for a slow client: while a client is not reading, programs' output piles up
  in their PTYs.
- The client learns of a size change by looking a few times a second, not by a signal.
- An upgrade does not carry: a program's half-printed escape sequence (the new parser starts
  clean), the view into the scrollback, the prefix waiting for its key, the keys page, what the
  alternate grid held when a program last left it, the saved cursor of the grid not in use,
  and calls in flight other than the upgrade itself (they are hung up on).
- If the new program passes the trial and then fails as it takes over, the terminals are
  lost: the process is already the new program, and when it exits the PTYs close. The trial
  reads the very file with the very code, so what is left is running out of memory, or a
  descriptor that is not what the file says.
- This is the first version that can hand over, so an upgrade between two different
  versions has never happened. The rule that keeps it possible is in `src/handover.zig`.
- A crash or a reboot still loses every terminal.
- A crashed host leaves `host.sock` behind; the next host sees that nobody answers and replaces it.
- The count runs a Python process every two seconds while a window is attached (about 40 ms
  each on an empty store; not measured on a large one). It is a stand-in until the store
  says when a thread changes.
- The count and the lists need `boxstep` on the PATH the host started with. A host started
  from a shell without it shows `?`, and alt+`i` and alt+`1` say so.

## Tested

- 2026-12-12, Linux x86_64 (glibc), Zig 0.17.1: `zig build test` (72 tests: the message
  framing, the parser, the screen model, the renderer, the JSON strings, a screen carried
  into a fresh one, the hand-over file's fields) and
  `python3 -m unittest host/test_host.py` (52 tests). The renderer's tests feed what it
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
  with a program, a session noted and listed, calls refused, no host, a call starting one)
  and an agent's status (kept, listed and shown; refused for another session; both guesses
  and what does not make one; a new session starting clean; the count of blocked agents out
  of view), the calls of stage 5 (hidden, close, send, read) and the adapter itself against
  the real host (open, open beside, go to, read, close, a terminal that will not close,
  deliver and its refusal, start an agent, join a workspace, a name taken elsewhere, a
  program that can't be run).
  2026-12-12T17:05Z, macOS arm64, Zig 0.17.1: `zig build test`, and `python3 -m unittest host/test_host.py`
  (63 tests, three runs in a row), adding the threads view (from two workspaces, back with
  `q` and with ctrl-b `t`, one at most, closed by going elsewhere, its own keys, no `boxstep`,
  a `boxstep` that fails, across an upgrade) and the count (in two workspaces at 80 columns,
  following the store with no key pressed, nothing shown for an empty store or one that is
  all ruled or blocked). The tests put this checkout's `core/boxstep.py` first on the PATH.
  `adapters/boxstep/test_adapter.py` (14 tests) runs the adapter against a stand-in host, and
  `core/test_index.py` covers the record in the index and a hook run with the host's
  environment against a stand-in host.
- 2026-12-15T01:24Z, macOS arm64, Zig 0.17.1: `zig build test` (91 tests) and
  `python3 -m unittest host/test_host.py` (92 tests), adding the keys of BOX-18: ctrl-b and
  every bare key reaching the program, back (flipping, from a list, after a close), the
  agents list and going to another workspace by it, one list at most, the line after the
  prefix on a first run and with something ready, the keys page at 60 by 12 and each way out
  of it, the four keys not built, a paste whole and in pieces, looking back by its new keys,
  and the agents list and back across an upgrade. The tests that left by ctrl-b `d` now close
  the window, or let a second window take over.
- 2026-12-21T15:32Z, macOS arm64, Zig 0.17.1: `zig build test` (119 tests) and the whole test line of
  `CLAUDE.md` (613 tests, of which `host/test_host.py` adds nine), for the agent's view of
  BOX-13: the view as drawn from the agents list, right again to the terminal and alt+`v`
  back up, no tabs and no find, left to the agent's row with what was typed to find kept, a
  thread's card and the way back from it (and after a ruling, twice), `k` on the first row
  and on a thread's, an agent with no terminal here and then no session, an outcome opened
  from the view, the shells of the workspace and up from one (through the view gone in by),
  up from a shell in a workspace with no agent, an upgrade with the view drawn, and a window
  of 40 by 10.
- 2026-12-23T15:35Z, macOS arm64, Zig 0.17.1: `zig build test` (144 tests) and the whole test line of `CLAUDE.md`
  (684 tests, of which `host/test_host.py` adds eight), for `start agent →`, with a stand-in for
  `claude` that calls the real hook: right, right from the agents list, twice over; its workspace
  there, gone, never known and of a name in use; the second of two agents of one role; a
  program that gives up, one that is not there and a refusal; two presses, and leaving before
  it is up; an upgrade while it starts. Not run: a real Claude Code session started this way.
- 2026-12-23T15:58Z, macOS arm64, Zig 0.17.1: `zig build test` (144 tests) and the whole test line of `CLAUDE.md`
  (702 tests, of which `host/test_host.py` adds eleven), for the new agent lists, with a stand-in for
  `claude`: the row and find, a role in a workspace, folders walked in and out of with a link, a
  file, a hidden one, a space in a name and forty in a small window, one that can't be read, a
  folder that is a workspace's, a shell, a new one beside an idle one of its role, one that does not start, no roles known, the key again
  and left, and an upgrade. Not run: a real Claude Code session, and macOS asking for a folder.
- 2026-12-23T16:43Z, macOS arm64, Zig 0.17.1: `zig build test` (145 tests) and the whole test line of `CLAUDE.md`
  (713 tests, of which `host/test_host.py` adds ten), for a restart, with a stand-in for `claude`:
  from the row, from the terminal and from the view; `back` and escape; the box at 60 by 12 while
  it works, is paused and is guessed; a start from the row; every place the key does nothing; a
  refusal, in the footer and on the status row; a new program that fails; an agent run in a shell
  that outlives it; one that will not hang up, with an upgrade asked for meanwhile; a close on
  the way. Not run: a real Claude Code session.
- 2026-12-23T18:21Z, macOS arm64, Zig 0.17.1: `zig build test` (156 tests) and the whole test line of `CLAUDE.md`
  (719 tests, of which `host/test_host.py` adds six), for the look: the exact and the numbered
  colors, none (`TERM=xterm`, `NO_COLOR`) with the same rows of text, a program's colors kept, an
  upgrade, a client that does not say, a guess in the lists; and in `src/look.zig` the contrast of
  every pair. Once, not in the suite: a host of 0.13.0 upgraded with its window open, and each
  screen drawn as a picture from what a window was sent and looked at. Not run: a real terminal emulator.
  `Window.screen` in the tests now leaves out a frame that has only half arrived.
- 2026-12-23T17:00Z, once, not in the suite, macOS arm64, Claude Code 2.1.357: a real session started
  from the new agent list, with its hooks. Prompts, a permission question approved and declined, esc
  in a turn, a question answered from its card, `/clear`, a resize, a paste, an upgrade, a close
  and a start again all read right. Seen and not fixed: `paused` comes 6 s after the question is on
  screen; at the question whether to trust a folder the row has no mark; alt+up does nothing in a
  program on the alternate screen, and does not say so; an agent's task in the list is its
  session's name.
- 2026-12-12, once, not in the suite: vim (syntax colours, splits, wide characters), nano,
  less and tmux with three panes run inside the host under `script`, and what the window was
  sent compared with what the program wrote, both read by a reference emulator (`pyte`):
  every row's text matched, live and again in a second window after a detach, and the
  cursor matched after the reattach. Colours were not compared.
- 2026-12-12, once, not in the suite: a real host, a workspace made by `ctl workspace` with a
  script as its program, and that script running the real `boxstep hook claude-code` with a
  SessionStart on stdin, then `boxstep agents --json`. The session was placed in terminal 1,
  the workspace recorded, `ctl list` showed the session, and the row came back live with its
  workspace and `surface` `boxstep`. Again with the status: SessionStart, UserPromptSubmit, a
  permission notification and Stop through the real hook command showed idle, working,
  blocked and idle in `ctl list`, and `agents --json` gave `observed` `idle`.
- 2026-12-12, once, not in the suite: `boxstep ui --kind agents` run in a host terminal beside
  a terminal whose session a real `boxstep hook` had started. The view listed the agent as
  live and idle in its workspace, and enter brought the agent's terminal into view.
- Upgrades, in the suite: one with a window attached, an agent's status set, a second
  workspace opened out of view and a program on the alternate screen (the list before and
  after equal, the same shell with its variable, the scrollback, the window still typing);
  one with no window, twice over; and one to a program that can't take over, refused with
  nothing changed.
- 2026-12-12, once, not in the suite: an upgrade with vim, less, top and coloured `git log`
  and `ls` output on screen. The window's rows before and after were equal in each, and so
  was the text of the scrollback and screen.
- Stage 2's check of the screen model alone against `pyte` on nine captures still stands;
  the model has not changed.
- Compiles for aarch64-macos, x86_64-macos, x86_64-linux-musl and aarch64-linux-gnu.
- Not tested: a restart (BOX-22) of a real agent session; any of it by hand in a
  real terminal emulator, which is where a wrong width, a flicker or a slow redraw would show.
