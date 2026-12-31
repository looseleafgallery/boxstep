# boxstep handoff

Updated 2026-12-31T15:15Z.

- **BOX-40**. Run automatic code review from a feature branch. See README and core/CARD.md.

- **BOX-25**. Agents that have not reported a session after five seconds appear as waiting. See host/HANDOFF.md.

- **BOX-43**. The terminal host reloads keybindings.yaml with its style settings. See host/src/keybindings.example.yaml for defaults and host/README.md for collision and reload behavior.

- **BOX-39**. Operator requests use a temporary terminal and a separate workspace grant. See README and core/CARD.md for delivery and approval semantics.

- **Operator guide**. README covers setup, identity verification, roster and workspace access.

- **BOX-38**. Local roster management and Alt+A launches. See README and core/CARD.md.

- **BOX-37**. Local Codex roles are opt-in. See adapters/codex/README.md for setup and its handoff for smoke test coverage.

- **BOX-36**. Follow a consultation from either participant. See docs/consultations.md for the disposable experiment and remaining live harness work.

- **BOX-32**. Run `go run ./cmd/boxstep-desktop` for the demo or add `--live` for a local read-only browser window. See README.

- **BOX-29 / BOX-34**. The opt-in workspace mailbox uses explicit CLI polling. See README and the core handoff. No automatic wake-up or TUI change.

- **BOX-33**. See core/CARD.md for the read-only portable role preview. Native launches are unchanged.

- **BOX-35**: the host checks the selected offer at launch and the saved binding before
  restart. See `boxstep binding HANDLE --json`, `core/CARD.md` and the host handoff.

## State

- **BOX-30**: shared role names now appear as `source:role`. Restart checks the
  previous harness before replacing a writer. See `core/HANDOFF.md`.

- **BOX-31, Git attribution**: optional local profiles on launch, per-instance bindings and
  an identity picker in host 0.16.0. No account or signing changes. See the README,
  `core/CARD.md` and the handoffs in core, host and internal/identity.

- **BOX-28, reading from Go**: `internal/reader` consumes overview and card v1 through the CLI.
  `cmd/boxstep-read` is a diagnostic for the next client. See `internal/reader/HANDOFF.md`.
- **Presentation has begun** (2026-12-14T19:36Z): the TUI is designed as nine tickets, BOX-12 to BOX-20,
  and the operator ruled that the host draws every screen; `core/ui.py` stays as it is until
  the host's screens replace it. BOX-12, the status row, is built: where you are on the
  left, a count of what is ready for you on the right, pins (`boxstep pin`, alt+`k`), and
  the first alt keys. Detail: `host/HANDOFF.md`, `core/HANDOFF.md`.
- **BOX-14, the lists** (2026-12-15T20:07Z): the host draws the threads list and the agents list itself, as
  one list component (`host/src/list.zig`), from `boxstep overview --json`, which gives every
  thread and agent the operator is shown as facts (`boxstep ready --json` is built from it).
  Sections, oldest first, what is pinned on top, a cursor that stays on a thing, `k` to pin,
  `/` to find. Right on a thread opens its card. Not built: `holds N`, which the
  operator will come back to. Detail: `host/HANDOFF.md`, `core/HANDOFF.md`.
- **BOX-13, the agent's view** (2026-12-21T15:19Z): right on an agent in the agents list draws that
  agent's view, the same list component with other rows: `go to agent →`, its open threads,
  and the shells of its workspace under `terminals`. alt+`v` goes up to it from a terminal.
  `core/ui.py`'s tabbed agent view is untouched. Detail: `host/HANDOFF.md`.
- **BOX-15, the card** (2026-12-21T21:25Z): the host draws a thread's card itself, and he answers,
  discusses or drops on one line at its end. `boxstep card` gives the thread whole, as facts,
  and `boxstep line` the one line that answers it and the session to type it into; the host
  types it there, and only that session's hook records it. The view it
  replaces, `boxstep ui --thread`, is gone. Detail: `host/HANDOFF.md`,
  `core/HANDOFF.md`.
- **BOX-16, the footers** (2026-12-22T00:32Z): every screen the host draws names the keys that work there, on the
  row above the status row, for the row the cursor is on; the line after the prefix and the one
  that says a pin has ended take its place until the next key. Detail: `host/HANDOFF.md`.
- **BOX-3, installing the host** (2026-12-22T23:05Z): `install.sh` builds `boxstep-host`, links it in
  `~/.local/bin`, and has a host that is running become the new one, so `git pull && ./install.sh`
  is the whole update. Without Zig it says so and skips it. And `boxstep ui`
  in a plain terminal shows the host's agents while a host runs; inside herdr nothing changes. Detail: `host/HANDOFF.md`.
- **BOX-17, closing and renaming** (2026-12-22T23:38Z): alt+`x` closes the terminal in view after a box asks,
  alt+`r` renames a shell on the status row, and back is the card again, once, after a discuss.
  `start agent →` (2026-12-23T15:35Z), the first row of the view of an agent with no session, starts it
  again in its workspace. alt+`a`, and the last row of the agents list, choose a new agent or a
  shell and where it starts (2026-12-23T15:58Z). Detail: `host/HANDOFF.md`.
- **BOX-19, the look** (2026-12-23T18:21Z): what the host draws is in one palette, a color for each of six
  meanings, and reads the same in a window with no color. Detail: `host/HANDOFF.md`.
- **BOX-20, the style file** (2026-12-27T15:02Z): the operator's own colors, in `~/.config/boxstep/style`. An open
  window follows a save. Detail: `host/HANDOFF.md`.
- **BOX-18, the keys** (2026-12-15T01:24Z): one map, in `host/src/keys.zig`. Every key of boxstep's is
  pressed with alt held or after alt+`/`; ctrl-b is the program's again, and with it went the
  detach key, the workspace keys and the terminal numbers. All of them act. Detail: `host/HANDOFF.md`.
- **The move off herdr has begun** (2026-12-12T00:38Z). The operator decided boxstep will host
  its own terminals: a long-running host process that owns the pseudo-terminals and draws them,
  a thin client, and the store as it is, with workspaces (a folder, its agents and the operator's
  own terminals) in place of herdr's workspaces and of links. It is built in stages, each its own
  pull request, and herdr stays usable until the stage that removes its adapter. Stage 0 is
  here: `adapters/claude-code/measure-hooks.py` logs what Claude Code's hooks report, to learn
  whether they can be the only source of an agent's activity; how to run it, and what to
  cover: `adapters/claude-code/HANDOFF.md`. The operator ran it on real sessions
  (2026-12-12): hooks are right except after the operator interrupts. A declined permission
  question and esc fire no hook, so the status is stale until the next prompt or, about a
  minute on, the idle notification. The host is to cover that from the keys it carries, in
  stage 4. The design is `docs/terminal-host.md`.
- **Stage 1, the terminal host** (2026-12-12T04:49Z): `host/`, in Zig, builds `boxstep-host`.
  `boxstep-host attach` gives one shell that keeps running when the window closes and is found
  again by the next attach. Nothing else uses it yet; herdr is still the surface. Detail: `host/HANDOFF.md`.
- **Stage 2, the screen in memory** (2026-12-12T05:11Z): the host parses what the shell prints
  into a screen model and paints it into a window that attaches, scrollback included, so
  nothing printed while detached is lost. Detail: `host/HANDOFF.md`.
- **Stage 3, several terminals** (2026-12-12T05:33Z): the host holds any number of terminals
  and draws the client's whole screen itself, the one in view and a status line, sending only
  what changed. ctrl-b is the leader key (new, next, previous, by number, look back, detach).
  The key, the commands and the status line were picked to have something to try and are the
  operator's to change. Detail: `host/HANDOFF.md`.
- **Stage 4, workspaces** (2026-12-12T14:19Z): the host groups its terminals into workspaces (a name and a
  folder), and `boxstep-host ctl` lets anything ask a running host what it holds or tell it
  to open something. `adapters/boxstep/adapter.py` is the host as a surface. Inside herdr
  nothing changes; a plain terminal has the host's world while one runs (2026-12-22T23:15Z,
  BOX-3), else herdr's. A session started in a host terminal is placed there and its
  workspace is recorded: a
  `workspaces` record in `index.json`, `workspace` on the session and its instance, and on
  every row of `agents --json`. The index version is still 1 and herdr's linked terminals are
  still there; both change at the cut-over. Detail: `host/HANDOFF.md`.
- **An agent's activity from hooks** (2026-12-12T14:33Z): each hook of a session in a host terminal tells the
  host whether the session is working, blocked or idle, and the host names it on the status
  line and in `agents --json` (`observed`). No hook fires at an interruption, so the host
  guesses from esc and from a key to a blocked agent, and marks the guess with `?`. The hook
  now has to be registered for PreToolUse, PermissionRequest (BOX-24, 2026-12-27T16:41Z: without it a
  question shows six seconds late), PostToolUse, Notification and Stop too:
  `adapters/claude-code/HANDOFF.md`. Detail: `host/HANDOFF.md`.
- **Stage 5, parity** (2026-12-12T14:59Z): the host adapter does everything the herdr adapter does for the
  core (go to, close, read, deliver, open a terminal, open one beside an agent, start an
  agent), through new `ctl` calls (`close`, `read`, `send`, `hidden`). The core asks the
  surface the caller is in (`surface_that` in `core/boxstep.py`), so `boxstep ui` inside the
  host uses the host and inside herdr uses herdr. Next is the cut-over, stage 6, which
  removes herdr; it should follow real use of the host, which nothing here has had.
  Detail: `host/HANDOFF.md`.
- **The threads view and the waiting count in the host** (2026-12-12T17:05Z), ahead of the cut-over:
  ctrl-b `t` shows `boxstep ui --kind threads` over the whole window and `q` or ctrl-b `t`
  goes back; the status line says `<n> waiting` from the new `boxstep waiting`, which the host
  runs every two seconds while a window is attached; `? waiting` when it can't be read, with
  the reason in `host.log`. Detail: `host/HANDOFF.md`.
- **Stage 7, upgrade in place** (2026-12-12T16:15Z), built ahead of stage 6: `boxstep-host ctl upgrade` makes
  the running host become the new program without closing a terminal. Screens cross as the
  bytes that redraw them; everything else as a small file. Detail: `host/HANDOFF.md`.
- **A session moved to the background joins its instance** (2026-12-11T21:22Z): one whose own
  record names nothing is placed by the earlier session's `continued-in`, instead of staying a
  pending row for good. Detail: `core/HANDOFF.md`.
- **The agents list opens plain again** (2026-12-08T00:24Z): the plugin's `agents` pane no longer
  passes `--filter`, and `--here` from a pane with no agent opens the plain list. The operator
  found he rarely searches for an agent. `boxstep ui --filter` is still there.
- **The agent's view is tabs** (2026-12-08T00:10Z): the agent on one line, then `threads`,
  `terminals`, `screen` and, for an agent in several panes, `panes`, one shown at a time; tab and
  shift-tab move between them, and each list part has its list's own keys. See `core/HANDOFF.md`.
- **A view of the agent you are with** (2026-12-07T19:49Z): `boxstep ui --kind agents --here`, and
  the plugin pane `agent`, open the view of the agent whose pane, or linked terminal, you are
  in. Detail: `core/HANDOFF.md`.
- **The agents list can open on its filter** (2026-12-07T19:34Z): type to narrow the
  list and press enter to go; esc gives the other keys. `boxstep ui --filter`; no key runs it now. Detail:
  `core/HANDOFF.md`.
- **An agent's own view** (2026-12-07T19:08Z): in `:agents`, `l` or right-arrow opens one agent's
  panes, the terminals linked to it and its threads; `n` there opens a terminal beside it, already
  linked. `:terminals` shows which agent each terminal is linked to; `L` links, `u` unlinks. A
  link is the operator's, kept in `index.json`, and ends with its terminal (I7, added the same
  day). Detail: `core/HANDOFF.md`.
- **A role can be renamed** (2026-12-07T14:45Z): `boxstep role <old> <new>`, from a terminal. An
  agent role was renamed where it is defined, and its instance, with open threads, stayed under
  the old role, so a session started in the new role got a new, empty instance. Detail:
  `core/HANDOFF.md`.

- The inbox was moved here, with no change in behaviour, from two other repos of the operator's:
  the app, its tests and the answers guard from one, the picker and the jump script from the other.
  The import commit names the source commits and paths; every file in it is byte-identical.
- Not installed from here yet. The live links and plugins still point at the old copies, which
  still exist. The move has three steps, each its own pull request:
  1. This repo, with the moved code, its tests, `install.sh` and `check.sh`.
  2. The old homes stop making these links and run `install.sh --replace-from <their checkout>`.
  3. The old homes delete their copies.
- **The index of instances and sessions is built** (2026-12-05), step 1 of four toward threads
  and views: `boxstep whoami`, `boxstep agents --json`, `boxstep hook claude-code`, `boxstep item-hash`. What it is and
  where it departs from its brief: `docs/design-record.md`.
- **Threads are built** (2026-12-05), step 2: each instance's items are threads in its own log,
  with `boxstep propose`, `context`, `outcome`, `drop`, `blocked`, `list`, `show`, `threads`.
  `herdr-inbox-ingest --agent` now reads and writes the caller's instance. The first command after
  this is pulled imports every existing list; `agent-<handle>/cards.json` becomes a derived view.
  Rulings are observed from the operator's prompt (2026-12-05T06:24Z): `go 3`, `no 3`, `3: text` and
  `drop #3` typed to a session are recorded on its instance's threads (`core/answers.py`).
  - Not live until `install.sh` is re-run (it links `~/.local/bin/boxstep`) and the hook is
    registered in Claude Code's settings (`adapters/claude-code/HANDOFF.md`).
  - 2026-12-05, the fork link: a forked or cleared session keeps its instance, a session run from
    inside another is never placed, and nothing is decided by pane. A copy of a session
    (`--fork-session`) is a new instance. Not seen live: a session moved to the background.
  - The view, step 3 (2026-12-05T07:44Z): `boxstep ui` shows `:agents` (enter goes to a pane, `l` shows its
    recent screen) and `:threads` (what waits on the operator, ranked; a thread opens with its
    context; `y` copies the answer to type; `p` asks its agent for a printout, `c` to explain
    again, `d` drops it, each sent to the agent's session). herdr plugin `boxstep.ui` opens either.
    Not live until `install.sh` is re-run, and it has no key yet.
  - Terminals in the view (2026-12-05T20:37Z): `:terminals` lists the surface's panes with no agent, and `n`
    there opens a new terminal in a place of its own. Detail: `core/HANDOFF.md`.
  - 2026-12-05T23:18Z: the inbox and picker plugins are `boxstep.inbox` and `boxstep.pick`, so every plugin
    here is named for the repo.
  - 2026-12-05T22:53Z: the view's herdr plugin is `boxstep.ui`, not `signal426.ui`. herdr reads the
    id from the manifest, so a pull renames it with no install step; a key bound to the old id
    opens nothing until it names the new one.
  - 2026-12-05T22:54Z: `docs/agent-model.md` is rewritten for a reader new to boxstep; what it held
    before (decisions, measurements, design changes) is `docs/design-record.md`, word for word.
  - Starting an agent from the view (2026-12-05T22:46Z): `n` in `:agents` lists the harness's roles, then
    asks for a folder on a line that begins as home, and starts a session there in a place of
    its own. Detail: `core/HANDOFF.md`.
    - 2026-12-07T18:46Z: the new place is shown only once the agent has started, so a failed
      start leaves the view up with the reason instead of off screen and blocking the keys.
  - 2026-12-05T19:04Z: `d` in `:agents` closes a row's pane after a `y`; `f` in `:threads` lists
    one agent's threads.
  - 2026-12-05T19:15Z: `d` in `:agents` also takes an instance with no session off the list, until a
    session runs in it again.
  - 2026-12-05T20:20Z: `g` on a go item in the `:threads` list sends go at once.
    `a` answers a thread from the view with a line bound to the version shown (`go 3@2`).
    Next: retire the old pane and picker for agents' items once the operator has used the view.
- Area handoffs: `core/HANDOFF.md`, `adapters/herdr/pick/HANDOFF.md`,
  `adapters/claude-code/HANDOFF.md`, `host/HANDOFF.md`.

## Known gaps against the rules in CLAUDE.md

Carried over as they were, on purpose: this move changes no behaviour. Each is a later step.

- A tool outside this repo reads `item_hashes` out of `cards.json` itself (found 2026-12-05: the
  ledger check of the repo the app was moved from). It becomes a call to the
  command line once that can return an item's hash.
- `core/` reaches herdr and Claude Code directly: `ingest.py` sends a herdr notification and reads
  `CLAUDE_CODE_SESSION_ID`; `inbox.py` runs `herdr pane list`, `agent focus` and `agent prompt`,
  and reads Claude Code transcripts for session names.
- Names that belong to users of the inbox are still here. Removing them changes behaviour or the
  contract, so each needs its own decision:
  - `coordinator`: the default writer in `ingest.py`, a card field in `core/CARD.md` that the pane
    shows, the pane's header and empty-store wording in `inbox.py`, the inbox plugin's description,
    and the tests that assert that wording.
  - Session names used as examples in `core/test_inbox.py` and in a comment in
    `adapters/herdr/agent-focus.sh`.
- Command, store and variable names still say `herdr-inbox`.
- The docstrings at the top of the two imported test files give their old paths. The tests were
  left byte-identical.

## Tested

- `python3 -m unittest core/test_inbox.py core/test_index.py adapters/claude-code/test_herdr_answers_guard.py adapters/claude-code/test_adapter.py adapters/herdr/test_adapter.py adapters/boxstep/test_adapter.py test_install.py`.
- 2026-12-05, the index: the hook run by real headless Claude Code 2.1.337 sessions against a
  scratch state folder: a fresh start made an instance, a resume and its end kept it, and a second
  fresh start continued it. Not tested: the hook in an interactive session or inside herdr (so
  placement, `/clear` in a pane and a closed pane rest on unit tests), and the picker popup opened
  by herdr.
- `install.sh` and `check.sh` with the real herdr 0.9.5 binary and HOME in a scratch folder: links
  made, both plugins linked, a plugin linked from another folder left alone, and taken over with
  `--replace-from`. herdr needs a HOME path short enough for its socket.
- A list written by the old copy of `ingest.py` reads identically through this one, numbering
  included, and the reverse.
- The pane, started from `adapters/herdr/inbox` as the manifest starts it, drew a list in a pty.
- Not tested: the popup opened by herdr from this repo's plugin folders, and the hook run by
  Claude Code from this repo. Both need the live links re-pointed.
