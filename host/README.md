# boxstep-host

boxstep's own terminal host, and the client that attaches to it. One binary, written in Zig.
The design is in [`docs/terminal-host.md`](../docs/terminal-host.md); this is stages 1 to 3 of
it: terminals that keep running when the window closes, a host that knows what each one's
screen shows, and several of them behind one window with a status line.

    boxstep-host attach              look through this terminal at the host, starting one if needed
    boxstep-host serve               run the host in the foreground, for debugging
    boxstep-host ctl WORDS...        one call to a running host; its answer is printed as JSON
    boxstep-host screen ROWS COLS    print the screen that the output on stdin leaves
    boxstep-host version

## A first session

    ./install.sh                     # builds boxstep-host and links it in ~/.local/bin
    cd ~/code/some-project
    boxstep-host attach

You should see your shell's prompt, with a grey strip at the bottom, the status row: the
workspace's name (the folder's), then your shell's name in brackets. Everything you type goes
to that shell, ctrl-c and ctrl-b included, as in any terminal. boxstep's own keys are pressed
with alt (option) held. Then:

1. alt+`c` opens a second terminal. The status row shows `  zsh [zsh]`, the one in view
   in brackets. alt+`q` and alt+`e` move between them, and alt+`b` goes back to the one you
   were on before.
2. Run something long (`top`) and close the window. Run `attach` again, from any terminal:
   `top` is still running. No key leaves the host: closing the window does.
3. `boxstep-host ctl workspace notes ~/notes` from any shell makes a second workspace and
   goes to it. alt+`1`, the agents list, is the way between workspaces.
4. With boxstep's hook registered (`adapters/claude-code/HANDOFF.md`), start `claude` in a
   terminal: the status row names it for the agent, with `○` before the name while it works
   and `●` when it is ready for you. alt+`1` lists it.
5. When a thread asks, the right edge of the row says `1`. alt+`n` shows it there
   (`dev #3 asked  <its title>  1/1`), alt+right opens that thread's card, and left brings
   you back. alt+`i` is the threads list: up and down, right into a thread, `k` to pin,
   `/` to find, left to leave. alt+`k` pins the agent in view: `◆` at the right edge, with a number after it when
   something of that agent's is ready. `?` there means the store could not be read:
   `host.log` says why.
6. `exit` in the last terminal ends the host.

When an agent launched or restarted by the host takes more than five seconds to
report its first session, the status row shows `●` and the agents list says
`waiting`. Use alt+`n` to select it and alt+right to check its terminal for a
folder trust prompt or another startup delay. The mark clears when the session
reports in or the terminal closes.

If the screen stays empty above the status line, the host is not hearing from the shell:
`boxstep-host ctl read 1` prints what the host has from it, and `host.log` in
`~/.local/state/boxstep` has anything the host complained of.

In `attach`, a key pressed with alt (option) held is the host's, and in a terminal no other
key is: ctrl-b goes to the program. alt+`/` is a prefix for a keyboard where alt is awkward:
press it, then the key; until that key the status row, or the footer of a screen boxstep
draws, names the keys that move you. Your
terminal emulator must send option as escape and the key (in iTerm2, "Left Option key: Esc+";
in Terminal, "Use Option as Meta key"). The table below shows the defaults.

| Keys | What they do |
|---|---|
| alt+`i` | the threads list, drawn over the terminal in view; left or escape, or alt+`i` again, leaves it for that terminal |
| alt+`1` | the agents list, the same way. Right or enter on an agent opens its view, and again there goes to its terminal, in whatever workspace; on a workspace with no agent, to its terminal |
| alt+`b` | back: the terminal you were on before. Again returns. From a list or a thread's card, the terminal you left. After a discuss sent you from a card to its agent's terminal, that card, once |
| alt+`q`, alt+`e` | the terminal before, the next one, in this workspace |
| alt+`n` | the next thing that is ready, on the status row; after the last, the count again |
| alt+right | go to the thing the row shows. With nothing on show the key is the program's |
| alt+`k` | pin, or unpin, the agent whose terminal is in view; in a list, the row under the cursor; on a card, its thread |
| alt+`c` | a new shell in this workspace, brought into view |
| alt+up | look back through what has scrolled away, half a window up; again, another. Then up and down a line, page up and page down half a window, left or escape to leave. Nothing reaches the program meanwhile. Not over a list or a card |
| alt+`?` or alt+`/` `?` | the keys page. Any key leaves it |
| alt+`v` | up from a terminal: an agent's view, on its first row; from a shell, the view of the agent you came through (else the workspace's first), on that shell's row; with no agent there, the agents list |
| alt+`x` | close the terminal in view. A box asks first, and opens on `back`: left, right or tab choose, enter selects, escape is `back`, and no other key does anything. The terminal before it on the row comes into view |
| alt+`r` | rename the shell in view, on the status row: enter sets the name, an empty one keeps the old, up or escape leaves. An agent's terminal has the agent's name, so there the key does nothing |
| alt+`s` | a new session for the agent in view, in its place, with its threads and its pin. A box asks first, as for a close. In a list it is the agent under the cursor. A shell has none |
| alt+`a` | a new agent, or a shell: what, then the workspace or the folder it starts in. Again leaves. The last row of the agents list, `new agent →`, goes there too |

In a list the bare keys are boxstep's (`BOX-14`). The row above the status row names the ones
that work on the row under the cursor, and a letter not named there does nothing:

| Keys | What they do |
|---|---|
| up, down, page up, page down | move the cursor a row, or half a window of rows |
| right, enter | into the row: a thread's card, an agent's view, a workspace's terminal |
| left, escape | clear what was typed to find; with nothing typed, leave the list |
| `k` | pin, or unpin, the row under the cursor |
| `s` | on an agent's row: a new session for it. A box asks first when one is running. You stay in the list |
| `/` | find, in a list that has rows: what is typed narrows the rows. A paste is text for that line, or nothing |

An agent's view (`BOX-13`) is the same list: `go to agent →` first, or `start agent →` for an
agent with no session, which starts it in its workspace and goes there; then its open threads,
then its workspace's shells under `terminals`. The keys are the list's, but `/`: there is no
find, and left goes up to the agents list, on that agent's row.

A thread's card (`BOX-15`) names its own keys on the row above the status row, and a key not
named there does nothing:

| Keys | What they do |
|---|---|
| up, down, page up, page down | move a line, or a screenful |
| right, enter | the next screenful; at the end, answer |
| `g`, `n` | on a go's question: go, no |
| `c`, `d` | at the end: discuss it, drop it |
| `k` | pin, or unpin, the thread |
| left, escape | back to where you came from |

On a line you type on, the arrows and letters are the line's: enter sends, up or escape
leaves it with what you typed kept. An answer can be given while the agent's session is in a
terminal here and it is not paused at a question of its own.

### Custom keybindings

Save `keybindings.yaml` under `$XDG_CONFIG_HOME/boxstep/` or
`~/.config/boxstep/`. The [complete example](src/keybindings.example.yaml)
lists every configurable action and its default. Keep just the entries you
want to override. The host checks for edits every half second while attached.
Help, prefix hints and footers follow the active map.

- `global` uses `alt+` chords. The prefix uses the same map without Alt on
  the second key. For instance, with `prefix: alt+m` and `agent: alt+j`,
  **Alt+M** then **J** does the same thing as **Alt+J**.
- `list` and `card` each use independent bare keys. A letter entered in a
  text field remains text. Navigation arrows, Enter, Escape and confirmation
  controls stay fixed.
- Set a binding to `none` to release it. An unclaimed Alt chord reaches
  the foreground program in a terminal. To reuse a default key, move or
  disable its original action in the same save. Swaps work in either order.
- The supported YAML subset uses one action per line, two spaces of
  indentation, simple or quoted values and space-separated `#` comments.
  Use lowercase a–z, digits or one of `/ ? . , ; - =`. Global actions except
  the prefix also accept `alt+left`, `alt+right`, `alt+up` and `alt+down`.
  Alt+Right also claims Alt+F because some terminals send the same bytes.
  The `go` binding still passes through when there is nothing to visit.
- An invalid file leaves the last valid map active, or the defaults at
  startup. Check the status line and `host.log` for a line number or the
  conflicting actions. The file limit is 16 KiB.

On macOS, Ghostty must send Option as Alt. If a chord types a symbol,
try `macos-option-as-alt = left` in Ghostty and use left Option. A shortcut
claimed by Ghostty or an outer multiplexer cannot reach Boxstep.

**Your own colors.** Copy `src/style.example` to `~/.config/boxstep/style`, change a color and
save: an open window follows within a second. Each name is one meaning, so `ready = #87d787` colors
the dot, the count and the section name at once. A name left out keeps its color, so a file of that
one line will do; with no file you get the example's colors. The status row names a line it can't
read. Your terminal shows the exact color when it says it can (`COLORTERM=truecolor`), else the
nearest of 256, where a small change may show nothing.

alt+`p`, alt+`t` and alt+left pass through by default. There is no key to detach: close the window.
Run `attach` again, from any terminal, and you are back where you were.

Terminals are grouped into **workspaces**: a name and a folder. The status line shows one
workspace at a time, its name first. The first workspace is the folder `attach` was run in.
More are made with `ctl`, which is also how the rest of boxstep talks to the host:

    boxstep-host ctl list                              # the workspaces and their terminals
    boxstep-host ctl workspace site ~/code/site        # go to "site", making it if there is none
    boxstep-host ctl workspace site ~/code/site -- vim # the same, with vim as its first terminal
    boxstep-host ctl open site -- htop                 # one more terminal in it
    boxstep-host ctl open site hidden -- htop          # the same, without bringing it into view
    boxstep-host ctl view 4                            # bring terminal 4 into view
    boxstep-host ctl read 4 50                         # the last 50 lines terminal 4 showed
    boxstep-host ctl send 4 'ls -la'                   # type into terminal 4 (no enter is added)
    boxstep-host ctl close 4                           # hang up on what runs in terminal 4
    boxstep-host ctl upgrade                           # the running host becomes this boxstep-host
    boxstep-host ctl agent 4 SESSION                   # note the agent session terminal 4 holds
    boxstep-host ctl status 4 SESSION working          # note what that agent is doing

After `zig build` the host that is running is still the old program. `ctl upgrade`, run from
the new one, swaps it in without closing anything: your shells, what is on their screens and
the window you are looking through all carry on. `install.sh` does both.

A terminal starts in its workspace's folder, with `BOXSTEP_WORKSPACE` and
`BOXSTEP_WORKSPACE_FOLDER` beside `BOXSTEP_TERMINAL` in its environment. A workspace goes when
its last terminal does.

`screen` is for looking at the screen model on its own:

    printf 'one\r\n\033[5Ctwo\033[1;1HX' | boxstep-host screen 3 20

## Build and test

Zig 0.17.1. With Zig installed, or with `pip install ziglang==0.17.1` and `python3 -m ziglang`
in place of `zig`:

    cd host
    zig build                 # makes zig-out/bin/boxstep-host
    zig build test            # unit tests, inside the Zig files
    cd .. && python3 -m unittest host/test_host.py    # the real binary, driven in a pseudo-terminal

`host/test_host.py` is skipped when the binary has not been built. It builds for Linux and
macOS; only Linux has been run.

## How it works

Five ideas carry it.

**A pseudo-terminal (PTY)** is a pair of file descriptors the kernel joins back to back. A
program on one end, the slave, believes it is on a terminal: it can ask for the size, switch
echo off, receive ctrl-c as a signal. Whoever holds the other end, the master, reads what the
program prints and writes what it should read as typing. A terminal emulator holds a master.
So does this host, one for each terminal.

**The host outlives the window** because it is not the window's child in any way that matters.
`attach` forks it into a session of its own, with no terminal, so the hang-up that closing a
window sends never reaches it. The shells are the host's children, on the host's PTYs.

**The host keeps its own copy of every screen.** Everything a program prints goes through a
parser into a grid of cells in the host's memory: the same work a terminal emulator does,
without the pixels. So the host knows what each terminal shows whether or not anyone is
looking, and whether or not it is the one in view.

**The host draws the client's whole screen.** A program's bytes never reach your real terminal.
After each round of work the host puts together a frame, the grid of the terminal in view
with the status line under it, and compares it with what it last sent the client. It sends
only the difference: after a keystroke a few bytes, after switching terminals most of a
screen. That is why switching, the status line and looking back need no special cases. They
are all just a different frame.

**The client is a pipe.** It puts your terminal in raw mode, so keys arrive as they are pressed
and nothing is echoed twice, switches to your terminal's alternate screen, and then copies:
keys to the host, bytes from the host to the screen. It keeps nothing.

The pieces are a pipeline:

    program -> PTY -> vt.zig -> screen.zig -> (frame) -> render.zig -> socket -> client -> your terminal
               bytes   parser    the model     loop.zig    the difference

What happens on `attach`, in order:

1. The client connects to the socket (`host.sock` in boxstep's state folder). If nobody
   answers it starts a host and tries again for two seconds.
2. It says which colors its terminal can show (`colorsOf` in `look.zig`) and sends its window's
   size. The host gives every terminal that size less the status line's
   row, and opens the first terminal if there is none.
3. The client goes raw, switches to the alternate screen, and both sides sit in `poll`: the
   client on your keys and the socket, the host on the socket and every PTY.
4. Keys travel as `input` messages. The host writes them to the PTY of the terminal in view,
   except a key with alt held, the prefix and the key after it, which it acts on itself.
5. When anything in view may have changed the host renders: frame, difference, `output`
   messages. A client that has just attached knows nothing, so its first render is the whole
   screen.
6. A few times a second the client compares its window's size to the last it sent, and sends
   a `resize` when it changed.
7. When the host says `bye` (another window attached, or its last terminal closed) the
   client switches off what the host switched on in your terminal, leaves the alternate
   screen, and exits. A closed window just looks like a hang-up from the client.
8. When a terminal's program exits the terminal goes, and the one before it in its workspace
   comes into view, or else the one after. When that was the workspace's last, you are where
   back goes, or on the agents list if that is nowhere. When the last terminal of all goes the
   host says `bye`, removes its socket and exits. Closing one with alt+`x` hangs up on its
   program and takes it off the screen at once; a program that has not ended 5 seconds later
   is killed.

A call (`ctl`) is a second kind of connection to the same socket. Whatever connects says who
it is by its first message: a `call` gets one `answer` or `refused` back and is hung up on;
anything else is a client, and takes the window over from the one before. So the poll list
is the listener, the client, the callers that have not finished saying their call, and the
PTYs.

**An upgrade** rests on one fact about Unix: when a process runs a new program (`exec`), it
stays the same process. Its memory is replaced; its open files are not. A shell on a PTY
neither knows nor cares what program holds the other end, only that something does. So:

1. The old host writes what it knows to `host.resume`: the workspaces, each terminal's id,
   process and descriptor number, and for each screen the bytes that redraw it (`carry.zig`:
   the scrollback, the grid, then the cursor and modes, as a program might have printed them).
2. It starts the new program once on the side, `serve check FILE`, which reads the file and
   exits. If that fails, the upgrade is refused and nothing has changed.
3. It marks the socket, the client's connection and every PTY to stay open, and `exec`s the
   new program as `serve resume`.
4. The new host reads the file, builds each screen by feeding those bytes through its own
   parser, and carries on in the poll loop. It knows nothing of what the client's window
   shows, so its first render draws everything, which is the renderer's ordinary case.

No memory layout crosses over, only text, numbers and terminal output, so the two programs
can differ as much as they like inside.

## Reading order

| File | What it is | Lines to look for |
|---|---|---|
| `src/proto.zig` | The messages on the socket: one byte of kind, four of length, then the payload | `Decoder`: bytes arrive in any pieces, so it collects until a whole message is there |
| `src/pty.zig` | Starting a program on a PTY | `spawn`: `posix_openpt`, `fork`, `setsid`, open the slave, make it the controlling terminal, `dup2` onto 0, 1 and 2, `execve` |
| `src/vt.zig` | The parser: bytes into "print this", "run this control code", "this sequence with these numbers" | The comment at the top lists the five kinds. `step` is the state machine; `inCsi` collects a sequence's numbers |
| `src/screen.zig` | The screen model: two grids of cells, the cursor, the scrollback, the modes | `print` (the delayed wrap at the last column), `index` and `scrollUp` (how a line reaches the scrollback), `csiDispatch` (the table of what each sequence does) |
| `src/render.zig` | Makes a real terminal match a frame, sending only what differs | `render`: the loop over rows, then the modes, then the cursor. The tests under it use a second screen model as a stand-in for the real terminal |
| `src/loop.zig` | The host: one thread around `poll` | `serve`'s loop; `onCaller` (a client or a call); `onInput`, `held` and `bare` (boxstep's keys); `Workspace`, `open` and `close`; `call` (what `ctl` can ask); `draw` (how a frame is put together) and `statusLine`; `lookBack` |
| `src/keys.zig` | Every key boxstep takes | `held` (a key with alt, or after the prefix) and `bare` (a key inside a screen boxstep draws); the keys page's words |
| `src/row.zig` | The status row, a line that takes its place, and a footer's line of keys | `draw`, `line`, `entries` |
| `src/page.zig` | The keys page | `draw` |
| `src/look.zig` | How what boxstep draws looks: what draws says a meaning, and this gives the color and weight for the window | `Look`, the meanings; `Palette`; `plain` and `colored`; `paint`, called once a frame from `draw` in `loop.zig` |
| `src/style.zig` | The operator's style file, read into a `Palette` | `read`; `readStyle` in `loop.zig` looks at the file and says what was skipped |
| `src/list.zig` | A list the host draws: sections of rows, a cursor that stays on a thing, find. It does not know which list it draws | `Model`, `State`, `draw`, `footer`, `move`, `typeIn`; `threadsModel` and `agentsModel` in `loop.zig` fill it |
| `src/ctl.zig` | `boxstep-host ctl`: sends one call, prints the answer | |
| `src/carry.zig` | A screen as the bytes that redraw it: the parser run backwards | `write`, and the order at the top. Its tests carry a screen into a fresh one and require them equal |
| `src/handover.zig` | The file one host leaves for the next | The format's rule at the top; `handOver` and `takeOver` in `loop.zig` are the two ends |
| `src/client.zig` | The client | `rawMode` and `restore`, `startHost` (the double fork), `attach`'s loop |
| `src/width.zig` | How many columns a character takes | |
| `src/sys.zig` | Paths and the few libc calls the rest needs | Why `Termios` is its own type, and why the ioctl numbers are written out |
| `src/main.zig` | The command line | |

## Adding to it

**Something new on screen.** Draw it with `look.of(<its meaning>)`, never with a color or a
weight. The six meanings are the operator's (`BOX-19`): one that fits none is a question for him.

**A color of its own for something.** Add a field to `Palette` in `look.zig` and its line to
`src/style.example`: the field's name is the name in the style file. The names are the operator's
(`BOX-20`), and in `core/CARD.md`.

**A key.** The map is the operator's (`BOX-18`): a key is added there first. Then add it to
`Key` and `letter` in `keys.zig`, and a case to `held` in `loop.zig`. If it changes what is in
view, set `self.dirty = true` and the next render does the rest. A key that works from
anywhere also goes in `named` in `keys.zig`, which is the keys page. Add a row to the table
at the top of this file, the key to `core/CARD.md`, and a test in `test_host.py`.

**A call for `ctl`.** Add a case to `call` in `loop.zig`: check the words, do the thing through
the same functions the keys use (`open`, `view`), write the JSON answer into `out`, and return
`null`, or return the reason as a sentence to refuse. `ctl.zig` needs no change: it sends
whatever words it is given. Add a line to the usage text in `main.zig`, the call to
`core/CARD.md`, and a test in `test_host.py` (the `ctl` helper there). If the Python core is to
use it, it goes through `adapters/boxstep/adapter.py`.

**Something the host must remember across an upgrade.** Anything new in `Host`, `Workspace`
or `Term` is forgotten by an upgrade unless it is written down. Write it at the very END of
the file in `handOver`, after the last terminal (for something per terminal, one field for
each, in the terminals' order), and read it in `takeOver` only if the file goes on that far.
Then a new host can still take over from the version before it, whose file simply stops
sooner. A change that can't be made that way needs a new format name in `handover.zig` and
code that reads both. Something new in the
screen model goes in `carry.zig` instead, with a round-trip test.

**What an agent is doing.** It arrives, it is not read off the screen: the harness's hooks
run `boxstep hook`, which calls `ctl status`. The host adds one thing, in `Term.guess`: what
a key it carries says when no hook will. To change a guess or add one, change that function
and its tests in `test_host.py` ("what an agent is doing").

**Something on the status row.** `statusLine` in `loop.zig` says what is on it and `row.zig`
lays it out: `draw` fills one row of cells, the right edge first and the terminals in the room
that leaves. A key of boxstep's own is added in `keys.zig` and acted on in `held`.
It is drawn like any other row, so there is nothing else to do.

**What is ready for the operator.** The host learns what the store holds from
`boxstep overview --json`, run as a child with its output in a pipe the loop watches (`start`,
`hear`, `tick`, `endAsk`), every two seconds and at once after a change: a stand-in for a
`ReadyChanged` event the store does not send yet. It never reads a store file. What an agent's
session is doing is the host's own (`wordOf`), and `things` puts the two together in the
order the row steps through them. A change the operator makes with a key (`pin`, `seen`) is a
run of `boxstep` too (`change`), one at a time, never ended early, and an answer asked for
before a change is not used (`gen`).

**A sequence the host does not know.** A program draws wrong, and the cause is a sequence
`screen.zig` ignores.

1. Find it: record the program's output (`script -qf out.raw`) and look at it with
   `boxstep-host screen ROWS COLS < out.raw`.
2. Write the test first, in `screen.zig`, in the style of the ones there: feed the bytes,
   expect the rows.
3. Add the case to `csiDispatch`, `escDispatch` or `setMode`. If it is a setting that changes
   what the real terminal sends back (a mouse mode, say), add a field to `Modes`, a line to
   `render` that passes it on, a line to `render.reset` that switches it off, and a check in
   the renderer's tests.

## Patterns to follow

- **One thread, one `poll`.** Anything new the host must wait on is another entry in the poll
  list and a function that handles it. No threads, no locks.
- **Change the model, mark it dirty, let `draw` draw.** Nothing but `render` writes escape
  sequences for the client's terminal.
- **Every write finishes.** Use `sys.writeAll`; a bare `write` may take part of what it is given.
- **Everything on the socket is a framed message.** A new thing to say is a new `Kind` in
  `proto.zig`, with a test there. Unknown kinds are skipped, so old and new can talk.
- **Memory is asked for in few places.** Buffers for messages and paths are fixed and live in
  the structs that use them. The allocator is used for a terminal and its grids, for each line
  kept in the scrollback, and for one frame and its bytes at each render. Running out is
  handled where it happens: a line is not kept, a render is skipped, a terminal is not opened.
  Nothing aborts.
- **libc through `std.c`,** and through an `extern` in `sys.zig` where the standard library has
  no name for a call or has the wrong shape for it. Say why next to the `extern`.
- **A behaviour gets an end-to-end test** in `test_host.py`, named for what the operator would
  see. Its `Window.screen()` gives the text a window shows. A pure function gets a `test`
  block beside it.
