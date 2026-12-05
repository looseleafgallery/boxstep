# boxstep

The decision inbox: where sessions put the questions and goes they need from the operator, and
where the operator reads and answers them.

It owns the app, the shapes that go in and out of it, and the store. What a session should do with
it, and when, is not decided here; whoever uses it decides that.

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
| `adapters/herdr/inbox/` | herdr plugin `signal426.inbox`, which opens the pane as a popup |
| `adapters/herdr/pick/` | herdr plugin `signal426.pick`, the agent picker, which shows each agent's open count |
| `core/ui.py` | `boxstep ui`, the full-screen view: agents, terminals (with a key for a new one), each with a jump to its pane, and the threads that wait on the operator |
| `adapters/herdr/ui/` | herdr plugin `boxstep.ui`, which opens `boxstep ui` |
| `adapters/herdr/adapter.py` | herdr as a surface: where a session is shown, and each agent pane's status |
| `adapters/claude-code/adapter.py` | Claude Code as a harness: its hook input as session events |
| `adapters/herdr/agent-focus.sh` | jumps to the pane running a named session |
| `adapters/claude-code/herdr-answers-guard.py` | Claude Code hook that keeps sessions from writing answers |

Lists and cards are stored in `~/.cache/herdr-inbox` (or `$XDG_CACHE_HOME/herdr-inbox`), the index
in `~/.local/state/boxstep` (or `$XDG_STATE_HOME/boxstep`). Nothing outside this repo reads or
writes their files: use `herdr-inbox-ingest` and `boxstep`.

Code that names a multiplexer or an agent harness belongs under `adapters/`. `core/` still calls
herdr and reads Claude Code's session id in a few places; those move out in later steps.

## Install

    ./install.sh
    ./check.sh

`install.sh` makes these, and changes nothing that isn't its own:

- `~/.local/bin/boxstep`, `~/.local/bin/herdr-inbox-ingest` and `~/.local/bin/herdr-agent-focus.sh`
- `~/.claude/hooks/herdr-answers-guard.py`
- the herdr plugins `signal426.inbox`, `signal426.pick` and `boxstep.ui`, when herdr is installed

A link or plugin that points somewhere else is left alone. To take one over from a checkout these
files used to live in, name it: `./install.sh --replace-from <that checkout>`, as often as needed.

Not done here, because it belongs to the machine's own setup: key bindings for the plugins and the
jump script, registering the two hooks in Claude Code's settings (the entries are in
[`adapters/claude-code/HANDOFF.md`](adapters/claude-code/HANDOFF.md)), and installing `fzf` and `jq`
for the picker. Until the index hook is registered the index stays empty, and the picker shows
each pane by its title.

The links point into this checkout, so a pull installs the new version, and checking out a branch
without a file removes it.

## Tests

    python3 -m unittest core/test_inbox.py core/test_index.py core/test_threads.py core/test_answers.py core/test_ui.py adapters/claude-code/test_herdr_answers_guard.py adapters/claude-code/test_adapter.py adapters/herdr/test_adapter.py test_install.py
