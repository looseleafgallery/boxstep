# Answers guard handoff

Updated 2026-12-01T20:15Z. Moved here with the script.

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

### Not stopped

- A script file that writes there when run, if the command line does not name
  the folder. Example: write `/tmp/s.sh` elsewhere, then `bash /tmp/s.sh`.
- A path assembled at run time, such as from base64 or a variable set in an
  earlier, separate tool call.
- A Claude session editing `~/.claude/settings.json` to drop the hook.
- Anything that is not a Claude Code tool call, including the inbox pane, MCP
  servers and other programs.

It is a guard against mistakes and casual forgery, not a sandbox.

### The pane is not affected

The pane writes drafts from its own python3 process. herdr starts it from
`adapters/herdr/inbox/herdr-plugin.toml`, and `write_answer` in `core/inbox.py`
uses `tempfile.mkstemp` and `os.replace`. No Claude tool call is involved, so
no PreToolUse hook runs. Checked by reading the code, not by a live key press.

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
