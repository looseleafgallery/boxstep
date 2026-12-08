# Working in boxstep

The decision inbox: its app, its contract and its store. The README is the map.

## Rules

- Never commit to `main`, force-push, or merge your own pull request. The operator reviews PRs.
- This repo stands alone. It names no agent role, no standard and no machine, and depends on no
  other repo of the operator's. Rules about how a session should use the inbox live with whoever
  uses it.
- `core/CARD.md` is the contract. A change to a field, a file in the store or the command line is a
  change to it, in the same PR.
- `core/SURFACE.md` is the contract for a surface adapter. A change to what core asks of one is a
  change to it and to `core/surface.py`, in the same PR.
- Nothing outside this repo reads the store's files. When something needs data from it, give the
  command line a way to return it.
- Code that names a multiplexer or an agent harness goes under `adapters/`, never in `core/`.
- Nothing here describes an employer or anything about one.

## Handoffs

`HANDOFF.md` at the root is the index. Area handoffs sit next to their code (`core/HANDOFF.md`,
`adapters/herdr/pick/HANDOFF.md`, `adapters/claude-code/HANDOFF.md`). Update them, with a time from
`date -u`, in the same PR as the change.

## Tests

`python3 -m unittest core/test_inbox.py core/test_index.py core/test_threads.py core/test_answers.py core/test_ui.py core/test_surface.py adapters/claude-code/test_herdr_answers_guard.py adapters/claude-code/test_adapter.py adapters/herdr/test_adapter.py test_install.py`,
then `./check.sh` on a machine where `install.sh` has run.
