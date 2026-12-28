#!/usr/bin/env bash
# Links boxstep into place on this machine. Safe to re-run; changes only its own links.
#
#   ~/.local/bin/boxstep                     the index of instances and sessions, and the hook entry
#   ~/.local/bin/herdr-inbox-ingest          the writer and reader of lists and cards
#   ~/.local/bin/herdr-agent-focus.sh        jumps to a session's pane by name
#   ~/.local/bin/boxstep-host                the terminal host, built here first when Zig is installed
#   ~/.claude/hooks/herdr-answers-guard.py   the Claude Code hook; registering it is the settings' job
#   herdr plugins boxstep.inbox, boxstep.pick and boxstep.ui
#
# A host that is running then becomes the one just built, with its terminals kept. So after a pull,
# running this again is the whole update.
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

# Named identities and consultations are optional. Native agents also run without Go.
if command -v go >/dev/null 2>&1 && go env GOVERSION >/dev/null 2>&1; then
    (cd "$HERE" && go build -o .boxstep-bin/identity ./cmd/boxstep-identity) || err "could not build the Git identity helper"
    (cd "$HERE" && go build -o .boxstep-bin/consult ./cmd/boxstep-consult) || err "could not build the consultation helper"
else
    say "skipped" "Go unavailable; named Git identities and consultations need the helpers (see README)"
fi

mkdir -p "$BIN" "$HOOKS_DEST"
link "$HERE/core/boxstep.py" "$BIN/boxstep"
link "$HERE/core/ingest.py" "$BIN/herdr-inbox-ingest"
link "$HERE/adapters/herdr/agent-focus.sh" "$BIN/herdr-agent-focus.sh"
link "$HERE/adapters/claude-code/herdr-answers-guard.py" "$HOOKS_DEST/herdr-answers-guard.py"

# The link is checked before the running host is touched: a host started from another checkout is
# not this one's to replace.
host_bin=$HERE/host/zig-out/bin/boxstep-host
built=1
if command -v zig >/dev/null 2>&1; then
    say "building" "boxstep-host"
    (cd "$HERE/host" && zig build) || { built=0; err "boxstep-host did not build, so it was left as it was (it needs the Zig that host/README.md names)"; }
elif [ -x "$host_bin" ]; then
    say "skipped" "zig not found, so boxstep-host is the one built here before"
else
    built=0
    say "skipped" "zig not found, so boxstep-host isn't built or linked"
fi
if [ "$built" = 1 ]; then
    link "$host_bin" "$BIN/boxstep-host"
    if [ "$(readlink "$BIN/boxstep-host")" = "$host_bin" ]; then
        if out=$("$host_bin" ctl upgrade 2>&1); then
            say "upgraded" "the running host is now $("$host_bin" version), with its terminals kept"
        elif [ "$out" = "boxstep-host: no host is running" ]; then
            say "ok" "no host is running, so there is none to upgrade"
        else
            err "the running host is still the old one: ${out#boxstep-host: }"
        fi
    fi
fi

herdr=$(command -v herdr || echo "$BIN/herdr")
if [ -x "$herdr" ]; then
    plugin boxstep.inbox "$HERE/adapters/herdr/inbox"
    plugin boxstep.pick "$HERE/adapters/herdr/pick"
    plugin boxstep.ui "$HERE/adapters/herdr/ui"
else
    say "skipped" "herdr not found, so the inbox, picker and view plugins aren't linked"
fi

exit $status
