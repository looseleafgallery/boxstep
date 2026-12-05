#!/usr/bin/env bash
# Links boxstep into place on this machine. Safe to re-run; changes only its own links.
#
#   ~/.local/bin/boxstep                     the index of instances and sessions, and the hook entry
#   ~/.local/bin/herdr-inbox-ingest          the writer and reader of lists and cards
#   ~/.local/bin/herdr-agent-focus.sh        jumps to a session's pane by name
#   ~/.claude/hooks/herdr-answers-guard.py   the Claude Code hook; registering it is the settings' job
#   herdr plugins signal426.inbox, signal426.pick and signal426.ui
#
# A link or plugin that points somewhere else is yours and is left alone. To take one over from a
# checkout these files used to live in, name that checkout: --replace-from DIR, as often as needed.
set -uo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
HOOKS_DEST=$HOME/.claude/hooks
BIN=$HOME/.local/bin
status=0
replace=()

say() { printf '%-9s %s\n' "$1" "$2"; }
err() { printf '%-9s %s\n' "error" "$1" >&2; status=1; }

while [ $# -gt 0 ]; do
    case "$1" in
        --replace-from)
            [ $# -ge 2 ] || { err "--replace-from needs a folder"; exit 2; }
            dir=$(cd "$2" 2>/dev/null && pwd) || dir=${2%/}
            replace+=("$dir")
            shift 2 ;;
        *) err "unknown argument $1 (usage: install.sh [--replace-from DIR]...)"; exit 2 ;;
    esac
done

# True for a path this installer may re-point: one of ours, or one under a --replace-from folder.
ours() {
    local dir
    case "$1" in "$HERE"/*) return 0 ;; esac
    for dir in ${replace[@]+"${replace[@]}"}; do
        case "$1" in "$dir"/*) return 0 ;; esac
    done
    return 1
}

# link <source> <dest>: make dest a link to source unless dest is the operator's own.
link() {
    local src="$1" dest="$2" target
    chmod +x "$src"
    if [ -L "$dest" ]; then
        target=$(readlink "$dest")
        if [ "$target" = "$src" ]; then
            say "ok" "$dest"
        elif ours "$target"; then
            ln -sfn "$src" "$dest" && say "repointed" "$dest -> $src"
        else
            say "own" "$dest links to $target; left alone"
        fi
    elif [ -e "$dest" ]; then
        say "own" "$dest is a file of your own; left alone"
    else
        ln -s "$src" "$dest" && say "linked" "$dest -> $src"
    fi
}

# plugin <id> <folder>: link a herdr plugin from its folder here.
plugin() {
    local id="$1" dir="$2" root
    root=$("$herdr" plugin list --plugin "$id" --json 2>/dev/null | python3 -c 'import json, sys
p = json.load(sys.stdin).get("result", {}).get("plugins") or [{}]
print(p[0].get("plugin_root") or "")' 2>/dev/null)
    if [ "$root" = "$dir" ]; then
        say "ok" "herdr plugin $id"
    elif [ -n "$root" ] && ! ours "$root/"; then
        say "own" "herdr plugin $id is linked from $root; left alone"
    else
        [ -z "$root" ] || "$herdr" plugin unlink "$id" >/dev/null 2>&1 || true
        if "$herdr" plugin link "$dir" >/dev/null 2>&1; then
            say "linked" "herdr plugin $id -> $dir"
        else
            err "herdr plugin link $dir failed"
        fi
    fi
}

mkdir -p "$BIN" "$HOOKS_DEST"
link "$HERE/core/boxstep.py" "$BIN/boxstep"
link "$HERE/core/ingest.py" "$BIN/herdr-inbox-ingest"
link "$HERE/adapters/herdr/agent-focus.sh" "$BIN/herdr-agent-focus.sh"
link "$HERE/adapters/claude-code/herdr-answers-guard.py" "$HOOKS_DEST/herdr-answers-guard.py"

herdr=$(command -v herdr || echo "$BIN/herdr")
if [ -x "$herdr" ]; then
    plugin signal426.inbox "$HERE/adapters/herdr/inbox"
    plugin signal426.pick "$HERE/adapters/herdr/pick"
    plugin signal426.ui "$HERE/adapters/herdr/ui"
else
    say "skipped" "herdr not found, so the inbox, picker and view plugins aren't linked"
fi

exit $status
