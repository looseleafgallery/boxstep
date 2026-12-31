# Decision cards

The format the herdr inbox reads, and the contract between whatever produces cards (a source) and
the pane. Any inbox can feed the pane by writing cards in this format through `herdr-inbox-ingest`.

## Sources

One cache folder per source, under `~/.cache/herdr-inbox` (or `$XDG_CACHE_HOME/herdr-inbox`):

| Source | Written by | Folder |
|---|---|---|
| default | `herdr-inbox-ingest <out_dir>` | `herdr-inbox/` |
| named, such as `personal` | `herdr-inbox-ingest --source personal <out_dir>` | `herdr-inbox/personal/` |

- A source name is lowercase letters, digits, `-` and `_`, up to 32 characters. `answers` is
  reserved.
- The pane shows every source it finds. With more than one, each card's meta row leads with its
  source, and the default source is labelled `default`.
- A machine shows a source only if something on that machine writes it. Keep a context's cards on
  that context's machines: never ingest work cards on a personal machine.

Each source folder holds:

| File | Written by | Holds |
|---|---|---|
| `cards.json` | ingest | `{written_at, writer, cards: [card, ...]}` |
| `last_error.json` | `ingest --error` | `{at, message}`, the last failed refresh; a later good refresh deletes it |
| `answers/<id>.json` | the pane | an answer draft, below |
| `answers/applied/`, `answers/failed/` | the source's applier | drafts it has handled |

## Producing cards

Write one file per card, `<out_dir>/decisions/<id>.json`, then run ingest on `<out_dir>`. The file
name is the card's id: 1 to 200 of `A-Z a-z 0-9 _ - . ~ : @ +`. Pass `--empty` when there are no
cards, and `--error "<message>"` when the query failed, so an empty inbox is never mistaken for a
broken one.

Send open cards. Ingest keeps a card that stops appearing, or comes back closed, for 24 hours as
closed, then drops it.

### An agent's Waiting on you list

An agent's list is the open threads of its instance, which `boxstep` keeps (see "The index and
threads" below). These commands are the older way in, kept for the sessions that use them.

An agent pipes its whole list of open items as a JSON list:
`herdr-inbox-ingest --agent <name> --stdin`, `[]` when none are open. `<name>` is the session's
name, up to 26 characters, with no dot. Agent lists never notify.

- A session `boxstep` has indexed reads and writes its own instance, whatever `<name>` it gives.
  It must be the instance's writer; otherwise the write exits 3 and names the writer.
- Any other caller, such as a script with no session, gets the instance whose handle is `<name>`,
  made on first use. Nothing checks that such a caller is the writer, so a script can still write
  into an instance whose writer is running, as it always could.
- A new number becomes a thread. An open number left out is done, with the outcome "closed by
  list".
- `agent-<handle>/cards.json` in the cache is a view `boxstep` derives after every change, for the
  pane: its `writer` is `boxstep`, and it is never read back as truth. A handle longer than 26
  characters has no view.

Keep the call a plain pipeline, such as `jq -nc '[...]' | herdr-inbox-ingest --agent <name> --stdin`
or `printf '%s' '<json>' | ...`. The answers guard (`adapters/claude-code/herdr-answers-guard.py`) refuses
any command that names the inbox and that it can't parse, such as a python heredoc that also
writes files. That refusal is about the command's shape, not about ingest.

`herdr-inbox-ingest --agent <name> --list` reads the list without writing. It prints the open
items as the JSON list `--stdin` takes, so they can be sent again unchanged, and on stderr the next
free number, when the list was written and by which session. A successful write prints the next
free number too. There is no separate `herdr-inbox` read command.

The numbering rule doesn't rest on the agent's memory:

- An item's `id` is its number, as a string: `"3"`.
- A number can't be used twice. A new item must be above the highest number the instance has
  used, even after the session restarts.
- An open item's content can't change under its number through a list. `boxstep propose --thread`
  revises one the operator has not ruled on.
- Either refusal exits 3, writes nothing, and names the next free number.
- The view records the session that last wrote as `session_id`.
- Each number keeps the SHA-256 of its headline (`boxstep item-hash`; `item_hashes` in the view):
  `question`, else `action`, with surrounding quotes stripped, whitespace collapsed and case
  folded. A number's hash is set once and kept after the item closes and drops out of the list, and
  `--adopt` carries it over, so an answer given by number can be traced to the text it answered.

The pane shows the focused pane's agent by default, from its `agent-<name>` source only. `t`
switches to every source. The header gives the list's age without warning about it. It warns when
the list was written by an earlier session than the one in the pane, when the agent is working,
and when no session of that name is running. `a` doesn't answer agent items. `y` copies
`answer_with`, else `go <n>` or `<n>: `, to type in the agent's session.

Two keys talk to the agent for you, through `herdr agent prompt` to its pane. Only the item number
comes from the card, so card text never becomes a prompt. The agent stays the only writer of its
list:

- `d` asks for `y` to confirm, then submits `drop #<n>: ...`. The agent closes the item without
  acting and rewrites its list.
- `c` submits `discuss #<n>: ...`, asking the agent to re-explain the item from scratch, and
  focuses its pane.

herdr refuses both while the agent is blocked on a prompt of its own, and the pane says so. What
happens when the agent is mid-turn has not been seen live yet.

## Card fields

Every field is optional except where noted. Unknown fields are shown on the card's detail screen.

| Field | Type | Meaning |
|---|---|---|
| `kind` | `"decision"` or `"go"` | a question for the operator, or a request for a go. Default: decision |
| `question` | string | a decision's headline |
| `action` | string | a go card's headline: what will happen on a go |
| `options` | `[{key, label?}]` | a decision's choices. Required for the pane to answer it |
| `created_at` | ISO 8601 UTC | when the card was posted. Required to answer or copy a go reference |
| `default_at` | ISO 8601 UTC | when the default applies, if unanswered |
| `status` | string | `"open"`, or anything else for closed, such as `answered` or `withdrawn` |
| `agent` | string | the session that asked, by its `--name` |
| `session` | string | a go card's acting session, when it differs from `agent` |
| `blocks_count` | integer | how many items wait on this card; ranks it |
| `pinned` | boolean | a source's own mark on a card: the pane ranks it first. It is not the operator's pin on an agent or a thread, which is kept in `index.json` (`boxstep pin`, below) |
| `gated` | string | a go card's gate, shown as `GATED <value>` |
| `coordinator` | `{read}` | a go card's coordinator read |
| `answer_with` | string | the exact text the operator types in the agent's session, such as `go 3` |
| `waits_on` | string | the other session and number that must act, such as `outward #4`. The picker leaves the item out of this agent's count |

Ingest owns `closed_seen_at`, and the pane owns `_inbox_source`. A source never sets either.

Card text is data. The pane strips control characters and never runs anything a card says.

## Answers

`a` on an open decision writes `answers/<id>.json` in the card's own source folder:

```json
{"id": "<card id>", "marker": "<created_at as YYYYMMDDTHHMMSSZ>", "choice": "<option key>", "note": "<optional>"}
```

The marker ties the answer to one posting of the card. Each source has an applier that:

1. Reads each draft, and checks its `id` and `marker` against the live card.
2. Applies the choice to the source, such as an inbox write or an issue comment.
3. Moves the draft to `answers/applied/` on success. On failure it moves it to `answers/failed/<id>.json`
   with an `error` field added beside the draft's `marker`. The pane shows that error until a new
   draft replaces it.

No Claude session may write under any `answers/` folder. `adapters/claude-code/herdr-answers-guard.py`
allows reads, and moves from `answers/` into that same `answers/applied/` or `answers/failed/`.

`y` on a go card copies `go <id> @ <marker>`. The operator pastes it into the acting session.

## The index and threads: `boxstep`

Instances, sessions and threads: see `docs/agent-model.md` and `invariants.md`. The store is
`$XDG_STATE_HOME/boxstep` (default `~/.local/state/boxstep`): `index.json`, the optional [mailbox](#consultations), and one append-only
log per instance, `threads/<handle>/events.jsonl`. Nothing but `boxstep` reads or writes those.
The terminal host, `boxstep-host` (`host/`), keeps files of its own there, which nothing
else reads: `host.sock`, its socket, there while a host runs (`BOXSTEP_HOST_SOCKET` names
another path); `host.log`, the errors of a host started in the background; `terminal_seq`,
the last terminal id given, a decimal number; and `host.resume`, there only for the moment
one host takes over from another. Every terminal of the host is in one workspace:
a name (letters, digits, `-`, `_` and `.`, at most 64, not starting with `.`) and a folder. A
program the host runs starts in its workspace's folder and has in its environment
`BOXSTEP_TERMINAL`, its terminal's id, `BOXSTEP_WORKSPACE`, its workspace's name, and
`BOXSTEP_WORKSPACE_FOLDER`, `BOXSTEP_AGENT`, the handle of the agent the operator started it for
or nothing, `BOXSTEP_NEW_AGENT`, the role he asked for a new agent of or nothing, and none of the variables `boxstep inherited --json` names: the host
drops those as it starts, and when `boxstep` does not say within two seconds it writes so to
`host.log` and starts with them. The host answers a program that asks what its terminal is
(`ESC [ c`: a VT220 with colour), whether it is well (`ESC [ 5 n`) and where the cursor is
(`ESC [ 6 n`); any other question goes unanswered. `boxstep-host attach` shows the host's terminals in the
terminal it is run in, one at a time with a status line under it, starting a host when none
runs; a host's first workspace is the folder it was started in, named for it. Closing the
window leaves it with everything still running; no key does. In a terminal every bare key
goes to the program, ctrl-b included. A key pressed
with alt held is the host's, when escape and the key arrive in one read: `i` shows the threads
list and `1` the agents list, and pressed again there each leaves; `b` goes back to the
terminal the operator was on before, and pressed again returns (from a list it goes to the
terminal he left; a list or a closed terminal is never where it lands); `q` and `e` show the
terminal before and the next one in the workspace, going round at the ends; `n` shows the
next thing that is ready on the status row, right-arrow (as `ESC [1;3C`, `ESC ESC [C` or
`ESC f`) goes to the thing on show and is the program's when none is, `k` pins or unpins the
agent whose terminal is in view; `c` opens a shell in the workspace in view, last there, and
shows it; up-arrow (as `ESC [1;3A` or `ESC ESC [A`) starts looking back through what has
scrolled away, half a window up, and pressed again goes another; `?` shows the keys page,
which any key leaves; `v` goes up from a terminal: from an agent's to that agent's view, on
its first row, and from a shell to the view of the agent the operator came to it through, or
else of the first agent of its workspace, on that shell's row, or with no agent in the
workspace to its row in the agents list. `v` does nothing in a list, a view or a card. `x`
asks to close the terminal in view, `r` renames the shell in view on the status row, `s` gives
the agent whose terminal is in view a new session (below) and does nothing in a shell, and `a`
opens the list a new agent is chosen from; again leaves it. alt+`/` is a
prefix: the key after it acts as if alt were held, a key that is none of these is dropped,
and until that key the status row, or over a list, a view, a card or the keys page the
footer, reads `? keys   i threads   1 agents   n next   b back`, with `n next` only when
something is ready and `b back` only when there is a terminal to go back to. Every other key, escape by itself, alt+left and any other alt key included, goes to
the program. While looking back the status row reads
`looking back   ↑↓ line   PgUp PgDn page   ← back` and no key reaches the program: up and
down move a line, page up and page down half a window, left or escape leaves, and so does
reaching the newest line. A list is
drawn by the host over the terminal in view, which stays the one in view under it: the status
row says `threads` or `agents`, the row above it is the footer, and there is one list
at most. The footer names the keys that work on the row under the cursor and no other, such
as `↑↓ move   → open   ← back   k pin   s restart   / find`: `k unpin` on a row that is pinned, no
`k` on one that can't be, `s restart` on an agent's row, `s start` when it has no session and no
`s` on any other, no `/ find` in an agent's view, `← back` alone in a list with no rows,
`← clear` while the list is narrowed, and while he types to find
`type to find   ↑↓ move   → open   ← clear`. A key that does not fit is left off whole, from
the end. The threads list is every thread of `overview --json`, each in one section:
`◆ pinned` (every one with a `pinned_at`, in the order pinned), `ready for you` (`asked`),
`ruled, not done` (`ruled`), `held up` (`blocked`, which reads `asked` on its row) and
`closed today` (`done` and `dropped`). A row is `<agent> #<number>`, `go` or `ask`, the
title, then the state and how long the thread has been in it (`asked 14m`, and `<1m` under a
minute); a closed thread is quiet unless its outcome is pinned and not yet seen. The agents
list is every agent of `overview --json` and every terminal whose session the store does not
name, in `◆ pinned`, `ready for you` (its word is `asked`, `paused` or `ready`) and
`the rest`, and then `no agent`, a row for each workspace none of whose terminals holds a
session, and last the row `new agent →`. An agent's row is its name, its terminal's title (`no session` for an agent with
none, `not here` for one whose session is in no terminal of this host), its word and how
long, its workspace, and `here` when the list is drawn over its terminal. A section with no
rows is not shown, and inside every section but the pinned one the rows are oldest first,
in the order the status row steps in. Up and down move the cursor a row, page up and page
down half a window. Right or enter goes into
its row: a thread's card opens, an agent's view is drawn, and a workspace's terminal comes
into view. `k`, or alt+`k`, pins what the row stands for or
ends its pin; on a thread pinned only through its agent it ends the agent's pin. It does
nothing on a closed thread that is not pinned, on a session the store does not name, on a
workspace's row, and until the store has said how the last change came out. `/` starts
a find line, and what is typed there narrows the rows, a thread by its agent or its title
and an agent by its name or its workspace, and a name typed whole puts the cursor on its
row whatever else matches; what is pasted into a list is text for that line, or nothing,
and what is pasted over the keys page or while looking back is nothing: a paste is never
keys. Left or escape clears what was typed, and with nothing typed leaves the list, as
the list's own key does, for the terminal it was drawn over; going anywhere else leaves it
too. A turn that ends while a list is drawn over its agent's terminal leaves that agent
`ready` until the list is left. An agent's view is the same list with that agent's rows,
drawn the same way, and the status row says the agent's name.
A new agent starts with the role and place lists, `new agent` on the status row. The first has the roles of
`boxstep roles --json` under `role` and then `shell`, a shell with no agent. When identities are configured, right on a role first opens
`Git identity`, with the workspace default or inherited environment first and then the
named identities. Right chooses, left goes back. A shell skips this step. Next is
`start <role> in`, or `start a shell in`: the host's workspaces, each with its folder, the
one in view marked `here` and under the cursor, and then `another folder →`. That is the
home folder, its path at the right of the first line: `start <role> here →`, then its
`folders`, by name, without those whose name begins with `.`; right goes into one. Right on
a workspace or on `start <role> here →`
runs what `boxstep launch --role <role> --in <folder> [--identity NAME] --json` says, in that workspace, or in
the one of that folder, made when there is none, and shows its terminal as for an agent
started again; a shell opens at once. The footer says `→ start` there. Left goes up a folder,
from the home folder to the workspaces, then through any identity selection to the roles, then to where they were opened from. Its first line is the agent's
name and, at the right, its workspace, followed by `no session` for an agent with none or
`not here` for one whose session is in no terminal of this host. Its first row is
`go to agent →`, the terminal's title, and the agent's word and how long, and right or enter
on it shows the agent's terminal. For an agent with no session it is `start agent →`, with
`no session` or how long it has asked, and right or enter starts the agent: the host runs what
`boxstep launch <handle> --json` says, in the agent's workspace, made again when it had gone.
An agent that has been in no workspace goes in the one whose folder it ran in, else in a new one
named for that folder. Its terminal is shown once its program has run a moment and while the
view is still drawn; until then the view stays. One that does not start leaves it too, and the
footer, or the status row over a terminal, says `<name> did not start: ` and why until the next
key. `s` on an agent's row in the agents list or on the first row of its view, alt+`s` there or in
its terminal, gives it a new session. With none it is started as above, at once, and its terminal
is not shown. With one, a box asks `restart <name>?`, says `it is working now`, `it is paused
now`, or `it may be working` when the host only guesses its status, and opens on `back`. On
`restart` the host asks `boxstep launch <handle> --again --json`, hangs up on the terminal's
program, killing what has not ended in 5 seconds, and once its processes are gone runs what that
said in the same terminal, which keeps its place on the row and in the lists and has a new id.
What the operator looks at does not change. Refused, or not answered, it ends nothing and says
`<name> goes on, not restarted: ` and why; a new program that fails at once says
`<name> ended and did not start again: ` and why. An upgrade waits until the new session has
been heard of, 5 seconds at most. It does nothing for a session the store does not name. An agent whose session is in no terminal of this
host has no first row: it runs somewhere else, and is not started twice. Then come
its threads, each row as in the threads list with `#<number>` alone: `ready for you` (`asked`,
oldest first, then its outcomes that are pinned and not yet seen), `ruled, not done` and
`held up`; a closed thread is not there, and a pin moves no row. Last is `terminals`, a row
`<name> →` for each terminal of its workspace that holds no session, which right or enter
shows. The view opens on its first row. `k` pins or unpins the agent on the first row and the
thread on a thread's row, and does nothing on a terminal's; there is no find. Left or escape
goes up to the agents list, on this agent's row, with what was typed to find there as it was.
A card opened from the view comes back to it, as to a list. With no row at all it says
`not here, and no open threads`. A thread's card is drawn by the host over the terminal in
view, as a list is, and there is a card or a list, never both: the status row says
`threads`. Its first line is `<agent> #<number>`, `go` or `ask`, and at its right the
thread's state and how long (`asked 14m ago`, `you ruled <1m ago`). Under a rule come the
title, a decision's options by their keys, what the agent wrote (`context` as it is, another
field after its name), what was added since, and last a line for each fact there is:
`holds up`, `held by`, `version` past the first, `recorded` (the operator's line as the store
has it), `sent`, `outcome` and `reason`. Nothing is cut: lines wrap, at 77 columns at most.
Up and down move a line, page up and page down a screenful, and right or enter the next
screenful while lines are left below. The row above the status row names the keys that work
now. Only at the card's end, and only while the thread is `asked` and the terminal that
holds its agent's session is in this host and not `blocked`, are three more offered: right
or enter answers, `c` discusses, `d` drops. A go is answered by `g` or `n` and nothing
else. An ask is answered, and a discuss worded, on a line that takes the rows it needs:
enter sends it, up or escape leaves it, and what was typed is kept until it is sent or the
host ends or is upgraded. Enter on an empty answer does nothing, and on an empty discuss asks for the fixed
request. A drop is asked in a box that opens on `back`. `k` pins or unpins the thread
wherever the card is, but for one that is closed and not pinned. A paste is text for the line
that is open, and nothing when none is. To send, the host runs `boxstep line` for the version on
the card and types the line it gives, with its enter, into the terminal that holds the session
it names; when `boxstep` refuses, has not answered in 5 seconds, or that terminal is gone or
`blocked`, nothing is typed and the status row says `nothing sent: <why>` until the next key.
Only the agent's prompt hook records it. Until the store shows that, the card says `sent`
with the line and a list's cursor counts the thread as answered; when the agent has not been
working for 5 seconds and the thread still asks, the answer is offered again. After a discuss
the agent's terminal comes into view. The card is what `boxstep card` says, asked when it is
opened and again when the thread's row in `overview --json` differs; a new version is shown
from its top, with a sentence on the status row. When it can't be read the card says
`not known: host.log says why`, and `host.log` gets `boxstep card <handle> <number> --json
<how it ended>: <the last line it printed>`. A card that shows the outcome of a thread that is
pinned and not yet seen makes it seen: the host runs `boxstep seen`, and the status row says
so. Left or escape goes back to the list the card was opened from, with the cursor on its
row, or on the next row that asks when that thread no longer does; opened from the status row
over a terminal, it goes back to that terminal, as alt+`b` always does. Going anywhere else
closes the card too. While a window is
attached the host runs `boxstep overview --json` every two seconds, at once after a change it
asked for, and when an agent's status changes: that output is the only way the host learns
what the store holds. When it can't be read (it exits non-zero, can't be run, prints
something else or another `version`, or has not finished after 10 seconds, when the host ends
it) the right edge of the status row shows `?` until it can, and the host writes
`boxstep overview --json <how it ended>: <the last line it printed>` to `host.log`, once for each
new reason. With no answer yet a list has no rows and says nothing; with none that can be
read it says `not known: host.log says why`, never that there are none. Looking back is not
started over a list or a card. `boxstep-host serve`
runs a host in the foreground. Both exit 1 with a line on stderr when they can't, 2 on a
malformed call. `boxstep-host screen <rows> <cols>` reads a program's output on stdin and
prints the screen it leaves, a row to a line without the spaces at its end, then
`cursor <row> <col>`, both counted from 1; it touches no file.
`boxstep-host ctl <words>` makes one call to a running host and prints its answer as one line
of JSON; it exits 1 with a line on stderr when the host refuses or none runs. The calls:
`list` gives `{"view": <the id of the terminal in view, or null>, "list": <`threads` or
`agents`, the list drawn over it, `agent` for an agent's view, `roles` or `places` for the two
lists of a new agent, or null>, "agent": <the
name of the agent whose view is drawn, or null>, "card": <the thread whose card is drawn, as
`<handle>#<number>`, or null>, "workspaces": [{"name",
"folder", "terminals": [{"id", "pid", "name", "title", "session", "status", "guessed"}]}]}`,
where `session` is the agent session the host was told the terminal holds, or null, `status`
is what that agent was last said to be doing (`working`, `blocked` on a question of its own,
`idle`, or `unknown`), and `guessed` is true when the host set it itself from a key it
carried: `idle` after esc alone to an agent working or blocked, `working` after enter or a
printed key to one blocked, since a harness reports neither; `workspace <name> <folder>
[-- <command>...]` brings that workspace into view, first making it, with one terminal in
`folder` running the command or else the shell, when the host has none of that name (this
call alone starts a host when none runs), and gives `{"workspace", "terminal", "created"}`;
`open <name> [-- <command>...]` opens one more terminal in a workspace and gives
`{"terminal"}`; in both, the word `hidden` after the names opens it without bringing it into
view; `view <id>` brings a terminal into view; `close <id>` hangs up on what runs in a
terminal, which goes once that has ended; `read <id> [<lines>]` gives `{"text"}`, the last
lines the terminal showed (200 unless said, fewer when they would not fit one answer), the
end of its scrollback and then its screen, a line each, without the empty rows under the
last one written; `send <id> <text>` types the text into a terminal, adding nothing; `agent <id> [<session>]` notes the
agent session a terminal holds, or with no session that it holds none;
`status <id> <session> <status>` notes what that agent is doing, and is refused for a terminal
that holds another session. The status row is the window's last row: the workspace in view, then each of its terminals by
name with no number, the one in view in brackets and every other with a space in their place.
An agent's terminal is named for its instance's handle once the store knows its session, and
before that, like a shell, for its program. Before an agent's name is `●` when it is ready for
the operator (it has a thread that asks, is `blocked`, or finished a turn the operator has not
looked at), `○` when it is `working`, and nothing otherwise; `?` follows the mark, or stands
alone, when the status is the host's guess, and in the agents list and an agent's view the word
keeps it: `idle? 3m`. A turn that ends while the terminal is in view of
an attached window is looked at already; one that ends otherwise is not, until the terminal
is next in view of a window. The right edge counts what is ready, the same in every
workspace: a thread that asks, a pinned thread that is `done` or `dropped` and not yet seen,
an agent that is `blocked` (shown as `paused`) or has finished unlooked at (`ready`). `◆`
stands there when anything is pinned, with the number of pinned things that are ready
directly after it, then the number of the rest; a number that is 0 is left out, so an empty
edge means nothing is pinned and nothing is ready, and `?` means the store could not be
read. alt+`n` puts one thing there with its place, `◆ qa #4 asked  <title>  1/6`, pinned
things first in the order pinned and then the one ready longest; again shows the next, and
after the last the count returns. Any other key brings the count back and still does what
it does. A pinned outcome that was on show when the operator stepped on or away is seen: the
host runs `boxstep seen` and the row says `qa #4 is done. You have seen it, so its pin has
ended.` until the next key; over a list, a view or a card the footer says it, and nothing
else said takes the footer's place. A change the store refuses reads `boxstep refused that change:
host.log says why`, and `host.log` gets `boxstep <pin, unpin or seen> <how it ended>: <the
last line it printed>`. Whatever the row says is at its right edge, where the count was, the
terminals' names giving way for it; one longer than the window ends in `…`. When the row is too narrow the terminals' names are cut to one
length, as far as one letter, and then terminals are left off; the right edge is kept whole.
What the host draws is in its own colors, each for one of six meanings: ready for the operator
(gold), moving (soft cyan), quiet (dim grey), pinned (purple), here (lavender on slate: the row
under the cursor, the terminal in view, the button enter would select), and boxstep's own frame,
keys and titles (grey, blue, cyan). A program's screen keeps the program's. The window's
terminal says what it can show when it attaches: any color when its `COLORTERM` is `truecolor`
or `24bit` or its `TERM` names one known to, the nearest of the 256 numbered ones when `TERM`
has `256color`, and otherwise, or with `NO_COLOR` set to anything, none: then bold, dim and a
reversed status row, with every word, mark and place the same. The operator's own colors are in
one file, `$XDG_CONFIG_HOME/boxstep/style` (default `~/.config/boxstep/style`), which only he
writes and only the host reads. A line is `<name> = #rrggbb`, and a `#` after the color, or at the
start of a line, begins a comment. The names are `background`, `text`, `ready`, `moving`, `quiet`,
`pinned`, `here`, `here_text`, `frame`, `keys`, `title`, `rule`, `strip`, `strip_text` and
`strip_name`, and `host/src/style.example` is the file that says what there is without one. A name
left out keeps its color. A line with another name, or with anything else for a color, is skipped
and the rest applies: the row says `skipped line 3 of ~/.config/boxstep/style: no such name` until
the next key or until the file is saved again, or, for several, `skipped lines 3, 7 of <file>: host.log
says why`, and `host.log` gets a line for each. A file that is there and can't be read, or holds
16 KB or more, reads `<file> can't be read` and is as none. The host looks at the file when a window
attaches and twice a second while one is, and draws with what it says now; it changes no word,
mark, weight or place, and nothing in a window that shows no color. `upgrade`
makes the running host become the `boxstep-host` that was asked, in the same process: every
terminal keeps running with its screen and scrollback, the workspaces, sessions and statuses
stay, the list or card that is drawn and where back goes stay (not where a list's cursor was or what was typed to find: it is on its first row again; nor what was typed on a card or sent from one and not yet recorded), what the store last said and which agents were looked at stay, a window that is attached stays attached, and the answer, from the new host, is
`{"upgraded": true, "version"}`. It is refused, and nothing changes, when the new program
can't read what the running host wrote down for it. A workspace goes when
its last terminal does. `BOXSTEP_HOST_BIN` names the `boxstep-host` that `boxstep` calls,
else the one on `PATH`, else the one built in `host/zig-out/bin`.
`index.json` holds, under `workspaces`, each workspace a session has started in:
`{<name>: {"folder": <path or null>, "created_at": <time>}}`. A session started in one has
`workspace`, its name, and so does that session's instance: an instance is in the workspace
its session last started in. Any number of instances can be in one workspace. A session's
`folder` is the one it last started in; a session of before 2026-12-23 may have none.
A session the operator started for an instance (`meant(env)` of the surface's adapter names it)
is placed in that instance, when it is of the same role and no session holds it. The first session
of a terminal he asked for a new agent in (`meant_new(env)` gives its role) is placed in a new
instance, whatever idle ones the role has. Any other new session is placed by the rule for its role.
`index.json` holds, under `pins`, what the operator pinned, meaning "tell me when this is
ready for me": `{<handle>: {"at": <time>}}` for an agent, whose pin stands until the operator
ends it, and `{<handle>#<n>: {"at": <time>}}` for a thread, whose pin ends when the operator
ends it or has seen how the thread came out. Nothing pins itself.
`index.json` also holds, under `terminals`, which instance each linked terminal is work for:
`{<surface>: {<the surface's id for the terminal>: {"instance": <handle>, "at": <time>}}}`.

| Command | What it does |
|---|---|
| `boxstep whoami` | Prints the handle of the instance the calling session belongs to. Exits 1 when the caller is not an indexed session, is not placed in an instance yet, or was started from inside another session. `--json` gives `handle`, `role`, `session_id`, `writer`, `writer_session` and `others`, the role's other instances. A contended caller gets `writer: false` and a line on stderr naming the session that holds the instance. |
| `boxstep agents --json` | `{"agents": [...], "surface": <name or null>, "terminals": [...]}`. `surface` is the one that was asked: the surface the caller is in, a popup of it included, and null when that one can't be asked; for a caller in none, boxstep's own host while one runs, else herdr. Under `agents`, one row per instance the operator has not taken off the list, one more for each contended session of it, one per pending session, then one per agent pane the index doesn't know. Under `terminals`, one row per pane of the surface that holds no agent, in the same shape, with `state` `terminal` and `title` the pane's title or else its folder; empty when the surface can't be asked or can't list them. Every row has `workspace`: for an instance the workspace recorded for it, for any other row the one the surface says its pane is in, null when there is none. A terminal row also has `id`, the surface's own id for the terminal or null, and `linked_to`, the handle of the instance it is linked to or null. A terminal is linked to at most one instance, by the operator from the view; the link is to the instance, so it outlives a session, and it is dropped once the surface no longer has that terminal. |
| `boxstep role <old> <new>` | Renames a role: every instance whose role is `old` gets the role `new` in `index.json`. Handles, sessions, threads, numbers and hashes don't change, so a session started in the new role continues the old role's work by the fresh-start rule. Prints `role <old> is now <new>: <handles>`. For the operator, from a terminal: run from inside a session it exits 3 and changes nothing. Exits 1 when no instance has the role `old`, 2 when a name is not a role's or the two are the same. |
| `boxstep item-hash <handle> <n> [--version <v>]` | Prints the SHA-256 of thread `n`'s headline in that instance, as recorded when the number was first used; it stays after the thread closes. `--version` gives a later version's. Exits 1 when the instance never had that number or version. Anything that checks an answer against an item's text asks this, and doesn't read `cards.json`. |
| `boxstep propose` | A new thread from a JSON item on stdin (the card fields above; `question` or `action` is required). Prints `<handle> #<n>`. `--thread <n>` makes a new version of a thread the operator has not ruled on. |
| `boxstep context <n>` | Adds the text on stdin to thread `n`. |
| `boxstep outcome <n>` | Records what was done, from stdin, and closes thread `n` as done. |
| `boxstep drop <n>` | Withdraws thread `n`; a reason on stdin is kept. |
| `boxstep blocked <n> --by <ref>` | Thread `n` waits on `ref`: another thread's number, or `<handle>#<m>`. Its card gets `waits_on`. `--clear` ends that. |
| `boxstep list --json` | `{"handle", "next", "open"}`: the calling instance's open threads as cards, and its next number. |
| `boxstep show <n>` | Everything about thread `n`: its versions, state, context, ruling, outcome. |
| `boxstep ui [--kind agents\|threads\|terminals] [--filter]` | The full-screen view. With `--filter` it opens on its filter line: what is typed narrows the list at once, up and down move the selection, enter goes straight to what enter does on the selected row and keeps the filter, right-arrow does what it does on that row, and esc clears the filter and gives the usual keys. A filter begun later with `/` works the same, except that its enter only keeps the filter. With `--here`, which goes with `--kind agents`, it opens on the view of one agent: the instance whose session is shown in the pane the operator is in, or else the one that pane's terminal is linked to. The pane is the one named in the environment variable `BOXSTEP_HERE` by whoever opened the view, or else the one the surface adapter says is focused (`here`). When that pane is neither, the list opens and its bottom line says so until a key is pressed. `:agents` lists the `agents` rows of `agents --json` and `:terminals` its `terminals` rows; in both, enter goes to the selected row's pane and closes the view. In `:terminals`, `l` or right-arrow shows what that pane last showed; a linked terminal carries its agent's handle under `AGENT`, `L` lists the agents and links the terminal to the one picked (moving it from any other), and `u` unlinks it. In `:agents`, `l` or right-arrow on a row with a handle opens that agent's own view, and on any other row shows what its pane last showed. The agent's view says the agent on its first line (handle, role when it differs, state, task, place) and its parts on the second, each with its count and the one shown in brackets: `threads` (how many wait on the operator), `terminals` (how many are linked to it), `screen` when a session of it is in a pane, and `panes` when it is in more than one. One part is shown at a time, starting with `threads`; tab and shift-tab go to the next and the previous, a digit to the part at that place. `threads`, `terminals` and `panes` are the `:threads`, `:terminals` and `:agents` lists narrowed to this agent, with every key and the `/` filter those lists have, except that `f` does nothing, `l` on a pane shows what it last showed, and each part keeps its own selected row; `screen` is what the agent's pane last showed, read again with each reload, where j and k scroll and enter goes to the pane. In every part `n` opens a terminal through the surface adapter (`open_terminal_beside`), as a tab in the workspace of the agent's pane and in its folder, or in a place of its own when the agent has no pane, links it to the agent, and only then goes to it and closes the view; left-arrow or `h` goes back to the list, as esc does once the part's filter is clear, and the list's own filter and selected row are as they were. In `:agents`, `n` starts an agent: it lists the roles the harness adapters give (`roles`), enter on one asks for a folder on a line that begins as `~` (enter takes it, or another is typed; `~` is expanded, nothing else), and the session is started there by the surface adapter (`start_agent`) with the harness adapter's command (`launch`), in a place of its own, named for its role at home and `<role>-<folder>` elsewhere; the view then closes. A session that stops at a question of its own before its first prompt counts as started. Esc, or an empty folder, starts nothing; a folder that doesn't exist, or a start that fails, is said on the bottom line and leaves no place behind. In `:terminals`, `n` opens a new terminal through the surface adapter (`open_terminal`), in a place of its own, and closes the view. In both, `d` asks for a `y`, then closes the selected row's pane through the surface adapter (`close`), which ends the session or shell in it. On an instance with no session and nothing waiting, `d` and `y` take it off the list instead (`hidden_at` on the instance in `index.json`): it keeps its handle, sessions and threads, its threads are still listed, and it is back when a session runs in it. Any other row with no pane is left as it is. `:threads` lists every open thread: first those that wait on the operator, ranked by how many open threads each holds up and then oldest first; then, dimmed, those ruled with no outcome yet, those that wait on something else, and those closed in the last 24 hours, newest first. Enter opens a thread (its card, how to answer, ruling, what it waits on and holds up, context newest first, earlier versions folded until `v`); enter again goes to the pane of the session that holds its instance. `g` on a go item in the list sends go at once, for the version on screen, with no second key; it sends nothing to a decision, and when a reload has just moved the selection to another row the first `g` only says so. `a` answers a waiting thread from the view: `g` or `n` on a go item, or a typed line on a decision, sent to that session as `go 3@2`, `no 3@2` or `3@2: <the line>` for the version on screen and recorded there by its prompt hook; nothing is sent when the thread has been revised, ruled or closed since, when the answer is one it can't take, or when it would read as more than one answer. `y` copies the answer to type there: `go 3@2` for a go item, `3@2: ` for a decision, built from the thread's number, version and kind and nothing the card says. In an open thread, `Y` copies a piece of its text whole, where the screen wraps it: its one backtick span at once (a second `Y` straight after lists the rest), or one picked from its backtick spans and lines; a piece that reads as an answer (`go 3`) or holds a control or format character is not copied, since a line pasted into a session counts as typed there. `p`, `c` and `d` send one line to the session that holds the thread's instance, through the surface adapter, as if typed there (see "What the view sends"); `d` asks for a `y` first. In `:threads`, `f` lists only the threads of the selected thread's agent, and `f` again or esc lists every agent's. `/` filters, `:` switches kind, `?` shows the keys, esc goes back, `q` quits. `--paint-once` draws once and exits, for timing. |
| `boxstep threads --json` | `{"instances": [{"handle", "role", "next", "threads"}]}`: every thread of every instance. |
| `boxstep waiting` | Prints how many threads wait on the operator over every instance, a decimal number and a newline: the `waiting` group of `:threads` (proposed and not blocked). Reads the store and writes nothing. |
| `boxstep ready --json` | What is ready for the operator as the store knows it, on one line: `{"version": 1, "pins", "threads", "agents"}`. `pins` is how many things are pinned. `threads` has one `{"agent", "number", "state", "title", "pinned_at", "since", "session"}` for each thread that asks (`state` `asked`: proposed and not blocked) and each thread pinned itself that is `done` or `dropped`: `title` is its headline on one line, `pinned_at` when it was pinned, or for one that asks when its agent was, else null, `since` when it was first proposed, both in seconds since 1970, and `session` its instance's writer or null. `agents` has one `{"handle", "session", "pinned_at", "asked"}` for each instance with a writer or a pin, `asked` being how many of its threads ask. What a session is doing is not in the store: whoever shows this adds the agents that are paused or have finished. Reads the store and writes nothing. `boxstep-host` no longer reads it: it reads `boxstep overview --json`, which this is built from. |
| `boxstep overview --json` | Every thread and agent the operator is shown, as facts, on one line: `{"version": 1, "pins", "threads", "agents"}`. `threads` has one `{"agent", "number", "kind", "title", "state", "since", "proposed", "pinned_at", "pin", "ready", "session", "rev", "version", "holds_up"}` for each open thread, each thread closed since midnight local time, and each thread pinned itself that is closed, however long ago. `kind` is `go` or `ask`. `state` is `asked` (proposed and not blocked), `blocked` (proposed, and waiting on another), `ruled`, `done` or `dropped`; a reader skips a row whose `state` it does not know. `since` is when the thread came into that state, in seconds since 1970: for `asked` the later of its current version and the last time it stopped being blocked, for `ruled` its ruling, for a closed one its closing. `proposed` is when it was first proposed. `pin` says whose pin `pinned_at` is: `thread`, `agent` (its agent is pinned and it asks) or null. `ready` is true for a thread that asks and for a closed one pinned itself, whose outcome is still to be seen: the rows `boxstep ready --json` has. `version` is the number of the thread's current version. `holds_up` is the open threads, of any instance, that wait on this one, as `[{"agent", "number"}]`. `rev` is how many events the thread's log holds for it: it only goes up, and every change to the thread moves it, context added to it included, which changes nothing else of a row. Whoever holds more of a thread than its row, such as its card, reads it again when the row differs; `rev` stands in for an event, `ThreadChanged`. `agents` has one `{"handle", "role", "session", "pinned_at", "asked", "asked_since", "workspace"}` for each instance that has a writer, a pin, or has not been taken off the list; `asked_since` is the oldest `since` of its threads that ask, or null. It says what a thing is and never where a screen puts it, and what a session is doing is not in the store: whoever shows this adds both. Fields may be added without a new `version`. Reads the store and writes nothing, so it can be asked as often as anyone likes; it stands in for an event, `StoreChanged`. |
| `boxstep overview --observed --json` | The same v1 projection with four additional nullable strings per agent. `session_title` is the indexed writer's title. `terminal_title` and `observed` are the title and last reported status from a read-only pane listing matched by writer session ID. Missing observations stay null. A status may lag or be a guess. `task` is currently null because no independent task source exists. This query does not attach, import or reconcile. The ordinary overview remains store-only. |
| `boxstep card <handle> <n> --json` | One thread, whole, as facts, on one line: `{"version": 1, "thread", "options", "text", "context", "ruling", "dropped", "waits_on", "outcome"}`. `thread` is the thread's row of `overview --json`, field for field, and is there for a thread the overview no longer lists. `options` is a decision's choices as `[{"key", "label"}]`, either one null when it was not given. `text` is `[{"name", "text"}]`: every other field the agent wrote on the current version, in the order written, with a value that is not a string given as JSON. Left out of it are the fields that have a place of their own (`id`, `kind`, `question`, `action`, `options`, `created_at`, `status`, `agent`, `answer_with`, `waits_on`), a name that starts with `_`, and an empty value. `context` is `[{"at", "text"}]`, oldest first. `ruling` is `{"at", "version", "choice", "note", "said"}`, or null. `dropped` is `{"by", "reason", "said"}` for a dropped thread, else null. `waits_on` is `{"text", "agent", "number"}`: what the thread waits on as written, and the thread that names, both null when it names none; null when the thread waits on nothing. `outcome` is what was done, or null. Every time is in seconds since 1970. It says what a thread is and never how a screen lays it out, and card text is data: whoever draws it strips control and format characters. Fields may be added without a new `version`. Exits 1 when there is no such agent or thread, 2 on a malformed call. Reads the store and writes nothing. |
| `boxstep line <handle> <n>@<v> go\|no\|answer\|discuss\|drop --json [-- <words>]` | The one line that says so to thread `n` as its version `v` put it, and the session to type it into, on one line: `{"version": 1, "line", "session"}`. It types nothing and writes nothing: whoever shows the thread types `line` into the terminal that holds `session`, and that session's prompt hook records it (see "Rulings"). `line` is `go 3@2`, `no 3@2`, `3@2: <words>`, `discuss #3: <words>` or `drop #3@2: <words>`. With no words a discuss is `discuss #3: explain it again from scratch, as if I had not seen it.` and a drop is `drop #3@2: dropped from the card.` The words are joined, and their whitespace becomes single spaces. `session` is the instance's writer, read in the same pass as the thread. For the operator, from a terminal or through a surface's key: run from inside a session it exits 3. It exits 3 as well, with `refused, nothing written: <why>` and nothing on stdout: when the thread is closed, or `v` is not its current version; for `go`, `no` and `answer`, when it is already ruled; when the answer is one the thread can't take (words to a go item, no words to a decision); when the words hold a control or format character; when the line would read as anything but that one answer, which `,` or `;` before a number and a colon makes it; and when no session holds the instance. Exits 1 when there is no such agent, 2 on a malformed call, which words after `go` or `no` are. |
| `boxstep launch <handle> --json` | What starts a session for an agent that has none, on one line: `{"version": 1, "handle", "run", "workspace", "folder"}`. It starts nothing and writes nothing: whoever has the terminals runs `run`, a program and its arguments, in `folder`. `run` starts the agent's role under the name its last session had, else its handle. `workspace` is the one its last session started in, or null. `folder` is that workspace's, else the one the last session started in. Exits 3 with the reason when a session is running in it, when no harness here has its role, and when the folder is not known or gone; 1 when there is no such agent. |
| `boxstep launch <handle> --again --json` | The same for an agent whose session the caller is about to end: a running session is no reason to refuse, and every other reason still is. It ends nothing. `run` is made from the agent's role and its session's name; what else that session was started with is not known, and is not there. |
| `boxstep launch --role <role> --in <folder> [--identity NAME] --json` | The same for a new session in a role: `folder` is that folder, `handle` and `workspace` are null, and it is called `<role>` in the home folder and `<role>-<folder name>` in any other. Which instance it is in is decided when it starts. Exits 3 when no harness here has the role and when there is no such folder. |
| `boxstep roles --json` | The roles a session can be started in here, as the harness adapters name them: `{"version": 1, "roles": [<role>, ...]}`, empty when there are none. With a configuration file, also returns `identities`, a sorted array of profile names. |
| `boxstep inherited --json` | The variables in the caller's environment that a surface sets for its own panes, as its adapter's `inherited(env)` names them, on one line: `{"version": 1, "names": [<name>, ...]}`, and an empty list when there are none. `boxstep-host` starts its programs without them. |
| `boxstep pin <handle> [<n>]`, `boxstep unpin <handle> [<n>]` | Pins the agent, or its thread `n`, and ends that pin. Prints `<handle> pinned` or `<handle> #<n> unpinned`. For the operator, from a terminal or through `boxstep-host`'s key: run from inside a session it exits 3 and changes nothing. Exits 3 as well when it is already so, when there is no such thread, and for a pin on a thread that is closed; 1 when there is no such agent; 2 on a malformed call. A pin changes no thread: it is not in any instance's log. |
| `boxstep seen <handle> <n>` | The operator has seen how pinned thread `n` came out: its pin ends. Prints `<handle> #<n> seen`. Exits 3 when the thread is open or not pinned, and from inside a session. |
| `boxstep hook <adapter>` | A harness adapter's hook entry, with the hook's input on stdin. Always exits 0; errors go to `hook-errors.log` in the store. Prints one line when it makes a new instance while earlier ones of the role have no live session. |

The thread commands act for the calling session's instance; a session never names itself. A write
needs the caller to be its instance's writer. What the rules refuse exits 3 with `refused, nothing
written: <why>` and changes nothing; a malformed call exits 2.

Every event in a log has `at`, `by` (`agent`, `operator`, `import` or `adopt`) and `session`, the
acting session's id or null. `ThreadBlocked` names what it waits on as `on`. `ThreadDropped` has
`reason`, and `said`: the operator's line as typed, or null for a drop that was not typed. A drop
logged before 2026-12-21 has no `said`, which reads as null.

### What the view sends

| Key | Line sent to the session | Recorded |
|-----|--------------------------|----------|
| `p` | `printout #3: write what I need to decide it as context on the thread (boxstep context 3), then say so in one line.` | `ContextRequested`, `by` `operator`, written by the view once the line is delivered. The thread's `asked_at` is its time until the next `ContextAdded`. |
| `c` | `discuss #3: explain it again from scratch, as if I had not seen it.` | Nothing. |
| `d` | `drop #3: dropped from the view.` | `ThreadDropped`, `by` `operator`, by the session's prompt hook when the line arrives; the reason is kept as `drop_reason`. |

An answer holding a control or format character (a pasted escape, a zero-width or
direction mark) is not sent. An answer sent with `a` passes through the surface, which was seen dropping a trailing full
stop (2026-12-05, twice): `said` and `note` record what arrived, not what was typed. The number,
version and choice are what bind a ruling. After sending, the view watches the thread for up to
5 seconds and says what was recorded (`recorded dev#3@2: b, note "fine"`), marks a recorded
choice that is not the one sent (`NOT AS SENT: ...`), or says `sent, nothing recorded yet`.

For `p`, `c` and `d` the wording is fixed and only the number changes: nothing a card says is sent. A line goes only
to the pane of the live session that holds the instance, looked up again when it is sent, and
never for a closed thread. A session that reads `printout #n` adds what the operator needs with
`boxstep context n`.

A thread's `state` is `proposed`, `decided` (ruled), `done` or
`dropped`. Proposed and decided threads are open and on the list. `dropped_by` is `agent`,
`operator`, `import` (it had closed before its list was imported) or `adopt`.

### Rulings

`boxstep hook <adapter>` records a ruling when the operator's prompt to a session answers one of
its instance's open threads. A line answers only when the whole line is in one of these forms,
verbs in any case, `#` optional, several joined by `,` or `;`:

| Line | Recorded |
|------|----------|
| `go 3`, `no 3`, `go 1, 4 and 6` | `ThreadRuled`, `choice` `go` or `no`. |
| `3: text` | `ThreadRuled`, `choice` the text. |
| `drop #3: reason` | `ThreadDropped`, `by` `operator`, `said` the line as typed. |
| `discuss #3: text` | Nothing. |
| `go 3@2`, `3@2: text`, `drop #3@2: reason` | The same, only while version 2 is thread 3's current version. Otherwise nothing, and the hook prints `boxstep: nothing recorded: #3 is at version 3 now; you saw version 2.` |

A thread's `ruling` is `{at, version, choice, note, said, session}`: `version` is the version
current when it was typed, `said` the answering line as typed. `choice` is `go`, `no`, an option's
key, or the text of a free answer. On a decision, `3: b` or `3: b, because it is cheaper` chooses option `b`
and `note` is `because it is cheaper`: the key must be the whole answer or be followed by `,` `.`
`:` `;` or ` - `. Any other text is a free answer, so `3: a mix of both` does not choose `a`. A go
item takes only `go` and `no`: a text answer to one records nothing and the session is told.
A line that is not in answer form but names a thread still waiting for its answer after `go`,
`no` or `drop` ("ah yes sorry, go 3") records nothing, and the hook prints
`boxstep: #3 looks answered in prose; nothing recorded. Type go 3 on its own line.` Only the first ruling on a thread is
recorded, and only from the session that holds the instance. An adapter passes on only what the
operator typed: never a message from another session, never pasted text it can tell apart. `core/answers.py` is the grammar.

A row of `agents`:

| Field | Meaning |
|---|---|
| `handle`, `role` | the instance; both null for an unindexed pane |
| `state` | `live`, `contended` (a running session of an instance another session holds), `orphan` (no live session, items waiting), `idle` (no live session, nothing waiting), `pending` (a forked session not yet placed in an instance; `handle` is null) or `unindexed` |
| `session_id`, `title` | the instance's writer, else its last session; on a `contended` row, the contended session |
| `observed` | the status the surface reports for the pane; null without one. From boxstep's own host it is `working`, `blocked`, `idle` or `unknown`, as the harness's hooks last said (`boxstep hook` passes each on), with `?` after it when it is the host's guess |
| `waiting`, `oldest_waiting` | the instance's threads that are proposed and not blocked, and the oldest one's `created_at`. For a pane the index doesn't know, those of the instance whose handle is the pane's title |
| `task`, `surface`, `pane`, `place`, `dir` | from the surface: the pane's title, the surface's name, the pane id, where it is, and its folder |

### Git identity

All `identity` commands return JSON. Names are 1–64 ASCII letters, digits, dots,
underscores or hyphens, starting with a letter or digit. [Configuration](../README.md#git-identities)
is local. Invalid configuration or a missing requested identity refuses the operation
(exit 3). Argument errors exit 2.

| Command | Result |
| --- | --- |
| `boxstep identity list` | Sorted array of profile names. No file means an empty list. |
| `boxstep identity preview [--in FOLDER] [--identity NAME]` | Attribution for a new launch, defaulting to the current directory. Returns origin (explicit, workspace path, or inherited), and for a selected profile its ref, revision, author and committer. |
| `boxstep identity preview HANDLE [--identity NAME]` | Resolve an instance's next launch. Its saved ref wins over workspace defaults. An override previews a change. With a binding, confirmation_required reports a difference. |
| `boxstep identity status HANDLE` | Next launch binding, current writer session, observed markers and status (reported, unverified or inactive). These markers are informational, never proof of identity or authority. |
| `boxstep identity set HANDLE NAME --confirm REVISION` | Operator only. Save the named profile for next launch if its current revision matches. Return next_launch. No signal is sent to a running process. |

For a new instance the explicit selection wins over the longest enclosing workspace
path. If neither applies, keep the inherited environment. A selected launch adds
`identity: {ref, revision, origin}` to the v1 launch response. The run array invokes
the local helper to check the revision again, set the four GIT_AUTHOR and GIT_COMMITTER
name and email variables, and exec the harness. Run the array literally. Never pass
it to a shell. Only this process and descendants inherit these changes. An edit
between preflight and exec can stop the replacement after its predecessor exits.

On session start the hook records BOXSTEP_GIT_IDENTITY and BOXSTEP_GIT_REVISION
as an optional `git_identity: {ref, revision}` in the session record in index.json.
The first reporting writer binds an unbound instance. A resume without markers
clears the session observation but preserves the instance binding. Its revision is a
digest of effective attribution only. Changes to workspace defaults do not silently
rebind instances. Approval to change attribution is separate from the restart
confirmation. No credential, key or environment dump is stored.

### Role selection

A local source is the harness adapter's stable `NAME`. The catalog key is the pair
(source, native role). A role name alone selects a unique offer. When two adapters
offer the same role, `boxstep roles --json` lists each as `source:role` in native role,
then source order. A qualified name also works when there is just one offer.

    boxstep launch --role local:sample --in . --json

Only the selector is qualified. The adapter receives `sample`, the session title
uses the native role and the new-instance placement hint is matched against
`sample`. The instance handle, thread ownership and optional Git identity remain
separate. The existing terminal picker can display selectors up to 64 bytes.
Longer qualified names can be passed to the CLI.

Launching an existing handle, including with `--again`, selects its current writer's
harness or the last session's harness if idle. When a legacy record has no harness,
the role must be unambiguous. An unavailable selection or missing capability refuses
the launch with exit 3 and no plan, before the host ends a session. A malformed
catalog also refuses discovery, so discarding a bad offer cannot make a role unique.

**Adapter contract.** A launcher implements `roles(env)` and `launch(role, name)`.
It may return the existing list of strings or entries like
`{"role":"sample","revision":"r7","requires":["repo.read"]}`. Only role is required. An optional `profile` names the adapter’s execution profile (default `native`).
Roles, source names and capability names are 1–64 ASCII letters, digits, dots,
underscores or hyphens, beginning with a letter or digit. Source names must be
unique. An unnamed legacy adapter can offer a unique role. The adapter declares
supported operations in `CAPABILITIES`, empty by default. Requirements filter
launch eligibility and never grant authority. Discovery does not call launch.

Revision is an optional opaque, printable, nonblank string of at most 256 characters.
An adapter may supply `role_revision(env, role)` to read the installed definition instead.
A null revision supports legacy adapters but cannot detect content changes. The profile
is an adapter-reported key, not a Git identity. Requirements are compared as a set.

### Portable role preview

`boxstep resolve FILE --profile NAME [--harness NAME] --json` reads a local UTF-8 JSON
snapshot up to 1 MiB. Example input follows.

```json
{
  "version": 1,
  "role": "cartographer",
  "instructions": "Review maps.",
  "standards": [{"name": "scale", "text": "Use meters."}],
  "requires": ["repo.read"],
  "profiles": {
    "direct": {"model": "large", "effort": "high"},
    "dispatched": {"model": "small", "effort": "low"}
  }
}
```

All fields shown are required, with at least the requested profile. The two lists
may be empty. Names, model and effort use the adapter key syntax above. Instructions
and standard text are nonblank strings. Unknown fields, duplicate keys, repeated
standard names and unsupported versions fail with exit 3 and no report.

The v1 report contains role, role_revision, ordered standards (name and revision),
selected profile, its defaults, sorted unique requires and an effective revision.
Text revisions are SHA-256 of decoded UTF-8 text. The effective revision is SHA-256
of compact, key-sorted JSON of those report fields including version, before adding
revision and optional harness. Other profiles do not affect it. Compare two reports
with `diff -u` after re-exporting to see which standards changed.

With --harness, the named local launch adapter must declare every requirement in
CAPABILITIES or resolution refuses with exit 3. Without it no adapter is loaded.
The check compares advertised support only. It cannot establish session permissions
or model availability. Snapshot content is data. Boxstep runs no provider, follows
no references and grants no tools or credentials. Model and effort are descriptive.

This preview leaves the native picker, installation, launch bindings and store alone.
A second live harness integration is still missing. The catalog tests use a fake
second adapter to exercise rejection. Launching a snapshot would require a trusted
harness implementation to consume the exact resolved instructions and standards.

### Launch bindings

A binding records source, native role, harness, profile, revision and sorted required
capabilities. For local adapters source and harness both use the adapter's NAME.
The fingerprint is a digest of those fields. The current file-backed adapter hashes the
installed role file only. External settings and hook-loaded documents are outside that
revision. Boxstep stores no copy of the role or harness credentials.

| Command | Contract |
| --- | --- |
| `boxstep roles --bound --json` | Adds fingerprints parallel to roles. The picker copies one when the operator chooses the role. |
| `boxstep launch --role ROLE --in DIR [--identity NAME] [--expect DIGEST] --bound --json` | Resolve the selected offer again. Refuse a stale selection. Add binding to the v1 plan. Run the returned argument array literally, once. |
| `boxstep launch HANDLE [--again] --bound --json` | Use the bound harness or, for older instances, the last session's harness. Refuse drift, missing capabilities, an unavailable executable or a missing identity before ending the writer. |
| `boxstep binding HANDLE --json` | Return the saved binding, session, observed receipt and available offer with fingerprint, or unavailable with a reason. |
| `boxstep binding HANDLE --confirm DIGEST --json` | Operator only. Recompute the available offer and store it for next launch if its fingerprint matches. Does not stop a process or change an existing session receipt. |

The original unbound queries retain their response shapes. They respect a saved
binding but do not issue a receipt. The host uses bound plans for both starts and
restarts. The plan sets BOXSTEP_LAUNCH in its child through an argv prefix. This
contains a random correlation ID, intended handle (null for new) and binding.
Neither discovery nor planning writes state. A writer's start hook checks its role,
harness and target under the index lock. A matching session records launch_id and
binding in index.json. The first bound writer initializes the instance binding.
Concurrent launches have separate receipts even when the role names match.
A launch that never registers creates no instance. An external session without
a receipt cannot replace the saved binding. These markers confer no authority.

A restart compares the available offer to the saved one before the host hangs up
the program. Changes after this check can still affect the harness as it opens the
role file. A receipt describes the launch plan, not proof of the bytes read by a model.

## Consultations

Opt in per named workspace in `$XDG_CONFIG_HOME/boxstep/consultations.json`
(default `~/.config/boxstep/consultations.json`). Each property is a workspace
name and its value is an array of permitted instance handles, for example
`{"lab":["one","two"]}`. Every pair on that list can consult. Each conversation
is private to its two participants under the existing local session trust model.
A process with the same OS privileges can impersonate a session or read its files.

All commands require the caller's indexed, active writer and recorded workspace.
The peer must belong to that workspace too, using the active writer or the last
instance workspace while offline. Moving or removing either participant suspends
access until both are eligible again. No command accepts a claimed sender.
The only delivery mechanism is explicit polling.

| Command after `boxstep consult` | Effect |
|---|---|
| `send HANDLE CID [--thread N@V]` | Open a request, optionally linking the requester's current open thread version. |
| `receive` | Read all unacknowledged incoming messages, grouped by conversation creation order and then by sequence. |
| `ack CID MID` | Acknowledge one incoming message. Repeating this is safe. |
| `show CID` | Read the ordered exchange including acknowledged messages. |
| `reply CID MID` | Either participant can clarify while open. |
| `complete CID MID [--artifact REF]...` | The recipient supplies the final result. Up to 16 nonblank references of up to 1024 bytes each are opaque text. Boxstep never opens them. |
| `cancel CID MID` | The requester withdraws the consultation with a reason. |

Send, reply, complete and cancel read nonblank text from stdin (up to 64 KiB).
Use stable IDs of 1–96 ASCII letters, digits, dots, hyphens or underscores,
starting with a letter or digit. CID is unique in the workspace and doubles as
the first MID. Other MIDs are unique within the exchange. Repeating an accepted
action with the same ID, sender, kind, body and metadata returns the current
conversation without appending. Conflicting reuse is refused. The first committed
completion or cancellation wins. Acknowledgements and retries remain available.
A consumer that crashes before ack sees the same message on its next receive
and should reuse the same reply ID. This does not deduplicate external effects.

Success returns JSON with version 1. Mutations and show return id, requester,
recipient, optional thread and messages. Message fields are id, sequence (from 1),
kind, from, to, text, acknowledged and optional artifacts. Receive returns a
messages array of envelopes with conversation, requester, message, thread and
thread_status. Show also reports thread_status. A link is current, stale, missing
or closed, or the status is null when unlinked. A stale or missing link cannot
open a new request. Changes never retarget an existing link. Only its reference
and status are shared. Message text never rules, closes, blocks or proposes a
thread, changes readiness or enters a terminal. Invalid usage exits 2 and
policy or lifecycle refusal exits 3.

Boxstep owns `consultations/v1.sqlite3` under the state directory. A row holds
one exchange, including acknowledgement flags, keyed by workspace and CID.
The CLI holds the index lock from writer validation through SQLite commit.
The Go helper evaluates transitions in memory. No mailbox content goes into
the index, hook output or thread log. The pilot retains history locally without
automatic expiry. Disabling the feature leaves pending requests on disk.

### Operator consultation view

An operator can explicitly opt in to read consultation history by naming
workspaces in `$XDG_CONFIG_HOME/boxstep/consultation-view.json` (default
`~/.config/boxstep/consultation-view.json`). The file is a JSON array of
workspace names. Both participants must still be allowed in consultations.json
and belong to that workspace. The operator projection is unavailable to
callers identified by a session adapter. As with ruling commands, this is
a local trust boundary. A process running as the operator can remove its own
session markers. A previously displayed snapshot may remain visible until refreshed.

Both forms of `overview` can include a v1 `consultations` array with key, id,
workspace, requester, recipient, state (open, completed or cancelled) and
message count (`count`). Keys are opaque, stable across session replacements
and scoped to the workspace and CID. Summaries contain no message bodies.
The array is omitted when empty or disabled. A failed read can set
`consultations_unavailable` without failing the rest of the overview.

`boxstep exchange KEY --json` checks access again and returns the summary
fields, version 1, ordered messages, optional thread and thread_status as
described above. A missing or unauthorized key exits 3 without a transcript.
The key is a lookup reference and grants no access. Clients treat artifact
references and message text as inert data. No view writes to the mailbox,
acknowledges delivery, changes readiness or issues a ruling.

### Harness registration and hook responses

An adapter may implement `dispatch_hook(payload, dispatch)` to validate and
normalize a hook payload before passing it to the existing event and activity
handlers. It owns stdout formatting when its harness expects a structured
response. Caller lookup, registration and activity must agree on the same
session ID. See the [local CLI adapter](../adapters/codex/README.md) for its
role directory, hook registration and session lifecycle.

The fresh-start rule considers idle instances of the same role only when
their bound harness, or last known harness for a legacy instance, matches
the incoming one. This also applies to placement hints. An unknown harness
retains legacy behavior. Two harnesses advertising the same role cannot
silently inherit each other's idle instance or open decisions by name.

## Local roster (BOX-38)

`boxstep roster list` returns the object in `$XDG_CONFIG_HOME/boxstep/roster.json`
(default `~/.config/boxstep/roster.json`, absent means empty). Keys are catalog names
of up to 63 characters. Values contain `selector` (HARNESS:ROLE) and optional
`identity` (local reference). `show NAME` returns one value. Operator-only
`set NAME HARNESS:ROLE [--identity NAME]` replaces the whole entry after local
resolution. `remove NAME` deletes it. Both return the updated object. All four
emit JSON and accept --json. Invalid entries and unknown members exit 3.

`roles --bound --json` appends available members as @NAME with fingerprints covering
their configuration and the resolved role. Unavailable roles remain visible in
roster list. `launch --role @NAME --in FOLDER [--expect DIGEST] --bound --json`
uses the preset or workspace identity and refuses an explicit override. The launch
plan and one-use receipt include `member`. A matching fresh writer gets a new
instance named from that member with the native role unchanged. Store `member`
on that instance and report it in binding inspection. Plain role launches skip idle
member instances. Restart by handle uses the saved binding and identity independently
of later roster changes. Unbound role discovery remains unchanged.

### Consultation target preview (BOX-39)

`boxstep exchange-targets HANDLE --json` returns an operator-only snapshot with
`version: 1`, `workspace`, `requester` and `targets` ordered by handle. Each peer
has a `handle` and a `running` boolean indicating an indexed writer. This says
nothing about readiness or approval. The requester must have a writer in a
workspace enabled for operator viewing. Both handles must belong to that
workspace and be listed in its participant policy. The requester is excluded.
An empty list is valid. An unavailable requester or grant exits 3. This query
creates no mailbox and grants no authority to send.

### Operator requests (BOX-39)

An operator can explicitly delegate initiation for selected requesters in
`consultation-request.json` next to the two consultation policy files. Its
shape is a workspace-to-handles object, for example `{"lab":["forge"]}`.
Read access alone cannot send. An eligible running requester has
`can_request: true` in operator overview. Invalid policy may set
`requests_unavailable`. Without the grant the existing read-only flow remains.

`boxstep request HANDLE` requires an interactive operator terminal. The
picker uses instance handles, marks offline peers and asks for confirmation
before sending a single line. A running writer may still need harness
approval. Recheck all grants, workspace and both writer IDs under the index
lock at submission. Changes require reopening the picker. This is a narrow
exception to the writer-only rule for initial sends. The message starts with
`[Operator request] ` for human readers. The prefix is descriptive and grants
no authority. The named requester's mailbox receives replies. No input is
injected into a running session. Agent commands still require their own
writer, including for acknowledgement, reply, completion and cancellation.

Overview and exchange detail include `delivery` for the original request.
It is `queued` until explicitly `acknowledged`, independent of later replies
and conversation state. Pickup requires polling. Reopen a conversation by
its existing key after restarting either participant.

## Automatic code review

`boxstep review` is an operator CLI workflow. It launches independent
noninteractive harness processes and leaves ad hoc consultations, roster
sessions, threads and rulings alone. It uses the current worktree and the
harnesses' own configuration. The implementation prompt requests local
commits only. The reviewer runs in a read-only sandbox. Boxstep grants no
extra tool permissions. Use a trusted checkout and restrict the writer's
permissions accordingly. Local approval is a record, not a Git access control.

- `start TASK [--base REF] [--max-revisions N]` requires a clean named
  branch other than main or master. The default base is the initial HEAD.
  An explicit base must be an ancestor with a nonempty diff and skips the
  initial implementation. The default N is 2. N must be nonnegative.
- The runner checks the branch, clean tree and expected HEAD between turns.
  An implementation must advance HEAD without merging and leave a nonempty
  change from the base. Each review uses both full commit IDs. The reviewer
  must return `clean` with no findings or `changes_requested` with a nonempty
  array of nonblank strings. A successful revision consumes one unit of N.
  Review always follows the last allowed revision.
- `status` returns the most recent run in this worktree. `show ID` retrieves
  a specific run. Version 1 JSON includes the task, branch, base and head,
  adapter names, phase, state, revision count and limit, implementation
  summaries, per-commit reviews, errors and any approval. Progress goes to
  stderr. Start and retry exit 3 on failure or cancellation. Inspect the
  returned state even on exit 0. Neither a clean review nor reaching the
  limit grants approval.
- `retry ID` runs the failed phase again. A runner that died without saving
  a failure can be retried once its worktree lock is free. Check for orphaned
  harness processes first. Dirty or moved worktrees are refused. To preserve
  a partial change, inspect and commit it yourself, cancel the old run and
  start a new review with its original base. No reset or rollback is performed.
- `cancel ID` closes an unapproved run. The foreground runner polls for
  cancellation during each turn and terminates the child process group.
  A late result cannot overwrite cancellation.
- `approve ID FULL_COMMIT [--accept-findings]` checks the reviewed HEAD
  before and after terminal confirmation. Only `awaiting_approval` and
  `limit_reached` qualify. The latter requires the flag. Approval stores
  the commit, time and whether findings were accepted. Approval and
  cancellation are final.
- The local store is `reviews/v1.sqlite3` under the Boxstep state directory.
  A lock named for the worktree path serializes runners. One unfinished run
  is allowed per worktree. Task text and model replies persist in plaintext.
  Indexed callers identified by their harness and children carrying
  `BOXSTEP_REVIEW_RUN` cannot issue review commands. As with the other local
  commands, processes running as the same OS user share a trust boundary.
