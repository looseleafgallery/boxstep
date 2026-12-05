"""Claude Code as a harness: turns its hook input into boxstep's session events.

Register `boxstep hook claude-code` for SessionStart, UserPromptSubmit and SessionEnd.
"""
NAME = "claude-code"


def caller_session(env):
    """The session a command was run from."""
    return env.get("CLAUDE_CODE_SESSION_ID") or None


def hook_events(payload):
    """One hook input, as a list of events for the index."""
    sid = payload.get("session_id")
    kind = payload.get("hook_event_name")
    # A subagent's hooks carry its parent's session id and its own agent type.
    if not isinstance(sid, str) or not sid or payload.get("agent_id"):
        return []
    if kind == "SessionEnd":
        return [{"event": "SessionEnded", "session_id": sid, "reason": payload.get("reason") or "other"}]
    if kind not in ("SessionStart", "UserPromptSubmit"):
        return []
    title = payload.get("session_title") or None
    started = {
        "event": "SessionStarted", "session_id": sid, "harness": NAME,
        # No hook fires for a session that was running before the hook was registered, so its
        # first prompt stands in for its start.
        "source": payload.get("source") or "prompt",
        "role": payload.get("agent_type") or title,
        "title": title,
        "transcript_path": payload.get("transcript_path"),
    }
    if kind == "SessionStart":
        return [started]
    # No hook fires at a rename; the next prompt carries the new title.
    return [started, {"event": "SessionRenamed", "session_id": sid, "title": title}]
