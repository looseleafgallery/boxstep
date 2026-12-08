# The surface contract

What boxstep's core asks of a surface adapter. [`CARD.md`](CARD.md) is the contract for the store
and the command line; this is the one for the other side, the thing sessions are shown in.

The checks are `core/surface.py`, and a change to this page is a change to them, in the same
pull request. Core's behaviour was not changed to write this page: it says what core does today.

## Words

| Word | Meaning |
|---|---|
| Surface | whatever shows sessions and shells to the operator, and can be asked about them |
| Pane | one place on a surface where one program runs. Its name is the surface's own, and a surface may give a name again once its pane has closed |
| Agent pane | a pane the surface says holds an agent |
| Terminal | a pane that holds no agent |
| Terminal id | the surface's own id for a pane's terminal, which it never gives again. Invariant I7 rests on it |
| Place | a short line saying where a pane is, in the surface's own terms, for the operator to read |

## What an adapter is

A Python file at `adapters/<name>/adapter.py`. Core loads every such file, in the order of their
paths, and calls its functions by name. A surface adapter has:

- `NAME`, a string. It is stored with each placement and each terminal link, so it must not
  change once used.
- `panes`, and `pane_ids` or `pane_sessions`. With these alone the view lists agents and their
  state, and nothing more.
- Any of the other functions below. Core asks whether an adapter has a function before it calls
  it, and the last column says what the operator gets without it.

Every function takes the environment of the calling process as its first argument, as a
mapping, and reads nothing from `os.environ` itself.

## Answers

- A function that lists answers `None` when the surface can't be asked: it isn't installed,
  isn't running, or gave something unreadable. An empty list means it was asked and has none.
- A function that does something answers `None` when it did it, or one line saying why not,
  written for the operator and shown as it is.
- A function that makes or reads something answers a pair: `(what, None)`, or `(None, why not)`.
- No function raises for anything the surface did or failed to do.

## The functions

| Function | Answers | Without it |
|---|---|---|
| `panes(env)` | every agent pane, as pane rows | required |
| `pane_ids(env)` | the name of every pane, agent or not | required, unless `pane_sessions` |
| `pane_sessions(env)` | `{pane: session id or None}` for every pane, agent or not: the session the surface itself reports there | a session is found only in the pane it started in |
| `pane_commands(env, panes)` | `{pane: argv}`, the command line in the foreground of those of `panes` that hold an agent. Never `None`: a pane it can't say is left out. Needs `pane_sessions` | a session shown through a harness's attach client has no pane |
| `placement(env)` | `{"surface": NAME, "pane": pane}` when the caller runs in a pane, else `None`. It reads the environment only | a session's pane is known only if `pane_sessions` reports it |
| `terminals(env)` | every terminal but the caller's own pane, as terminal rows | the view has no terminals |
| `terminal_ids(env)` | the terminal id of every pane, agent or not. Needs `terminals` | a link to a terminal that has closed is never dropped |
| `here(env, pane=None)` | `{"pane", "id"}` for `pane`, or for the pane the surface has focused when `pane` is `None`; `None` when it has no such pane | `boxstep ui --here` opens the plain list |
| `focus(env, pane)` | shows the pane to the operator | enter in the view goes nowhere, and says so |
| `close(env, pane)` | closes the pane, which ends what runs in it | `d` in the view closes nothing, and says so |
| `read(env, pane, lines=200)` | `(text, None)`: the last `lines` lines the pane showed, as plain text | the view shows no screen |
| `deliver(env, pane, text)` | submits `text` to the agent in the pane as one prompt, as if typed there. It refuses when the agent is waiting on a question of its own | nothing can be sent from the view |
| `open_terminal(env)` | `(pane, None)`: a new terminal in a place of its own, shown | `n` in `:terminals` opens nothing |
| `open_terminal_beside(env, pane=None)` | `({"pane", "id"}, None)`: a new terminal beside the agent in `pane`, in its folder, or in a place of its own with no pane. Not shown: the caller links it and then goes to it. Needs `focus` | `n` in an agent's view opens nothing |
| `start_agent(env, executable, args, cwd, name)` | `(pane, None)`: `executable` with `args`, started in `cwd` and labelled `name`, in a place of its own, shown once it has started. `(pane, why)` when it started but something after went wrong | `n` in `:agents` starts nothing |

### A pane row

Every key is present.

| Key | Value |
|---|---|
| `pane` | the pane's name |
| `session_id` | the session the surface reports in it, or `None` |
| `status` | a word for what the agent is doing. Core shows it as it is and reads no meaning into it |
| `title` | the pane's title, or `None` |
| `place` | its place, or `None` |
| `dir` | the last part of its folder, or `None` |

### A terminal row

`pane` is present. `id`, `title`, `place` and `dir` may be left out or `None`. A row with no `id`
can't be linked to an agent.

## What core relies on

- **Every pane is listed.** `pane_ids` and `pane_sessions` name every pane the surface has. Core
  ends a session whose pane is no longer listed and whose process is gone, so a pane left out is
  a session ended.
- **A terminal id is never given twice.** A link is kept under it, and ends when `terminal_ids`
  no longer has it.
- **A failed start leaves nothing behind**, and shows nothing: the view that asked stays on
  screen to say why.
- **A session that stops at a question of its own before its first prompt has started.**
- **What `deliver` submits is what was passed**, as one prompt. A ruling is recorded from what
  the session's prompt hook then sees, so text the surface changes on the way is a ruling
  changed.
- **A reported session may be stale.** A harness can move a session to a new id in the same pane
  without the surface hearing of it. Core takes a report that names an ended session as no
  evidence, so a surface need not correct it.

## Testing an adapter

`surface.Conformance` in `core/surface.py` is the contract as tests. An adapter's own tests mix
it into a test case that sets `surface` to the adapter module and gives `world()`, which stands
up a surface with one agent pane and one terminal. `adapters/herdr/test_adapter.py` does this
with a script in herdr's place, and `core/test_surface.py` with `core/fake_surface.py`, a surface
whose panes are a JSON file.

`core/test_surface.py` also loads every adapter in the checkout and holds each surface among them
to `surface.problems`, which needs no surface to run.

## Not in the contract

What a surface does for boxstep today that this page does not cover. Each is a later step.

- **One surface at a time.** `boxstep agents` lists the panes of the first adapter whose `panes`
  answers, and `open_terminal`, `start_agent` and `here` go to the first adapter that has them.
  Two surfaces in use at once are not listed together.
- **Status has no vocabulary.** The words are the surface's own. A surface that can't tell what
  an agent is doing can't get it from the harness yet.
- **Opening the view.** The view is started by the surface (a popup and a key, for herdr), which
  passes the pane the key was pressed in as `BOXSTEP_HERE`. How a surface hosts the view is its
  own business.
- **Notifications.** `core/ingest.py` raises one through herdr directly.
- **The old pane.** `core/inbox.py` calls herdr directly.
- **Who may type into a pane.** The guard under `adapters/claude-code/` refuses a session's tool
  call by matching one surface's commands. Each surface needs its own rules there.
- **Watching.** The view asks again every few seconds. Nothing subscribes to a surface.
