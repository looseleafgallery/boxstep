# Git attribution

Updated 2026-12-28T13:31Z.

BOX-31. This package reads a local YAML file and resolves attribution. The helper
in `cmd/boxstep-identity` implements list, resolve and exec for `core/identity.py`.
The named profile is pinned by a digest of the effective author and committer.
Only exec sets environment variables. No keys or service credentials are involved.

Run `go test ./internal/identity`, then `go build -o .boxstep-bin/identity ./cmd/boxstep-identity`
and `python3 -m unittest core/test_identity.py`. The integration tests run Git locally
in temporary worktrees. The real terminal test also requires a built host and local sockets.
