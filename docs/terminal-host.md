# boxstep's own terminals: the design

boxstep is moving off herdr. It will host its own terminals: start the programs, keep them
running when the window closes, and draw them. This is the design the operator settled on
2026-12-11, in the order it was worked out: the objects, the parts that carry them, and the
stages it is built in. What exists so far is said in [`host/HANDOFF.md`](../host/HANDOFF.md).

Two reasons for the move: the operator wants to learn how a terminal program of this kind is
built, and boxstep should not depend this closely on another program.

## The objects

Roles, instances, sessions, threads and rulings stay as [`agent-model.md`](agent-model.md) has
them. Three things are new or changed.

**Terminal.** A program running on a pseudo-terminal the host owns: a shell, or an agent's
interface. It has an id the host gives it and never gives twice. It lives in memory: when the
host ends, the terminal ends, and so does its scrollback. Every terminal belongs to exactly one
workspace.

**Workspace.** A named container: a folder, any number of agents, and the operator's own
terminals. Its usual shape is one agent and one working terminal, the agent's interface and the
operator's shell side by side in one place; the first agent in a workspace is its main one. Work
with no agent is a workspace with no agent. Names are resolved inside the workspace. A workspace
remembers its folder and its agents, not its shells. The workspace replaces the link between a
terminal and an instance: a terminal is with an agent because they share a workspace.

**Client.** The window attached to the host. One at a time: a second window takes over from the
first.

Decisions that shape these:

| Decision | What was chosen |
|---|---|
| A real multiplexer or a view over another | Real: its own pseudo-terminals, its own screen model, detach and attach |
| Splits | None. One terminal fills the screen. Panes, if they come, are for looking, not typing |
| Where an agent's activity comes from | The harness's hooks, never the screen's text |
| What boxstep lists | Only what was started inside it |
| An agent started by hand in a shell | It joins that shell's workspace |
| A second agent in a workspace | Allowed. boxstep does not restrict; it reports and guides |
| What an agent may do with its workspace's terminals | Read them, not type into them |
| What counts as a ruling | A line the operator typed, or one boxstep's own view sent (as `g` does). A pasted line records nothing |
| Scrollback | In memory only |
| Mouse | Not in the first build |
| A status line | Yes: one reserved row. Its content is a presentation question, to be tried and revised |
| Viewers | A read-only viewer (markdown first) is a wanted follow-up; the design leaves room for a terminal that only shows |

### In the store

Built in stage 4: a `workspaces` record in `index.json` (name, folder, when first seen); a
`workspace` pointer on each session started in one and on its instance; a session's placement
names a terminal id; of terminals the store keeps only `terminal_seq`, the last id given. The
store holds no list of a workspace's agents: they are the instances that point at it.

Left for the cut-over (stage 6), because herdr's linked terminals still use them until then:
the `terminals` links go, and the index version becomes 2.

## The parts

```
 your terminal emulator
        |  keys in, bytes out
     client            thin: raw mode, pass keys on, write what comes back
        |  local socket, framed messages
      host             long-running, one thread around poll()
        |- input router    which keys are boxstep's, which go to the program
        |- PTY layer       starts programs on pseudo-terminals, reads and writes them
        |- parser          turns a program's escape sequences into operations
        |- screen model    the grid of cells each terminal would be showing
        `- renderer        the fewest bytes that make the client's screen match
        |
      store            the files boxstep has today, written by the Python core
```

- The **host** and the **client** are written in Zig and live in `host/`. Everything else stays
  Python (the core, the store, the hooks, the adapters) and talks to the host over its socket.
- The host starts on demand, the first time a client attaches. It is not a login service.
- The host is the only thing that knows what a terminal shows. The client keeps nothing, so a
  closed or lost window costs nothing.
- Terminals survive an upgrade of the host (`boxstep-host ctl upgrade`): it replaces itself in
  place, keeping the pseudo-terminals open and carrying each screen across as the bytes that
  redraw it. They do not survive a crash or a reboot.

## The stages

Each is its own pull request. herdr stays usable until stage 6.

| Stage | What it adds |
|---|---|
| 0. Measure | A hook logger, to learn whether hooks alone can say what an agent is doing (`adapters/claude-code/measure-hooks.py`) |
| 1. One terminal that survives | Host, client, socket. One shell that outlives the window |
| 2. The screen in memory | Parser and screen model: the host knows what a terminal shows, attached or not |
| 3. Several terminals | The host draws the client's whole screen, sending only what changed. Switching, a leader key, a first status line, looking back through the scrollback |
| 4. Workspaces | The workspace in the store and in the host; agents started in a workspace; `boxstep-host ctl`, the way the Python core asks the host things. Then, as its own pull request, an agent's activity from hooks, with the host's guess at an interruption |
| 5. Parity | Everything the herdr adapter does today, done by the host: go to a terminal, close it, read it, send an agent a line, open a terminal, start an agent |
| 6. Cut over | The herdr adapter and its plugins go |
| 7. Upgrade in place | The host replaces itself without losing terminals. Built before stage 6, which waits on real use of the host |

Presentation (what the lists, the status line and the keys look like) is designed after these,
as a whole.
