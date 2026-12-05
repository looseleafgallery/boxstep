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
                   if s["instance"] == handle and not s.get("ended_at")),
                  key=lambda sid: idx["sessions"][sid]["live_seq"])


def writer(idx, handle):
    """The one session that may act for an instance, or None: the one running longest.
    INVARIANT: I1. A session that comes back while another holds the instance waits its turn."""
    live = live_sessions(idx, handle)
    return live[0] if live else None


def require_writer(idx, sid):
    """Returns the session's handle, or raises Contended naming the session that holds it."""
    handle = idx["sessions"][sid]["instance"]
    holder = writer(idx, handle)
    if holder != sid:
        raise Contended("%s is held by session %s; this session may read but not write" % (handle, holder))
    return handle


def last_session(idx, handle):
    """The instance's writer, else the session of it that started last."""
    sid = writer(idx, handle)
    if sid:
        return sid
    own = [sid for sid, s in idx["sessions"].items() if s["instance"] == handle]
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


def continue_or_new(idx, role, now):
    """The fresh-start rule. Of the role's instances with no live session: continue the one with
    open threads; with none, the lowest handle; with several, none of them. Returns (handle, the
    earlier instances it was not given)."""
    idle = sorted((h for h, i in idx["instances"].items() if i["role"] == role and not writer(idx, h)),
                  key=lambda h: (len(h), h))
    open_ = [h for h in idle if has_open_threads(idx, h)]
    if len(open_) == 1:
        return open_[0], []
    if idle and not open_:
        return idle[0], []
    handle = next_handle(idx, role)
    idx["instances"][handle] = {"role": role, "created_at": now}
    return handle, open_


def _live(idx, session):
    idx["seq"] += 1
    session["live_seq"] = idx["seq"]
    session["ended_at"] = session["end_reason"] = None


def _end(session, reason, now):
    session["ended_at"] = now
    session["end_reason"] = reason


def _same_place(a, b):
    return bool(a and b and a.get("surface") == b.get("surface") and a.get("pane") == b.get("pane"))


# ── events ───────────────────────────────────────────────────────────────────

def session_started(idx, ev, now=None):
    """SessionStarted. `ev`: session_id, source, role, title, harness, transcript_path, placement.
    Returns {handle, session_id, created, earlier}, or None when the session has no role."""
    now = now or now_iso()
    sid, place = ev["session_id"], ev.get("placement")
    known = idx["sessions"].get(sid)
    if known:
        if known.get("ended_at"):
            _live(idx, known)
        for key in ("title", "transcript_path"):
            if ev.get(key):
                known[key] = ev[key]
        if place:
            known["placement"] = place
        return {"handle": known["instance"], "session_id": sid, "created": False, "earlier": []}

    role = (ev.get("role") or "").strip()
    cleared = None
    for other_id, other in idx["sessions"].items():
        if not _same_place(other.get("placement"), place):
            continue
        if not other.get("ended_at"):
            # A session of another role, or of none, in the same pane is a child run from it.
            if role and role == idx["instances"][other["instance"]]["role"]:
                _end(other, "pane-reused", now)
        elif other.get("end_reason") == "clear" and ev.get("source") == "clear":
            if not cleared or other["ended_at"] > idx["sessions"][cleared]["ended_at"]:
                cleared = other_id

    created, earlier = False, []
    if cleared and not writer(idx, idx["sessions"][cleared]["instance"]):
        handle = idx["sessions"][cleared]["instance"]
    elif not role:
        return None
    else:
        before = set(idx["instances"])
        handle, earlier = continue_or_new(idx, role, now)
        created = handle not in before
    idx["sessions"][sid] = {
        "instance": handle, "harness": ev.get("harness"), "title": ev.get("title"),
        "transcript_path": ev.get("transcript_path"), "source": ev.get("source"),
        "started_at": now, "placement": place,
    }
    _live(idx, idx["sessions"][sid])
    return {"handle": handle, "session_id": sid, "created": created, "earlier": earlier}


def session_renamed(idx, sid, title):
    """SessionRenamed. The instance and its role don't change."""
    session = idx["sessions"].get(sid)
    if session and title and session.get("title") != title:
        session["title"] = title


def session_ended(idx, sid, reason, now=None):
    """SessionEnded, from the harness or, for a session that left no event, from the surface."""
    session = idx["sessions"].get(sid)
    if session and not session.get("ended_at"):
        _end(session, reason or "other", now or now_iso())


def reconcile(idx, surface, pane_ids, now=None):
    """SessionEnded for each live session whose pane the surface no longer has. `pane_ids` is
    every pane the surface has, agent or not; None means it didn't answer.

    The session id a surface reports for a pane is not evidence: a harness can move a session to
    a new id in the same pane without the surface hearing of it."""
    if pane_ids is None:
        return
    listed = set(pane_ids)
    for sid, session in idx["sessions"].items():
        place = session.get("placement") or {}
        if session.get("ended_at") or place.get("surface") != surface:
            continue
        if place.get("pane") not in listed:
            _end(session, "pane-gone", now or now_iso())
