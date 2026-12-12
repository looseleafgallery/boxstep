# Working in boxstep

The decision inbox: its app, its contract and its store. The README is the map.

## Rules

- Never commit to `main`, force-push, or merge your own pull request. The operator reviews PRs.
- This repo stands alone. It names no agent role, no standard and no machine, and depends on no
  other repo of the operator's. Rules about how a session should use the inbox live with whoever
  uses it.
- `core/CARD.md` is the contract. A change to a field, a file in the store or the command line is a
  change to it, in the same PR.
- Nothing outside this repo reads the store's files. When something needs data from it, give the
  command line a way to return it.
- Code that names another multiplexer or an agent harness goes under `adapters/`, never in `core/`.
  boxstep's own terminal host is `host/`.
- Nothing here describes an employer or anything about one.

## Handoffs

`HANDOFF.md` at the root is the index. Area handoffs sit next to their code (`core/HANDOFF.md`,
`adapters/herdr/pick/HANDOFF.md`, `adapters/claude-code/HANDOFF.md`, `host/HANDOFF.md`). Update them, with a time from
`date -u`, in the same PR as the change.

## Tests

`python3 -m unittest core/test_inbox.py core/test_index.py core/test_threads.py core/test_answers.py core/test_ui.py adapters/claude-code/test_herdr_answers_guard.py adapters/claude-code/test_adapter.py adapters/claude-code/test_measure_hooks.py adapters/herdr/test_adapter.py adapters/boxstep/test_adapter.py test_install.py host/test_host.py`,
then `./check.sh` on a machine where `install.sh` has run. `host/test_host.py` is skipped until
the host is built: `cd host && zig build && zig build test` (Zig 0.17.1; `host/README.md`).
