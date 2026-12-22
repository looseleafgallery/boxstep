#!/usr/bin/env bash
# Proves install.sh's work still holds on this machine. One PASS, FAIL or SKIP line per check;
# exits non-zero on any failure. Changes nothing.
set -uo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
BIN=$HOME/.local/bin
failures=0

pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s: %s\n' "$1" "$2"; failures=$((failures + 1)); }
skip() { printf 'SKIP  %s: %s\n' "$1" "$2"; }

# linked <label> <source> <dest>
linked() {
    [ "$(readlink "$3" 2>/dev/null)" = "$2" ] && [ -x "$3" ] && pass "$1 linked" \
        || fail "$1" "$3 is not a link to $2; run install.sh"
}

linked "boxstep" "$HERE/core/boxstep.py" "$BIN/boxstep"
linked "herdr-inbox-ingest" "$HERE/core/ingest.py" "$BIN/herdr-inbox-ingest"
linked "herdr-agent-focus.sh" "$HERE/adapters/herdr/agent-focus.sh" "$BIN/herdr-agent-focus.sh"
# While this link's target is missing, the hook's registration lets every call through.
linked "answers guard" "$HERE/adapters/claude-code/herdr-answers-guard.py" "$HOME/.claude/hooks/herdr-answers-guard.py"

if [ -x "$HERE/host/zig-out/bin/boxstep-host" ]; then
    linked "boxstep-host" "$HERE/host/zig-out/bin/boxstep-host" "$BIN/boxstep-host"
elif command -v zig >/dev/null 2>&1; then
    fail "boxstep-host" "not built; run install.sh"
else
    skip "boxstep-host" "not built, and zig not found"
fi

# ── herdr ────────────────────────────────────────────────────────────────────
herdr=$(command -v herdr || echo "$BIN/herdr")
if [ -x "$herdr" ]; then
    for p in inbox pick ui; do
        id="boxstep.$p"
        root=$("$herdr" plugin list --plugin "$id" --json 2>/dev/null | python3 -c 'import json, sys
p = json.load(sys.stdin).get("result", {}).get("plugins") or [{}]
print(p[0].get("plugin_root") or "")' 2>/dev/null)
        [ "$root" = "$HERE/adapters/herdr/$p" ] && pass "herdr $p plugin linked from this repo" \
            || fail "herdr $p plugin" "linked from '${root:-nowhere}'; run install.sh"
    done
else
    skip "herdr plugins" "herdr not found"
fi

# herdr 0.9 resolves agents by pane id and not by terminal id, so a script passing terminal ids
# fails quietly.
if grep -q 'terminal_id' "$HERE/core/inbox.py" "$HERE/adapters/herdr/pick/pick.sh" "$HERE/adapters/herdr/agent-focus.sh"; then
    fail "agent targets" "a script passes terminal ids, which herdr 0.9's agent commands reject"
else
    pass "the inbox, the picker and the jump script name agents by pane id"
fi

# herdr runs plugins with its server's PATH. The picker must find its tools anyway, so run its
# dependency probe with only the system folders on PATH.
out=$(env -i HOME="$HOME" PATH=/usr/bin:/bin bash "$HERE/adapters/herdr/pick/pick.sh" --deps 2>&1)
[ $? -eq 0 ] && pass "the picker finds fzf and jq with only the system folders on PATH, as herdr runs it" \
    || fail "picker tools" "${out:-pick.sh --deps failed}"

exit $((failures > 0))
