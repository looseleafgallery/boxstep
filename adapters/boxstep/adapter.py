"""boxstep's own terminal host as a surface: where a session is shown, and which workspace it is in.

The host is `boxstep-host` (host/). This asks it things through `boxstep-host ctl`, which prints
JSON. It answers a caller in one of the host's terminals, and one in a plain terminal while a
host runs. The core asks a caller's own surface alone, so inside another surface it isn't asked.
"""
import json
import os
import re
import shutil
import subprocess
import time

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


def meant(env):
    """The handle of the agent the operator started the caller's terminal for, or None."""
    return (env.get("BOXSTEP_AGENT") or None) if env.get("BOXSTEP_TERMINAL") else None


def meant_new(env):
    """The role the operator asked for a new agent of, in the caller's terminal, or None."""
    return (env.get("BOXSTEP_NEW_AGENT") or None) if env.get("BOXSTEP_TERMINAL") else None


def _binary(env):
    built = os.path.join(os.path.dirname(os.path.dirname(HERE)), "host", "zig-out", "bin", "boxstep-host")
    for path in (env.get("BOXSTEP_HOST_BIN"), shutil.which("boxstep-host", path=env.get("PATH")), built):
        if path and os.access(path, os.X_OK):
            return path
    return None


def _ask(env, *words):
    """One call to the host: (its answer, None), or (None, why there is none)."""
    binary = _binary(env)
    if not binary:
        return None, "boxstep-host can't be found"
    try:
        out = subprocess.run([binary, "ctl", *words], capture_output=True, text=True, timeout=5, env=env)
        if out.returncode:
            said = out.stderr.strip()
            return None, (said[len("boxstep-host: "):] if said.startswith("boxstep-host: ") else said)[:120] or "exit %d" % out.returncode
        return json.loads(out.stdout), None
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return None, str(exc)


def _call(env, *words):
    """One call to the host. Its answer, or None when there is no host or it refused."""
    return _ask(env, *words)[0]


def usable(env):
    """Whether this surface can be asked to open things: from inside the host, or while one runs."""
    return bool(env.get("BOXSTEP_TERMINAL")) or _call(env, "list") is not None


def _terminals(env):
    """Every terminal the host has, as (workspace, terminal) pairs, or None when it can't be asked."""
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


def terminal_ids(env):
    """The host's id for every terminal it has, whatever runs in it, or None when it can't be
    asked. An id is never given twice."""
    return pane_ids(env)


def focus(env, pane):
    """Brings a terminal into view. Returns None, or why it couldn't."""
    _, why = _ask(env, "view", str(pane))
    return "boxstep's host could not go to %s: %s" % (pane, why) if why else None


def close(env, pane):
    """Closes a terminal by hanging up on what runs in it. Returns None, or why it couldn't. A
    program may ignore a hang-up, so this waits to see the terminal go."""
    _, why = _ask(env, "close", str(pane))
    if why:
        return "boxstep's host could not close %s: %s" % (pane, why)
    end = time.time() + 2
    while time.time() < end:
        ids = pane_ids(env)
        if ids is None or str(pane) not in ids:
            return None
        time.sleep(0.05)
    return "%s was told to end and is still running" % pane


def deliver(env, pane, text):
    """Submits text to the agent in a terminal, as if typed there. Returns None, or why it
    couldn't. The line and the enter that submits it are sent apart: an agent's interface can
    take a line that arrives with its enter for a paste."""
    for _, t in _terminals(env) or []:
        if str(t["id"]) == str(pane) and t.get("status") == "blocked" and not t.get("guessed"):
            return "the agent in %s is waiting on a prompt of its own: answer that first" % pane
    for part in (text, "\r"):
        _, why = _ask(env, "send", str(pane), part)
        if why:
            return "boxstep's host could not reach %s: %s" % (pane, why)
        time.sleep(0.05)
    return None


def read(env, pane, lines=200):
    """The last `lines` lines a terminal showed, as (text, None), or (None, why it couldn't be read)."""
    found, why = _ask(env, "read", str(pane), str(int(lines)))
    if why or not isinstance((found or {}).get("text"), str):
        return None, "boxstep's host could not read %s: %s" % (pane, why or "it gave no text")
    return found["text"], None


def _own_workspace(env):
    """The name of the workspace the caller is in, else of the one in view, else ""."""
    at = (here(env) or {}).get("pane") if not env.get("BOXSTEP_WORKSPACE") else None
    return env.get("BOXSTEP_WORKSPACE") or next(
        (ws["name"] for ws, t in (_terminals(env) or [] if at else []) if str(t["id"]) == at), "")


def open_terminal(env):
    """A new terminal in the caller's workspace, or from outside the host in the one in view,
    shown. Returns (its pane, None), or (None, why it couldn't)."""
    found, why = _ask(env, "open", _own_workspace(env))
    if why:
        return None, "boxstep's host could not open a terminal: %s" % why
    return str(found["terminal"]), None


def open_terminal_beside(env, pane=None):
    """A new terminal for work beside the agent in `pane`: one more in that terminal's workspace,
    so in its folder. With no pane, where `open_terminal` opens one. Returns ({"pane", "id"}, None), or
    (None, why it couldn't).

    INVARIANT: it is not shown; the caller goes to it once it has recorded what it is for."""
    name = next((ws["name"] for ws, t in _terminals(env) or [] if pane and str(t["id"]) == str(pane)), None)
    name = name or _own_workspace(env)
    found, why = _ask(env, "open", name, "hidden")
    if why:
        return None, "boxstep's host could not open a terminal: %s" % why
    return {"pane": str(found["terminal"]), "id": str(found["terminal"])}, None


def start_agent(env, executable, args, cwd, name):
    """A new agent, shown once it has started: `executable` with `args`, in the workspace `name`.
    The workspace is made in `cwd` when the host has none of that name; when it has one in that
    folder the agent joins it. Returns (its pane, None), or (None, why it couldn't).

    INVARIANT: nothing is shown until the agent has started, so a start that fails leaves the
    caller's view on screen to say why."""
    name = re.sub(r"[^A-Za-z0-9._-]", "-", name).lstrip(".")[:64] or "agent"
    folder = os.path.realpath(cwd)
    found, why = _ask(env, "list")
    if why:
        return None, "boxstep's host could not start %s: %s" % (name, why)
    there = next((ws for ws in found.get("workspaces") or [] if ws.get("name") == name), None)
    if there and there.get("folder") != folder:
        return None, "the workspace %s is in %s: start it from there, or close that workspace first" % (name, there.get("folder"))
    asked = ["open", name, "hidden"] if there else ["workspace", name, folder, "hidden"]
    made, why = _ask(env, *asked, "--", executable, *args)
    if why:
        return None, "boxstep's host could not start %s: %s" % (name, why)
    pane = str(made["terminal"])
    time.sleep(0.4)  # a program that can't be run is gone by now, and its terminal with it
    if pane not in (pane_ids(env) or []):
        return None, "%s did not start: %s ended at once" % (name, executable)
    unseen = focus(env, pane)
    return pane, "%s started, but %s" % (name, unseen) if unseen else None
