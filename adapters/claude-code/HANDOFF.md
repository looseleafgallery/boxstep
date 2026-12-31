# Claude Code adapter handoff

Updated 2026-12-31T15:15Z.

- **BOX-40**. implement_review uses a fresh print-mode process with existing permissions. See core/test_review.py for the offline stand-in.

- **BOX-33**. The adapter declares repo.read support for portable previews. Actual permissions remain session-specific.

**BOX-35**: role_revision hashes the installed role file, following symlinks.
It does not cover settings, hook-loaded standards or model aliases resolved elsewhere.
The adapter still launches the role by name.

The Go test in `reader_test.go` uses synthetic start and end hooks to exercise the real CLI
in an isolated home. It changes no adapter behavior. See `internal/reader/HANDOFF.md`.

## adapter.py: the index hook

Turns Claude Code's hook input into `SessionStarted`, `SessionRenamed` and `SessionEnded` for
boxstep's index, and a prompt into `OperatorSaid`. `boxstep hook claude-code` is its entry. It reads `session_id`, `source`,
`reason`, `session_title`, `agent_type`, `transcript_path`, `cwd` and `prompt`. The prompt is passed to
boxstep, which keeps only a line that answers one of the session's items (`core/CARD.md`,
"Rulings") and writes the rest nowhere.
`roles(env)` lists the roles a session can be started in, the `.md` files in the `agents` folder
of Claude Code's own folder whose names are plain letters, digits, `-` and `_`; `launch(role,
name)` gives the command that starts one (`claude --agent <role> --name <name>`).
`SessionStarted` carries `folder`, the hook's `cwd`; `session_folder(transcript_path)` reads it from
the transcript, its first `cwd`, for a session indexed before that was kept.
`process()` also gives when the process began and whether it is a spare (`claude bg-spare`, or
under `claude bg-pty-host`), whose environment says nothing of where the session is shown;
`running(pid, started)` says whether a session's process is still that process. Seen 2026-12-05:
a background session, pid unchanged for 7 hours, shown first in one herdr pane and then, through
`claude attach <id>`, in another, with `HERDR_PANE_ID` in its environment naming the first.
`typed()` decides what of a prompt is the operator's own. Measured on 2.1.337, 2026-12-05, with a
hook that logged `prompt`: typed text arrives bare; a one-line paste arrives bare too; a
42-line paste arrives as `\n\n<pasted_content id="eab9">\n…\n</pasted_content id="eab9">\n`; a
message from another session fires the hook with a prompt that is
`<cross-session-message from="…" from-name="…" from-mode="…">\n…\n</cross-session-message>`.
Not measured: where the paste threshold is. A background task that ends after its turn does fire
the hook (2.1.357, 2026-12-23), then Stop; a prompt that begins with any tag is dropped, so it
records nothing. It also reads
`CLAUDE_PID` and the pids above it (`ps`), once per session, and the `derived-from` record near the
top of a session's transcript, to tell a child, a `/clear` and a fork, and `continued-in` in the
earlier session's transcript, to tell a move from a copy.

`activity(payload)` (2026-12-12T14:33Z) says what one hook input means for the session: `working` at
UserPromptSubmit, PreToolUse and PostToolUse, `idle` at Stop, SessionStart and the idle
notification, `blocked` at PermissionRequest (2026-12-27T16:41Z) and at a permission notification, nothing for a
subagent's hooks but its PermissionRequest, since that question is on the session's screen. The
hook must print nothing there: Claude Code would read it as an answer. The
rules are the ones `measure-hooks.py` was run with. `boxstep hook` passes it to a surface
that has `activity`, which is boxstep's own host; under herdr it does nothing, and a hook
for one of the five extra events costs one start of Python (about 50 ms, measured here).

To register it, add this group to each of `SessionStart`, `UserPromptSubmit` and `SessionEnd` in
`hooks` in `~/.claude/settings.json`, and for an agent's status in boxstep's own host to
`PreToolUse`, `PermissionRequest`, `PostToolUse`, `Notification` and `Stop` as well. Without
`PermissionRequest` an agent that asks reads as working for six seconds:

```json
{
  "hooks": [
    {
      "type": "command",
      "command": "f=\"$HOME/.local/bin/boxstep\"; [ -x \"$f\" ] || exit 0; exec \"$f\" hook claude-code",
      "timeout": 10
    }
  ]
}
```

- The hook always exits 0. What goes wrong is written to `hook-errors.log` in the store.
- On SessionStart it prints one line when it makes a new instance while earlier ones of the role
  have no live session. Claude Code adds a SessionStart hook's output to the session's context.
- Not registered anywhere yet (2026-12-05). Run by real headless sessions through a scratch
  settings file only.

Tests: `python3 -m unittest adapters/claude-code/test_adapter.py`.

## measure-hooks.py: what the hooks report

A measuring tool, added 2026-12-12T00:38Z, for one question: can Claude Code's hooks be the only
source of an agent's activity (working, idle, blocked on a question of its own)? Today that comes
from the surface's reading of the pane. It is not installed and is run from the checkout; it goes
once the answer is in `docs/design-record.md`.

- As a hook it appends one line per event to `measure/hooks.jsonl` under boxstep's state folder
  (`BOXSTEP_MEASURE_LOG` names another file): the time, the event, the session, a tool's name, a
  notification's type and words, and the names of every field the input had. It never keeps a
  prompt, a tool's input or its output. It always exits 0 and prints nothing.
- `python3 adapters/claude-code/measure-hooks.py --settings` prints the `hooks` entries for
  SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, Notification, Stop, SubagentStop and
  SessionEnd, naming this checkout's copy. Add each beside what `~/.claude/settings.json` already
  has for that event; take them out again when the measuring is done.
- `python3 adapters/claude-code/measure-hooks.py --summary` reads the log: per session, its
  events, the time spent working, idle and blocked, how each blocked time ended, every
  notification's type and words, and the two findings that would count against hooks: work that
  began while the session counted as idle with no prompt, and a block nothing ended.
- How an event is read: a prompt or a tool call is working; Stop and SessionStart are idle; a
  notification whose type or words say permission is blocked, one that says idle or "waiting for
  your input" is idle, any other says nothing; a subagent's events say nothing of the session.
  Both notification readings were seen live (below): `permission_prompt`, "Claude needs your
  permission", and `idle_prompt`, "Claude is waiting for your input".
- Measured 2026-12-12 by the operator, interactive sessions, summaries read by hand:
  - A prompt, its tool calls and Stop read as working then idle. A subagent's stop changes
    nothing, rightly.
  - A permission question approved: blocked from the notification until the tool's
    PostToolUse (7s). Right.
  - A permission question declined: no hook fires. The log stayed blocked for 50s, until the
    next prompt, while the session was idle. **A gap.**
  - Esc in the middle of a turn: no hook fires. The log stayed working. **The same gap.**
  - Both end at the next prompt, or at the `idle_prompt` notification, seen once about a
    minute after the session went idle.
  - `/clear`: SessionEnd for the old session and SessionStart for a new one 0.08s later.
- Measured 2026-12-23, one interactive session of 2.1.357 in a host terminal:
  - `permission_prompt` came 6.1s after the PreToolUse of the tool it asks about, twice. Until
    then the session reads as working.
  - A terminal that is hung up on: SessionEnd, with the reason `other`.
  - The question whether to trust a new folder: no hook until it is answered.
- Measured 2026-12-27, one interactive session of 2.1.358 in manual mode, in a host terminal:
  - `PermissionRequest` came within 0.02s of the question being on the screen, and
    `permission_prompt` 6.0s after it; the same for a question asked with AskUserQuestion.
  - A permission a subagent asks: its PermissionRequest carries `agent_id`, the notification does
    not. Put in the background, its parent's Stop came 0.35s after the question, so the session
    reads as idle from then until the notification.
  - Claude Code runs no PermissionRequest for a sandboxed command's network request (its docs):
    there the notification is still the first word.
- More of 2026-12-12:
  - A session that worked with no prompt at all (three tool calls): its PreToolUse events
    showed it working. The summary flags it; the flag means only that a prompt is not the
    one thing that starts work.
  - An `agent_completed` notification ("tooling finished") arrived once; it says nothing of
    activity and is read as nothing.
  - `sleep` runs with no permission question, so it cannot be used to make one.
  - Conclusion: hooks can be the source of an agent's activity, except after the operator
    interrupts (a decline, or esc). The host carries the operator's keys, so the plan is for
    it to mark an agent "probably idle" when it passes esc to one that is working, or a key
    to one that is blocked, until the next hook says otherwise (stage 4 of
    `docs/terminal-host.md`).
  - Not measured: a question the agent asks through its own prompt, and a background task
    that finishes after Stop.

Tests: `python3 -m unittest adapters/claude-code/test_measure_hooks.py`.

## herdr-answers-guard.py

A Claude Code PreToolUse hook. It refuses any Claude session's tool call that would create,
change, move in or delete a file under the herdr-inbox `answers/` folder, so a
draft there can be taken as written by the inbox pane.

### Allowed

- Read, and Bash commands built only from readers: cat, ls, jq, grep, find
  without `-delete` or `-exec`, and similar. Redirecting their output elsewhere
  is fine.
- `mv` of named files sitting directly in `answers/` into `answers/applied/` or
  `answers/failed/`. Literal paths only. No globs, no `-t`.
- `mkdir -p answers/applied` or `answers/failed`.

### Refused

- Write, Edit, MultiEdit and NotebookEdit on a path under `answers/`. That
  includes `applied/` and `failed/`. Paths are resolved through symlinks and
  `..`, and compared case-folded.
- Bash: redirects into `answers/`, any non-reader with an argument under it,
  such as cp, mv in, tee, touch, rm, ln, dd, sed -i or git, any non-reader
  while cd'd inside it, and interpreters such as python3 or sh -c whose code
  mentions it.
- A redirect whose target the guard can't resolve, such as `"$T/x"`, in a command that mentions
  `herdr-inbox`. Use a literal path.
- Unparseable input that mentions herdr-inbox. The hook fails closed then.
- Typing into a session: `herdr agent prompt`, `herdr agent send-keys`, `herdr pane send-keys`,
  `herdr pane send-text` and `herdr pane run` (herdr's own guide: it "queues command text and
  Enter together"), by name, by full path, through `$HERDR_BIN_PATH` or any other
  variable, quoted, behind `env` and the like, or inside `sh -c` or `xargs`. Text typed into a
  session counts as its operator's, so only the operator types there. An unparseable command
  that names herdr with one of those words is refused too.

### Not stopped

- A script file that writes there when run, if the command line does not name
  the folder. Example: write `/tmp/s.sh` elsewhere, then `bash /tmp/s.sh`.
- A path assembled at run time, such as from base64 or a variable set in an
  earlier, separate tool call.
- A Claude session editing `~/.claude/settings.json` to drop the hook.
- Anything that is not a Claude Code tool call, including the inbox pane, MCP
  servers and other programs.

- For typing: `herdr api`; `herdr agent start ... -- <agent args>`, which can give a new session
  an opening prompt, and that session may continue an instance with open items; a script file that runs herdr, and a command
  assembled at run time.

It is a guard against mistakes and casual forgery, not a sandbox.

### The pane is not affected

The pane writes drafts from its own python3 process. herdr starts it from
`adapters/herdr/inbox/herdr-plugin.toml`, and `write_answer` in `core/inbox.py`
uses `tempfile.mkstemp` and `os.replace`. No Claude tool call is involved, so
no PreToolUse hook runs. Checked by reading the code, not by a live key press.
The same holds for the pane's `d` and `c` keys, which run `herdr agent prompt` from that process
(`send_to_agent` in `core/inbox.py`): the guard does not see them.

## Install

1. `install.sh` links the script to `~/.claude/hooks/herdr-answers-guard.py`.
2. Registering it is the job of whatever owns Claude Code's settings on the machine, not of this
   repo. The entry:

```json
"PreToolUse": [
  {
    "matcher": "Bash|Write|Edit|MultiEdit|NotebookEdit",
    "hooks": [
      {
        "type": "command",
        "command": "f=\"$HOME/.claude/hooks/herdr-answers-guard.py\"; [ -r \"$f\" ] || exit 0; exec python3 \"$f\"",
        "timeout": 10
      }
    ]
  }
]
```

The command lets every call through when the script is missing. Without that
check, python3 exits 2 on a missing file, which Claude Code reads as a refusal,
and every Bash and Write call in every session would be blocked. This matters
because the link points into a checkout, so checking out a branch
without the script removes it. While it is missing, the guard is off.

A session that was already running picked up the hook without a restart. This
was checked once, in one session, on 2026-10-28.

## State

- 2026-12-01: moved to this repo, unchanged. Not installed from here yet.
- 2026-10-30: two false refusals fixed. The interpreter rule matches `answers` only as a name of
  its own, so `herdr-answers-guard.py` no longer trips it. An unresolvable redirect target is
  still refused, now with a message saying so instead of claiming it writes into `answers/`.
- 2026-10-28: first installed. Checked live: `touch` into `answers/applied/` was refused and `ls`
  passed.

Tests: `python3 -m unittest adapters/claude-code/test_herdr_answers_guard.py`.
