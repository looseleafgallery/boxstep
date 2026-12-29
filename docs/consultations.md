# Following a consultation across clients

Run from a clean checkout with Go 1.22+, Python 3, Git and Zig 0.17.1.
The fixtures create their own homes, workspace grants, Git worktrees and
local programs. They need no credentials, network service or installed roles.

```sh
mkdir -p .boxstep-bin
go build -o .boxstep-bin/identity ./cmd/boxstep-identity
go build -o .boxstep-bin/consult ./cmd/boxstep-consult
go build -o .boxstep-bin/desktop ./cmd/boxstep-desktop
python3 -m unittest core.test_exchange
(cd host && zig build && zig build test)
python3 -m unittest host.test_host.HostTest.test_consultation_and_desktop_show_same_result
```

The test uses the Claude Code adapter with a stand-in executable and a second
local test adapter. Each runs the real bound launch plan, commits in its own
worktree and registers through the hook CLI. The second adapter takes its
role revision from the portable resolver. The test repeats with that snapshot
absent and a native role instead.

| Check | Expected observation |
|---|---|
| Git attribution | atlas and delta each author and commit their own changes |
| Clarification | A request and two replies precede the result |
| Replacement | The new delta session retains its binding and receives the pending clarification |
| Operator access | No summaries by default. Removing the workspace blocks a previously valid key |
| Result | Both clients show “Thirty days.” and the reference `notes/window.md` |
| Decisions | Zero ready threads after completion, one after atlas explicitly proposes a question |

The host test uses a real pseudo-terminal and queries the desktop against the
same disposable store. It checks navigation back to the instance and the ready
count after attempting ruling keys. The experiment verifies delivery and
attribution, with scripted responses. Real model inference, a production
second harness adapter, portable instruction injection, and authentication
or signing with distinct remote accounts remain untested. Artifact references
are labels. Neither client opens the path.
