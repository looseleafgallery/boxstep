# Agent model

Written 2026-12-01T23:09Z, updated 2026-12-04T23:15Z. A design, not built. The code today keys everything by session name;
see "What this replaces".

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

## Invariants: proposed, not adopted

Only the operator adds an invariant. These four are a proposal, waiting on the operator as item #6
on the architect's list (open as of 2026-12-01T23:09Z). Until they are adopted there is no
`invariants.md` here, and nothing may be judged against them.

- I1: an instance has at most one live session.
- I2: a session belongs to exactly one instance for its whole life.
- I3: an ask belongs to exactly one instance, and a number is never reused within it.
- I4: a handle is never given to another instance while the first still has open asks or a handoff.

## Tests the lifecycle needs when it is built

- Two fresh sessions of one role start at the same moment with one orphan: only one may inherit.
- A resume.
- A fresh start with zero, one and two orphans.
- A rename in the middle of a session.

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
or kills), automatic compaction, `--continue`, `--fork-session`, named agent types and nested
subagents.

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
