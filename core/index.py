"""The index of instances and sessions. See docs/agent-model.md and invariants.md.

An instance is one piece of ongoing work with a handle (`dev`, `dev.2`); a session is one run of
it. The index is one file under the state folder, changed only inside `changing()`, which holds a
lock. Standard library only; names no harness and no surface.
"""
import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone

STATE_DIR = os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "boxstep")
VERSION = 1


class Contended(Exception):
    """A session tried to act for an instance that another session holds."""


class Unplaced(Exception):
    """A session tried to act before it belongs to an instance, or is a child and never will."""


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def empty():
    return {"version": VERSION, "seq": 0, "instances": {}, "sessions": {}}


def read(state_dir=None):
    try:
        with open(os.path.join(state_dir or STATE_DIR, "index.json")) as f:
            doc = json.load(f)
    except FileNotFoundError:
        return empty()
    if not isinstance(doc, dict) or doc.get("version") != VERSION:
        raise ValueError("index.json is not a version %d index" % VERSION)
    doc.setdefault("instances", {})
    doc.setdefault("sessions", {})
    doc.setdefault("seq", 0)
    return doc


@contextmanager
def changing(state_dir=None):
    """Yields the index under the lock and writes it back when the block changed it."""
    state_dir = state_dir or STATE_DIR
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(state_dir, "index.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        idx = read(state_dir)
        before = json.dumps(idx, sort_keys=True)
        yield idx
        if json.dumps(idx, sort_keys=True) == before:
            return
        fd, tmp = tempfile.mkstemp(dir=state_dir, prefix=".index")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(idx, f, indent=1)
            os.replace(tmp, os.path.join(state_dir, "index.json"))
        except BaseException:
            os.unlink(tmp)
            raise


# ── reading ──────────────────────────────────────────────────────────────────

def live_sessions(idx, handle):
    """The instance's running sessions, in the order they last became live."""
    return sorted((sid for sid, s in idx["sessions"].items()
                   if s.get("instance") == handle and not s.get("ended_at")),
                  key=lambda sid: idx["sessions"][sid]["live_seq"])


def writer(idx, handle):
    """The one session that may act for an instance, or None: the one running longest.
    INVARIANT: I1. A session that comes back while another holds the instance waits its turn."""
    live = live_sessions(idx, handle)
    return live[0] if live else None


def require_writer(idx, sid):
    """Returns the session's handle, or raises Contended naming the session that holds it."""
    handle = idx["sessions"][sid].get("instance")
    if not handle:
        parent = idx["sessions"][sid].get("child_of")
        raise Unplaced("this session was started from session %s and has no instance" % parent if parent
                       else "this session has not been placed in an instance yet")
    holder = writer(idx, handle)
    if holder != sid:
        raise Contended("%s is held by session %s; this session may read but not write" % (handle, holder))
    return handle


def last_session(idx, handle):
    """The instance's writer, else the session of it that started last."""
    sid = writer(idx, handle)
    if sid:
        return sid
    own = [sid for sid, s in idx["sessions"].items() if s.get("instance") == handle]
    return max(own, key=lambda sid: idx["sessions"][sid]["started_at"]) if own else None


def has_open_threads(idx, handle):
    """Threads arrive in a later step; until then no instance has any here."""
    return False


# ── the rules ────────────────────────────────────────────────────────────────

def next_handle(idx, role):
    """INVARIANT: I6. Instances are never deleted, so a handle in the index is never free."""
    if role not in idx["instances"]:
        return role
    n = 2
    while "%s.%d" % (role, n) in idx["instances"]:
        n += 1
    return "%s.%d" % (role, n)


def compatible(idx, handle, harness):
    """An idle name is not permission to switch its harness."""
    saved = idx["instances"].get(handle, {}).get("binding") or {}
    previous = saved.get("harness")
    if not previous:
        previous = idx["sessions"].get(last_session(idx, handle), {}).get("harness")
    return not harness or not previous or harness == previous


def continue_or_new(idx, role, now, harness=None):
    """The fresh-start rule. Of the role's instances with no live session: continue the one with
    open threads; with none, the lowest handle; with several, none of them. Returns (handle, the
    earlier instances it was not given)."""
    idle = sorted((h for h, i in idx["instances"].items() if not i.get("member") and i["role"] == role and not writer(idx, h)
                   and compatible(idx, h, harness)),
                  key=lambda h: (len(h), h))
    open_ = [h for h in idle if has_open_threads(idx, h)]
    if len(open_) == 1:
        return open_[0], []
    if idle and not open_:
        return idle[0], []
    return _new_instance(idx, role, now), open_


def _shown(idx, handle):
    """An instance a session runs in is on the list again."""
    (idx["instances"].get(handle) or {}).pop("hidden_at", None)


def _live(idx, session):
    idx["seq"] += 1
    session["live_seq"] = idx["seq"]
    session["ended_at"] = session["end_reason"] = None
    _shown(idx, session.get("instance"))


def _end(session, reason, now):
    session["ended_at"] = now
    session["end_reason"] = reason


def _placed(idx, sid, handle):
    """INVARIANT: I2. A session is placed once and never moves."""
    session = idx["sessions"][sid]
    if session.get("instance") not in (None, handle):
        raise ValueError("session %s is already in %s" % (sid, session["instance"]))
    session["instance"] = handle
    _shown(idx, handle)
    session.pop("pending", None)
    session.pop("child_of", None)
    if session.get("workspace"):
        idx["instances"][handle]["workspace"] = session["workspace"]


def _new_instance(idx, role, now):
    handle = next_handle(idx, role)
    idx["instances"][handle] = {"role": role, "created_at": now}
    return handle


def _first_there(idx, sid):
    """True when no other session has been where this one is shown."""
    place = idx["sessions"][sid].get("placement")
    return bool(place) and not any(o.get("placement") == place for other, o in idx["sessions"].items() if other != sid)


def _place_fresh(idx, sid, now, meant=None, meant_new=None):
    """Places an unplaced session by the fresh-start rule, or in `meant`, the instance the operator
    started it for, or in a new one when he asked for a new agent of the role `meant_new`. Returns
    what the session is told.
    INVARIANT: I1. `meant` counts only for its own role and while no session holds it.
    INVARIANT: he asked for one new agent: `meant_new` counts for the first session of its place."""
    role = idx["sessions"][sid].get("role")
    if not role:
        idx["sessions"][sid].pop("pending", None)
        return {"handle": None, "session_id": sid, "created": False, "earlier": []}
    harness = idx["sessions"][sid].get("harness")
    if ((idx["instances"].get(meant) or {}).get("role") == role and not writer(idx, meant)
            and compatible(idx, meant, harness)):
        _placed(idx, sid, meant)
        return {"handle": meant, "session_id": sid, "created": False, "earlier": []}
    if meant_new == role and _first_there(idx, sid):
        handle = _new_instance(idx, role, now)
        _placed(idx, sid, handle)
        return {"handle": handle, "session_id": sid, "created": True, "earlier": []}
    before = set(idx["instances"])
    handle, earlier = continue_or_new(idx, role, now, harness)
    _placed(idx, sid, handle)
    return {"handle": handle, "session_id": sid, "created": handle not in before, "earlier": earlier}


# ── events ───────────────────────────────────────────────────────────────────

def session_started(idx, ev, now=None):
    """SessionStarted. `ev`: session_id, source, role, title, harness, transcript_path, placement,
    pid, pid_started (when that process began, as the harness adapter words it), ancestors (the
    pids above pid), workspace ({"name", "folder"} where the surface groups its terminals, else
    None), folder (the one it started in), meant (the instance the operator started it for, or
    None), meant_new (the role he asked for a new agent of, or None). Returns {handle, session_id, created, earlier}; handle
    is None for a session that is pending or a child. Returns None when a session with no role
    has nothing to join."""
    now = now or now_iso()
    result = _session_started(idx, ev, now)
    _joined(idx, ev["session_id"], ev.get("workspace"), now)
    return result


def _joined(idx, sid, workspace, now):
    """A session runs in a workspace: a named folder of the surface's that holds agents and the
    operator's own terminals. The workspace is recorded, with its folder, the first time a
    session is seen in it, and the session's instance points at it. An instance is where its
    session last started: one that starts somewhere else takes the instance along. Nothing is
    refused; any number of instances can point at one workspace."""
    session = idx["sessions"].get(sid)
    name = (workspace or {}).get("name")
    if not session or not name:
        return
    session["workspace"] = name
    record = idx.setdefault("workspaces", {}).setdefault(name, {"folder": None, "created_at": now})
    if workspace.get("folder"):
        record["folder"] = workspace["folder"]
    if session.get("instance"):
        idx["instances"][session["instance"]]["workspace"] = name


def _session_started(idx, ev, now):
    sid, place = ev["session_id"], ev.get("placement")
    known = idx["sessions"].get(sid)
    if known:
        if known.get("ended_at"):
            _live(idx, known)
        for key in ("title", "transcript_path", "pid", "pid_started"):
            if ev.get(key):
                known[key] = ev[key]
        # A prompt comes from wherever the session has moved to since.
        if ev.get("folder") and (ev.get("source") != "prompt" or not known.get("folder")):
            known["folder"] = ev["folder"]
        if place:
            known["placement"] = place
        return {"handle": known.get("instance"), "session_id": sid, "created": False, "earlier": []}

    role = (ev.get("role") or "").strip()
    source, pid = ev.get("source"), ev.get("pid")
    session = {
        "instance": None, "role": role or None, "harness": ev.get("harness"), "title": ev.get("title"),
        "transcript_path": ev.get("transcript_path"), "source": source,
        "started_at": now, "placement": place, "pid": pid, "pid_started": ev.get("pid_started"),
        "folder": ev.get("folder"),
    }
    result = {"handle": None, "session_id": sid, "created": False, "earlier": []}

    def same_harness(other):
        return other.get("harness") == ev.get("harness") and other.get("pid") is not None

    if source == "clear" and pid is not None:
        # The same process went on under a new id.
        before = [o for o in idx["sessions"].values()
                  if same_harness(o) and o["pid"] == pid and o.get("end_reason") == "clear" and o.get("instance")]
        if before:
            idx["sessions"][sid] = session
            _live(idx, session)
            _placed(idx, sid, max(before, key=lambda o: o["ended_at"])["instance"])
            return dict(result, handle=session["instance"])
    if source == "fork":
        # Its parent is named only in its transcript, which isn't written yet.
        session["pending"] = True
    elif source != "clear":
        parents = [other_id for other_id, o in idx["sessions"].items()
                   if same_harness(o) and not o.get("ended_at") and o["pid"] in (ev.get("ancestors") or [])]
        if parents:
            session["child_of"] = parents[0]
    if not (session.get("pending") or session.get("child_of") or role):
        return None
    idx["sessions"][sid] = session
    _live(idx, session)
    if session.get("pending") or session.get("child_of"):
        return result
    if ev.get("member"):
        handle = next_handle(idx, ev["member"])
        idx["instances"][handle] = {"role": role, "member": ev["member"], "created_at": now}
        _placed(idx, sid, handle)
        return dict(result, handle=handle, created=True)
    return _place_fresh(idx, sid, now, ev.get("meant"), ev.get("meant_new"))


def session_linked(idx, sid, link, now=None):
    """What a session's own record says it came from, read once it can be: `link` is
    {"via": "fork" | "clear" | "subprocess", "session_id": the earlier session, "moved": true when
    the earlier session's record says it went on as this one}, or None for a
    session whose record names nothing. Places a session that is still unplaced; changes no other.

    What was guessed at the start gives way to it: a session taken for a child is placed when its
    record says it is a fork or a clear. Then the result carries `contradicts`, the guess."""
    now = now or now_iso()
    session = idx["sessions"].get(sid)
    if not session or session.get("instance") or session.get("linked"):
        return None
    via = (link or {}).get("via")
    parent = idx["sessions"].get((link or {}).get("session_id"))
    if via == "subprocess":
        session.pop("pending", None)
        session.update(child_of=link["session_id"], linked=True)
        return None
    if via not in ("fork", "clear"):
        # A fork always names its parent, so a pending session keeps waiting for the record.
        if not session.get("pending"):
            session["linked"] = True
        return None
    guess = session.get("child_of")
    session["linked"] = True
    if parent and parent.get("instance") and via == "fork" and not link.get("moved"):
        # A copy is a new instance of its original's role: always a new handle, never an idle one.
        handle = next_handle(idx, idx["instances"][parent["instance"]]["role"])
        idx["instances"][handle] = {"role": idx["instances"][parent["instance"]]["role"], "created_at": now}
        _placed(idx, sid, handle)
        result = {"handle": handle, "session_id": sid, "created": True, "earlier": []}
    elif parent and parent.get("instance"):
        if via == "fork" and not parent.get("ended_at"):
            _end(parent, "forked", now)
        _placed(idx, sid, parent["instance"])
        result = {"handle": parent["instance"], "session_id": sid, "created": False, "earlier": []}
    else:
        session.pop("child_of", None)
        result = _place_fresh(idx, sid, now)
    return dict(result, contradicts=guess) if guess else result


def unplaced(idx, sid):
    """True for a session whose own record may still place it or confirm what it is."""
    session = idx["sessions"].get(sid)
    return bool(session and not session.get("instance") and not session.get("linked")
                and (session.get("pending") or session.get("child_of")))


def session_renamed(idx, sid, title):
    """SessionRenamed. The instance and its role don't change."""
    session = idx["sessions"].get(sid)
    if session and title and session.get("title") != title:
        session["title"] = title


def role_renamed(idx, old, new):
    """RoleRenamed: the operator gave a role a new name. Every instance of `old` becomes an instance
    of `new`, so a session started in the new role continues their work. Returns their handles.
    INVARIANT: I2, I3, I6. Only the role changes: handles, sessions and threads stay as they are."""
    if old == new:
        raise ValueError("the new role is the same as the old one")
    moved = sorted((h for h, i in idx["instances"].items() if i["role"] == old), key=lambda h: (len(h), h))
    if not moved:
        raise LookupError("no instance has the role %s" % old)
    for handle in moved:
        idx["instances"][handle]["role"] = new
    return moved


def session_ended(idx, sid, reason, now=None):
    """SessionEnded, from the harness or, for a session that left no event, from the surface."""
    session = idx["sessions"].get(sid)
    if session and not session.get("ended_at"):
        _end(session, reason or "other", now or now_iso())


def instance_hidden(idx, handle, now=None):
    """InstanceHidden: the operator put an instance with no running session out of sight. It keeps
    its handle, its sessions and its threads, and is shown again when a session runs in it.
    INVARIANT: I3, I6. Nothing is deleted, so no handle or thread number is ever given twice."""
    if handle not in idx["instances"]:
        raise ValueError("there is no instance called %s" % handle)
    if writer(idx, handle):
        raise ValueError("a session is running in %s" % handle)
    idx["instances"][handle]["hidden_at"] = now or now_iso()


def pinned(idx, key, on, now=None):
    """Pinned, Unpinned: the operator's pin on an agent (`key` its handle) or on a thread
    (`<handle>#<n>`), meaning "tell me when this is ready for me". Returns whether anything
    changed. Ending a thread's pin because its outcome was seen is OutcomeSeen, the same change."""
    pins = idx.setdefault("pins", {})
    if (key in pins) == on:
        return False
    if on:
        pins[key] = {"at": now or now_iso()}
    else:
        del pins[key]
        if not pins:
            del idx["pins"]
    return True


def pin_at(idx, key):
    return (idx.get("pins") or {}).get(key, {}).get("at")


def hidden(idx, handle):
    return bool(idx["instances"][handle].get("hidden_at"))


def terminal_linked(idx, surface, terminal, handle, now=None):
    """TerminalLinked: the operator said a terminal of his is work for an instance. A terminal that
    was linked to another instance moves to this one.
    INVARIANT: I7. Kept under the terminal, so it has one instance or none."""
    if handle not in idx["instances"]:
        raise ValueError("there is no instance called %s" % handle)
    if not surface or not terminal:
        raise ValueError("this terminal can't be told from another, so it can't be linked")
    idx.setdefault("terminals", {}).setdefault(surface, {})[terminal] = {"instance": handle, "at": now or now_iso()}


def terminal_unlinked(idx, surface, terminal):
    """TerminalUnlinked: the operator took a terminal back as his own. Returns the handle it was
    linked to, or None."""
    was = (idx.get("terminals") or {}).get(surface, {}).pop(terminal, None)
    return was["instance"] if was else None


def terminals_listed(idx, surface, terminals):
    """Drops the links of terminals the surface no longer has. `terminals` is every terminal it
    has now, whatever runs in it; None means it didn't answer, and nothing is dropped.
    INVARIANT: I7. A link ends with its terminal."""
    if terminals is None:
        return
    held = (idx.get("terminals") or {}).get(surface) or {}
    for gone in set(held) - set(terminals):
        del held[gone]


def links(idx, surface):
    """{terminal: the handle it is linked to}, for one surface."""
    return {t: link["instance"] for t, link in ((idx.get("terminals") or {}).get(surface) or {}).items()}


def reconcile(idx, surface, pane_ids, now=None, alive=None, reported=None):
    """Brings live sessions in line with what the surface shows. `pane_ids` is every pane the
    surface has, agent or not; None means it didn't answer. `alive(session)` says whether the
    session's own process is still running; `reported` is {pane: session id} as the surface
    itself reports it.

    A session's life is its process, not its pane. A session whose pane is gone ends
    (`pane-gone`) only when its process is not running; one that is still running stays live and
    keeps its instance, with no placement. An unplaced session whose process is gone ends
    (`process-gone`).

    Where a session is shown comes from the surface's own report. A session with no placement
    takes the pane the surface reports for its id, and a pane the surface reports for another
    live session is not this one's placement. A report naming a session that has ended is not
    evidence: a harness can move a session to a new id in the same pane without the surface
    hearing of it."""
    if pane_ids is None:
        return
    now = now or now_iso()
    alive = alive or (lambda session: False)
    listed, reported = set(pane_ids), {p: s for p, s in (reported or {}).items() if s}
    shown = {sid: pane for pane, sid in reported.items()}
    for sid, session in idx["sessions"].items():
        if session.get("ended_at"):
            continue
        place = session.get("placement") or {}
        if place and place.get("surface") != surface:
            continue
        holder = idx["sessions"].get(reported.get(place.get("pane"))) if place else None
        taken = bool(holder) and holder is not session and not holder.get("ended_at")
        if place and (place.get("pane") not in listed or taken):
            if place["pane"] not in listed and not alive(session):
                _end(session, "pane-gone", now)
                continue
            session["placement"] = place = None
        if not place:
            if sid in shown and shown[sid] in listed:
                session["placement"] = {"surface": surface, "pane": shown[sid]}
            elif session.get("pid") is not None and not alive(session):
                _end(session, "process-gone", now)
