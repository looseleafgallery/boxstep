"""A surface with no multiplexer behind it, for tests: its panes are a JSON file.

BOXSTEP_FAKE_SURFACE names the file and BOXSTEP_FAKE_PANE the pane the caller runs in. Without
the file the surface can't be asked. It is not under adapters/, so nothing loads it unless a
test puts it there as `<folder>/fake/adapter.py`.

The file: {"panes": [...], "focused": a pane or null, "typed": [[pane, text], ...], "made": n,
"missing": [executables that won't start]}. A pane: {"pane", "id", "agent" (true when it holds
one), "session_id", "status", "title", "place", "dir", "argv", "screen"}.
"""
import json
import os

NAME = "fake"


def make(path, panes=(), **more):
    """Writes a surface with these panes to `path` and returns the environment to ask it from."""
    world = dict({"panes": [dict(p) for p in panes], "focused": None, "typed": [], "made": 0, "missing": []}, **more)
    with open(path, "w") as f:
        json.dump(world, f)
    return {"BOXSTEP_FAKE_SURFACE": path}


def world(env):
    """The surface as it stands, or None when it can't be asked."""
    try:
        with open(env.get("BOXSTEP_FAKE_SURFACE") or "") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save(env, w):
    tmp = env["BOXSTEP_FAKE_SURFACE"] + ".tmp"
    with open(tmp, "w") as f:
        json.dump(w, f)
    os.replace(tmp, env["BOXSTEP_FAKE_SURFACE"])


def _pane(w, pane):
    return next((p for p in w["panes"] if p["pane"] == pane), None)


def _new(w, **fields):
    """A pane whose name and id were never given before."""
    w["made"] += 1
    made = dict({"pane": "f%d" % w["made"], "id": "term-%d" % w["made"], "agent": False, "session_id": None,
                 "status": "unknown", "title": None, "place": "fake / %d" % w["made"], "dir": "", "argv": ["sh"],
                 "screen": ""}, **fields)
    w["panes"].append(made)
    return made


CANT = "the fake surface can't be asked"


def placement(env):
    pane = env.get("BOXSTEP_FAKE_PANE")
    return {"surface": NAME, "pane": pane} if pane else None


def panes(env):
    w = world(env)
    if w is None:
        return None
    return [{"pane": p["pane"], "session_id": p.get("session_id"), "status": p.get("status") or "unknown",
             "title": p.get("title"), "place": p.get("place"), "dir": p.get("dir")} for p in w["panes"] if p.get("agent")]


def pane_sessions(env):
    w = world(env)
    return None if w is None else {p["pane"]: p.get("session_id") for p in w["panes"]}


def pane_ids(env):
    found = pane_sessions(env)
    return None if found is None else list(found)


def pane_commands(env, panes):
    w = world(env) or {"panes": []}
    return {p["pane"]: p["argv"] for p in w["panes"] if p["pane"] in panes and p.get("agent") and p.get("argv")}


def terminals(env):
    w = world(env)
    if w is None:
        return None
    return [{"pane": p["pane"], "id": p.get("id"), "title": p.get("title"), "place": p.get("place"), "dir": p.get("dir")}
            for p in w["panes"] if not p.get("agent") and p["pane"] != env.get("BOXSTEP_FAKE_PANE")]


def terminal_ids(env):
    w = world(env)
    return None if w is None else [p["id"] for p in w["panes"] if p.get("id")]


def here(env, pane=None):
    w = world(env)
    found = _pane(w, pane or w.get("focused")) if w else None
    return {"pane": found["pane"], "id": found.get("id")} if found else None


def focus(env, pane):
    w = world(env)
    if w is None:
        return CANT
    if not _pane(w, pane):
        return "the fake surface has no pane %s" % pane
    w["focused"] = pane
    _save(env, w)
    return None


def close(env, pane):
    w = world(env)
    if w is None:
        return CANT
    if not _pane(w, pane):
        return "the fake surface has no pane %s" % pane
    w["panes"] = [p for p in w["panes"] if p["pane"] != pane]
    w["focused"] = None if w.get("focused") == pane else w.get("focused")
    _save(env, w)
    return None


def read(env, pane, lines=200):
    w = world(env)
    if w is None:
        return None, CANT
    found = _pane(w, pane)
    if not found:
        return None, "the fake surface has no pane %s" % pane
    return "".join((found.get("screen") or "").splitlines(True)[-int(lines):]), None


def deliver(env, pane, text):
    w = world(env)
    if w is None:
        return CANT
    found = _pane(w, pane)
    if not found:
        return "the fake surface has no pane %s" % pane
    if not found.get("agent"):
        return "%s holds no agent" % pane
    if found.get("status") == "blocked":
        return "the agent in %s is waiting on a prompt of its own: answer that first" % pane
    w["typed"].append([pane, text])
    _save(env, w)
    return None


def open_terminal(env):
    w = world(env)
    if w is None:
        return None, CANT
    made = _new(w)
    w["focused"] = made["pane"]
    _save(env, w)
    return made["pane"], None


def open_terminal_beside(env, pane=None):
    w = world(env)
    if w is None:
        return None, CANT
    beside = _pane(w, pane) if pane else None
    if pane and not beside:
        return None, "the fake surface has no pane %s" % pane
    made = _new(w, dir=beside.get("dir") if beside else "", place=beside.get("place") if beside else None)
    _save(env, w)  # not shown: the caller goes to it
    return {"pane": made["pane"], "id": made["id"]}, None


def start_agent(env, executable, args, cwd, name):
    w = world(env)
    if w is None:
        return None, CANT
    if executable in w.get("missing", []):
        return None, "the fake surface could not start %s: %s not found" % (name, executable)
    made = _new(w, agent=True, status="idle", title=name, dir=os.path.basename(cwd), argv=[executable, *args])
    w["focused"] = made["pane"]
    _save(env, w)
    return made["pane"], None
