# Boxstep operator guide

Boxstep runs local agent sessions side by side in a terminal. Pick a role for a
one-off session or save a named agent with its own Git identity. Your harness
handles sign-in, permissions and execution.

## 1. Install from this checkout

For the terminal host and helpers, put Python 3, Git, Go 1.22+, Zig 0.17.1
and your chosen harness on PATH. Include `~/.local/bin` in your shell's PATH
before starting the host. From the repository root, run

```sh
./install.sh
boxstep-host version
```

Keep the checkout in place. The installer links back to it. After pulling
updates, rerun the installer to rebuild the host and helpers.

Boxstep looks for configuration under `~/.config/boxstep/` or
`$XDG_CONFIG_HOME/boxstep/` when set. Create the directory if needed.

```sh
mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/boxstep"
```

## 2. Connect a harness

Choose either or both. Sign in to each CLI separately first.

**Codex** — From the checkout, preview the hook changes, then apply them.

```sh
python3 adapters/codex/setup.py
python3 adapters/codex/setup.py --apply
```

Open Codex, review and trust the Boxstep commands in `/hooks`, then restart
Codex. Create `codex/review.md` inside the Boxstep config directory with
plain instructions such as “Review the diff for regressions. Report findings
with file and line references. Leave files unchanged.” See the
[Codex setup guide](adapters/codex/README.md) for hook paths and portable roles.

**Claude Code** — Put your agent definitions in `~/.claude/agents/` or
`$CLAUDE_CONFIG_DIR/agents/`. Register the [Claude Code hooks](adapters/claude-code/HANDOFF.md)
in your settings. Installation alone leaves registration to you.

Check discovery with `boxstep roles --json`. A role can appear here even if
its hooks still need approval. If you just want to try a role, skip to step 5.

## 3. Choose who gets credit for Git commits

Create `identities.yaml` in the Boxstep config directory. Replace the example
names, emails and absolute paths with your own. The `workspaces` section is
optional. Omit it if you only want explicit identity choices.

```yaml
identities:
  dev:
    name: Demo Developer
    email: dev@example.org
  review:
    name: Demo Reviewer
    email: review@example.org
workspaces:
  /Users/me/projects: dev
  /Users/me/projects/reviews: review
```

An explicit choice wins. Otherwise the closest enclosing workspace wins, so a
repository inside `/Users/me/projects/reviews` uses `review`. With no match,
the session inherits your usual Git environment. Plain shells are unchanged.

**Check before launching.** Run these from the repository you'll work in.
Compare the default with the explicit selection. If the default says
`inherited`, check the workspace path.

```sh
boxstep identity list
boxstep identity preview --in "$PWD"
boxstep identity preview --in "$PWD" --identity review
```

This sets the Git author and committer for the launched process. SSH keys,
push authentication and commit signing stay with your existing tools. Keep
credentials out of this file. For separate author and committer details see
[Git identity](core/CARD.md#git-identity).

## 4. Save a named agent (optional)

From an operator shell, bind a name to an installed `harness:role` and an
optional identity. This example uses the Codex role and Git profile above.

```sh
boxstep roster set sentinel codex:review --identity review
boxstep roster show sentinel
```

Boxstep writes `roster.json`. Repeat `set` to replace the entry. Omit
`--identity` to use workspace defaults. Changes apply to new instances.

## 5. Launch and verify

From your project directory, run `boxstep-host attach`. Press **Alt+A**,
choose `@sentinel` and select a workspace. A plain role offers an identity
picker when profiles exist. A named member goes straight to the workspace.

Each new launch of a member gets a distinct handle, such as `sentinel` or
`sentinel.2`. Use the actual handle in an operator shell to verify attribution.

```sh
boxstep identity status sentinel
```

Compare the saved binding with the observed identity. An unverified session
has no confirmed launch marker. Check the harness hooks before relying on it.

**Changing an existing instance** — Editing a profile can block restart.
Preview the intended identity, then replace REVISION with the exact revision
from the preview. Restart the instance from its row to apply the change.

```sh
boxstep identity preview sentinel --identity review
boxstep identity set sentinel review --confirm REVISION
```

If the role itself changed, inspect `boxstep binding sentinel --json` and
review the [launch binding](core/CARD.md#launch-bindings) before accepting it.

## Keyboard shortcuts

To put terminal navigation under your left hand, save this as
`keybindings.yaml` in the Boxstep config directory.

```yaml
global:
  before: alt+a
  after: alt+d
  up: alt+w
  agent: alt+q
list:
  find: f
```

**Alt+A / Alt+D** switch terminals, **Alt+W** opens the current agent's
view and **Alt+Q** starts a new agent. In lists, **F** starts a search.
Press **Alt+?** to see the current map. Changes apply while the host runs.
Delete the file to restore defaults. See the [full example](host/src/keybindings.example.yaml)
and [binding rules](host/README.md#custom-keybindings).

## Optional collaboration settings

Use the workspace name shown in the host and actual instance handles.
These files live in the Boxstep config directory.

| File | Example contents | Effect |
| --- | --- | --- |
| `consultations.json` | `{"lab":["forge","sentinel"]}` | Allows these two instances to exchange requests in lab. |
| `consultation-view.json` | `["lab"]` | Lets the operator read eligible exchanges in lab, including existing history. |
| `consultation-request.json` | `{"lab":["forge"]}` | Also lets the operator initiate a request from forge in lab. |

For a review, start both agents in lab. Press **Alt+1**, open forge and
choose **request consultation**. Type the number beside sentinel, enter
a one-line question with the commit or diff to review, then confirm with
**y**. Blank input cancels. Offline peers cannot be selected.

The request enters the recipient's mailbox with an operator label. Agents
must poll with `boxstep consult receive`. A running session may still be
waiting for harness approval. Open the exchange under either agent to
follow acknowledgement and replies, including after a restart.

See [consultations](docs/consultations.md) for a worked example. To follow
live activity in the read-only desktop preview, run
`go run ./cmd/boxstep-desktop --live` from the checkout in an operator shell.

## Automatic code review

Run this from an operator shell in a trusted, clean Git worktree on a feature
branch. Sign in to both CLIs first. Each turn starts a fresh process using
your local accounts and permissions. Claude Code needs permission to edit,
test and commit in print mode. Codex needs support for read-only execution
and structured output. Each turn can incur usage charges.

```sh
boxstep review start "Fix the empty search results page" --max-revisions 2
```

Claude Code implements the task and commits locally. Codex reviews the full
change from the starting commit. If it finds problems, Boxstep sends the
findings back to Claude Code and asks Codex to review the result again.
The default allows two fixes and up to three reviews. A clean review stops
the loop early. A zero limit still permits the initial implementation.

To review existing commits without making edits, give the starting revision
and a zero limit. This only needs Codex.

```sh
boxstep review start "Check empty search results" --base main --max-revisions 0
```

The command stays in the foreground. In another terminal in the same
worktree, use `boxstep review status` for the run ID, commits and findings.
Use `boxstep review cancel ID` or Ctrl+C to stop. Inspect any partial work.
After a failed turn, `boxstep review retry ID` resumes from the last clean
checkpoint if the branch and commit still match.

For `awaiting_approval`, inspect the diff and tests, then run
`boxstep review approve ID FULL_COMMIT` and type `approve`. For
`limit_reached`, inspect the remaining findings. Cancel and address them
manually, or explicitly add `--accept-findings` to approve with them open.
Approval records your decision locally. Boxstep never pushes or merges.

See the [review contract](core/CARD.md#automatic-code-review) for recovery,
storage and permission boundaries.
