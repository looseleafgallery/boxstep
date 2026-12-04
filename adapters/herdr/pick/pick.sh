#!/usr/bin/env bash
# Fuzzy agent picker for herdr. Lists every pane that runs an agent, by its
# Claude session name when it has one, and focuses the chosen pane. The preview
# shows the agent's recent screen. Needs fzf and jq.
set -euo pipefail

# HERDR_BIN_PATH names the server's own binary, which can be gone after an upgrade
HERDR="${HERDR_BIN_PATH:-}"
[ -x "$HERDR" ] || HERDR=$(command -v herdr || echo "$HOME/.local/bin/herdr")
export HERDR

# herdr runs plugins with the PATH its server started with, which has no mise
# folders: mise activates in fish only. fzf and jq are mise pins, so look in
# mise's shims too. A shim runs the pinned version.
PATH="${MISE_DATA_DIR:-$HOME/.local/share/mise}/shims:$PATH"

missing=""
for tool in fzf jq; do
  command -v "$tool" >/dev/null 2>&1 || missing="$missing $tool"
done
# --deps: report the missing tools and exit, for checks/herdr.sh
if [ "${1:-}" = "--deps" ]; then
  [ -z "$missing" ] && exit 0
  echo "missing:$missing"; exit 1
fi
if [ -n "$missing" ]; then
  echo "not installed:$missing" >&2
  read -r -n 1 -s
  exit 1
fi

# The /rename title of a Claude session is its last custom-title record.
session_name() {
  local transcript
  for transcript in "$HOME"/.claude/projects/*/"$1".jsonl; do
    [ -f "$transcript" ] || continue
    grep -h '"type":"custom-title"' "$transcript" | tail -1 | jq -r '.customTitle // empty'
    return
  done
}

# Open Waiting on you items per agent, from each agent's own list in the inbox
# cache, agent-<name>/cards.json (CARD.md in the agents repo, herdr-inbox/). A card with waits_on is
# another agent's item and counts there only. {} when there are no lists.
open_counts() {
  local cache="${XDG_CACHE_HOME:-$HOME/.cache}/herdr-inbox" f name
  for f in "$cache"/agent-*/cards.json; do
    [ -f "$f" ] || continue
    name=$(basename "$(dirname "$f")"); name=${name#agent-}
    jq -c --arg n "$name" '(.cards // [])[]
      | select(type == "object" and ((.status // "open") == "open") and (has("closed_seen_at") | not)
               and (has("waits_on") | not))
      | $n' "$f" 2>/dev/null
  done | jq -sc 'group_by(.) | map({key: .[0], value: length}) | from_entries'
}

rows() {
  local tabs workspaces counts
  workspaces=$("$HERDR" workspace list | jq -c '[.result.workspaces[] | {key: .workspace_id, value: .label}] | from_entries')
  tabs=$(for ws in $(echo "$workspaces" | jq -r 'keys[]'); do
    "$HERDR" tab list --workspace "$ws" | jq -c '.result.tabs[] | {key: .tab_id, value: .label}'
  done | jq -sc 'from_entries')

  counts=$(open_counts)
  "$HERDR" agent list | jq -r --argjson ws "$workspaces" --argjson tabs "$tabs" '
    .result.agents[]
    | [ .pane_id,
        (.agent_session.value // ""),
        (.terminal_title_stripped // .agent // "?"),
        (.agent_status // "unknown"),
        (($ws[.workspace_id] // .workspace_id) + " / " + ($tabs[.tab_id] // .tab_id)),
        ((.foreground_cwd // .cwd // "") | split("/") | last) ]
    | @tsv' |
  while IFS=$'\t' read -r pane session title status place dir; do
    name=""
    [ -n "$session" ] && name=$(session_name "$session")
    [ -n "$name" ] || name="$title"
    waiting=$(jq -r --arg n "$name" '.[$n] // 0 | if . > 0 then "\(.) waiting" else "-" end' <<<"$counts")
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$pane" "$name" "$waiting" "$status" "$place" "$dir"
  done | column -t -s $'\t'
}

list=$(rows)
if [ -z "$list" ]; then
  echo "No agents are running." >&2
  read -r -n 1 -s
  exit 0
fi

choice=$(printf '%s\n' "$list" | fzf \
  --with-nth 2.. --nth 1.. --layout reverse --border none \
  --prompt 'agent> ' --info inline \
  --with-shell 'bash -c' \
  --preview '"$HERDR" agent read {1} --source recent --lines 200 --ansi 2>/dev/null | tail -n "$FZF_PREVIEW_LINES"' \
  --preview-window 'down,60%,border-top' || true)

[ -n "$choice" ] || exit 0
exec "$HERDR" agent focus "${choice%% *}"
