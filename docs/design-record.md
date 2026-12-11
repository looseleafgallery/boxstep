# Design record

The working record behind [`agent-model.md`](agent-model.md): decisions as they were made, what the
harness was measured to do, and where the build departed from its plan. Read that page first.

Written 2026-12-01T23:09Z, updated 2026-12-05T08:47Z. The index of instances and sessions, threads and
rulings are built ("What is built"); grants and the views are not.

## Decisions

Decided by the operator in the `architect` session on 2026-12-01, list items #4 and #5. The
answers below are quoted as the architect relayed them. They were not read from the operator's
session by the writer of this file: both items were already closed, and the command line shows open
items only.

- **#4.** Question: "is an agent an instance of a role, with a handle boxstep assigns (dev, dev.2),
  instead of a named thing?"
  Answer: "4: instance"
- **#5.** Question: "when a fresh session of a role starts, does it pick up an earlier instance of
  that role?"
  Answer: "5: given our discussion here, your proposal fits, but we can build that into our process
  lifecycle and make sure it stays true and is tested as it evolves"

The proposal that #5 accepts is the lifecycle below.

Decided by the operator in the `architect` session on 2026-12-05. The questions are quoted as the
architect relayed them; the answers were read from that session's record.

- **#8.** Question: "after /clear in a session, is the new session the same instance?"
  Answer (04:48:40Z): "do we think that a "clear" operation should close a thread? imo, no, because
  in my case, it actually gets quite confusing when clear mutates the inbox because i'm mostly doing
  it for token usage reasons". The architect took this as "8: same" and says it confirmed that to
  him in that session.
- **#9.** Question: "adopt these six invariants, in thread terms, each with a test?"
  Answer (04:53:39Z): "go 9". They are in [`invariants.md`](../invariants.md).
- **#10.** Question: "new store under ~/.local/state/boxstep and a boxstep command, with
  herdr-inbox-ingest kept as a compatibility path until the agents repo moves?"
  Answer (04:53:39Z): "go 10".
- **#12.** Question: "when an ended session is resumed after a fresh session has already taken over
  its instance, which one may write?"
  Answer (05:05:23Z): "12: first". The session already running stays the instance's one writer.
  The resumed session is in the same instance, contended: it may read, and its writes fail with an
  error naming the writer. It becomes the writer when the writer ends.
- **#13.** Question: "when two or more instances of a role are idle, which one does a fresh session
  continue?"
  Answer (05:05:23Z): "13: agreed on your recommended behavior". The behaviour the architect had
  recommended: continue the one idle instance that has open threads; if none has any, the lowest
  handle; if two or more have, start a new instance and tell the session which exist. This
  replaces #5's "only when exactly one" clause.
- **#14.** Question: "when Claude Code moves a running session to a new id (a fork, such as sending
  it to the background), is the new session the same instance?"
  Answer (05:26:43Z): "14: same". Linked by `derived-from` in the new transcript, never by pane
  alone. The old session ends with reason `forked`.
- **#16.** Question: "is an explicit fork (claude --resume X --fork-session) the same instance as
  X, or a new instance of the role?"
  Answer (05:49:23Z): "16: new". A copy is a new instance of its original's role, always with a
  new handle. A move stays the same instance, as #14 ruled.
- **#17.** Question: "reword I2 to 'a session is placed in at most one instance, and once placed
  it never moves'?"
  Answer (05:49:23Z): "go 17".
- **#19.** Question: "boxstep: block Claude sessions from typing into other panes (herdr agent
  prompt and send-keys)?"
  Answer (06:28:37Z): "go 19". The Claude Code guard refuses a tool call that has herdr type into
  a pane. It stops mistakes and casual forgery, not a script written to a file and run later.
- **#20.** Question: "boxstep: rule from the view by delivering a versioned answer (go 3@2) to the
  agent session, instead of building grants?"
  Answer (06:55:25Z): "go 20". Grants as a separate mechanism are not built unless a gap appears.
  Until whoever sets the rules for sessions has reworded them, nothing may tell a session to rely
  on a ruling delivered from the view.
- **#21.** Question: "boxstep: once you have used the new view, does it replace alt+i and alt+f?"
  Answer (06:55:25Z): "go 21". After the operator has used it, `:threads` and `:agents` take the
  places of the list pane and the picker for agents' items. The list pane stays for card sources
  that are not agents. The keys are the machine's own setup.
- **#23.** Question: "boxstep: when you answer in prose ("ah yes sorry, go 31"), should it record
  a ruling, or record nothing and tell you so?"
  Answer (07:32:05Z): "23: strict". Only a line wholly in answer form rules. Prose that names a
  thread still waiting for its answer after go, no or drop records nothing, and the session is
  told to type the answer on its own line. The notice only informs, so "don't go 31 yet" gets it
  too.

## The model

The operator's framing: a session is an implementation of an instance, like a process.

| Level | What it is | Owns | Survives the session ending |
|---|---|---|---|
| Role | the name the operator types, such as `dev` | nothing in boxstep; its definition lives outside this repo | yes |
| Instance | one piece of ongoing work, with a handle boxstep assigns (`dev`, `dev.2`) | its asks, its numbering | yes |
| Session | one run of an instance | harness session id, transcript path, start source | no |
| Placement | where a session is shown | surface and pane id | no |

boxstep knows a role only as a name. It holds no list of roles and no rule about any of them.

## Lifecycle

- A resumed session is the same instance.
- A fresh session of a role continues an earlier instance of that role with no live session: the
  one with open threads; when none has any, the lowest handle. When two or more have open threads
  it is a new instance with the next free handle, and it is told which earlier ones exist. With no
  earlier instance free, it is a new instance too.
- An ended session that comes back is live again in its own instance. When another session holds
  the instance by then, the one that came back is contended until that one ends.
- After `/clear`, the new session joins the instance of the session that ended with reason `clear`
  in the same process. With no process to match on, the fresh-start rule applies.
- A forked session is pending, in no instance, until its own record names the session it came
  from. It is placed by its first `boxstep` command, else its next prompt or its end.
  - A move: the earlier session's record says it went on as the new one. The earlier session ends
    with reason `forked` and the new one joins its instance as the writer.
  - A copy: the earlier session's record says nothing. The copy is a new instance of the earlier
    session's role, with a new handle even when another instance of the role is idle, and the
    earlier session is left alone, running or not.
- A session started under a live session's process is that session's child and is never placed.
  Only Claude Code processes count as ancestors.
- What is guessed at a session's start gives way to its own record whenever that appears: a session
  taken for a child is placed when its record says it is a fork or a clear, and that is logged once.
- A session with no role is not indexed. Its role is its agent type, else its title.
- An instance with open asks and no live session stays visible, as an orphan.
- The caller is resolved from the harness session id in the environment, so a producer never
  passes its own name. This changes the producer contract in `core/CARD.md`, in a later step.

## Events

| Event | Produced by |
|---|---|
| `SessionStarted` | boxstep, from the harness adapter |
| `SessionRenamed` | boxstep, from the harness adapter |
| `SessionEnded` | boxstep, from the harness adapter |
| `AskOpened` | boxstep |
| `AskClosed` | boxstep |
| `AskAnswered` | boxstep |

`StatusChanged` is consumed from the surface, not produced.

Who consumes each event is not designed yet.

## Invariants

Six, adopted 2026-12-05: [`invariants.md`](../invariants.md). The four proposed here earlier, as
item #6, were withdrawn by the architect unadopted.

## What is built

Steps 1 and 2 of four: the index, threads, and rulings observed from what the operator types.

- `core/index.py`: the index, one file under `$XDG_STATE_HOME/boxstep`, changed under a lock. The
  events `SessionStarted`, `SessionRenamed` and `SessionEnded` are its functions.
- `core/boxstep.py`, installed as `boxstep`: `whoami`, `agents --json`, `hook <adapter>`.
- `adapters/claude-code/adapter.py` turns Claude Code's hook input into those events.
  `adapters/herdr/adapter.py` says where a session is shown and what herdr observes of each pane.
- The picker reads `boxstep agents --json`.
- `core/threads.py`: each instance's threads, as an append-only log of events
  (`threads/<handle>/events.jsonl`) replayed on every read. `boxstep propose`, `context`,
  `outcome`, `drop`, `blocked`, `list`, `show` and `threads` change and read them.
- `herdr-inbox-ingest --agent` reads and writes the caller's instance, and each list written
  before threads is imported into the instance with its name, once.
- `core/answers.py`: the form an answer takes (`go 3`, `no 3`, `3: text`, `drop #3: why`,
  `discuss #3: text`). When the operator's prompt reaches a session, the hook records a
  `ThreadRuled` for each open thread of that session's instance that a line of it answers, bound
  to the version current then, with the answering line as typed. `drop` is a `ThreadDropped` by
  the operator; `discuss` records nothing. A ruled thread is `decided` and stays on the list
  until its session closes it.
- `core/ui.py`, `boxstep ui`: the full-screen view, step 3. Built so far: `:agents`, every row
  `boxstep agents --json` gives, with a filter; enter goes to the row's pane through the surface
  adapter (`focus`) and `l` shows what the pane last showed (`read`). The surface's panes with no
  agent are a kind of their own, `:terminals`, where `n` opens a new one (`open_terminal`). In `:agents`, `n` starts an agent: a
  role from the harness adapter (`roles`, `launch`), then a folder, started by the surface
  adapter in a place of its own (`start_agent`).
  `d` closes a row's pane after a `y` (`close`), or takes an instance with no session and nothing
  waiting off the list until a session runs in it again (`index.instance_hidden`). In `:threads`, `f` lists one agent's threads. `:threads`, every open
  thread: what waits on the operator first, ranked by how many open threads each holds up, then
  oldest; then those ruled with no outcome, and those blocked. A thread opens with its card, how
  to answer it, its ruling, what it waits on and holds up, its context newest first and its
  earlier versions. `y` copies the answer to type, made from the thread's number and kind only.
  The view reads through core's functions and writes nothing. Everything is read again every 2
  seconds, which stands in for watching the store and subscribing to the surface. Opening to
  first paint took 60 ms for either kind with 4 instances and 50 threads (2026-12-05, 20 runs,
  herdr asked for its panes). `p`, `c` and `d` send a fixed line with the thread's number
  (`printout #3: ...`, `discuss #3: ...`, `drop #3: ...`) to the session that holds the
  instance, through the surface adapter (`deliver`), only to a live holder shown in a pane and
  never for a closed thread. A delivered printout is a `ContextRequested` event by the
  operator, the one thing the view itself writes; the drop is recorded by the session's prompt
  hook when the line arrives. Threads closed in the last 24 hours are listed last, dimmed, and
  open with their ruling and outcome or drop reason. Ruling from the view (#20): `a` on a waiting thread sends one line to the
  holder's session, `go 3@2`, `no 3@2` or `3@2: <what the operator typed>`, naming the version
  on screen. The thread is read again before sending. The session's prompt hook records it, and
  records a versioned answer only while that version is current; an answer with no version
  means what it always did. A line delivered this way reaches the hook exactly as typing does
  (measured 2026-12-05), so nothing on the machine tells the view's line from one a session
  forged; the guard on sessions typing into panes (#19) is what stands between. The surface
  was seen dropping a trailing full stop from a delivered line, so a note may arrive altered;
  the view reads the thread back after sending and shows what was recorded, and marks a
  recorded choice that differs from the one sent.
- Not built: a grant (#20: none, unless a gap appears).

The lifecycle tests are in `core/test_index.py`: a fresh start with zero, one and two orphans; two
sessions starting together with one orphan; a resume; a resume after a takeover; a compaction;
`/clear` with and without a pane; a killed session; a rename. The thread tests are in
`core/test_threads.py`.

## Design changes

Where the build departs from the architect's brief of 2026-12-05, and why.

- **Answering from the view starts with one key, `a`, not with the option keys** (2026-12-05).
  The plan had a thread's option keys rule directly, with `g` and `n` on a go item. Those keys
  are the view's own (b, c, d, g, j, k, l, p, q, r, v, y), so `a` opens answering: `g` or `n`
  on a go item, a typed line on a decision. The typed line also carries a note or a free answer.
- **A note sent from the view records what arrived, and the view reads it back** (2026-12-05).
  Observed: two delivered lines arrived without their final full stop. One was typed in the
  view by the operator, who is unsure the stop was typed; the same text sent again arrived
  whole, as did `b, ok?` and `b, x. y`. The other, `drop #42: dropped from the view.`, was a
  shell argument and is unexplained. The view shows what was recorded after every send; that
  is the standing check. An answer holding a control or format character is refused before
  sending, since a pane can take one as a key.
- **`Y` copies a thread's own text** (2026-12-05). `y` was built to copy nothing a card says,
  so that no card could put an answer on the clipboard. The operator could not select a long
  command in an open thread, so `Y` copies a backtick span or a line of the thread's text
  whole, and keeps the rule another way: a piece that reads as an answer is refused.
  After copying a thread's one command the bottom line reads `copied (Y again for the rest):`
  and then the text: the hint comes first because the line is cut to the screen's width.
- **`boxstep hook` takes the adapter's name** (`boxstep hook claude-code`). The brief had no
  argument. `core/` may not name a harness, so the caller does.
- **A session the index has never seen is indexed at its next SessionStart or prompt,** by the
  fresh-start rule. Otherwise every session already running when the hook is registered would
  stay unindexed until it restarts. Agreed by the architect. Two such sessions of one role become
  `<role>` and `<role>.2` in the order their events arrive; which of them the existing list of
  that name belongs to is for the step that imports lists.
- **Nothing is decided by pane any more** (2026-12-05, with #14). Step 1 ended a session when
  another of its role started in its pane, and matched `/clear` by pane. Both are gone: `/clear`
  is matched by process, a fork by its record, a child by its process ancestry. A pane only ends a
  session by no longer existing in herdr's list of all panes. The session id herdr reports for a
  pane is not used: after a fork herdr went on reporting the old id. So `boxstep agents` matches a
  pane to a live session by its id, else by the pane the session started in.
- **A subagent's hook input is ignored:** it carries its parent's session id.
- **A session's life is its process, not its pane** (2026-12-05). A running background session's
  pane was closed and the session shown again in another pane; boxstep ended it as `pane-gone`,
  its instance lost its writer, and its next prompt started it again in the gone pane. Now a
  session whose pane is gone ends only when its process is not running: the harness adapter says
  whether the recorded pid is still that Claude Code process, by when it began. A running one
  stays live, keeps its instance, and has no placement. An unplaced session ends
  (`process-gone`) once its process is gone. I1 means what it meant; how "live" is told changed.
- **Where a session is shown comes from the surface, never from a spare process's environment.**
  Claude Code starts background processes ahead of time (`claude bg-spare` under
  `claude bg-pty-host`); a session that later runs in one inherits the environment of whatever
  started the spare, so its pane id there says nothing. For such a session the environment is
  ignored. A session with no placement takes the pane herdr itself reports for its id. A report
  naming another live session takes the pane from a session recorded there; a report naming an
  ended session moves nothing (after a fork herdr went on reporting the old id).
  Measured 2026-12-05: herdr reports no session for a pane holding `claude attach <id>`. So
  where the surface reports none, the command a pane holds is asked for (one call to herdr for
  each such agent pane, 3 ms each here), and a harness's attach client names the start of its
  session's id. That joins the pane to a session only when it is the start of exactly one
  session id in the index. An attach by name (`claude attach dev`) joins nothing, so that
  session's row says it isn't shown in a pane boxstep can find. If herdr comes to report a
  session for attach clients, no pane is left to ask about and this path goes quiet on its own.
- **A live session with no recorded process and no placement is never ended by a check:**
  nothing is there to judge it by. Sessions indexed before processes were recorded can be in
  that state and go on holding their instance. Ending the session (its SessionEnd, or `/exit`
  in it) clears it.
- **A session killed with SIGKILL in a pane that stays open counts as live** until the pane closes.
  Candidate fix, not built: Claude Code lists its running sessions with their pids
  (`claude agents --json`), which the adapter could use to tell a dead session without the pane.
- **The fork link is read late, not at the start.** The brief had the adapter read the new
  transcript's first record at SessionStart. Measured: the transcript doesn't exist then, nor at
  the first prompt; the record is there by the first tool call, and is never the first line. So a
  fork is pending until then. `/clear` writes the same record, but is matched by process at once.
- **A move and a copy are told apart by the earlier session's transcript:** `continued-in` naming
  the new session means a move. This rests on one of each: one session Claude Code moved to the
  background, and one `--resume <id> --fork-session`, which left no such record.
- **An explicit copy first joined its original's instance,** contended beside a running original,
  while #16 was open. Since "16: new" it is a new instance.
- **A background move was seen once** (2026-12-11). It started with source `fork`, in a
  `claude bg-spare` process, and its own transcript never got a `derived-from` record; only the
  earlier session's `continued-in` named it. So a pending session whose record names nothing is
  placed by the earlier session's `continued-in`, read from sessions of its harness and role that
  were live when it started (`moved_from` in `core/boxstep.py`). If a move starts with source
  `startup` instead, it is first taken for a child of the session it replaces, then placed as a
  move when its record appears. `hook-errors.log` will say so, with the source.
- **An ended session that comes back** is a resume, or a prompt from a session wrongly thought
  gone. Ruling #12 covers both.
- **Nothing refuses a contended session's writes yet,** because step 1 has no write commands.
  `index.require_writer` is the check they will call, and it is tested. The choice of an
  instance's one writer is one function, `index.writer`.
- **No instance is ever deleted,** so instances with no live session pile up. The continue rule is
  one function, `index.continue_or_new`.
- **The waiting count in `boxstep agents` is a stand-in:** the open items of the list kept under
  the session's title, as the picker counted them. Two instances whose sessions share a title show
  the same count. Threads replace it.
- **`boxstep agents` writes when it finds a session gone.** `SessionEnded` for a killed session
  comes from the surface, and this is the only place the surface is asked outside a start.
- **`StatusChanged` is not consumed as an event:** each `boxstep agents` lists herdr's panes, the
  stand-in the brief names.

- **Threads have no snapshot file** (step 2). State is the replay of the log, which is tens of
  events; the derived `cards.json` is the only materialised view. A last line cut short by a crash
  is ignored on read and removed, with a note in `hook-errors.log`, on the next write.
- **One more event than the brief: `ListImported`,** once per imported list, carrying its numbering
  and the hash of every number it had used, including closed ones.
- **A list sent whole can't say why an item left it.** Each omitted open thread is done, "closed by
  list", with no ruling claimed. A thread ruled before it left keeps its ruling.
- **`--adopt` has no job for an indexed session:** a rename keeps the instance. It exits 0 and does
  nothing. For a caller with no session it still moves a list, as events.
- **`--adopt` refuses a number its new list has already used,** naming it. Before threads it
  replaced the new list's record of that number.
- **A log that breaks a rule stops its instance.** A log in which a number begins twice, or with
  a broken line that is not the last, fails every command for that instance rather than guess:
  a session's hook notes it in `hook-errors.log` in the store and carries on, and reading the
  list reports an error. Look there, and at the instance's `threads/<handle>/events.jsonl`.
- **Source names may contain a dot** after the first character, so `agent-dev.2` is shown.
- **An indexed session that gives another list's name gets its own list.** `--agent <name>` no
  longer reads someone else's list from inside a session.

## What the harness was measured to do

Measured 2026-12-04 on Claude Code 2.1.337 with a throwaway hook that logged its input. Runs were
headless (`-p`), where "the next prompt" is a new process resuming the session, except the rows
marked interactive, which drove one running session in a terminal.

| Question | Measured |
|---|---|
| Does the session id survive a resume? | Yes. Same `session_id` and `transcript_path`; SessionStart `source` is `resume`. |
| A compaction? | Yes, for `/compact`. PreCompact fires, then SessionStart with `source: compact`, same id and path. |
| `/clear`? | No. SessionEnd fires for the old id with `reason: clear`, then SessionStart with `source: clear` and a new id and a new transcript. The title carries over. The old id can still be resumed. |
| Is there a session-end hook? | Yes, SessionEnd: `session_id`, `transcript_path`, `cwd`, `reason`. It carries no `session_title`. |
| When does it fire? | On a run finishing, on `/clear`, and on SIGTERM, SIGHUP and SIGINT. Not on SIGKILL. |
| Interactive: on `/exit`? | Yes, with `reason: prompt_input_exit`. |
| Interactive: when the terminal closes under the session? | Yes, with `reason: other`. |
| Does a hook fire at `/rename`? | No, and no UserPromptSubmit fires for the command. Headless and interactive. |
| Does the next prompt carry the new title? | Yes. Headless: on SessionStart and UserPromptSubmit of the next run. Interactive: on the next UserPromptSubmit in the same process, same `session_id`. |
| What does a fork fire? | `claude --resume <id> --fork-session`: SessionStart with `source: fork` for a new id; its input names no parent. No SessionEnd for the old id, which wasn't running. (2026-12-05) |
| When can a new session's origin be read? | The new transcript gets a `derived-from` record naming the earlier session, `via` `fork`, `clear` or `subprocess` (a session run from inside another). It isn't on disk at SessionStart. Fork: there at the first tool call. `/clear`: there at the next prompt. A child: there by its first Stop. A compaction writes one naming the session itself. (2026-12-05) |
| Does `/clear` keep the process? | Yes: `CLAUDE_PID` is the same on SessionEnd `clear` and SessionStart `clear`. (2026-12-05, interactive) |
| Can a child be told at its start? | Not from its environment: its hooks see its own session id and pid. Its process ancestry reaches its parent session's pid. Two interactive sessions in panes had no session among their ancestors; a session moved to the background had the process it came from. (2026-12-05) |
| Do hooks carry the agent type? | Yes, when the session was started with one: `agent_type` is on SessionStart, UserPromptSubmit and SessionEnd (measured 2026-12-05, headless, an agent given by flag). |
| What do the subagent hooks carry? | The parent's `session_id` and `transcript_path`, an `agent_id` and `agent_type`; SubagentStop adds `agent_transcript_path`. No timestamp. A compaction produces a SubagentStop with an empty `agent_type` and no SubagentStart. |

What follows for the lifecycle:

- `session_title` is on SessionStart and UserPromptSubmit only. A session's end must be matched by
  `session_id`.
- A killed session leaves no SessionEnd, so "no live session" can't rest on that event alone.
- `/clear` gives a new session id, so "a resumed session is the same instance" needs a rule for it.
  The pair SessionEnd `reason: clear` and SessionStart `source: clear` identifies it.
- Several sessions can carry one name at once, each with its own id.

- A rename is seen only at the next prompt, so `SessionRenamed` is produced then, not at the rename.

Not exercised: quitting with ctrl-d, a pane closed by the multiplexer itself (whether it hangs up
or kills), automatic compaction, `--continue`, a session moved to the background (which source it starts with, and whether the session it
came from gets a SessionEnd), nested subagents, and an agent type defined in the user's own
agents folder.

## Threads and grants

Decided by the operator in the `architect` session on 2026-12-04, as the architect relayed it; not
read from the operator's session by the writer of this file. The operator's words, on the
architect's summary: "1. thread model and grants sounds great".

- The unit is a thread: one decision with its trail, beginning at the first proposal.
- Its states are proposed, decided, done and dropped. A re-proposal is a new version. `blocked_by`
  is the one edge between threads.
- A ruling is a grant, bound to one version of a proposal and delivered to the acting session on
  the operator's key press.

Threads and rulings are built; grants are not. What is observed, and what is not:

- **Only the prompt typed into a session rules on that session's threads.** An answer typed
  elsewhere, or relayed by another session, records nothing.
- **Text nobody typed is not the operator's.** Claude Code 2.1.337, measured 2026-12-05, runs
  the prompt hook for a message from another session (the prompt begins
  `<cross-session-message ...>`) and for a paste (a long one arrives inside
  `<pasted_content id="x">` ... `</pasted_content id="x">`). The adapter passes on nothing of a
  prompt that begins with a tag or holds that wrapper anywhere, and cuts pasted blocks out.
- **What can't be told from typing counts as typed:** a short paste, which arrives as bare text;
  a suggested prompt the operator accepts (the harness proposes that text from the conversation,
  so a session can influence what is suggested, but only the operator's key press accepts it); and keys another program sends to the session's
  terminal. For the last, the Claude Code guard refuses a tool call that has herdr type into a
  pane (#19); a program that is not a Claude tool call is not stopped.
- **Only the instance's writer has a ruling recorded.** An answer typed to a session that does not
  hold its instance is not recorded, and that session is told so.
- **Only a line wholly in answer form counts,** and only for a number that is open. Of the prompt,
  boxstep keeps the answering line and nothing else.
- **A ruling names the version it was given on.** A ruled thread can't be revised; a change is a
  new thread.
- **An item takes only the answers it has.** A go item takes `go` and `no`; a text answer to one
  records nothing and the session is told (seen 2026-12-05: "29: b go 30", two numbers flipped,
  was recorded as the choice on a go item). On a decision, an option's key alone, or followed
  by punctuation, chooses that option and the rest is kept as a note; other text is a free
  answer, so "a mix of both" never chooses option a. A flipped
  number can't be detected: the session confirming what it heard is the guard.
- **The first ruling stands.** A later answer to a decided thread records nothing, and the
  session is told so: a change after a ruling is a new item.

## What this replaces

Before threads a list was keyed by session name alone: `core/ingest.py` wrote an agent's list to
the source `agent-<name>`, and `--adopt` moved it by hand after a rename. Two sessions with one
name therefore shared a list and its numbering. Now each instance has its own. The same holds outside this repo for whatever keeps per-session
state by name.
