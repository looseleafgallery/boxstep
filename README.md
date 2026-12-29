# boxstep

The decision inbox: where sessions put the questions and goes they need from the operator, and
where the operator reads and answers them.

It owns the app, the shapes that go in and out of it, and the store. What a session should do with
it, and when, is not decided here; whoever uses it decides that.

## A look

`boxstep ui` is one full-screen view, a list at a time. The pictures are of a made-up setup.

**Agents.** Every agent, what it is doing, how many questions it has waiting on you and for how
long. Enter goes to its pane.

![The agents list: six agents with their state, what waits on you, task and place](docs/img/agents.png)

**Start one.** `n` lists your roles; pick one, then the folder it starts in.

![Picking a role for a new agent](docs/img/new-agent-role.png)

![The folder a new agent starts in, on the bottom line](docs/img/new-agent-folder.png)

**Type to find one.** `/` filters the list as you type; up and down move, enter keeps the
filter. `boxstep ui --filter` opens the list on its filter, for a key that should start there.

**One agent's work in one place.** `l` or right-arrow opens an agent's own view: its panes, the
terminals you linked to it, and its threads. `n` there opens a terminal beside the agent, already
linked. Left-arrow goes back. A key of its own can open the view of the agent you are with: run
from an agent's pane, or from a terminal linked to one, `boxstep ui --here` starts there.

**Look before you go.** In that view, `l` again shows what a pane last showed, without leaving.

![An agent's recent screen, read from its pane](docs/img/agent-screen.png)

**Tidy up.** `d` closes an agent's pane, or takes one with no session off the list.

![Taking an idle agent off the list, after a confirmation](docs/img/remove-idle.png)

**Terminals.** The panes that hold no agent have a list of their own, with `n` for a new one.
One linked to an agent carries that agent's handle; `L` links one, `u` makes it yours alone again.

![The terminals list: three terminals named by folder](docs/img/terminals.png)

## What is where

| Path | What it is |
|---|---|
| `core/boxstep.py` | the command line, installed as `boxstep`: the index of instances and sessions |
| `core/index.py` | the index and its lifecycle rules ([`docs/agent-model.md`](docs/agent-model.md), [`invariants.md`](invariants.md)) |
| `core/ingest.py` | the command line, installed as `herdr-inbox-ingest`: writes and reads lists and cards |
| `core/inbox.py` | the pane the operator reads and answers in |
| [`core/CARD.md`](core/CARD.md) | the contract: card fields, sources, an agent's list, answers, and the command line |
| [`docs/agent-model.md`](docs/agent-model.md) | the model: roles, instances, sessions, threads and answers |
| [`docs/design-record.md`](docs/design-record.md) | the working record behind it: decisions, measurements, design changes |
| `adapters/herdr/inbox/` | herdr plugin `boxstep.inbox`, which opens the pane as a popup |
| `adapters/herdr/pick/` | herdr plugin `boxstep.pick`, the agent picker, which shows each agent's open count |
| `core/ui.py` | `boxstep ui`, the full-screen view: agents, terminals (with a key for a new one), each with a jump to its pane, and the threads that wait on the operator |
| `adapters/herdr/ui/` | herdr plugin `boxstep.ui`, which opens `boxstep ui` |
| `adapters/boxstep/adapter.py` | boxstep's own terminal host as a surface, for whatever runs in one of its terminals: where a session is shown, its workspace and status, and going to, reading, closing and opening terminals and starting agents |
| `adapters/herdr/adapter.py` | herdr as a surface: where a session is shown, and each agent pane's status |
| `adapters/claude-code/adapter.py` | Claude Code as a harness: its hook input as session events |
| `adapters/herdr/agent-focus.sh` | jumps to the pane running a named session |
| `adapters/claude-code/herdr-answers-guard.py` | Claude Code hook that keeps sessions from writing answers |
| [`host/`](host/README.md) | `boxstep-host`, boxstep's own terminal host and its client, in Zig: the first stages of the move off herdr, not used by the rest yet |
| [`docs/terminal-host.md`](docs/terminal-host.md) | the design of that move: terminals, workspaces, the host's parts, the stages |

Lists and cards are stored in `~/.cache/herdr-inbox` (or `$XDG_CACHE_HOME/herdr-inbox`), the index
in `~/.local/state/boxstep` (or `$XDG_STATE_HOME/boxstep`). Nothing outside this repo reads or
writes their files: use `herdr-inbox-ingest` and `boxstep`.

Code that names another multiplexer or an agent harness belongs under `adapters/`; boxstep's own
terminal host is `host/`. `core/` still calls
herdr and reads Claude Code's session id in a few places; those move out in later steps.

## Install

    ./install.sh
    ./check.sh

`install.sh` makes these, and changes nothing that isn't its own:

- `~/.local/bin/boxstep`, `~/.local/bin/herdr-inbox-ingest` and `~/.local/bin/herdr-agent-focus.sh`
- `~/.local/bin/boxstep-host`, built here first, when Zig is installed (the version is in
  [`host/README.md`](host/README.md))
- `~/.claude/hooks/herdr-answers-guard.py`
- the herdr plugins `boxstep.inbox`, `boxstep.pick` and `boxstep.ui`, when herdr is installed

A link or plugin that points somewhere else is left alone. To take one over from a checkout these
files used to live in, name it: `./install.sh --replace-from <that checkout>`, as often as needed.

Not done here, because it belongs to the machine's own setup: key bindings for the plugins and the
jump script, registering the two hooks in Claude Code's settings (the entries are in
[`adapters/claude-code/HANDOFF.md`](adapters/claude-code/HANDOFF.md)), and installing `fzf` and `jq`
for the picker. Until the index hook is registered the index stays empty, and the picker shows
each pane by its title.

To update:

    git pull && ./install.sh

The links point into this checkout, so a pull alone updates everything but the host, and checking
out a branch without a file removes it. The host is a program that has to be built: `install.sh`
builds it, and a host that is running becomes the new one with its terminals, their screens and
your window kept. A build that fails leaves the host as it was, and says so.

## Inspect a launch binding

The terminal host remembers which harness and role definition started an instance.
If the selection changes while the picker is open, reopen it. If a restart says
the binding changed, the old session keeps running. Inspect the difference first:

    boxstep binding dev.2 --json

Compare `binding` (the next launch), `observed` (the current session's receipt) and
`available` (what the adapter offers now). To accept that exact offer for the next
launch, copy its fingerprint into the following command from an operator terminal:

    boxstep binding dev.2 --confirm FINGERPRINT --json

Restart with `s` when ready. A missing harness must be restored. Git identity changes
have their own confirmation below. A null revision means the adapter cannot detect
changes to definition content. The [contract](core/CARD.md#launch-bindings) describes
what each fingerprint covers.

## Git identities

Run `./install.sh` with Go 1.22 or later to build the optional identity helper.
For just the helper, run `go build -o .boxstep-bin/identity ./cmd/boxstep-identity`
from this checkout. The new picker needs the updated terminal host too.

Create `~/.config/boxstep/identities.yaml` (under `$XDG_CONFIG_HOME` if set).
Use absolute workspace paths. For example:

```yaml
identities:
  dev:
    name: Demo Developer
    email: dev@example.org
  review:
    author: {name: Demo Reviewer, email: review@example.org}
    committer: {name: Demo Builder, email: build@example.org}
workspaces:
  /Users/me/projects: dev
  /Users/me/projects/reviews: review
```

The committer defaults to the author. Keep this file local. It takes names and emails only.
These are Git commit defaults. They grant no access and do not select an SSH key, sign
commits, or change which account authenticates a push.

    boxstep identity list
    boxstep identity preview --in "$PWD"
    boxstep identity preview --in "$PWD" --identity review

In the host, press alt+a and choose a role. If there are profiles, choose one or leave
the cursor on the first row to use the closest enclosing workspace default. Then choose
the folder. No matching default means the usual inherited environment. Plain shells
skip the picker. Without a config file the original flow is unchanged.

To inspect an existing instance, substitute its handle for `dev.2`:

    boxstep identity status dev.2
    boxstep identity preview dev.2
    boxstep identity preview dev.2 --identity review

To change the next launch, inspect the preview and use its revision:

    boxstep identity set dev.2 review --confirm REVISION

Restart the instance with `s` from its row. Setting a profile leaves the running
process alone. A changed profile blocks restart until confirmed. If a bound profile
is missing, restore it or explicitly set another. External sessions without the
launch markers show as unverified. See [the CLI contract](core/CARD.md#git-identity).

## Read from Go

With Go 1.22 or later and Python 3, from the repo root:

    go test -count=1 ./...
    go run ./cmd/boxstep-read -cli ./core/boxstep.py
    go run ./cmd/boxstep-read -cli ./core/boxstep.py sample 1

The last two read your current overview and one card. Replace `sample 1` with a handle and
number from the overview. Omit `-cli` to use the installed `boxstep`. No host is needed.
The command is a diagnostic, not a new wire format. The [CLI contract](core/CARD.md) still
owns both JSON shapes.

To see a thread survive its session without touching your own data, run
`go test -count=1 -v ./adapters/claude-code -run TestReaderAfterSessionEnd`.
It creates two linked threads through the real CLI in a temporary home, ends the
session, pins one thread and checks both directions of the dependency.

## Tests

    go build -o .boxstep-bin/identity ./cmd/boxstep-identity
    python3 -m unittest core/test_catalog.py core/test_identity.py core/test_inbox.py core/test_index.py core/test_threads.py core/test_answers.py core/test_ui.py adapters/claude-code/test_herdr_answers_guard.py adapters/claude-code/test_adapter.py adapters/claude-code/test_measure_hooks.py adapters/herdr/test_adapter.py adapters/boxstep/test_adapter.py test_install.py host/test_host.py

### Preview a portable role

Run `boxstep resolve role.json --profile direct --json` to inspect a local snapshot
and its standard revisions. Add `--harness NAME` to check required capabilities.
See the [file format and example](core/CARD.md#portable-role-preview).
This command leaves installed roles and running sessions untouched.

### Try a local consultation

Use two instances in the same named workspace. Find their handles with
`boxstep agents --json`. Run `./install.sh` with Go 1.22+ or build just the helper
from this checkout with `go build -o .boxstep-bin/consult ./cmd/boxstep-consult`.

In `~/.config/boxstep/consultations.json` (or under `$XDG_CONFIG_HOME`), list the
handles allowed to exchange messages in each workspace. For example, the two
participants below share the workspace `lab`.

```json
{"lab": ["one", "two"]}
```

From the current writer of `one`, choose a stable request ID and send the question.

```sh
echo 'Which unit should we use?' | boxstep consult send two units-1
```

From the current writer of `two`, even after a restart, read and answer it.

```sh
boxstep consult receive
echo 'Use meters.' | boxstep consult complete units-1 answer-1
boxstep consult ack units-1 units-1
```

Back in `one`, run `boxstep consult receive`, then `boxstep consult ack units-1 answer-1`.
A receipt only stops redelivery. Keep the same IDs and text when retrying.
No command starts or wakes an agent. Only an explicit proposal creates an operator
question. See the [mailbox contract](core/CARD.md#consultations) for discussion,
cancellation, versioned thread links and storage.

### Desktop preview

From the checkout, run `go run ./cmd/boxstep-desktop` with Go 1.22 or later.
Open the printed loopback URL in a desktop browser. The default demo reads
embedded fixtures only. Try following **Holds up** to a dependent card and
**Waits on** back to the original.

For a live view, put this checkout's `boxstep` on PATH (for example with
`./install.sh`) and run `go run ./cmd/boxstep-desktop --live`. Leave the TUI
running. Open the new URL, select a card, change the list in the TUI and press
**Refresh** in the browser. Selection follows the instance and thread number.
A changed or missing card is flagged. After 30 seconds the snapshot is marked
stale. A failed refresh keeps the last successful view.

The server binds a random port on 127.0.0.1. Keep the temporary URL private.
Ctrl-C in the launching shell stops the preview. The client only reads overview
and card data. It cannot rule, dispatch, attach to a terminal or run user-supplied
commands. The browser receives local thread text, so use a trusted browser profile.

The demo illustrates three observation gaps. A working status can lag a permission
prompt (BOX-24). A trust prompt before registration can leave no writer to observe
(BOX-25). A terminal title can repeat the session name (BOX-26). The client keeps
those labels separate and shows an unknown task until a source reports one.

### Follow a consultation

Try `go run ./cmd/boxstep-desktop` with no configuration. Open the printed
URL and choose **retention** under atlas or delta. Use the back link to
return to the same instance.

For live data, install the updated CLI and host. Set up the participant list
as described above. To let the operator read all eligible consultations in
the workspace named lab, put `["lab"]` in
`~/.config/boxstep/consultation-view.json` (or under `$XDG_CONFIG_HOME`).
This includes existing history. Remove the workspace to stop future reads.

* **TUI** · Alt+1 opens agents. Enter an instance, select a row under
  consultations and press Right. Left takes you back to the instance.
* **Desktop** · Run `go run ./cmd/boxstep-desktop --live` from an operator
  terminal. Select the exchange under either participant. Use Refresh to
  follow replies. Artifact references are displayed as text.

Reading a consultation does not acknowledge it or add it to the operator's
ready list. See the [isolated experiment](docs/consultations.md) for the
two-harness scenario and its limitations.

### Local Codex CLI

The [Codex adapter](adapters/codex/README.md) adds local Markdown roles and
portable JSON snapshots to the existing role picker. Preview hook setup with
`python3 adapters/codex/setup.py`. Setup and hook trust are opt-in. Running
`install.sh` alone leaves your Codex configuration untouched.

## Named agents

Use a roster member when you want to reuse a particular harness, role and optional
Git identity. With a locally configured Codex role called `review`, for example, run

```sh
boxstep roster set sentinel codex:review
boxstep roster list
boxstep roster show sentinel
```

In the terminal host press Alt+A, choose `@sentinel`, then a workspace. Each new launch
gets its own handle (`sentinel`, `sentinel.2`, ...). Restart an existing handle to
continue its work. The harness still owns permissions and execution.

Repeat `set` with `--identity NAME` to select a configured Git identity. Omitting that
option restores workspace or inherited attribution for future launches. The regular
role picker remains available for one-off choices. `boxstep roster remove sentinel`
removes the shortcut and leaves existing instances alone.
