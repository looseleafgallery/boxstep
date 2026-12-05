"""herdr as a surface: where a session is shown, and what herdr observes of each agent pane."""
import json
import os
import shutil
import subprocess

NAME = "herdr"


def placement(env):
    """Where the calling process is shown, or None outside herdr."""
    pane = env.get("HERDR_PANE_ID")
    return {"surface": NAME, "pane": pane} if pane else None


def _binary(env):
    # HERDR_BIN_PATH names the server's own binary, which can be gone after an upgrade
    for path in (env.get("HERDR_BIN_PATH"), shutil.which("herdr", path=env.get("PATH")),
                 os.path.join(env.get("HOME") or os.path.expanduser("~"), ".local/bin/herdr")):
        if path and os.access(path, os.X_OK):
            return path
    return None


def _call(binary, *args):
    out = subprocess.run([binary, *args], capture_output=True, text=True, timeout=5)
    return json.loads(out.stdout)["result"]


def rows(agents, workspaces, tabs):
    """herdr's three lists as boxstep's pane rows."""
    ws = {w["workspace_id"]: w.get("label") for w in workspaces}
    tab = {t["tab_id"]: t.get("label") for t in tabs}
    return [{
        "pane": a["pane_id"],
        "session_id": (a.get("agent_session") or {}).get("value") or None,
        "status": a.get("agent_status") or "unknown",
        "title": a.get("terminal_title_stripped") or a.get("agent") or None,
        "place": "%s / %s" % (ws.get(a.get("workspace_id")) or a.get("workspace_id"),
                              tab.get(a.get("tab_id")) or a.get("tab_id")),
        "dir": os.path.basename(a.get("foreground_cwd") or a.get("cwd") or ""),
    } for a in agents]


def focus(env, pane):
    """Shows a pane. Returns None, or why it couldn't."""
    binary = _binary(env)
    if not binary:
        return "herdr can't be found"
    try:
        out = subprocess.run([binary, "agent", "focus", pane], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as exc:
        return "herdr could not go to %s: %s" % (pane, exc)
    if out.returncode:
        return "herdr could not go to %s: %s" % (pane, (out.stderr or out.stdout).strip()[:120] or "exit %d" % out.returncode)
    return None


def deliver(env, pane, text):
    """Submits text to the agent in a pane, as if typed there. Returns None, or why it couldn't."""
    binary = _binary(env)
    if not binary:
        return "herdr can't be found"
    try:
        out = subprocess.run([binary, "agent", "prompt", pane, text], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        return "herdr could not reach %s: %s" % (pane, exc)
    if out.returncode:
        said = (out.stderr or out.stdout).strip()
        if "agent_blocked" in said:
            return "the agent in %s is waiting on a prompt of its own: answer that first" % pane
        return "herdr could not reach %s: %s" % (pane, said[:120] or "exit %d" % out.returncode)
    return None


def read(env, pane, lines=200):
    """The last `lines` lines a pane showed, as (text, None), or (None, why it couldn't be read)."""
    binary = _binary(env)
    if not binary:
        return None, "herdr can't be found"
    try:
        out = subprocess.run([binary, "agent", "read", pane, "--source", "recent", "--lines", str(int(lines)), "--format", "text"],
                             capture_output=True, text=True, timeout=5)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return None, "herdr could not read %s: %s" % (pane, exc)
    if out.returncode:
        return None, "herdr could not read %s: %s" % (pane, (out.stderr or out.stdout).strip()[:120] or "exit %d" % out.returncode)
    return out.stdout, None


_AGENT_PANES = None  # the panes the last listing said hold an agent


def pane_sessions(env):
    """{pane: the session id herdr itself reports for it, or None}, for every pane herdr has,
    agent or not. None when herdr can't be asked."""
    global _AGENT_PANES
    binary = _binary(env)
    if not binary:
        return None
    try:
        panes = _call(binary, "pane", "list")["panes"]
        found = {p["pane_id"]: (p.get("agent_session") or {}).get("value") or None for p in panes}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return None
    _AGENT_PANES = {p["pane_id"] for p in panes if p.get("agent")}
    return found


def pane_commands(env, panes):
    """{pane: the command line of its foreground process}, for those of `panes` that hold an
    agent. One call to herdr for each, so ask only about panes herdr reports no session for."""
    binary = _binary(env)
    found = {}
    for pane in panes if binary else []:
        if _AGENT_PANES is not None and pane not in _AGENT_PANES:
            continue
        try:
            procs = _call(binary, "pane", "process-info", "--pane", pane)["process_info"]["foreground_processes"]
            argv = procs[0]["argv"]
        except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError):
            continue
        if isinstance(argv, list) and all(isinstance(a, str) for a in argv):
            found[pane] = argv
    return found


def pane_ids(env):
    """Every pane herdr has, agent or not, or None when herdr can't be asked."""
    found = pane_sessions(env)
    return None if found is None else list(found)


def panes(env):
    """Every pane running an agent, or None when herdr can't be asked.

    StatusChanged is herdr's event; listing on each call stands in for subscribing to it.
    """
    binary = _binary(env)
    if not binary:
        return None
    try:
        agents = _call(binary, "agent", "list")["agents"]
        workspaces = _call(binary, "workspace", "list")["workspaces"]
        tabs = []
        for w in workspaces:
            tabs += _call(binary, "tab", "list", "--workspace", w["workspace_id"])["tabs"]
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None
    return rows(agents, workspaces, tabs)
