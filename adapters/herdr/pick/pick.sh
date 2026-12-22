#!/usr/bin/env bash
# Fuzzy agent picker for herdr. Lists every pane that runs an agent, by its
# instance handle when boxstep has indexed it, and focuses the chosen pane. The
# preview shows the agent's recent screen. Needs fzf, jq and python3.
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

# One row per agent pane, from boxstep's index: the instance's handle when the session is
# indexed, else the pane's title. This plugin runs from its own folder in the checkout.
BOXSTEP="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/../../../core/boxstep.py"

rows() {
  python3 "$BOXSTEP" agents --json | jq -r '
    .agents[] | select(.pane and .surface == "herdr")
    | [ .pane, (.handle // .title // "?"),
        (if .waiting > 0 then "\(.waiting) waiting" else "-" end),
        (.observed // "unknown"), .place, .dir ]
    | @tsv' | column -t -s $'\t'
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
