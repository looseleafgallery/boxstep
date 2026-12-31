# Inbox handoff

Updated 2026-12-31T15:15Z.

- **BOX-40**. review.py checkpoints the foreground loop. Run python3 -m unittest core.test_review for offline Git, harness and terminal coverage.

- **BOX-39**. Operator requests use a temporary terminal and a separate workspace grant. See README and core/CARD.md for delivery and approval semantics.


- **BOX-38**. roster.py owns local presets. Only a matching launch receipt creates a named instance. See test_catalog and test_identity.

- **BOX-37**. A structured hook dispatcher can wrap normal event processing. Fresh placements respect existing harness ownership. See CARD.md.

- **BOX-36**. Consultation summaries and detail are opt-in for operator callers. See CARD.md for both grants. Run core.test_exchange with the three helpers built.

- **BOX-32**. The optional observed overview reads a surface listing without reconciling it. See CARD.md and the isolated test in test_threads.py.

- **BOX-29 / BOX-34**. The CLI holds the writer lock across the SQLite commit. Build the consult helper per README, then run `python3 -m unittest core/test_consult.py` and `go test -race ./internal/consult`. See CARD.md for the workspace allowlist.

- **BOX-33**. Use `boxstep resolve FILE --profile NAME --json` to compare snapshots. The optional harness check uses local capabilities only. Test with `python3 -m unittest core/test_catalog.py`.

- Adapter discovery reads source directly so timestamp-cached bytecode cannot hide revision changes. Missing executables retain the host diagnostic during preflight.

- **BOX-35**: `binding.py` compares the picker's fingerprint and saves the receipt
  under the index lock on registration. Test with `python3 -m unittest core/test_catalog.py`.
  Definition confirmation and Git identity confirmation are independent.

## State

- **BOX-30**: `catalog.py` resolves local offers for both launch commands and the
  legacy UI. `test_catalog.py` uses fake adapters in temporary folders. No change to
  stored identity or launch JSON. Revision pinning belongs to BOX-35. See the role
  selection section of `CARD.md` before adding a provider.

- **BOX-31**: `identity.py` bridges the CLI and the Go identity helper. Launch plans
  stay read-only. A session's start hook records the selected profile and revision. An
  operator can change the next launch with `identity set`. See `CARD.md` for the contract.
  Build the helper as shown in the README before running `python3 -m unittest core/test_identity.py`.

- `boxstep launch <handle> --json` (2026-12-23T15:35Z, BOX-17): what starts a session for an agent that has none,
  and where (`launch`, `cmd_launch`). A query, as `line` is: the host runs it. A session keeps the
  `folder` it started in, and one from before that is read from its transcript. A new session
  goes in the instance it was started for (`meant`, from the surface's adapter; `_place_fresh`)
  and not in whichever of the role's the fresh-start rule takes, when it has that role and is
  free (I1).
- `boxstep launch <handle> --again --json` (2026-12-23T16:43Z, BOX-22): the same for an agent whose session the host is about to
  end. The host asks before it ends anything, so what would stop the start leaves the agent as it
  was. A restart rests on two rules already here: the new session is placed by `meant`, and
  `reconcile`, run at its start, ends the old one when its terminal's id is gone and its process
  is too. A surface that restarts a session must see to both first.
- `boxstep roles --json` and `boxstep launch --role <role> --in <folder> --json` (2026-12-23T15:58Z, BOX-17): what the
  host's new agent lists read. `launch_new` and `start_agent` name a session alike (`name_in`). A
  session he starts that way is always a new instance (the operator, 2026-12-23T16:05Z): `meant_new`, from the
  surface's adapter, counted once for each terminal (`_first_there`). Every other new session
  still goes by the fresh-start rule.
- `boxstep inherited --json` (2026-12-21T23:20Z) names the caller's variables that belong to a surface's own
  panes, from each adapter's optional `inherited(env)`. The host drops them as it starts.
- A thread whole, and the line that answers it (2026-12-21T20:17Z), for the card the host will
  draw (BOX-15). `boxstep-host` reads both since 0.8.0. `boxstep ui --thread`,
  which hosts 0.6.0 and 0.7.0 ran for a card, is gone (2026-12-21T23:33Z).
  - `boxstep card <handle> <n> --json` (`card`, `cmd_card`): the thread's row of the overview,
    then its options, the other fields the agent wrote, its context, ruling, drop, what it waits
    on and its outcome. Facts only: the screen wraps and places. It reads with `index.read()`
    and replays every log once, as the overview does; it is not built on `thread_rows`, which
    asks surfaces and can write the index.
  - `boxstep line <handle> <n>@<v> <verb> --json [-- <words>]` (`cmd_line`): the line to type
    and the session to type it into, `{"version", "line", "session"}`. It types and writes
    nothing; the ruling is still recorded only by the prompt hook of the session that holds the
    thread. Refused from inside a session, and when the instance has no writer.
  - `answer_line` holds the checks for every line typed for the operator. `rule_from_view`
    calls it, so the old view and `line` can't drift; its messages are as they were. New with
    it: a discuss or a drop may carry the operator's words, so both get the control-character
    check and the check that the line reads as that one answer. Without it
    `discuss #1: why not a, drop 3: it is stale` would drop thread 3. A typed line itself is
    read as before: this bounds what boxstep makes, not what the operator types.
  - `overview` rows gain `rev` (events in the log that name the thread), `version` and
    `holds_up`. `rev` is the stand-in for `ThreadChanged`: added context changes no other field
    of a row. `overview` and `card` share `_thread_rows`, so a card's `thread` is its row.
  - `ThreadDropped` gains `said`, the operator's line as typed (`threads.drop`). It is read
    from the event beside the replay, so a thread's own shape did not change; an older drop
    reads as null.
  - Not done: a card's options are `key` and `label` only. Cards written with `id` or
    `consequence` on an option (some agents' lists have them) show neither, as in `ui.py`.

- The overview (2026-12-15T15:53Z), for the lists the host draws (BOX-14). `boxstep overview --json`
  (`overview`, `cmd_overview`) gives every thread and agent the operator is shown, as facts:
  what a thread is (`asked`, `blocked`, `ruled`, `done`, `dropped`), since when, whose pin holds
  it, and whether it is ready. It never says where a screen puts a thing: the threads list and
  an agent's view section the same thread differently. Open threads, threads closed since
  midnight local time (the operator's ruling for `closed today`), and pinned outcomes however
  old. `boxstep ready --json` is now built from it, the rows where `ready` is true, in the shape
  it always had; `core/test_threads.py` holds the two to each other. `since` for a thread that
  asks is the later of its current version and its last `ThreadUnblocked`, read from the log
  beside the replay, so a thread's own shape did not change. Nothing reads the overview yet:
  the host's poll moves to it with the lists. Measured on the operator's store, 2026-12-15: 15
  thread rows and 9 agents, 7 KB, 56 to 64 ms a call, the same as `ready`.
- Pins, and what is ready (2026-12-14T19:36Z), for the host's status row (BOX-12). `index.json` holds
  `pins`: the operator's pin on an agent (its handle) or on a thread (`<handle>#<n>`), through
  `index.pinned` and `index.pin_at`. `boxstep pin`, `unpin` and `seen` change it, and are
  refused from inside a session: nothing pins itself. A pin is not an event in a thread's log
  and changes no thread (I4). `boxstep ready --json` (`cmd_ready`) is a query like `waiting`,
  with `index.read()` and no adapters: threads that ask, pinned outcomes not yet seen, each
  agent's session, pin and how many of its threads ask, with a `version`. The terminal host
  runs it where it ran `boxstep waiting`, which stays as a command. An agent's pin does not
  make its closed threads ready, only a thread's own pin does. A card's own `pinned` field,
  which the old pane ranks by, is untouched and is a different thing; one meaning for the
  word is still owed.
- `boxstep waiting` (2026-12-12T17:05Z): how many threads wait on the operator over every instance, a
  number and a newline. It is `waiting()` summed over the index's instances, the same group
  `thread_rows` calls `waiting`, and reads with `index.read()`, never `imported()`: it is a
  query and writes nothing. The terminal host runs it every two seconds. A list not yet imported
  is not counted until something else imports it.
- Workspaces are recorded (2026-12-12T14:19Z). A surface adapter may have `workspace(env)`, giving
  `{"name", "folder"}` for the caller, and `session_in(env, pane, session_id)`, to be told
  which session a pane holds; only `adapters/boxstep` has them. `cmd_hook` passes the
  workspace to `index.session_started`, which records it under `workspaces` and points the
  session and its instance at it (`_joined` in `core/index.py`). Rows of `agents --json` carry
  `workspace`. `agent_here` now takes the first adapter that answers `here`, not the first
  that has it, since two surfaces can be installed at once. The other places that pick a
  surface by what it can do (`open_terminal`, `open_terminal_beside`, `start_agent`) ask
  `surface_that` (2026-12-12T14:59Z): the surface the caller is in when it can do it, else the first
  that can and says it may be asked from here (`usable(env)`, which only `adapters/boxstep`
  has: false outside the host while none runs).
- Which surface is asked (2026-12-22T23:14Z): the one the caller is in, alone (`own_surface`, `asked` in
  `core/boxstep.py`); in none, each adapter in turn, so the host while one runs and else herdr.
  An adapter says a caller is in its surface with `within(env)`, or without it by `placement`:
  herdr's popups are in no pane, and take herdr's world from its socket variable.
- A move to the background is placed by the earlier session's record (2026-12-11T21:22Z). Seen
  once, live: Claude Code moved a session to the background and started the new one in a
  `claude bg-spare` process with source `fork`. Its transcript had no `derived-from` record, so
  it stayed pending for good and showed as a pending row beside its own instance. When a pending
  session's record names nothing, `moved_from` in `core/boxstep.py` now reads the transcripts of
  sessions of the same harness and role that were live when it started, newest first, and takes
  the one with `continued-in` naming it. That one is ended as `forked` and the new session holds
  its instance, as for a move whose record names it. A fork no record names still waits.
  Not seen: a move whose earlier session ended more than a minute before the new one started.
- Opening on the agent you are with (2026-12-07T19:49Z): `boxstep ui --kind agents --here` opens
  one agent's view at once. `agent_here` in `core/boxstep.py` asks the surface adapter where the
  operator is (`here`: the pane named in `BOXSTEP_HERE`, else the focused one), then takes the
  instance whose session is shown in that pane, else the one its terminal is linked to (I7).
  With neither, the list opens and says the pane belongs to no agent. The herdr
  plugin has a pane `agent` that runs it (plugin 0.3.3); a key should open it with
  `--env BOXSTEP_HERE=$HERDR_ACTIVE_PANE_ID`, since herdr gives a key's command the pane it was
  pressed in. Tested with a stand-in herdr. Not seen: the popup from a key inside herdr, and
  whether herdr still reports the pane underneath as focused while a popup is open (the reason
  the key passes the pane itself).
- Opening on the filter (2026-12-07T19:34Z): `boxstep ui --filter` starts with the filter line
  open and `state.quick` set. The herdr plugin's `agents` pane ran it from plugin 0.3.2 until
  0.3.4 (2026-12-08T00:24Z), when the operator went back to the plain list; nothing runs it now.
  Typing narrows the list; up and down move; enter leaves the line and acts as enter on the
  selected row; right-arrow likewise; esc clears the filter and gives the usual keys. `quick`
  ends with the first enter or esc, so a filter begun later with `/` keeps its old enter. Up,
  down and right now also work in a `/` filter, where they did nothing. `:threads` and
  `:terminals` open as before. Not seen: the popup opened by its key inside herdr, and whether
  herdr reads a changed manifest command without the plugin being loaded again.
- The agent's view is tabs (2026-12-08T00:10Z). One part is shown at a time: `PARTS` in `core/ui.py`,
  one entry each (name, the list it narrows to the agent or None for text, when it is shown,
  the number on its tab, what it says when empty, its keys). `threads`, `terminals` and `panes`
  are the lists themselves with `State.of_agent` narrowing them, so their keys, columns and
  filter are the lists'; `_in_desk` takes only the view's own keys (tab, shift-tab, digits, `n`,
  back) and passes the rest on. `screen` is the one text part: the loop reads the pane
  (`desk_wants`, `desk_filled`) on entering it and on each reload. While the view is open
  `state.kind` is the shown part's list and the `:agents` filter waits in `state.desk["back"]`.
  This replaces the stacked page described under the next entry. A design review chose
  tabs over folding sections: one cursor and one bottom line for three lists left the threads'
  keys dead. Not built: a key that goes to the agent's pane from any part (`h` then enter does);
  digits on the tab labels. Known, as before: `n` for an agent with no pane can open a terminal
  the surface gives no id for, which is then not linked.
- An agent's own view, and terminals linked to an agent (2026-12-07T19:08Z).
  - **The link.** `index.json` holds `terminals`: `{surface: {terminal id: {instance, at}}}`. It
    is kept under the terminal, so a terminal has one instance or none (I7). It changes only in
    `core/index.py`: `terminal_linked` (TerminalLinked; linking again moves it),
    `terminal_unlinked` (TerminalUnlinked) and `terminals_listed`, which drops the links of
    terminals the surface no longer has. `agent_rows` calls that on each read, only when
    something is linked, and stands in for hearing a terminal close. The link is to the
    instance, so it outlives a session. Nothing is inferred from a folder or a place.
  - **Why the surface's id and not the pane.** herdr names panes `w7:p2` and can give a name
    again; it also gives each terminal an id of its own (`terminal_id`), which the adapter
    returns as `id` on a terminal row and from `terminal_ids`. A terminal with no id can't be
    linked, and the view says so. Not known: whether herdr keeps these ids when it restores a
    saved session; if it doesn't, links end at a restart.
  - **The view.** In `:agents`, `l` or right-arrow opens the selected agent's view (`state.desk`
    in `core/ui.py`): its panes, its linked terminals, its threads. The load for it, kind
    `desk` in `cmd_ui`, carries all three lists from one read of the surface. `n` there has the
    surface adapter open a terminal unshown (`open_terminal_beside`: a tab in the agent's
    workspace, in its folder), links it, and only then goes to it, so a failure leaves the view
    up. `:terminals` shows each terminal's agent; `L` picks one to link to, `u` unlinks.
  - **What `l` was.** A pane's recent screen is now one level deeper: `l` in the agent's view,
    and still `l` in `:terminals` and on an `:agents` row with no instance.
  - Not built: an agent seeing or typing into its linked terminals; a command to link from
    outside the view; the agent's last message in its view.
  - Tested with stand-ins for herdr. Seen against herdr 0.9.5 by hand: `workspace create
    --no-focus` and `tab create --workspace --no-focus` return `root_pane` with `pane_id` and
    `terminal_id`, and `agents --json` gives each real terminal its id. Not seen: the keys
    pressed in the view inside herdr.
- `boxstep role <old> <new>` (2026-12-07T14:45Z): `index.role_renamed` gives every instance of
  role `old` the role `new`; `cmd_role` in `core/boxstep.py` runs it under the index lock. Only
  the instance's `role` in `index.json` changes. The handle stays, so the thread log, numbers,
  hashes and `agent-<handle>/cards.json` are untouched, and the fresh-start rule then continues
  the instance for a session of the new role.
  - Refused from any session (a caller the harness adapter names), indexed or not: a session
    could otherwise take another role's open threads. `--adopt` could not do this job: it
    moves threads to another handle and refuses a number the new handle has used.
  - Not changed: a session's own `role` in the index, which is what it was started as. A session
    of the old role that is still pending is placed by the old name.
  - Not handled: the old and the new role both having an instance with open threads. The
    fresh-start rule then starts a new instance and names the two, as for any role.
  - Not run against a real store, only in tests.

- The view's herdr plugin opens as a popup the size of the window, not a zoomed pane
  (2026-12-05T23:24Z). A zoomed plugin pane is a pane, so after going to a pane from the view
  herdr's last focused pane was the view, already closed, and a last-pane key went nowhere. A
  popup is not a pane. It draws a border, and the view has no pane of its own any more for the
  terminals list to leave out. Not seen: a last-pane
  key after a jump from the popup.
- The old pane (`core/inbox.py`) finds an agent's pane through `boxstep agents --json`
  (`session_panes`, `index_panes`), so focus, `d` and `c` reach a session whose pane the
  surface reports no session for. It falls back to transcript titles when boxstep or the
  surface can't be asked.
- `index.reconcile` judges a session by its process (`alive`, from the harness adapter's
  `running`) and takes placement from what the surface reports (`reported`, from the surface
  adapter's `pane_sessions`). `reconcile` in `core/boxstep.py` wires the two. Where herdr
  names no session for an agent pane, `surface_panes` joins it through the pane's command
  (`pane_commands`) and the harness adapter's `attached_session`.

- The view: `core/ui.py` is `boxstep ui`. Keys and rows are plain functions (`press`, `screen`,
  `State`) tested without a terminal; `run` is the curses loop. It is handed `load(kind)`,
  `focus`, `read` and `copy` by `cmd_ui` in `core/boxstep.py` and names no surface. Kinds:
  `:agents` and `:threads`, whose rows are `agent_rows` and `thread_rows`. An open thread or an
  agent's screen is `State.detail`. `y` copies the answer to type; `Y` in an open thread copies a piece of its
  text whole (`pieces`, `not_copyable`, `State.picking`). `p`, `c`, `d` go through
  `tell` in `core/boxstep.py`, which sends fixed wording (`TELL`) through the surface adapter's
  `deliver` to the pane of the live session holding the instance; a delivered printout is a
  `ContextRequested` event. Closed threads of the last 24 hours are a fourth, dimmed group.
  `a` rules from the view through `rule_from_view`: one versioned line (`go 3@2`, `3@2: text`)
  sent the same way, recorded by the session's prompt hook; `answers.py` reads the version and
  `observe` refuses one that is no longer current. After a send the view watches the thread
  (`ui.watch`, `recorded` in `core/boxstep.py`) and shows what was recorded. Not seen live: the
  read-back, which needs this grammar installed in the session's hook. Not measured: that a delivered line reaches the session's
  prompt hook as typed text. Not seen: the view
  opened by herdr, enter going to a pane from inside one, `l` and `y` pressed by a person.
- Rulings: `core/answers.py` is the answer grammar; `observe` in `core/boxstep.py` records
  `ThreadRuled` and the operator's drops from the prompt hook. `threads.choice_of` decides what an
  answer chooses: a go item takes only go and no; an option key is kept with the rest as `note`.
  `answers.in_prose` finds prose that names a waiting thread after go, no or drop; `observe`
  tells the session and records nothing. Not seen with a live prompt yet.
- An agent's list is now its instance's threads (`core/threads.py`, `core/CARD.md`). The three
  `--agent` forms of `herdr-inbox-ingest` call into `boxstep`; `cards.json` under `agent-<handle>`
  is derived. The pane is unchanged except that a source name may contain a dot.

- The inbox takes more than one source:
  - `herdr-inbox-ingest --source <name>` writes `~/.cache/herdr-inbox/<name>/`. Without the flag it
    writes the root as before, so the first writer needs no change.
  - The pane merges every source. With more than one, each card shows its source and the header
    shows each source's age.
  - Answers go to the card's own source folder.
  - The answers guard covers every source's `answers/`, and refuses moves between sources.
- `CARD.md` is the card format and the source and applier contract.
- A card with no `kind` is a decision everywhere, `a` included. Until this fix `a` refused it
  with "a answers decision cards only", while the list showed it as a decision.

- `herdr-inbox-ingest --agent <name> --list` reads
  an agent's list: open items as JSON on stdout, next free number on stderr. A write prints the
  next free number too. Pipe `--list` through `jq` into `--stdin` to add an item; the answers
  guard passes that pipeline.

- **Renaming a session keeps its list** (2026-12-01). `herdr-inbox-ingest --agent <new> --adopt
  <old>` moves the old list's cards and its high water to `agent-<new>`.
  - It moves the open cards and those closed in the last 24 hours, and takes the higher of the two
    high waters.
  - It retires the old folder: `cards.json` goes, and `retired.json` names the new list. The pane
    stops showing it, and `--stdin` or `--list` under the old name exits 3 and points at the new one.
  - It is refused, with nothing written, when the new name already has open items. Running it again
    for the same pair is harmless.
  - Not covered: the agent space (`~/.agents/<name>/`) is still keyed by name, so a renamed session
    starts with an empty handoff. Moving the space is a separate change.

- **Item hashes** (2026-12-01, brought here 2026-12-04). An agent list's `cards.json` keeps
  `item_hashes`, described in `CARD.md`. Something outside this repo reads them straight from
  `cards.json` today, to check an answer given by number against the item's text. Any redesign of
  the store must keep them, or an equivalent that check can read.
- Starting an agent from the view (2026-12-05T22:46Z): `n` in `:agents` asks the harness adapters for their
  roles (`roles`), lists them, then asks for a folder on a line that begins as `~`. `start_agent`
  in `boxstep.py` names the session for its role, or `<role>-<folder>` away from home, takes the
  command from the harness adapter (`launch`) and has the surface adapter start it in a place of
  its own (`start_agent`). Nothing is written to the index: the session enters it by its own
  hooks. An agent that stops at a question of its own before its first prompt, such as whether
  to trust the folder, counts as started and the view goes to it. Seen against herdr 0.9.5 by
  hand: `agent start` typed the command with its arguments. Not seen: the keys pressed in the
  view inside herdr, and a start that reaches a ready prompt.
  - 2026-12-07T18:46Z: the surface adapter makes the new place unshown and goes to it only once
    the agent has started, so a start that fails leaves the view on screen with the reason.
    Before, the place was shown first; on 2026-12-07 a refused start left the view running but
    off screen, and every key that opens a view was refused until that process ended (herdr
    allows one popup). Tested with a stand-in herdr only. Not seen: a refused start inside
    herdr, and what herdr does to a popup when another workspace takes the screen. A started
    agent that herdr cannot go to is left running and the view says so.
- Terminals in the view (2026-12-05T18:41Z): `agent_rows` also returns `terminals`, the surface's
  panes with no agent (`terminals` in a surface adapter). `:agents` lists them after the agents;
  enter and `l` work on them, and `n` opens a new one (`open_terminal`). It is for running with
  one agent or terminal to a place and the view as the only way between them. Seen against a
  running herdr 0.9.5: listing, going to one, reading one, opening one. Not seen: the keys
  pressed in the view inside herdr. Gap: when the surface moves an agent's pane to a new id and
  reports an earlier session id for it, the session is live with no pane and the pane is listed
  as unindexed.
- Closing a pane and the agent filter (2026-12-05T19:04Z): in `:agents`, `d` asks for a `y` and
  closes the row's pane through the surface adapter (`close`), which ends the session or shell
  in it; a row with no pane is left alone (the operator's choice: running sessions he forgot,
  not rows with no session). In `:threads`, `f` lists only the selected thread's agent
  (`State.only`), and `f` again or esc lists all. Seen against a running herdr 0.9.5: the
  adapter's `close` on a throwaway workspace, which went with its only pane. Not seen: the keys
  pressed in the view inside herdr, or a running agent's pane closed this way.
- Taking an instance off the list (2026-12-05T19:15Z): in `:agents`, `d` and `y` on an instance with no
  session and nothing waiting hide it (`index.instance_hidden`, `hidden_at` on the instance).
  The operator's case: the rows he wanted gone had no pane, so closing a pane did nothing for
  them. Nothing is deleted: the instance keeps its handle, sessions and threads, its threads
  are still listed, and it is shown again when a session is placed in it or one of its own
  comes back (`_shown`). An instance with threads waiting, or a live session with no pane, is
  left alone. Tested through the view in a terminal of its own; not seen in herdr.
- Go in one key (2026-12-05T20:20Z): in the `:threads` list, `g` on a go item sends go at once for the version
  on screen (`_go_now`), with no second key; the operator asked for it. `g` is therefore no
  longer "first" in that list (it still is in `:agents`, and it still scrolls an open thread).
  When a reload took the selected row away and chose another, the first `g` only says which
  row is now selected (`State.shifted`); any key clears that. `a` then `g` or `n` is unchanged.
  Not seen: a go sent this way to a live session.
- Terminals are a kind of their own (2026-12-05T20:37Z): `:terminals` (`boxstep ui --kind terminals`, plugin
  entry `terminals`) lists the surface's panes with no agent; enter, `l`, `n` and `d` work
  there. `:agents` no longer lists terminals and `n` is not a key in it (the operator's
  proposal: a key for agents and a key for terminals). `:t` still means threads. Painted once
  against the live store: one terminal listed. A re-run of `install.sh` is needed for herdr to
  learn the new plugin entry.

## Next

- A source fed from an issue tracker:
  - A script that reads issues labelled `needs-you` with `gh` and writes them out as cards.
  - An applier that posts each answer as an issue comment that carries the marker.
  - A `launchd` job that runs both. Opt-in per machine, through config.
- The issue body format that carries a card's fields. Proposed, not agreed. In short:
  - Card id `<source>-<number>`, title is the question or action, labels `needs-you`
    (open card), `go` (go card) and `pinned`. Closed or unlabelled is closed.
  - One hidden block in the body, `<!-- herdr-card v1 {json} -->`, holding `created_at` and
    `options` (required) and the other card fields; `>` escaped as `\u003e`.
  - Asking again edits the block with a new `created_at`, so the marker changes.
  - Answer comment, first line `herdr-answer: <key> @ <marker>`; the applier rechecks the issue
    is open, labelled and on the same marker before posting.
  - Open: who may ask; who applies the default; whether a malformed issue reaches the pane.
- Open-card count in herdr's sidebar through `herdr pane report-metadata`. Untested from a popup
  plugin.

## Installed

- Not installed from this repo yet: the live links still point at the copies this code was moved
  from. `install.sh` links `~/.local/bin/herdr-inbox-ingest` to `core/ingest.py` and the plugin to
  `adapters/herdr/inbox`, whose `inbox.py` is a link to `core/inbox.py`. The pane runs fresh on
  each popup open, so a pull in the linked checkout installs it.

Tests: the command in `CLAUDE.md`.
