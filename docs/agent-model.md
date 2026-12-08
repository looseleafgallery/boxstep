# Agent model

How boxstep keeps track of who is asking you what, when the sessions doing the asking come and go.

You run several agent sessions. Each one stops now and then to ask you a question or wait for a
go. A session is disposable: you clear it to save tokens, resume it tomorrow, or the harness moves
it to the background under a new id. What it asked you should not vanish, renumber or land on
someone else's list when that happens. So boxstep does not hang questions on sessions.

## The four things

| | What it is | Example | Outlives a session |
|---|---|---|---|
| Role | the kind of agent you start | `dev` | yes |
| Instance | one piece of ongoing work in a role, with a handle boxstep assigns | `dev`, `dev.2` | yes |
| Session | one run of an instance in the harness | a Claude Code session id | no |
| Placement | where a session is shown | a herdr pane | no |

A session is to an instance what a process is to a program: it does the work, and it can be
replaced. Questions belong to the instance. boxstep knows a role only as a name; what a role
means is defined wherever you define your agents.

## What happens when

| You do this | boxstep does this |
|---|---|
| Start a session in a role for the first time | A new instance, named for the role: `dev` |
| Start another while the first is still running | A second instance: `dev.2` |
| Start one when an earlier instance of the role has no session | It continues that instance, and its open questions |
| Resume a session | Same instance |
| `/clear` | Same instance: clearing context never closes a question |
| The harness moves the session to a new id, such as to the background | Same instance |
| Copy a session (`--fork-session`) | A new instance of the same role; the original is left alone |
| End a session that still has open questions | The instance stays listed, as an `orphan`, until they are answered or dropped |
| End a session with nothing open | The instance is `idle`; you can take it off the list, and it returns when a session runs in it |
| Resume a session whose instance another session now holds | It is `contended`: it can read its list but not write to it, until the holder ends |

When several instances of a role have no session, a new session continues the one with open
questions. If none has any, it continues the lowest handle. If two or more have, it starts a new
instance and is told which exist, since boxstep can't know which you meant.

When you rename a role where you define your agents, tell boxstep too, from a terminal:
`boxstep role <old> <new>`. The role's instances keep their handles and their questions, and a
session started in the new role continues them. Without it, the new name is a new role with a
new, empty instance, and the old one's questions stay behind.

Two kinds of session are never tracked: one with no role, and one started from inside another
session, such as a subagent.

## Threads

A thread is one question or one go, with everything said about it.

- It gets a number in its instance, and that number is never used again there.
- It is **waiting** until you answer, **ruled** once you have, then **done** when the agent
  records what it did. Either of you can **drop** it.
- An agent can revise a waiting thread: that is a new version. Once you have ruled, the thread
  can't change; a change is a new thread.
- A thread can be **blocked** by another, in this instance or a different one.

Starting, clearing or ending a session never changes a thread.

## Answers

You answer by typing a line in the session that asked, or from the view, which types it there
for you.

| Line | Means |
|---|---|
| `go 3` / `no 3` | yes or no to go item 3 |
| `3: b` | option b on decision 3 |
| `3: b, but keep the old name` | option b, with a note |
| `3: something else entirely` | a free answer |
| `go 3@2` | go, but only if thread 3 is still at version 2 |
| `drop #3: not needed` | close it without a ruling |
| `discuss #3: why not a?` | talk about it; records nothing |

The rules, chosen so that a ruling always means you made it:

- **Only what you type into the session that holds the thread counts.** An answer typed
  elsewhere, relayed by another session, or pasted as a block records nothing.
- **Only a line wholly in answer form counts.** "ah yes, go 3" records nothing, and the session
  is told so.
- **An item takes only the answers it has.** A go item takes `go` and `no`.
- **A ruling binds to the version you saw.** The view always sends the versioned form, so an
  answer to a thread revised since is refused.
- **The first ruling stands.** A later answer to a ruled thread records nothing.

What this can't do: a short paste arrives looking like typing, and so do keys another program
sends to the session's terminal. The Claude Code guard in this repo refuses an agent's tool call
that types into a pane, which stops mistakes and casual forgery, not a determined script.

## What always holds

Six invariants, each with a test, in [`invariants.md`](../invariants.md). In short: an instance
has one writer; a session never changes instance; a thread stays in its instance and keeps its
number; only a proposal, a ruling, a drop or an outcome changes a thread; a ruling binds to one
version; a handle is never handed to another instance while it has open threads.

## How it plugs in

boxstep's core names no harness and no multiplexer. Two kinds of adapter connect it:

- A **harness adapter** turns the harness's hooks into session events (started, renamed, ended)
  and passes on what you typed. Claude Code is the one here.
- A **surface adapter** says where sessions are shown, and goes to, reads, opens and closes
  panes. herdr is the one here. What core asks of one is
  [`../core/SURFACE.md`](../core/SURFACE.md).

## Known limits

- A session killed outright (SIGKILL) in a pane that stays open counts as live until the pane
  closes.
- A session shown through an attach by name, rather than by id, is live but boxstep can't find
  its pane.
- Instances are never deleted, only taken off the list.

## More

[`design-record.md`](design-record.md) is the working record behind this page: each decision as
it was made, what the harness was measured to do, and where the build departed from its plan.
[`../core/CARD.md`](../core/CARD.md) is the contract for the store and the command line.
