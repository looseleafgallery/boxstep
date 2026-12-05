#!/usr/bin/env python3
"""boxstep: the index of instances and sessions, from the command line.

Usage:
  boxstep whoami [--json]     the instance the calling session belongs to
  boxstep agents --json       every instance and every agent pane, one row each
  boxstep hook ADAPTER        a harness adapter's hook entry: its hook input on stdin
  boxstep item-hash HANDLE N [--version V]
                              the hash of item N's headline on HANDLE's list

The caller is resolved from the harness session id in the environment, so a session never names
itself. Adapters live in adapters/<name>/adapter.py; this file names none of them.
"""
import glob
import importlib.util
import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import index  # noqa: E402
import ingest  # noqa: E402

ADAPTERS = os.environ.get("BOXSTEP_ADAPTERS") or os.path.join(os.path.dirname(HERE), "adapters")


def adapters():
    found = []
    for path in sorted(glob.glob(os.path.join(ADAPTERS, "*", "adapter.py"))):
        spec = importlib.util.spec_from_file_location("boxstep_adapter_%d" % len(found), path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        found.append(module)
    return found


def first(mods, name, *args):
    """The first answer any adapter gives to `name`, with the adapter that gave it."""
    for mod in mods:
        fn = getattr(mod, name, None)
        answer = fn(*args) if fn else None
        if answer is not None:
            return answer, mod
    return None, None


# ── declared status, until threads exist ─────────────────────────────────────

def waiting(title):
    """Open items on the list kept under a session's title: (count, oldest created_at).

    Stands in for an instance's open threads. A card with waits_on is another list's to count.
    """
    if not title or not ingest.SOURCE.fullmatch(ingest.AGENT_PREFIX + title):
        return 0, None
    cards = ingest.read_previous(ingest.cache_for(ingest.AGENT_PREFIX + title)) or []
    mine = [c for c in cards if ingest.is_open(c) and "waits_on" not in c]
    times = sorted(c["created_at"] for c in mine if isinstance(c.get("created_at"), str))
    return len(mine), (times[0] if times else None)


# ── commands ─────────────────────────────────────────────────────────────────

def cmd_hook(name):
    mods = adapters()
    mod = next((m for m in mods if getattr(m, "NAME", None) == name and hasattr(m, "hook_events")), None)
    if not mod:
        raise ValueError("no harness adapter named %r" % name)
    events = mod.hook_events(json.load(sys.stdin))
    if not events:
        return 0
    idx = index.read()
    if all(_settled(idx, ev) for ev in events):
        return 0
    place, surface = first(mods, "placement", os.environ)
    proc = None
    if any(ev["event"] == "SessionStarted" and not idx["sessions"].get(ev["session_id"], {}).get("pid")
           for ev in events):
        proc = getattr(mod, "process", lambda env: None)(os.environ)
    with index.changing() as idx:
        for ev in events:
            if ev["event"] == "SessionStarted":
                if ev["session_id"] not in idx["sessions"] and surface:
                    index.reconcile(idx, surface.NAME, surface.pane_ids(os.environ))
                told(index.session_started(idx, dict(ev, placement=place, **(proc or {}))))
            elif ev["event"] == "SessionRenamed":
                index.session_renamed(idx, ev["session_id"], ev.get("title"))
            elif ev["event"] == "SessionEnded":
                link(idx, ev["session_id"], mods)
                index.session_ended(idx, ev["session_id"], ev.get("reason"))
            if ev["event"] != "SessionEnded":
                told(link(idx, ev["session_id"], mods))
    return 0


def told(result):
    """Says what a newly placed session needs to know."""
    if result and result["created"] and result["earlier"]:
        print("boxstep: this session is %s. Earlier instances with no live session: %s." % (
            result["handle"], ", ".join(result["earlier"])))


def link(idx, sid, mods):
    """Places a session that was waiting on its own record, when its harness can read it now."""
    if not index.unplaced(idx, sid):
        return None
    session = idx["sessions"][sid]
    mod = next((m for m in mods if getattr(m, "NAME", None) == session.get("harness")), None)
    found = getattr(mod, "session_link", lambda path: False)(session.get("transcript_path"))
    if found is False:
        return None
    if found and found["via"] == "fork":
        parent = idx["sessions"].get(found["session_id"]) or {}
        found["moved"] = getattr(mod, "session_moved", lambda path, to: False)(parent.get("transcript_path"), sid)
    result = index.session_linked(idx, sid, found)
    if result and result.get("contradicts"):
        note("session %s was taken at its start for a child of session %s (source %s), and its own record says %s of session %s" % (
            sid, result["contradicts"], session.get("source"), found["via"], found["session_id"]))
    return result


def note(text):
    try:
        os.makedirs(index.STATE_DIR, exist_ok=True)
        with open(os.path.join(index.STATE_DIR, "hook-errors.log"), "a") as log:
            log.write("%s %s\n" % (index.now_iso(), text))
    except OSError:
        pass


def _settled(idx, ev):
    """True when an event would change nothing, so the lock isn't needed."""
    session = idx["sessions"].get(ev["session_id"])
    if ev["event"] == "SessionEnded":
        return not session or bool(session.get("ended_at"))
    if not session:
        return ev["event"] != "SessionStarted" or not (ev.get("role") or ev.get("source") in ("fork", "clear"))
    if index.unplaced(idx, ev["session_id"]):
        return False
    if ev["event"] == "SessionRenamed":
        return not ev.get("title") or session.get("title") == ev["title"]
    return ev.get("source") == "prompt" and not session.get("ended_at") and bool(session.get("pid"))


def cmd_whoami(as_json):
    mods = adapters()
    sid, _ = first(mods, "caller_session", os.environ)
    idx = index.read()
    if sid and index.unplaced(idx, sid):
        with index.changing() as idx:
            link(idx, sid, mods)
    session = idx["sessions"].get(sid) if sid else None
    if not session:
        print("boxstep: this session is not indexed" if sid else "boxstep: not run from a session",
              file=sys.stderr)
        return 1
    handle = session.get("instance")
    if not handle:
        parent = session.get("child_of")
        print("boxstep: this session was started from session %s and has no instance" % parent if parent
              else "boxstep: this session is not placed in an instance yet", file=sys.stderr)
        return 1
    holder = index.writer(idx, handle)
    if holder != sid and not session.get("ended_at"):
        print("boxstep: %s is held by session %s; this session may read but not write" % (handle, holder),
              file=sys.stderr)
    if as_json:
        role = idx["instances"][handle]["role"]
        print(json.dumps({
            "handle": handle, "role": role, "session_id": sid,
            "writer": holder == sid, "writer_session": holder,
            "others": sorted(h for h, i in idx["instances"].items() if i["role"] == role and h != handle),
        }))
    else:
        print(handle)
    return 0


def cmd_agents():
    mods = adapters()
    panes, surface = None, None
    for mod in mods:
        if hasattr(mod, "panes"):
            panes, surface = mod.panes(os.environ), mod
            if panes is not None:
                break
    idx = index.read()
    pane_ids = surface.pane_ids(os.environ) if panes is not None else None
    if pane_ids is not None:
        before = json.dumps(idx, sort_keys=True)
        index.reconcile(idx, surface.NAME, pane_ids)
        if json.dumps(idx, sort_keys=True) != before:
            with index.changing() as idx:
                index.reconcile(idx, surface.NAME, pane_ids)
    by_session = {p["session_id"]: p for p in panes or [] if p.get("session_id")}
    by_pane = {p["pane"]: p for p in panes or []}
    rows, shown = [], set()
    for handle in sorted(idx["instances"]):
        sid = index.last_session(idx, handle)
        session = idx["sessions"].get(sid) or {}
        live = index.writer(idx, handle) is not None
        place = session.get("placement") or {}
        pane = None
        if live:
            # The surface can still name the id a session had before the harness moved it.
            pane = by_session.get(sid) or (
                by_pane.get(place.get("pane")) if surface and place.get("surface") == surface.NAME else None)
        if pane:
            shown.add(pane["pane"])
        count, oldest = waiting(session.get("title"))
        rows.append({
            "handle": handle, "role": idx["instances"][handle]["role"],
            "state": "live" if live else "orphan" if count or index.has_open_threads(idx, handle) else "idle",
            "session_id": sid, "title": session.get("title"),
            "observed": pane["status"] if pane else None,
            "waiting": count, "oldest_waiting": oldest,
            "task": pane["title"] if pane else None,
            "surface": surface.NAME if pane else None, "pane": pane["pane"] if pane else None,
            "place": pane["place"] if pane else None, "dir": pane["dir"] if pane else None,
        })
        for other in index.live_sessions(idx, handle)[1:]:
            held = idx["sessions"][other]
            pane = by_session.get(other) or by_pane.get((held.get("placement") or {}).get("pane"))
            if pane and pane["pane"] in shown:
                pane = None
            if pane:
                shown.add(pane["pane"])
            rows.append(dict(rows[-1], state="contended", session_id=other, title=held.get("title"),
                             observed=pane["status"] if pane else None, task=pane["title"] if pane else None,
                             surface=surface.NAME if pane else None, pane=pane["pane"] if pane else None,
                             place=pane["place"] if pane else None, dir=pane["dir"] if pane else None))
    for sid, session in sorted(idx["sessions"].items()):
        if not session.get("pending") or session.get("ended_at"):
            continue
        place = session.get("placement") or {}
        pane = by_session.get(sid) or (
            by_pane.get(place.get("pane")) if surface and place.get("surface") == surface.NAME else None)
        if pane and pane["pane"] in shown:
            pane = None
        if pane:
            shown.add(pane["pane"])
        count, oldest = waiting(session.get("title"))
        rows.append({
            "handle": None, "role": session.get("role"), "state": "pending",
            "session_id": sid, "title": session.get("title"),
            "observed": pane["status"] if pane else None, "waiting": count, "oldest_waiting": oldest,
            "task": pane["title"] if pane else None, "surface": surface.NAME if pane else None,
            "pane": pane["pane"] if pane else None, "place": pane["place"] if pane else None,
            "dir": pane["dir"] if pane else None,
        })
    for pane in panes or []:
        if pane["pane"] in shown:
            continue
        count, oldest = waiting(pane["title"])
        rows.append({
            "handle": None, "role": None, "state": "unindexed",
            "session_id": pane["session_id"], "title": pane["title"],
            "observed": pane["status"], "waiting": count, "oldest_waiting": oldest,
            "task": pane["title"], "surface": surface.NAME, "pane": pane["pane"],
            "place": pane["place"], "dir": pane["dir"],
        })
    print(json.dumps({"agents": rows, "surface": surface.NAME if panes is not None else None}, indent=1))
    return 0


def cmd_item_hash(handle, number, version):
    """The hash a recorded ruling is checked against. An item has one version until threads exist."""
    if not ingest.SOURCE.fullmatch(ingest.AGENT_PREFIX + handle) or not ingest.NUMBER.fullmatch(number):
        print("boxstep: item-hash takes a handle and an item number", file=sys.stderr)
        return 2
    found = ingest.read_item_hashes(ingest.cache_for(ingest.AGENT_PREFIX + handle)).get(number)
    if version != "1" or not isinstance(found, str):
        print("boxstep: %s has no item #%s%s" % (handle, number, "" if version == "1" else " version " + version),
              file=sys.stderr)
        return 1
    print(found)
    return 0


def main(argv):
    if argv[:1] == ["hook"] and len(argv) == 2:
        # A hook must never fail the session it runs in: errors go to a log.
        try:
            return cmd_hook(argv[1])
        except Exception:
            try:
                os.makedirs(index.STATE_DIR, exist_ok=True)
                with open(os.path.join(index.STATE_DIR, "hook-errors.log"), "a") as log:
                    log.write("%s hook %s\n%s\n" % (index.now_iso(), argv[1], traceback.format_exc()))
            except OSError:
                pass
            return 0
    if argv in (["whoami"], ["whoami", "--json"]):
        return cmd_whoami("--json" in argv)
    if argv == ["agents", "--json"]:
        return cmd_agents()
    if argv[:1] == ["item-hash"] and (len(argv) == 3 or (len(argv) == 5 and argv[3] == "--version")):
        return cmd_item_hash(argv[1], argv[2], argv[4] if len(argv) == 5 else "1")
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
