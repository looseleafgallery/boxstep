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


def within(env):
    """Whether the caller runs inside herdr. A plugin's popup, and a command a key runs, are in no
    pane, but herdr gives them its socket all the same."""
    return bool(env.get("HERDR_PANE_ID") or env.get("HERDR_SOCKET_PATH"))


def inherited(env):
    """The variables herdr gives a program in one of its panes, for whoever starts a terminal that
    is in none of them. herdr's own hook reports a session to the pane these name."""
    names = [name for name in env if name.startswith("HERDR_")]
    if env.get("TERM_PROGRAM") == NAME:
        names += [name for name in ("TERM_PROGRAM", "TERM_PROGRAM_VERSION") if name in env]
    return sorted(names)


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


NO_AGENT = "agent_not_found"  # herdr's answer when a pane holds no agent: a terminal


def _tab_of(binary, pane):
    return next((p.get("tab_id") for p in _call(binary, "pane", "list")["panes"] if p.get("pane_id") == pane), None)


def focus(env, pane):
    """Shows a pane. Returns None, or why it couldn't. herdr goes to a pane with no agent by its
    tab, so in a tab of several panes the one shown is the one last used there."""
    binary = _binary(env)
    if not binary:
        return "herdr can't be found"
    try:
        out = subprocess.run([binary, "agent", "focus", pane], capture_output=True, text=True, timeout=5)
        if out.returncode and NO_AGENT in out.stderr + out.stdout:
            tab = _tab_of(binary, pane)
            if tab:
                out = subprocess.run([binary, "tab", "focus", tab], capture_output=True, text=True, timeout=5)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        return "herdr could not go to %s: %s" % (pane, exc)
    if out.returncode:
        return "herdr could not go to %s: %s" % (pane, (out.stderr or out.stdout).strip()[:120] or "exit %d" % out.returncode)
    return None


def close(env, pane):
    """Closes a pane, which ends what runs in it. Returns None, or why it couldn't."""
    binary = _binary(env)
    if not binary:
        return "herdr can't be found"
    try:
        out = subprocess.run([binary, "pane", "close", pane], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as exc:
        return "herdr could not close %s: %s" % (pane, exc)
    if out.returncode:
        return "herdr could not close %s: %s" % (pane, (out.stderr or out.stdout).strip()[:120] or "exit %d" % out.returncode)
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
        asked = [pane, "--source", "recent", "--lines", str(int(lines)), "--format", "text"]
        out = subprocess.run([binary, "agent", "read", *asked], capture_output=True, text=True, timeout=5)
        if out.returncode and NO_AGENT in out.stderr + out.stdout:
            out = subprocess.run([binary, "pane", "read", *asked], capture_output=True, text=True, timeout=5)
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


def terminals(env):
    """Every pane with no agent in it, but the caller's own, or None when herdr can't be asked."""
    binary = _binary(env)
    if not binary:
        return None
    try:
        panes = _call(binary, "pane", "list")["panes"]
        ws = {w["workspace_id"]: w.get("label") for w in _call(binary, "workspace", "list")["workspaces"]}
        tab = {}
        for w in {p.get("workspace_id") for p in panes if not p.get("agent")}:
            tab.update({t["tab_id"]: t.get("label") for t in _call(binary, "tab", "list", "--workspace", w)["tabs"]})
        return [{
            "pane": p["pane_id"],
            "id": p.get("terminal_id") or None,
            "title": p.get("terminal_title") or None,
            "place": "%s / %s" % (ws.get(p.get("workspace_id")) or p.get("workspace_id"),
                                  tab.get(p.get("tab_id")) or p.get("tab_id")),
            "dir": os.path.basename(p.get("foreground_cwd") or p.get("cwd") or ""),
        } for p in panes if not p.get("agent") and p["pane_id"] != env.get("HERDR_PANE_ID")]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return None


def terminal_ids(env):
    """herdr's own id for every terminal it has, whatever runs in it, or None when it can't be
    asked. A pane's name can be given again after it closes; this id is not."""
    binary = _binary(env)
    if not binary:
        return None
    try:
        return [p["terminal_id"] for p in _call(binary, "pane", "list")["panes"] if p.get("terminal_id")]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return None


def here(env, pane=None):
    """Where the operator is: `pane` when the caller knows it, else the pane herdr has focused.
    Returns {"pane", "id"}, or None when herdr can't be asked or has no such pane."""
    binary = _binary(env)
    if not binary:
        return None
    try:
        panes = _call(binary, "pane", "list")["panes"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return None
    for p in panes:
        if p.get("pane_id") == pane if pane else p.get("focused"):
            return {"pane": p["pane_id"], "id": p.get("terminal_id") or None}
    return None


def open_terminal_beside(env, pane=None):
    """A new terminal for work beside the agent in `pane`: a tab of its own in that pane's
    workspace, started in its folder. With no pane, a workspace of its own. Returns
    ({"pane", "id"}, None), or (None, why it couldn't).

    INVARIANT: it is not shown; the caller goes to it once it has recorded what it is for."""
    binary = _binary(env)
    if not binary:
        return None, "herdr can't be found"
    try:
        if pane:
            beside = _call(binary, "pane", "get", pane)["pane"]
            asked = ["tab", "create", "--workspace", beside["workspace_id"],
                     "--cwd", beside.get("foreground_cwd") or beside.get("cwd") or env.get("HOME") or os.path.expanduser("~")]
        else:
            asked = ["workspace", "create", "--cwd", env.get("HOME") or os.path.expanduser("~")]
        out = subprocess.run([binary, *asked, "--no-focus"], capture_output=True, text=True, timeout=5)
        if out.returncode:
            return None, "herdr could not open a terminal: %s" % ((out.stderr or out.stdout).strip()[:120] or "exit %d" % out.returncode)
        made = json.loads(out.stdout)["result"]["root_pane"]
        return {"pane": made["pane_id"], "id": made.get("terminal_id") or None}, None
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        return None, "herdr could not open a terminal: %s" % exc


def open_terminal(env):
    """A new terminal in a workspace of its own, shown. Returns (its pane, None), or (None, why
    it couldn't)."""
    binary = _binary(env)
    if not binary:
        return None, "herdr can't be found"
    try:
        out = subprocess.run([binary, "workspace", "create", "--cwd", env.get("HOME") or os.path.expanduser("~"), "--focus"],
                             capture_output=True, text=True, timeout=5)
        if out.returncode:
            return None, "herdr could not open a terminal: %s" % ((out.stderr or out.stdout).strip()[:120] or "exit %d" % out.returncode)
        return json.loads(out.stdout)["result"]["root_pane"]["pane_id"], None
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        return None, "herdr could not open a terminal: %s" % exc


NOT_READY = "agent_not_ready"  # it started, and waits on a question of its own before its first prompt


def _runs(binary, pane, executable):
    """True when `executable` is what runs in the pane: it started, however slowly."""
    try:
        procs = _call(binary, "pane", "process-info", "--pane", pane)["process_info"]["foreground_processes"]
        return any(os.path.basename(p["argv"][0]) == executable for p in procs)
    except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError):
        return False


def start_agent(env, executable, args, cwd, name):
    """A new agent in a workspace of its own, shown once it has started: `executable` with `args`,
    started in `cwd` and labelled `name`. Returns (its pane, None), or (None, why it couldn't); a
    workspace made for an agent that did not start is closed again.

    INVARIANT: nothing is shown until the agent has started, so a start that fails leaves the
    caller's view on screen to say why."""
    binary = _binary(env)
    if not binary:
        return None, "herdr can't be found"
    pane = None
    try:
        out = subprocess.run([binary, "workspace", "create", "--cwd", cwd, "--label", name, "--no-focus"],
                             capture_output=True, text=True, timeout=5)
        if out.returncode:
            return None, "herdr could not open a place for %s: %s" % (name, (out.stderr or out.stdout).strip()[:120] or "exit %d" % out.returncode)
        pane = json.loads(out.stdout)["result"]["root_pane"]["pane_id"]
        out = subprocess.run([binary, "agent", "start", name, "--kind", executable, "--pane", pane, "--timeout", "20000", "--", *args],
                             capture_output=True, text=True, timeout=30)
        if out.returncode and NOT_READY not in out.stderr + out.stdout and not _runs(binary, pane, executable):
            why = "herdr could not start %s: %s" % (name, (out.stderr or out.stdout).strip()[:120] or "exit %d" % out.returncode)
            close(env, pane)
            return None, why
        unseen = focus(env, pane)
        return pane, "%s started, but %s" % (name, unseen) if unseen else None
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        if pane:
            close(env, pane)
        return None, "herdr could not start %s: %s" % (name, exc)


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
