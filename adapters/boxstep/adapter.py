"""boxstep's own terminal host as a surface: where a session is shown, and which workspace it is in.

The host is `boxstep-host` (host/). This asks it things through `boxstep-host ctl`, which prints
JSON. It answers only for a caller that is itself in one of the host's terminals: while another
surface is still in use beside the host, a command run there is about that surface.
"""
import json
import os
import shutil
import subprocess

NAME = "boxstep"
HERE = os.path.dirname(os.path.abspath(__file__))


def placement(env):
    """Where the calling process is shown, or None outside the host."""
    pane = env.get("BOXSTEP_TERMINAL")
    return {"surface": NAME, "pane": pane} if pane else None


def workspace(env):
    """The workspace the calling process is in, {"name", "folder"}, or None outside the host."""
    name = env.get("BOXSTEP_WORKSPACE")
    if not name or not env.get("BOXSTEP_TERMINAL"):
        return None
    return {"name": name, "folder": env.get("BOXSTEP_WORKSPACE_FOLDER") or None}


def _binary(env):
    built = os.path.join(os.path.dirname(os.path.dirname(HERE)), "host", "zig-out", "bin", "boxstep-host")
    for path in (env.get("BOXSTEP_HOST_BIN"), shutil.which("boxstep-host", path=env.get("PATH")), built):
        if path and os.access(path, os.X_OK):
            return path
    return None


def _call(env, *words):
    """One call to the host. Its answer, or None when there is no host or it refused."""
    binary = _binary(env)
    if not binary:
        return None
    try:
        out = subprocess.run([binary, "ctl", *words], capture_output=True, text=True, timeout=5, env=env)
        return json.loads(out.stdout) if out.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _terminals(env):
    """Every terminal the host has, as (workspace, terminal) pairs, or None when it can't be asked
    or the caller is not in the host."""
    if not env.get("BOXSTEP_TERMINAL"):
        return None
    found = _call(env, "list")
    try:
        return [(ws, t) for ws in found["workspaces"] for t in ws["terminals"]]
    except (KeyError, TypeError):
        return None


def _row(ws, t):
    return {
        "pane": str(t["id"]),
        "title": t.get("title") or t.get("name") or None,
        "place": ws.get("name"),
        "workspace": ws.get("name"),
        "dir": os.path.basename(ws.get("folder") or ""),
    }


def pane_sessions(env):
    """{pane: the session id the host was told it holds, or None}, for every terminal the host
    has. None when the host can't be asked."""
    found = _terminals(env)
    return None if found is None else {str(t["id"]): t.get("session") or None for _, t in found}


def pane_ids(env):
    """Every terminal the host has, or None when it can't be asked."""
    found = pane_sessions(env)
    return None if found is None else list(found)


def panes(env):
    """Every terminal that holds an agent session, or None when the host can't be asked. The
    status is what its harness's hooks last told the host: working, blocked, idle or unknown.
    One that ends in `?` is the host's guess from a key the operator pressed, since no hook
    fires at an interruption."""
    found = _terminals(env)
    if found is None:
        return None
    return [dict(_row(ws, t), session_id=t["session"],
                 status=(t.get("status") or "unknown") + ("?" if t.get("guessed") else ""))
            for ws, t in found if t.get("session")]


def terminals(env):
    """Every terminal with no agent session in it, but the caller's own, or None when the host
    can't be asked. A terminal's id is never given twice, so it serves as `id` too."""
    found = _terminals(env)
    if found is None:
        return None
    return [dict(_row(ws, t), id=str(t["id"])) for ws, t in found
            if not t.get("session") and str(t["id"]) != env.get("BOXSTEP_TERMINAL")]


def here(env, pane=None):
    """Where the operator is: `pane` when the caller knows it, else the terminal in view.
    Returns {"pane", "id"}, or None when the host can't be asked or has no such terminal."""
    if not env.get("BOXSTEP_TERMINAL"):
        return None
    found = _call(env, "list")
    try:
        ids = [str(t["id"]) for ws in found["workspaces"] for t in ws["terminals"]]
        at = pane if pane else None if found.get("view") is None else str(found["view"])
    except (KeyError, TypeError):
        return None
    return {"pane": at, "id": at} if at in ids else None


def session_in(env, pane, session_id):
    """Tells the host which agent session a terminal holds, or with None that it holds none.
    The host only knows what its terminals print; boxstep's hooks know what runs in them."""
    _call(env, "agent", str(pane), *([session_id] if session_id else []))


def activity(env, pane, session_id, status):
    """Tells the host what the agent session in a terminal is doing: working, blocked or idle.
    The host refuses it for a terminal that holds another session."""
    _call(env, "status", str(pane), session_id, status)
