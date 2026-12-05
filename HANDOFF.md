# boxstep handoff

Updated 2026-12-04T23:36Z.

## State

- The inbox was moved here, with no change in behaviour, from two other repos of the operator's:
  the app, its tests and the answers guard from one, the picker and the jump script from the other.
  The import commit names the source commits and paths; every file in it is byte-identical.
- Not installed from here yet. The live links and plugins still point at the old copies, which
  still exist. The move has three steps, each its own pull request:
  1. This repo, with the moved code, its tests, `install.sh` and `check.sh`.
  2. The old homes stop making these links and run `install.sh --replace-from <their checkout>`.
  3. The old homes delete their copies.
- Area handoffs: `core/HANDOFF.md`, `adapters/herdr/pick/HANDOFF.md`,
  `adapters/claude-code/HANDOFF.md`.

## Known gaps against the rules in CLAUDE.md

Carried over as they were, on purpose: this move changes no behaviour. Each is a later step.

- `adapters/herdr/pick/pick.sh` reads `cards.json` itself to count open items. It becomes a call to
  the command line once that has a count command.
- A tool outside this repo reads `item_hashes` out of `cards.json` itself. It becomes a call to the
  command line once that can return an item's hash.
- `core/` reaches herdr and Claude Code directly: `ingest.py` sends a herdr notification and reads
  `CLAUDE_CODE_SESSION_ID`; `inbox.py` runs `herdr pane list`, `agent focus` and `agent prompt`,
  and reads Claude Code transcripts for session names.
- Names that belong to users of the inbox are still here. Removing them changes behaviour or the
  contract, so each needs its own decision:
  - `coordinator`: the default writer in `ingest.py`, a card field in `core/CARD.md` that the pane
    shows, the pane's header and empty-store wording in `inbox.py`, the inbox plugin's description,
    and the tests that assert that wording.
  - Session names used as examples in `core/test_inbox.py` and in a comment in
    `adapters/herdr/agent-focus.sh`.
- Command, store and variable names still say `herdr-inbox`.
- The docstrings at the top of the two imported test files give their old paths. The tests were
  left byte-identical.

## Tested

- `python3 -m unittest core/test_inbox.py adapters/claude-code/test_herdr_answers_guard.py test_install.py`.
- `install.sh` and `check.sh` with the real herdr 0.9.5 binary and HOME in a scratch folder: links
  made, both plugins linked, a plugin linked from another folder left alone, and taken over with
  `--replace-from`. herdr needs a HOME path short enough for its socket.
- A list written by the old copy of `ingest.py` reads identically through this one, numbering
  included, and the reverse.
- The pane, started from `adapters/herdr/inbox` as the manifest starts it, drew a list in a pty.
- Not tested: the popup opened by herdr from this repo's plugin folders, and the hook run by
  Claude Code from this repo. Both need the live links re-pointed.
