#!/usr/bin/env python3
"""Measures what Claude Code's hooks report, to learn whether they can be the only source of an
agent's activity: working, idle, or blocked on a question of its own.

As a hook (no arguments) it reads one hook input on stdin and appends one line to a log. It keeps
the event's name, the session, the tool's name and a notification's own words; it never keeps a
prompt, a tool's input or its output. It always exits 0 and prints nothing, so it can't change
what a session does.

    measure-hooks.py              the hook: stdin is Claude Code's hook input
    measure-hooks.py --summary    what the log shows, a session at a time
    measure-hooks.py --settings   the entries to add to Claude Code's settings

The log is `measure/hooks.jsonl` under boxstep's state folder, or the file BOXSTEP_MEASURE_LOG
names. This is a measuring tool: it is not installed, and it goes once the answer is recorded.

Standard library only.
"""
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone

EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Notification", "Stop",
          "SubagentStop", "SessionEnd")
KEPT = ("session_id", "agent_type", "notification_type", "tool_name", "source", "reason", "stop_hook_active")
MESSAGE_MAX = 200


def log_path(env):
    state = env.get("XDG_STATE_HOME") or os.path.join(env.get("HOME") or os.path.expanduser("~"), ".local", "state")
    return env.get("BOXSTEP_MEASURE_LOG") or os.path.join(state, "boxstep", "measure", "hooks.jsonl")


def record(payload, now):
    """One hook input as the line that is kept. `keys` names every field the input had, so a
    field this tool doesn't know about is seen without its value being kept."""
    line = {"at": now, "event": payload.get("hook_event_name")}
    for key in KEPT:
        if payload.get(key) is not None:
            line[key] = payload[key]
    if payload.get("agent_id"):
        line["subagent"] = True
    if line["event"] == "Notification" and isinstance(payload.get("message"), str):
        line["message"] = payload["message"][:MESSAGE_MAX]
    line["keys"] = sorted(payload)
    return line


def activity(line):
    """What a logged event says the session is doing, or None when it says nothing.
    A subagent's events are its own, not the session's."""
    event = line.get("event")
    if line.get("subagent") or event == "SubagentStop":
        return None
    if event in ("UserPromptSubmit", "PreToolUse", "PostToolUse"):
        return "working"
    if event in ("Stop", "SessionStart"):
        return "idle"
    if event == "SessionEnd":
        return "ended"
    if event == "Notification":
        kind = line.get("notification_type") or ""
        said = (line.get("message") or "").lower()
        if "permission" in kind or "permission" in said:
            return "blocked"
        if "idle" in kind or "waiting for your input" in said:
            return "idle"
    return None


def _seconds(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def spans(lines):
    """[(state, seconds it lasted, the event that began it, the event that ended it or None)]
    for one session's lines, oldest first. An event that repeats the state extends its span."""
    found, state, began, opener = [], None, None, None
    for line in lines:
        to = activity(line)
        if to is None or to == state:
            continue
        if state is not None:
            found.append((state, _seconds(line["at"]) - began, opener, line["event"]))
        state, began, opener = to, _seconds(line["at"]), line["event"]
    if state is not None:
        found.append((state, _seconds(lines[-1]["at"]) - began, opener, None))
    return found


def read_log(path):
    """{session id: its lines, oldest first}. A last line cut short mid-append is left out."""
    sessions = {}
    try:
        with open(path) as f:
            for raw in f:
                try:
                    line = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(line, dict) and line.get("at"):
                    sessions.setdefault(line.get("session_id") or "?", []).append(line)
    except FileNotFoundError:
        pass
    return sessions


def summary(sessions):
    """The log as text: per session its events, how long it was in each state, and the two things
    that would make hooks a poor only source: work that began while the session counted as idle, and a
    blocked state that nothing ended."""
    if not sessions:
        return "nothing logged yet\n"
    out = []
    for sid, lines in sessions.items():
        counts = Counter(line.get("event") or "?" for line in lines)
        found = spans(lines)
        out.append("session %s  (%d events, %s to %s)" % (sid, len(lines), lines[0]["at"], lines[-1]["at"]))
        out.append("  events:   " + ", ".join("%s %d" % pair for pair in sorted(counts.items())))
        totals = Counter()
        for state, lasted, _, _ in found:
            totals[state] += lasted
        out.append("  time in:  " + (", ".join("%s %.0fs" % pair for pair in sorted(totals.items())) or "no state seen"))
        blocked = [(lasted, ended) for state, lasted, _, ended in found if state == "blocked"]
        out.append("  blocked:  %d time(s)" % len(blocked) + "".join(
            "\n            for %.0fs, ended by %s" % (lasted, ended or "nothing: still blocked at the last event")
            for lasted, ended in blocked))
        late = sum(1 for before, (state, _, opener, _) in zip([(None,)] + found, found)
                   if state == "working" and before[0] == "idle" and opener != "UserPromptSubmit")
        out.append("  work that began while idle, with no prompt: %d time(s)%s" % (
            late, "" if not late else "  <- a status that only a prompt can set to working would have missed this"))
        said = Counter((line.get("notification_type") or "-", line.get("message") or "-")
                       for line in lines if line.get("event") == "Notification")
        for (kind, message), n in sorted(said.items()):
            out.append("  notification x%d  type=%s  %r" % (n, kind, message))
        unknown = sorted(set(counts) - set(EVENTS))
        if unknown:
            out.append("  events this tool doesn't know: " + ", ".join(unknown))
        out.append("  last state: %s" % (found[-1][0] if found else "none"))
        out.append("")
    return "\n".join(out)


def settings(script):
    """The `hooks` entries that run this file for every event it measures."""
    group = [{"hooks": [{"type": "command", "command": "python3 %s" % script, "timeout": 5}]}]
    return json.dumps({"hooks": {event: group for event in EVENTS}}, indent=2) + "\n"


def main(argv, env=os.environ, stdin=sys.stdin, stdout=sys.stdout):
    if argv[1:2] == ["--summary"]:
        stdout.write(summary(read_log(argv[2] if len(argv) > 2 else log_path(env))))
        return 0
    if argv[1:2] == ["--settings"]:
        stdout.write(settings(os.path.realpath(__file__)))
        return 0
    try:
        payload = json.load(stdin)
        if isinstance(payload, dict):
            path = log_path(env)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            with open(path, "a") as f:
                f.write(json.dumps(record(payload, now)) + "\n")
    except Exception:  # a measuring hook must never get in a session's way
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
