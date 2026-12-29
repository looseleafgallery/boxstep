# Codex CLI in Boxstep

This adapter is for local interactive Codex CLI sessions launched from Boxstep.
Use a CLI with [command hooks](https://developers.openai.com/codex/hooks/)
including SessionStart, UserPromptSubmit and SessionEnd. Install Boxstep from
this checkout first. Both `boxstep` and `codex` must be on the host's PATH.

## Set up once

1. Inspect [hooks.json](hooks.json). Run the following from the repository root.
   The first command previews which events would be added.

   ```sh
   python3 adapters/codex/setup.py
   python3 adapters/codex/setup.py --apply
   ```

   The helper merges commands into `$CODEX_HOME/hooks.json` (default
   `~/.codex/hooks.json`). It preserves unrelated handlers and rewrites JSON
   formatting. For a symlink managed by dotfiles, merge the example into its
   source instead. Avoid registering duplicates in config.toml or other scopes.

2. Start Codex separately and use `/hooks` to inspect and trust the new commands.
   Check that `boxstep` resolves to your installation. Restart Codex after setup.
   Boxstep checks for the required entries in the user JSON file at launch.
   Only Codex knows whether they're enabled and trusted. Without working hooks,
   a CLI may open without receiving its role or registering.

3. Put a file such as `review.md` containing plain role instructions under
   `~/.config/boxstep/codex/` (or `$XDG_CONFIG_HOME/boxstep/codex/`).
   A role name starts with a lowercase ASCII letter or digit, then lowercase
   letters, digits, underscores or hyphens, up to 28 characters total.
   Use only files you trust. The entire Markdown file is context.

   Alternatively, put a [portable v1 snapshot](../../core/CARD.md#portable-role-preview)
   in that directory as `ROLE.json`. Its role must match the filename. Use
   only one format per name. Boxstep checks the direct profile, ordered standards
   and required capabilities. The adapter currently advertises `repo.read`.
   Profile model and effort are descriptive. Your Codex configuration still
   controls the actual model, permissions, sandbox, account and tools.

4. Run `boxstep roles --bound --json`. In the TUI press Alt+A, select the
   role and choose a workspace. Shared role names appear as `codex:review`
   and `claude-code:review`. Inspect `boxstep binding HANDLE --json` from
   another terminal to confirm the registered harness and revision.

## Verify a session

Ask Codex to run `boxstep whoami --json` in its shell. The writer owns the
instance. Commands use the Codex thread ID and the Boxstep launch marker.
Keep those environment variables available to shell tools. Normal filesystem
restrictions still apply to the Boxstep state directory, including its lock.
If a tool cannot reach it, use your usual permission review process. The
adapter changes no permissions. Git attribution uses the normal Boxstep picker.

Use [consultations](../../README.md#try-a-local-consultation) with an explicitly
permitted peer in the same workspace. The mailbox is polled. It never injects
messages into a Codex prompt. Only submit operator commands on their own line.
A single-line UserPromptSubmit is treated as user input under Boxstep's local
trust model. Do not feed automated prompts to a managed session as operator input.

## Lifecycle and limits

- Registration happens on SessionStart. Role content goes into additionalContext,
  including after compaction. Codex may truncate large context. A definition
  change between planning and the hook refuses registration. Restart after edits.
- Stop means idle. Interrupt, tool and permission hooks update observed activity.
  SessionEnd releases the writer. An ungraceful kill can miss the end hook.
- Restart creates a fresh Codex thread for the existing Boxstep instance.
  Opening a saved transcript outside Boxstep, switching threads, forks and
  nested sessions are outside this first integration. Ordinary Codex sessions
  without the Boxstep role marker do not register.
- Remove the role files to stop advertising them. Remove only the
  `boxstep hook codex` entries to unregister the hooks. No change to the
  existing Claude Code installation is required.
