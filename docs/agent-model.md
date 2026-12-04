# Agent model

Written 2026-12-01T23:09Z. A design, not built. The code today keys everything by session name;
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

## Not verified, and the design depends on them

- Whether the harness session id survives a resume, `/clear` and compaction.
- Whether a session-end hook exists, and what it carries.
- Whether the first prompt after `/rename` carries the new title.

## What this replaces

Today a list is keyed by session name alone: `core/ingest.py` writes an agent's list to the source
`agent-<name>`, and `--adopt` moves it by hand after a rename. Two sessions with one name therefore
share a list and its numbering. The same holds outside this repo for whatever keeps per-session
state by name.
