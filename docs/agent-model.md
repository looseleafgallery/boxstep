# Agent model

Written 2026-12-01T23:09Z, updated 2026-12-05T05:10Z. The index of instances and sessions is
built ("What is built"); threads and rulings are not. Lists are still keyed by session name; see
"What this replaces".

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
- A fresh session of a role continues an earlier instance only when exactly one instance of that
  role exists with no live session. Otherwise it is a new instance with the next free handle, and
  it is told which earlier ones exist.
- After `/clear`, the new session joins the instance of the session that just ended with reason
  `clear` in the same pane. With no pane to match on, the fresh-start rule applies.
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

Step 1 of four: the index, and nothing about threads.

- `core/index.py`: the index, one file under `$XDG_STATE_HOME/boxstep`, changed under a lock. The
  events `SessionStarted`, `SessionRenamed` and `SessionEnded` are its functions.
- `core/boxstep.py`, installed as `boxstep`: `whoami`, `agents --json`, `hook <adapter>`.
- `adapters/claude-code/adapter.py` turns Claude Code's hook input into those events.
  `adapters/herdr/adapter.py` says where a session is shown and what herdr observes of each pane.
- The picker reads `boxstep agents --json`.

The lifecycle tests are in `core/test_index.py`: a fresh start with zero, one and two orphans; two
sessions starting together with one orphan; a resume; a compaction; `/clear` with and without a
pane; a killed session; a rename.

## Design changes

Where the build departs from the architect's brief of 2026-12-05, and why.

- **`boxstep hook` takes the adapter's name** (`boxstep hook claude-code`). The brief had no
  argument. `core/` may not name a harness, so the caller does.
- **A session the index has never seen is indexed at its next SessionStart or prompt,** by the
  fresh-start rule. Otherwise every session already running when the hook is registered would
  stay unindexed until it restarts. Agreed by the architect. Two such sessions of one role become
  `<role>` and `<role>.2` in the order their events arrive; which of them the existing list of
  that name belongs to is for the step that imports lists.
- **A start in a pane ends any other live session indexed in that pane** (reason `pane-reused`),
  as well as the surface check the brief names. A killed session leaves no event, and the surface
  can lag behind a start.
- **The surface ends a session only when it is sure:** its pane is no longer listed, or runs a
  different session. A pane that is listed with no session id proves nothing. So a session killed
  in a pane that stays open counts as live until something else starts there.
- **An ended session that comes back** (a resume, or a prompt from a session wrongly thought gone)
  is live again in its own instance when nothing else holds it.
- **Not built: an ended session that comes back after another session continued its instance.**
  I1 and I2 pull against each other there. The index refuses the event with a named error,
  `Contended`, which the hook logs; the session stays indexed as ended. It waits on the operator
  (item #12 on the architect's list). The choice of an instance's one writer is one function,
  `index.writer`.
- **No instance is ever deleted,** so instances with no live session pile up, and once a role has
  two of them a fresh start no longer continues either. Whether to refine the rule waits on the
  operator (#13 on the architect's list). The rule is one function, `index.continue_or_new`.
- **The waiting count in `boxstep agents` is a stand-in:** the open items of the list kept under
  the session's title, as the picker counted them. Two instances whose sessions share a title show
  the same count. Threads replace it.
- **`boxstep agents` writes when it finds a session gone.** `SessionEnded` for a killed session
  comes from the surface, and this is the only place the surface is asked outside a start.
- **`StatusChanged` is not consumed as an event:** each `boxstep agents` lists herdr's panes, the
  stand-in the brief names.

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
or kills), automatic compaction, `--continue`, `--fork-session`, nested subagents, and an agent type defined in the user's own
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

Not built. Until it is, and until whoever sets the rules for sessions changes them, an answer
counts only where it is typed today.

## What this replaces

Today a list is keyed by session name alone: `core/ingest.py` writes an agent's list to the source
`agent-<name>`, and `--adopt` moves it by hand after a rename. Two sessions with one name therefore
share a list and its numbering. The same holds outside this repo for whatever keeps per-session
state by name.
