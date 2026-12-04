#!/usr/bin/env bash
# Focus the herdr pane running the Claude session named $1 (its /rename title).
# herdr knows each pane's Claude session id, not its name, so `herdr agent
# focus <name>` fails. The name is the last custom-title record in that
# session's transcript under ~/.claude/projects. $1 may be a glob, such as
# 'product-*' for one pod per project; the first matching pane wins.
set -euo pipefail

NAME="${1:?usage: herdr-agent-focus.sh <session-name-or-glob>}"
# HERDR_BIN_PATH names the server's own binary, which can be gone after an upgrade
HERDR="${HERDR_BIN_PATH:-}"
[ -x "$HERDR" ] || HERDR=$(command -v herdr || echo "$HOME/.local/bin/herdr")

while read -r session pane; do
  for transcript in "$HOME"/.claude/projects/*/"$session".jsonl; do
    [ -f "$transcript" ] || continue
    title=$(grep -h '"type":"custom-title"' "$transcript" | tail -1 | jq -r '.customTitle // empty')
    # shellcheck disable=SC2053 # unquoted on purpose: $NAME is a glob
    if [[ -n "$title" && "$title" == $NAME ]]; then
      exec "$HERDR" agent focus "$pane"
    fi
  done
done < <("$HERDR" pane list | jq -r '.result.panes[] | select(.agent_session.value) | "\(.agent_session.value) \(.pane_id)"')

"$HERDR" notification show "No herdr pane runs $NAME" --sound none >/dev/null
exit 1
