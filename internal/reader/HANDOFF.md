# Go reader handoff

Updated 2026-12-29T00:02Z.

- **BOX-36**. Exchange reads one transcript by the opaque overview key. The desktop keeps consultation selection separate from thread references.

- **BOX-32**. ObservedOverview requests optional surface facts. The desktop preview uses explicit refresh, stable Ref selection and a revision check across queries. Test with `go test ./internal/reader ./cmd/boxstep-desktop`.

## State

BOX-28 adds a standard-library client for the two version 1 projections in `core/CARD.md`.
The Python CLI owns the store. The reader starts one process per query, with no shell.
The command in `cmd/boxstep-read` is for manual inspection. See the root README for examples.

## Using it

Use the zero value of `reader.Client` for an installed boxstep. Set Path for a checkout.
Pass a context with a deadline. Check errors with errors.Is against ErrVersion, ErrMalformed,
ErrCommand or the context error. A failed exit also wraps *exec.ExitError.
A thread's Ref survives a session ending. Version counts proposals and Rev counts events.
Refresh the card when its overview row changes. The two queries do not share a snapshot.
The returned text is data. Clients must handle control characters when rendering it.

## Tests

Run `go test -count=1 ./...` with Python 3 on PATH. The adapter test uses the real CLI
and temporary state. The package tests use synthetic JSON and a stand-in executable.
