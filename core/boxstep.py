#!/usr/bin/env python3
"""boxstep: the index of instances and sessions, from the command line.

Usage:
  boxstep whoami [--json]     the instance the calling session belongs to
  boxstep agents --json       every instance and every agent pane, one row each
  boxstep role OLD NEW        every instance of role OLD becomes one of role NEW; from a terminal only
  boxstep ui [--kind KIND] [--filter] [--here]
                              the full-screen view of a kind: agents, or the threads that wait on the operator;
                              with --filter it opens on its filter line, ready to type; with --here it
                              opens on the view of the agent whose pane, or linked terminal, you are in
  boxstep hook ADAPTER        a harness adapter's hook entry: its hook input on stdin
  boxstep item-hash HANDLE N [--version V]
                              the hash of thread N's headline in HANDLE's instance
  boxstep review --help          run a bounded local implementation and review loop
  boxstep consult --help         exchange messages with a permitted instance in this workspace
  boxstep propose [--thread N]   a new thread from a JSON item on stdin; prints its number.
                                 With --thread, a new version of one not yet ruled on
  boxstep context N              adds the text on stdin to thread N
  boxstep outcome N              records what was done, from stdin, and closes thread N
  boxstep drop N                 withdraws thread N; a reason on stdin is kept
  boxstep blocked N --by REF     thread N waits on REF (`M`, or `HANDLE#M`); --clear ends that
  boxstep list --json            the calling instance's open threads and its next number
  boxstep show N                 everything about thread N
  boxstep threads --json         every instance's threads
  boxstep waiting                how many threads wait on the operator, over every instance
  boxstep ready --json           what is ready for the operator, and what is pinned
  boxstep overview [--observed] --json        every thread and agent the operator is shown, as facts
  boxstep request HANDLE       compose an operator request in a terminal
  boxstep exchange-targets HANDLE --json   operator preview of permitted peers
  boxstep exchange KEY --json   operator view of one enabled consultation
  boxstep card HANDLE N --json   one thread, whole, as facts
  boxstep line HANDLE N@V go|no|answer|discuss|drop --json [-- WORDS]
                                 the one line that says so to thread N as its version V put it, and
                                 the session to type it into; from a terminal only, and it types nothing
  boxstep launch HANDLE [--again] [--bound] --json
                                 what starts a session for an agent that has none, and where; it
                                 starts nothing. With --again, for one whose session is to be ended first
  boxstep launch --role ROLE --in FOLDER [--identity NAME] [--expect DIGEST] [--bound] --json
                                 the same for a new session in a role, in a folder
  boxstep roster --help       manage local named agents
  boxstep identity --help     list, preview, inspect or bind Git attribution
  boxstep binding HANDLE [--confirm FINGERPRINT] --json
  boxstep resolve FILE --profile NAME [--harness NAME] --json
  boxstep roles [--bound] --json           the roles a session can be started in here
  boxstep inherited --json       the environment's variables that say which pane a caller is in
  boxstep pin HANDLE [N]         pins an agent, or its thread N; from a terminal only
  boxstep unpin HANDLE [N]       ends that pin
  boxstep seen HANDLE N          the operator saw how pinned thread N came out: its pin ends

A session writes to its own instance and never names it. Only the instance's one writer may write.

The caller is resolved from the harness session id in the environment, so a session never names
itself. Adapters live in adapters/<name>/adapter.py; this file names none of them.
"""
import calendar
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import unicodedata

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import binding  # noqa: E402
import portable  # noqa: E402
import catalog  # noqa: E402
import roster  # noqa: E402
import identity  # noqa: E402
import index  # noqa: E402
import answers  # noqa: E402
import ingest  # noqa: E402
import threads  # noqa: E402

ADAPTERS = os.environ.get("BOXSTEP_ADAPTERS") or os.path.join(os.path.dirname(HERE), "adapters")


def adapters():
    found = []
    for path in sorted(glob.glob(os.path.join(ADAPTERS, "*", "adapter.py"))):
        spec = importlib.util.spec_from_file_location("boxstep_adapter_%d" % len(found), path)
        module = importlib.util.module_from_spec(spec)
        # A same-size edit within one second can leave timestamp-based bytecode
        # looking current. Preflight must see the adapter on disk.
        with open(path, "rb") as source:
            code = compile(source.read(), path, "exec", dont_inherit=True)
        exec(code, vars(module))
        found.append(module)
    return found


def own_surface(mods):
    """The surface the caller is in, or None. Being in one is more than being shown in a pane of
    it (`placement`): a popup is in no pane, so a surface that has them says so with `within`."""
    for mod in mods:
        holds = getattr(mod, "within", None) or getattr(mod, "placement", None)
        if holds and holds(os.environ):
            return mod
    return None


def asked(mods):
    """The adapters to ask what is on screen: the surface the caller is in, alone, else each in
    turn. So one surface's world is never shown to a caller who is inside another."""
    mine = own_surface(mods)
    return [mine] if mine else mods


def surface_that(mods, can):
    """The surface to ask for `can`: the one the caller is in when it can, else the first that can
    and may be asked from here."""
    mine = own_surface(mods)
    if mine and hasattr(mine, can):
        return mine
    return next((m for m in mods if hasattr(m, can) and getattr(m, "usable", lambda env: True)(os.environ)), None)


def first(mods, name, *args):
    """The first answer any adapter gives to `name`, with the adapter that gave it."""
    for mod in mods:
        fn = getattr(mod, name, None)
        answer = fn(*args) if fn else None
        if answer is not None:
            return answer, mod
    return None, None


# ── threads ──────────────────────────────────────────────────────────────────

def state_of(handle):
    """An instance's threads; none for a handle that can't have a store."""
    return threads.state_of(handle) if threads.HANDLE.fullmatch(handle or "") else threads.empty()


index.has_open_threads = lambda idx, handle: threads.has_open(state_of(handle))


def waiting(handle):
    """An instance's threads that wait on the operator: (count, oldest created_at)."""
    return threads.waiting(state_of(handle))


def legacy_lists():
    """(name, cards.json, already imported) for each agent list in the cache that boxstep didn't
    derive. One that is already imported only needs its view written again."""
    try:
        entries = sorted(os.listdir(ingest.CACHE_DIR))
    except OSError:
        return []
    found = []
    for entry in entries:
        name = entry[len(ingest.AGENT_PREFIX):]
        if not entry.startswith(ingest.AGENT_PREFIX) or not threads.HANDLE.fullmatch(name):
            continue
        try:
            with open(os.path.join(ingest.CACHE_DIR, entry, "cards.json")) as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and doc.get("writer") != threads.WRITER:
            found.append((name, doc, threads.exists(name)))
    return found


def import_lists(idx):
    """Carries each list written before threads into the store of the instance with its name,
    once. Runs under the index lock. A list whose name has no instance makes one."""
    now = index.now_iso()
    for name, doc, done in legacy_lists():
        if not done:
            idx["instances"].setdefault(name, {"role": name, "created_at": now})
            threads.append(name, threads.from_legacy(name, doc, now))
        derive(name, doc.get("session_id"))


def imported():
    """The index, after any list not yet imported has been."""
    if legacy_lists():
        with index.changing() as idx:
            import_lists(idx)
    return index.read()


def derive(handle, session=None):
    """Writes the instance's open threads where the pane reads a list: agent-<handle>/cards.json.
    Only boxstep writes it, and it is never read back as truth."""
    source = ingest.AGENT_PREFIX + handle
    cache = ingest.cache_for(source)
    if not ingest.SOURCE.fullmatch(source) or ingest.retired_to(cache):
        return
    state = state_of(handle)
    if not session:
        try:
            with open(os.path.join(cache, "cards.json")) as f:
                session = json.load(f).get("session_id")
        except (OSError, ValueError, AttributeError):
            session = None
    ingest.write_atomic(cache, "cards.json", {
        "written_at": index.now_iso(), "writer": threads.WRITER, "high_water": state["high_water"],
        "item_hashes": threads.flat_hashes(state), "session_id": session,
        "cards": threads.shown_cards(state, ingest.parse_time(index.now_iso()))})
    try:
        os.unlink(os.path.join(cache, "last_error.json"))
    except FileNotFoundError:
        pass


def instance_for(idx, sid, name, write):
    """The instance a caller acts for: its own when it is an indexed session, else the one whose
    handle is `name`. A session not yet placed, or a child, may read by name and not write.
    INVARIANT: I1. An indexed session writes only as its instance's writer."""
    session = idx["sessions"].get(sid) if sid else None
    if session and session.get("instance"):
        return index.require_writer(idx, sid) if write else session["instance"]
    if session and (write or not name) and (session.get("pending") or session.get("child_of")):
        return index.require_writer(idx, sid)  # raises: it has no instance to write to
    if not name:
        raise index.Unplaced("this is not a session boxstep has indexed, so it has no instance")
    return name


def change(name, make):
    """Appends the events `make(state, session, now)` returns to the caller's instance, under the
    lock. Returns (handle, events, the state after)."""
    mods = adapters()
    sid, _ = first(mods, "caller_session", os.environ)
    with index.changing() as idx:
        import_lists(idx)
        if sid and index.unplaced(idx, sid):
            link(idx, sid, mods)
        handle = instance_for(idx, sid, name, True)
        now = index.now_iso()
        idx["instances"].setdefault(handle, {"role": handle, "created_at": now})
        made = make(state_of(handle), sid, now)
        events = made if isinstance(made, list) else [made]
        threads.append(handle, events)
        derive(handle, sid)
        return handle, events, state_of(handle)


def view(name=None):
    """(handle, state) of the instance the caller reads."""
    sid, _ = first(adapters(), "caller_session", os.environ)
    handle = instance_for(imported(), sid, name, False)
    return handle, state_of(handle)


def refused(error):
    print("refused, nothing written: %s" % error, file=sys.stderr)
    return 3


def stdin_text():
    return "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()


# ── the list commands sessions have always used ──────────────────────────────

def agent_list(name, argv):
    """`herdr-inbox-ingest --agent NAME` with --list, --stdin or --adopt OLD."""
    cache = ingest.cache_for(ingest.AGENT_PREFIX + name)
    try:
        if argv[0] == "--adopt":
            return adopt(name, argv[1])
        sid, _ = first(adapters(), "caller_session", os.environ)
        idx = imported()
        moved = ingest.retired_to(cache)
        if moved and not (idx["sessions"].get(sid) or {}).get("instance"):
            print("this list was renamed to %s: use --agent %s" % (moved, moved), file=sys.stderr)
            return 3
        if argv == ["--list"]:
            handle, state = view(name)
            try:
                with open(os.path.join(ingest.cache_for(ingest.AGENT_PREFIX + handle), "cards.json")) as f:
                    doc = json.load(f)
            except (OSError, ValueError):
                doc = {}
            items = threads.open_cards(state)
            print(json.dumps(items, indent=1))
            print("open %d, next free #%d, written %s by session %s" % (
                len(items), threads.next_number(state), doc.get("written_at") or "never",
                doc.get("session_id") or "unknown"), file=sys.stderr)
            return 0
        cards = ingest.read_stdin_cards(sys.stdin.read(), numbered=True)
        handle, _, state = change(name, lambda state, sid, now: threads.from_list(state, cards, now, sid))
    except (threads.Refused, index.Contended, index.Unplaced) as e:
        return refused(e)
    shown = threads.shown_cards(state, ingest.parse_time(index.now_iso()))
    n_open = len(threads.open_cards(state))
    print("herdr-inbox %s%s: cached %d open, %d closed in the last 24h, next free #%d" % (
        ingest.AGENT_PREFIX, handle, n_open, len(shown) - n_open, threads.next_number(state)))
    return 0


def adopt(new, old):
    """A renamed session keeps its instance, so there is nothing to move. For a caller that is no
    indexed session, moves OLD's open threads, numbering and hashes to NEW and retires OLD."""
    sid, _ = first(adapters(), "caller_session", os.environ)
    if (index.read()["sessions"].get(sid) or {}).get("instance"):
        print("a renamed session keeps its instance and its list; nothing to do")
        return 0
    if new == old:
        print("--adopt needs a different old name", file=sys.stderr)
        return 2
    old_cache = ingest.cache_for(ingest.AGENT_PREFIX + old)
    with index.changing() as idx:
        import_lists(idx)
        moved = ingest.retired_to(old_cache)
        if moved:
            print("%s was already adopted by %s" % (old, moved), file=sys.stderr)
            return 3 if moved != new else 0
        if not threads.exists(old):
            print("%s has no list to adopt" % old, file=sys.stderr)
            return 1
        was, now_state, now = state_of(old), state_of(new), index.now_iso()
        if threads.has_open(now_state):
            print("refused, nothing written: %s already has open items; close them first" % new, file=sys.stderr)
            return 3
        open_ = [t for t in was["threads"].values() if threads.is_open(t)]
        used = sorted((t["number"] for t in open_ if t["number"] in now_state["threads"] or t["number"] in now_state["hashes"]), key=int)
        if used:  # INVARIANT: I3. A number NEW has used is never given a second thread.
            print("refused, nothing written: %s has already used %s; a number is never reused" % (
                new, ", ".join("#" + n for n in used)), file=sys.stderr)
            return 3
        high = max(was["high_water"], now_state["high_water"])
        idx["instances"].setdefault(new, {"role": new, "created_at": now})
        threads.append(new, [{"event": "ListImported", "at": now, "by": "adopt", "session": None, "from": old,
                              "high_water": high, "hashes": threads.flat_hashes(was)}] + [
            {"event": "ThreadImported", "thread": t["number"], "at": now, "by": "adopt", "session": None, "from": old,
             "card": {k: v for k, v in threads.card_of(t).items() if k != "id"}}
            for t in sorted(open_, key=lambda t: int(t["number"]))])
        threads.append(old, [threads.drop(was, t["number"], now, by="adopt", reason="moved to %s" % new) for t in open_])
        ingest.write_atomic(old_cache, ingest.RETIRED, {"adopted_by": new, "at": now, "high_water": high})
        for leftover in ("cards.json", "last_error.json"):
            try:
                os.unlink(os.path.join(old_cache, leftover))
            except FileNotFoundError:
                pass
        derive(new)
    print("herdr-inbox %s%s: adopted %d open from %s, next free #%d" % (
        ingest.AGENT_PREFIX, new, len(open_), old, high + 1))
    return 0


# ── commands ─────────────────────────────────────────────────────────────────

def cmd_hook(name):
    mods = adapters()
    mod = next((m for m in mods if getattr(m, "NAME", None) == name and hasattr(m, "hook_events")), None)
    if not mod:
        raise ValueError("no harness adapter named %r" % name)
    payload = json.load(sys.stdin)
    if hasattr(mod, "dispatch_hook"):
        return mod.dispatch_hook(payload, lambda normalized: dispatch_hook(mods, mod, normalized))
    return dispatch_hook(mods, mod, payload)


def dispatch_hook(mods, mod, payload):
    try:
        return hooked(mods, mod, mod.hook_events(payload))
    finally:
        # After the events: a session's start is what tells the surface which pane holds it.
        active(mods, mod, payload)


def active(mods, harness, payload):
    """Passes on what a hook says its session is doing, to a surface that can't see it."""
    status = getattr(harness, "activity", lambda payload: None)(payload)
    if not status:
        return
    place, surface = first(mods, "placement", os.environ)
    if place and hasattr(surface, "activity"):
        surface.activity(os.environ, place["pane"], payload["session_id"], status)


def hooked(mods, mod, events):
    if not events:
        return 0
    idx = index.read()
    if all(_settled(idx, ev) for ev in events):
        return 0
    place, surface = first(mods, "placement", os.environ)
    workspace = getattr(surface, "workspace", lambda env: None)(os.environ) if surface else None
    meant = getattr(surface, "meant", lambda env: None)(os.environ) if surface else None
    meant_new = getattr(surface, "meant_new", lambda env: None)(os.environ) if surface else None
    if meant_new:
        meant_new = meant_new.rsplit(":", 1)[-1]  # placement compares the native role
    # The process is read at each start a harness reports, and at a prompt only for a session
    # that has none recorded or was ended: a resumed session runs in a new process.
    proc = None
    if any(ev["event"] == "SessionStarted" and (ev.get("source") != "prompt" or not (
            idx["sessions"].get(ev["session_id"]) or {}).get("pid") or idx["sessions"][ev["session_id"]].get("ended_at"))
           for ev in events):
        proc = dict(getattr(mod, "process", lambda env: None)(os.environ) or {})
    if (proc or {}).pop("spare", False):
        place = workspace = meant = meant_new = None  # its environment is that of whatever started the spare process
    with index.changing() as idx:
        import_lists(idx)  # before any start is placed: the continue rule looks at open threads
        for ev in events:
            if ev["event"] == "SessionStarted":
                if ev["session_id"] not in idx["sessions"] and surface:
                    reconcile(idx, mods, surface)
                told(index.session_started(idx, dict(
                    ev, placement=place, workspace=workspace, meant=meant, meant_new=meant_new,
                    member=binding.fresh_member(idx, ev), **(proc or {}))))
                identity.record(idx, ev)
                binding.record(idx, ev)
                noted(surface, place, ev["session_id"])
                if place is None and surface and not (idx["sessions"].get(ev["session_id"]) or {}).get("placement"):
                    reconcile(idx, mods, surface)  # the surface may say where it is shown
            elif ev["event"] == "SessionRenamed":
                index.session_renamed(idx, ev["session_id"], ev.get("title"))
            elif ev["event"] == "SessionEnded":
                link(idx, ev["session_id"], mods)
                index.session_ended(idx, ev["session_id"], ev.get("reason"))
                noted(surface, place, None)
            elif ev["event"] == "OperatorSaid":
                told(link(idx, ev["session_id"], mods))
                observe(idx, ev["session_id"], ev.get("text"))
                continue
            if ev["event"] != "SessionEnded":
                told(link(idx, ev["session_id"], mods))
    return 0


def observe(idx, sid, text):
    """Records what the operator's words rule on, for the threads of the session they were typed
    in: a ruling for `go 3`, `no 3` or `3: ...`, a drop for `drop #3`, nothing for `discuss #3`.
    An answer that names a version (`go 3@2`) is recorded only while that is the thread's current
    version. Only the instance's writer can have a ruling recorded (I1); nothing else of the text
    is kept."""
    session = idx["sessions"].get(sid) or {}
    handle = session.get("instance")
    if not handle or not threads.HANDLE.fullmatch(handle):
        return
    state = state_of(handle)
    open_ = {n for n, t in state["threads"].items() if threads.is_open(t)}
    found = [f for f in answers.answered(text, open_) if f[1] != "discuss"]
    # prose that names an item still waiting for its answer rules nothing; the session is told
    waiting = {n for n in open_ if state["threads"][n]["state"] == "proposed"}
    prose = answers.in_prose(text, waiting)
    if not found and not prose:
        return
    holder = index.writer(idx, handle)
    if holder != sid:
        if found:
            print("boxstep: nothing recorded for %s. This session doesn't hold %s; session %s does." % (
                ", ".join("#" + f[0] for f in found), handle, holder))
        return
    for number, verb, version in prose:
        print("boxstep: #%s looks answered in prose; nothing recorded. Type %s %s%s on its own line." % (
            number, verb, number, "@%d" % version if version else ""))
    now, events = index.now_iso(), []
    for number, verb, said, line, version in found:
        at = threads.current(state["threads"][number])["n"]
        if version is not None and version != at and state["threads"][number]["state"] == "proposed":
            # the answer was to a wording that has since changed
            print("boxstep: nothing recorded: #%s is at version %d now; you saw version %d." % (number, at, version))
        elif verb == "drop":
            events.append(threads.drop(state, number, now, "operator", said, sid, line))
        elif state["threads"][number]["state"] != "proposed":
            # the first ruling stands, and the session is told, so nobody thinks it changed
            ruling = state["threads"][number]["ruling"] or {}
            print("boxstep: #%s was already ruled %s at %s; nothing recorded. A change after a ruling is a new item." % (
                number, json.dumps(ruling.get("choice")), ruling.get("at")))
        else:
            try:
                choice, note = threads.choice_of(state["threads"][number], verb, said)
            except threads.Refused as e:  # an answer the item can't take: said, not recorded
                print("boxstep: %s; nothing recorded." % e)
                continue
            events.append(threads.rule(state, number, choice, line, now, sid, note))
    if events:
        threads.append(handle, events)
        derive(handle)


def noted(surface, place, sid):
    """Tells a surface that can't see what runs in its panes which session the caller's pane
    holds, or with None that it holds none now."""
    if surface and place and hasattr(surface, "session_in"):
        surface.session_in(os.environ, place["pane"], sid)


def surface_panes(surface, mods, idx):
    """{pane: the session shown in it, or None}, or None when the surface can't say.

    A pane's session is the one the surface reports. Where it reports none, the command the pane
    holds can show it: a harness's client attached to a session names the start of that
    session's id. That joins only when it is the start of exactly one session id in the index."""
    if not hasattr(surface, "pane_sessions"):
        ids = surface.pane_ids(os.environ)
        return None if ids is None else dict.fromkeys(ids)
    seen = surface.pane_sessions(os.environ)
    silent = [pane for pane, sid in (seen or {}).items() if not sid]
    readers = [m.attached_session for m in mods if hasattr(m, "attached_session")]
    if not silent or not readers or not hasattr(surface, "pane_commands"):
        return seen
    for pane, argv in surface.pane_commands(os.environ, silent).items():
        for read in readers:
            start = read(argv)
            matches = [sid for sid in idx["sessions"] if sid.startswith(start)] if start else []
            if len(matches) == 1:
                seen[pane] = matches[0]
                break
    return seen


def reconcile(idx, mods, surface, seen=False):
    """index.reconcile with what the surface shows and whether each session's process runs."""
    seen = surface_panes(surface, mods, idx) if seen is False else seen
    if seen is None:
        return

    def alive(session):
        mod = next((m for m in mods if getattr(m, "NAME", None) == session.get("harness") and hasattr(m, "running")), None)
        return bool(mod and mod.running(session.get("pid"), session.get("pid_started")))

    index.reconcile(idx, surface.NAME, list(seen), alive=alive, reported=seen)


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
    if found is None and session.get("pending"):
        found = moved_from(idx, sid, mod)
    if found and found["via"] == "fork" and "moved" not in found:
        parent = idx["sessions"].get(found["session_id"]) or {}
        found["moved"] = getattr(mod, "session_moved", lambda path, to: False)(parent.get("transcript_path"), sid)
    result = index.session_linked(idx, sid, found)
    if result and result.get("contradicts"):
        note("session %s was taken at its start for a child of session %s (source %s), and its own record says %s of session %s" % (
            sid, result["contradicts"], session.get("source"), found["via"], found["session_id"]))
    return result


MOVE_SLACK = 60  # seconds an earlier session may have ended before the one it went on as started


def moved_from(idx, sid, mod):
    """The link for a pending session that an earlier session's record says it went on as, when
    its own record names nothing. Seen once, 2026-12-11: a session moved to the background started
    with source fork, and its transcript never got a derived-from record. None when no session says so.

    Only sessions of the same harness, and of its role when it has one, that were live when `sid`
    started are read."""
    moved = getattr(mod, "session_moved", None)
    session = idx["sessions"][sid]
    started = session.get("started_at")
    if not moved or not started:
        return None
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(
        calendar.timegm(time.strptime(started, "%Y-%m-%dT%H:%M:%SZ")) - MOVE_SLACK))
    for other_id, other in sorted(idx["sessions"].items(), key=lambda kv: kv[1].get("started_at") or "", reverse=True):
        handle = other.get("instance")
        if (other_id == sid or not handle or other.get("harness") != session.get("harness")
                or (session.get("role") and idx["instances"].get(handle, {}).get("role") != session["role"])
                or (other.get("started_at") or "") > started
                or (other.get("ended_at") and other["ended_at"] < since)):
            continue
        if moved(other.get("transcript_path"), sid):
            return {"via": "fork", "session_id": other_id, "moved": True}
    return None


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
    if ev["event"] == "OperatorSaid":
        return not session or not (any(f[1] != "discuss" for f in answers.answered(ev.get("text")))
                                   or answers.in_prose(ev.get("text")))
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


def cmd_role(old, new):
    """The operator's, from a terminal: a session can't move another role's work into its own."""
    if not threads.HANDLE.fullmatch(old) or not threads.HANDLE.fullmatch(new) or old == new:
        print("boxstep: role takes the role's old name and a different new one", file=sys.stderr)
        return 2
    sid, _ = first(adapters(), "caller_session", os.environ)
    if sid:
        return refused("a role is renamed from a terminal, not from a session")
    with index.changing() as idx:
        import_lists(idx)
        try:
            moved = index.role_renamed(idx, old, new)
        except LookupError as e:
            print("boxstep: %s" % e, file=sys.stderr)
            return 1
    print("role %s is now %s: %s" % (old, new, ", ".join(moved)))
    return 0


def cmd_agents():
    print(json.dumps(agent_rows(adapters()), indent=1))
    return 0


def copy_text(text):
    """Puts text on the clipboard. Returns None, or why it couldn't."""
    for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"]):
        if shutil.which(cmd[0]) is None or (cmd[0] == "wl-copy" and not os.environ.get("WAYLAND_DISPLAY")):
            continue
        try:
            res = subprocess.run(cmd, input=text, text=True, capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as e:
            return "copy failed: %s" % e
        return None if res.returncode == 0 else "copy failed: %s" % ((res.stderr or res.stdout).strip()[:120] or cmd[0])
    return "no clipboard tool: install pbcopy, wl-copy or xclip"


# What the view sends to a session: fixed wording and the thread's number, never what a card
# says. Of these only `drop` is an answer (core/answers.py), so only it is recorded on arrival.
TELL = {
    "printout": "printout #%s: write what I need to decide it as context on the thread (boxstep context %s), then say so in one line.",
    "discuss": "discuss #%s: explain it again from scratch, as if I had not seen it.",
    "drop": "drop #%s: dropped from the view.",
}
# The reason a drop carries when the operator gave none, on the line `line` makes.
DROPPED = "dropped from the card."


def send(mods, handle, text):
    """Types one line into the pane of the live session that holds an instance, through the
    surface adapter that shows it. The holder is looked up now. Returns None, or why not."""
    holder = next((r for r in agent_rows(mods)["agents"]
                   if r.get("handle") == handle and r.get("state") == "live" and r.get("pane")), None)
    if not holder:
        return "no session that holds %s is shown in a pane" % handle
    mod = next((m for m in mods if getattr(m, "NAME", None) == holder.get("surface") and hasattr(m, "deliver")), None)
    if not mod:
        return "nothing here can type into a pane on %s" % (holder.get("surface") or "an unknown surface")
    return mod.deliver(os.environ, holder["pane"], text)


def rule_from_view(mods, row, version, answer):
    """Sends the operator's answer to a thread, bound to the version they were shown, to the
    session that holds its instance: `go 3@2`, `no 3@2` or `3@2: <their words>`. The thread is
    read again first: nothing is sent when it is closed, already ruled, or at another version,
    or when the answer is one the thread can't take, holds a control or format character, or
    would read as more than one answer. The session's prompt hook records the ruling when the line arrives. Returns what to say."""
    handle, number = row.get("handle") or "", str(row.get("number") or "")
    if not number.isdigit() or not threads.HANDLE.fullmatch(handle) or not isinstance(version, int):
        return "nothing sent: this row names no thread"
    answer = " ".join(str(answer or "").split())
    try:
        line = answer_line(handle, number, version, answer if answer in ("go", "no") else "answer", answer)
    except threads.Refused as e:
        return "nothing sent: %s" % e
    why = send(mods, handle, line)
    return "nothing sent: %s" % why if why else "sent to %s: %s" % (handle, line)


def answer_line(handle, number, version, verb, text):
    """The one line that says `verb` (go, no, answer, discuss or drop) to a thread at the version
    the operator was shown, for the session that holds it. Raises threads.Refused, and then
    nothing is to be typed, for a thread or an answer that can't take it.
    INVARIANT: I5. A line made for the operator rules only the version he saw, and answers one thread."""
    name = "%s#%s" % (handle, number)
    thread = state_of(handle)["threads"].get(number)
    if not thread or not threads.is_open(thread):
        raise threads.Refused("%s is closed" % name)
    if verb in ("go", "no", "answer") and thread["state"] != "proposed":
        raise threads.Refused("%s is already ruled %s" % (name, json.dumps((thread["ruling"] or {}).get("choice"))))
    at = threads.current(thread)["n"]
    if at != version:
        raise threads.Refused("%s is at version %d now; you saw version %d. Read it again" % (name, at, version))
    text = " ".join(str(text or "").split())
    odd = next((ch for ch in text if unicodedata.category(ch).startswith("C")), None)
    if odd:  # the line is typed into a terminal, where such a character can act as a key
        raise threads.Refused("the answer holds a control character (U+%04X); type it without" % ord(odd))
    if verb == "discuss":
        text = text or (TELL["discuss"] % number).split(": ", 1)[1]
        line, reads_as = "discuss #%s: %s" % (number, text), (number, "discuss", text, None)
    elif verb == "drop":
        text = text or DROPPED
        line, reads_as = "drop #%s@%d: %s" % (number, version, text), (number, "drop", text, version)
    elif verb == "answer":
        threads.choice_of(thread, verb, text)
        line, reads_as = "%s@%d: %s" % (number, version, text), (number, verb, text, version)
    else:
        line, reads_as = "%s %s@%d" % (verb, number, version), (number, verb, "", version)
    if answers.line_answers(line) != [reads_as]:
        raise threads.Refused("that would read as more than one answer; say it without `,` or `;` before a number and colon")
    return line


def recorded(row, version, answer):
    """What a thread's log holds for an answer the view sent: None while the thread still waits,
    else (what to say, whether it is what was sent). What was sent passes through the surface,
    so the choice recorded is compared with the one the answer meant; the note is shown as it
    was recorded."""
    handle, number = row.get("handle") or "", str(row.get("number") or "")
    name = "%s#%s@%s" % (handle, number, version)
    thread = state_of(handle)["threads"].get(number)
    if not thread or thread["state"] == "proposed":
        return None
    ruling = thread.get("ruling")
    if not ruling:
        return "sent, but %s#%s was closed with no ruling" % (handle, number), False
    answer = " ".join(str(answer or "").split())
    try:
        meant, note = threads.choice_of(thread, answer if answer in ("go", "no") else "answer", answer)
    except threads.Refused:
        meant, note = answer, None
    if ruling.get("version") != version or ruling.get("choice") != meant:
        return "%s: recorded choice %s at version %s, you sent %s" % (
            name, json.dumps(ruling.get("choice"), ensure_ascii=False), ruling.get("version"),
            json.dumps(meant, ensure_ascii=False)), False
    said = "recorded %s: %s" % (name, ruling["choice"])
    if ruling.get("note"):
        said += ", note %s" % json.dumps(ruling["note"], ensure_ascii=False)
    if (ruling.get("note") or None) != note:
        said += " (you typed %s)" % json.dumps(note, ensure_ascii=False)
    return said, True


def rule_and_watch(mods, row, version, answer):
    """rule_from_view for the view: (what to say, check, what to say if nothing is recorded in
    time). `check` is `recorded` for this answer, or None when nothing was sent."""
    said = rule_from_view(mods, row, version, answer)
    if not said.startswith("sent to "):
        return said, None, None
    return (said, lambda: recorded(row, version, answer),
            "sent, nothing recorded yet: check %s's pane" % (row.get("handle") or "the agent"))


def tell(mods, row, verb):
    """Sends `verb` about a thread to the session that holds its instance, through the surface
    adapter that shows it. The thread and the holder are read again here, so nothing goes to a
    closed thread or to a session that doesn't hold the instance. A printout that was delivered
    is recorded as ContextRequested. Returns what to tell the operator."""
    handle, number = row.get("handle") or "", str(row.get("number") or "")
    if verb not in TELL or not number.isdigit() or not threads.HANDLE.fullmatch(handle):
        return "nothing sent: this row names no thread"
    name = "%s#%s" % (handle, number)
    thread = state_of(handle)["threads"].get(number)
    if not thread or not threads.is_open(thread):
        return "nothing sent: %s is closed" % name
    why = send(mods, handle, TELL[verb] % ((number, number) if verb == "printout" else number))
    if why:
        return "nothing sent: %s" % why
    if verb == "printout":
        with index.changing():
            state = state_of(handle)
            if threads.is_open(state["threads"][number]):
                threads.append(handle, [threads.request_context(state, number, index.now_iso())])
    return "sent to %s: %s #%s" % (handle, verb, number)


def harness_roles(mods):
    return catalog.selectors(catalog.discover(mods))


def name_in(role, path):
    """What a new session is called: its role, and the folder too when that isn't home."""
    if path == os.path.realpath(os.path.expanduser("~")):
        return role
    return "%s-%s" % (role, re.sub(r"[^A-Za-z0-9_.-]+", "-", os.path.basename(path)).strip("-") or "root")


def start_agent(mods, role, folder):
    """Starts a session in `role` in `folder`, in a place of its own on the surface, and shows it.
    It is named for its role, and for the folder too when that isn't home. Returns None, or why
    it couldn't. The session enters the index by its own hooks, like any other."""
    try:
        selected = catalog.select(mods, role)
    except threads.Refused as e:
        return str(e)
    role = selected.role
    surface = surface_that(mods, "start_agent")
    if not surface:
        return "nothing here can start an agent"
    path = os.path.realpath(os.path.expanduser(folder))
    if not os.path.isdir(path):
        return "nothing started: %s is not a folder" % folder
    name = name_in(role, path)
    try:
        executable, args = selected.adapter.launch(role, name)
        run = identity.prepare({"folder": path, "run": [executable, *args]})["run"]
    except threads.Refused as e:
        return str(e)
    return surface.start_agent(os.environ, run[0], run[1:], path, name)[1]


def agent_here(mods):
    """The handle of the agent the operator is with: the instance whose session is shown in the
    pane he is in, or the one that pane's terminal is linked to. None when it is neither. The
    pane is the one named in BOXSTEP_HERE by whoever opened the view, else the one the surface
    has focused."""
    at, surface = first(asked(mods), "here", os.environ, os.environ.get("BOXSTEP_HERE") or None)
    if not at:
        return None
    for row in agent_rows(mods)["agents"]:
        if row.get("handle") and row.get("pane") == at["pane"] and row.get("surface") == surface.NAME:
            return row["handle"]
    return index.links(index.read(), surface.NAME).get(at.get("id"))


def cmd_ui(kind, paint_once, quick=False, here=False):
    """The full-screen view. It reads through agent_rows (agents and terminals) and thread_rows, and goes to a pane or
    reads its screen through the surface adapter that showed it."""
    import ui
    mods = adapters()

    def surface(row, can):
        return next((m for m in mods if getattr(m, "NAME", None) == row.get("surface") and hasattr(m, can)), None)

    def focus(row):
        mod = surface(row, "focus")
        if not mod:
            return "nothing here can go to a pane on %s" % (row.get("surface") or "an unknown surface")
        return mod.focus(os.environ, row["pane"])

    def new():
        mod = surface_that(mods, "open_terminal")
        return mod.open_terminal(os.environ)[1] if mod else "nothing here can open a terminal"

    def close(row):
        mod = surface(row, "close")
        if not mod:
            return "nothing here can close a pane on %s" % (row.get("surface") or "an unknown surface")
        return mod.close(os.environ, row["pane"])

    def hide(row):
        try:
            with index.changing() as idx:
                index.instance_hidden(idx, row.get("handle"))
        except ValueError as e:
            return str(e)
        return None

    def link(row, handle):
        try:
            with index.changing() as idx:
                index.terminal_linked(idx, row.get("surface"), row.get("id"), handle)
        except ValueError as e:
            return str(e)
        return None

    def unlink(row):
        with index.changing() as idx:
            index.terminal_unlinked(idx, row.get("surface"), row.get("id"))
        return None

    def beside(agent):
        """A new terminal linked to an agent, then shown: None, or why it couldn't."""
        mod = surface(agent, "open_terminal_beside") if agent.get("pane") else surface_that(mods, "open_terminal_beside")
        if not mod:
            return "nothing here can open a terminal"
        made, why = mod.open_terminal_beside(os.environ, agent.get("pane"))
        if why:
            return why
        why = link({"surface": mod.NAME, "id": made["id"]}, agent.get("handle"))
        if why:
            return "a terminal was opened, but not linked: %s" % why
        return mod.focus(os.environ, made["pane"])

    def load(kind):
        if kind == "threads":
            return thread_rows(mods)
        rows = agent_rows(mods)
        return dict(rows, threads=thread_rows(mods, agents=rows)["threads"]) if kind == "desk" else rows

    def read(row):
        mod = surface(row, "read")
        if not mod:
            return None, "nothing here can read a pane on %s" % (row.get("surface") or "an unknown surface")
        return mod.read(os.environ, row["pane"], 200)

    desk = agent_here(mods) if here else None
    try:
        return ui.main(load, focus, read, copy_text,
                       lambda row, verb: tell(mods, row, verb),
                       lambda row, version, answer: rule_and_watch(mods, row, version, answer), kind, paint_once, new, close, hide,
                       lambda: harness_roles(mods), lambda role, folder: start_agent(mods, role, folder),
                       link=link, unlink=unlink, beside=beside, quick=quick, desk=desk,
                       message="this pane belongs to no agent; pick one" if here and not desk else "")
    except threads.Refused as e:
        return refused(e)
    except ValueError as e:
        print("boxstep: %s" % e, file=sys.stderr)
        return 2


# What a thread waits on: another thread's number, or `<handle>#<m>` (`outward #4` is read too).
REF = re.compile(r"\s*(?:(%s)(?:\s*#|\s+))?#?(\d+)\s*" % threads.HANDLE.pattern)


def thread_rows(mods, now=None, agents=None):
    """Every open thread of every instance, and those closed in the last 24 hours, one row each:
    first those that wait on the operator, ranked by how many open threads each one holds up and
    then oldest first; then those ruled with no outcome yet; then those that wait on something
    else; then the closed, newest first. Each row carries the pane of the session that holds its
    instance, when one is shown."""
    now = now or time.time()
    agents = agents or agent_rows(mods)
    held = {row["handle"]: row for row in agents["agents"] if row.get("handle") and row.get("state") == "live"}
    idx = index.read()
    found = []
    for handle in sorted(idx["instances"]):
        for thread in state_of(handle)["threads"].values():
            closed = None if threads.is_open(thread) else threads._seconds(thread["closed_at"])
            if threads.is_open(thread) or (closed is not None and closed >= now - threads.CLOSED_SHOWN_S):
                found.append((handle, thread))
    blocks = {}
    for handle, thread in found:
        if not threads.is_open(thread):
            continue
        ref = thread["blocked_by"] or threads.current(thread)["card"].get("waits_on")
        m = REF.fullmatch(ref) if isinstance(ref, str) else None
        if m:
            blocks.setdefault((m.group(1) or handle, m.group(2)), []).append("%s#%s" % (handle, thread["number"]))
    rows = []
    for handle, thread in found:
        card, agent = threads.current(thread)["card"], held.get(handle) or {}
        group = ("closed" if not threads.is_open(thread) else "ruled" if thread["state"] == "decided"
                 else "blocked" if threads.is_blocked(thread) else "waiting")
        kind = "go" if card.get("kind") == "go" else "decision"
        rows.append({
            "handle": handle, "role": idx["instances"][handle].get("role"), "number": thread["number"], "group": group,
            "kind": kind, "headline": card.get("action") if kind == "go" and card.get("action") else card.get("question") or card.get("action"),
            "created_at": thread["versions"][0].get("created_at"), "version": len(thread["versions"]),
            "closed_at": thread["closed_at"],
            "blocked_by": thread["blocked_by"] or card.get("waits_on"),
            "blocks": blocks.get((handle, thread["number"]), []), "thread": thread,
            "surface": agent.get("surface"), "pane": agent.get("pane"),
            "agent_state": agent.get("state") or "no session holds it"})
    order = {"waiting": 0, "ruled": 1, "blocked": 2, "closed": 3}
    rows.sort(key=lambda r: (order[r["group"]], -len(r["blocks"]) if r["group"] == "waiting" else 0,
                             -(threads._seconds(r["closed_at"]) or 0) if r["group"] == "closed" else 0,
                             r["created_at"] or "", r["handle"], int(r["number"])))
    return {"threads": rows, "surface": agents.get("surface")}


def agent_rows(mods):
    """Every instance the operator has not hidden and every agent pane, one row each, with the
    surface that was asked, and under `terminals` the surface's panes that hold no agent."""
    panes, surface = None, None
    for mod in asked(mods):
        if hasattr(mod, "panes"):
            panes, surface = mod.panes(os.environ), mod
            if panes is not None:
                break
    idx = imported()
    seen = surface_panes(surface, mods, idx) if panes is not None else None
    if seen is not None:
        before = json.dumps(idx, sort_keys=True)
        reconcile(idx, mods, surface, seen)
        if json.dumps(idx, sort_keys=True) != before:
            with index.changing() as idx:
                reconcile(idx, mods, surface, seen)
    by_session = {p["session_id"]: p for p in panes or [] if p.get("session_id")}
    by_pane = {p["pane"]: p for p in panes or []}
    rows, shown = [], set()
    for handle in sorted(idx["instances"]):
        if index.hidden(idx, handle):
            continue  # put out of sight by the operator; its threads are still listed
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
        count, oldest = waiting(handle)
        rows.append({
            "handle": handle, "role": idx["instances"][handle]["role"],
            "state": "live" if live else "orphan" if count or index.has_open_threads(idx, handle) else "idle",
            "session_id": sid, "title": session.get("title"),
            "observed": pane["status"] if pane else None,
            "waiting": count, "oldest_waiting": oldest,
            "task": pane["title"] if pane else None,
            "surface": surface.NAME if pane else None, "pane": pane["pane"] if pane else None,
            "place": pane["place"] if pane else None, "dir": pane["dir"] if pane else None,
            "workspace": idx["instances"][handle].get("workspace"),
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
            "dir": pane["dir"] if pane else None, "workspace": session.get("workspace"),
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
            "place": pane["place"], "dir": pane["dir"], "workspace": pane.get("workspace"),
        })
    terminals = surface.terminals(os.environ) if panes is not None and hasattr(surface, "terminals") else None
    linked = index.links(idx, surface.NAME) if terminals is not None else {}
    if linked and hasattr(surface, "terminal_ids"):
        listed = surface.terminal_ids(os.environ)
        if listed is not None and set(linked) - set(listed):
            with index.changing() as idx:
                index.terminals_listed(idx, surface.NAME, listed)
                linked = index.links(idx, surface.NAME)
    return {"agents": rows, "surface": surface.NAME if panes is not None else None, "terminals": [{
        "handle": None, "role": None, "state": "terminal", "session_id": None,
        "title": t.get("title") or t.get("dir") or "terminal", "observed": None, "waiting": 0, "oldest_waiting": None,
        "task": None, "surface": surface.NAME, "pane": t["pane"], "place": t.get("place"), "dir": t.get("dir"),
        "id": t.get("id"), "linked_to": linked.get(t.get("id")), "workspace": t.get("workspace"),
    } for t in terminals or []]}


def cmd_item_hash(handle, number, version):
    """The hash a recorded ruling is checked against."""
    if not threads.HANDLE.fullmatch(handle) or not ingest.NUMBER.fullmatch(number) \
            or not ingest.NUMBER.fullmatch(version):
        print("boxstep: item-hash takes a handle, an item number and a version number", file=sys.stderr)
        return 2
    imported()
    found = threads.item_hash(state_of(handle), number, version)
    if not found:
        print("boxstep: %s has no item #%s%s" % (handle, number, "" if version == "1" else " version " + version),
              file=sys.stderr)
        return 1
    print(found)
    return 0


def cmd_thread(argv):
    """The commands a session changes or reads its own threads with."""
    verb, number = argv[0], (argv[1] if len(argv) > 1 else None)
    try:
        if verb == "list":
            handle, state = view()
            print(json.dumps({"handle": handle, "next": threads.next_number(state), "open": threads.open_cards(state)}, indent=1))
            return 0
        if verb == "show":
            handle, state = view()
            thread = state["threads"].get(number)
            if not thread:
                print("boxstep: %s has no #%s" % (handle, number), file=sys.stderr)
                return 1
            print(json.dumps(dict(thread, handle=handle), indent=1))
            return 0
        if verb == "propose":
            try:
                card = json.loads(sys.stdin.read())
            except ValueError as e:
                print("boxstep: stdin is not JSON: %s" % e, file=sys.stderr)
                return 2
            if number:
                make = lambda state, sid, now: threads.revise(state, number, card, now, sid)
            else:
                make = lambda state, sid, now: threads.propose(state, card, now, sid)
        elif verb == "context":
            text = stdin_text()
            make = lambda state, sid, now: threads.add_context(state, number, text, now, sid)
        elif verb == "outcome":
            text = stdin_text()
            make = lambda state, sid, now: threads.record_outcome(state, number, text, now, sid)
        elif verb == "drop":
            text = stdin_text()
            make = lambda state, sid, now: threads.drop(state, number, now, "agent", text, sid)
        elif argv[2] == "--clear":
            make = lambda state, sid, now: threads.unblock(state, number, now, sid)
        else:
            make = lambda state, sid, now: threads.block(state, number, argv[3], now, sid)
        handle, events, _ = change(None, make)
    except (threads.Refused, index.Contended, index.Unplaced) as e:
        return refused(e)
    print("%s #%s" % (handle, events[0]["thread"]))
    return 0


def cmd_threads():
    idx = imported()
    out = []
    for handle in sorted(idx["instances"]):
        state = state_of(handle)
        out.append({"handle": handle, "role": idx["instances"][handle]["role"], "next": threads.next_number(state),
                    "threads": sorted(state["threads"].values(), key=lambda t: int(t["number"]))})
    print(json.dumps({"instances": out}, indent=1))
    return 0


def cmd_waiting():
    """The `waiting` group of the threads view, over every instance. A query: it reads the store
    and never writes, so it is safe to ask as often as anyone likes."""
    idx = index.read()
    print(sum(waiting(handle)[0] for handle in idx["instances"]))
    return 0


READY_VERSION = 1
OVERVIEW_VERSION = 1


def _midnight():
    """When today began, local time, in seconds since 1970. From the local date, so it is right on
    the days the clocks change."""
    t = time.localtime()
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


def overview(observed=False):
    """Every thread and agent the operator is shown, as facts, and what is pinned. It says what a
    thread is and since when; where a screen puts it is the screen's. What an agent's session is
    doing is not in the store. Only the observed variant queries a surface.
    A query: it reads the store and never writes. It stands in for an event, StoreChanged: until
    the store says when it changed, whoever shows this asks again."""
    idx = index.read()
    pins = idx.get("pins") or {}
    today = _midnight()
    out = {"version": OVERVIEW_VERSION, "pins": len(pins), "threads": [], "agents": []}
    logs = _logs(idx)
    held_up = _held_up(logs)
    for handle in sorted(idx["instances"]):
        instance = idx["instances"][handle]
        held = index.writer(idx, handle)
        pinned = threads._seconds(index.pin_at(idx, handle))
        count, oldest = 0, None
        for thread, row in _thread_rows(idx, handle, logs[handle], held_up):
            closed = None if threads.is_open(thread) else threads._seconds(thread["closed_at"])
            if not threads.is_open(thread) and row["pin"] != "thread" and not (closed is not None and closed >= today):
                continue  # closed before today, and not a pinned outcome still to be seen
            if row["state"] == "asked":
                count += 1
                oldest = row["since"] if oldest is None else min(oldest, row["since"])
            out["threads"].append(row)
        if held or pinned is not None or not index.hidden(idx, handle):
            out["agents"].append({"handle": handle, "role": instance.get("role"), "session": held, "pinned_at": pinned,
                                  "asked": count, "asked_since": oldest, "workspace": instance.get("workspace")})
    if observed:
        # agent_rows also reconciles sessions and terminal links. This projection
        # must never do either, even when the surface is missing.
        panes = {}
        for mod in asked(adapters()):
            rows = mod.panes(os.environ) if hasattr(mod, "panes") else None
            if rows is not None:
                panes = {p["session_id"]: p for p in rows if p.get("session_id")}
                break
        for agent in out["agents"]:
            sid = agent["session"]
            pane = panes.get(sid, {})
            session = idx["sessions"].get(sid, {})
            agent.update(session_title=session.get("title"), terminal_title=pane.get("title"),
                         task=None, observed=pane.get("status"))
    return out


def _logs(idx):
    """{handle: (its events, the state they add up to)} for every instance."""
    found = {}
    for handle in idx["instances"]:
        events = threads.load(handle) if threads.HANDLE.fullmatch(handle or "") else []
        found[handle] = (events, threads.replay(events))
    return found


def _named(ref, handle):
    """(agent, number) of the thread a `waits_on` names, read from `handle`'s instance, or None."""
    m = REF.fullmatch(ref) if isinstance(ref, str) else None
    return (m.group(1) or handle, m.group(2)) if m else None


def _held_up(logs):
    """{(agent, number): the open threads that wait on that thread, as [{"agent", "number"}]}."""
    found = {}
    for handle in sorted(logs):
        for thread in sorted(logs[handle][1]["threads"].values(), key=lambda t: int(t["number"])):
            on = threads.is_open(thread) and _named(thread["blocked_by"] or threads.current(thread)["card"].get("waits_on"), handle)
            if on:
                found.setdefault(on, []).append({"agent": handle, "number": thread["number"]})
    return found


def _thread_rows(idx, handle, log, held_up):
    """(thread, its row of `overview`) for every thread of an instance, in number order."""
    events, state = log
    held = index.writer(idx, handle)
    pinned = threads._seconds(index.pin_at(idx, handle))
    unblocked = {ev.get("thread"): ev.get("at") for ev in events if ev.get("event") == "ThreadUnblocked"}
    revs = {}
    for ev in events:
        revs[ev.get("thread")] = revs.get(ev.get("thread"), 0) + 1
    for thread in sorted(state["threads"].values(), key=lambda t: int(t["number"])):
        own = threads._seconds(index.pin_at(idx, "%s#%s" % (handle, thread["number"])))
        closed = None if threads.is_open(thread) else threads._seconds(thread["closed_at"])
        current = threads.current(thread)
        card = current["card"]
        proposed = threads._seconds(thread["versions"][0].get("created_at")) or 0
        version_at = threads._seconds(current.get("created_at")) or proposed
        waits = thread["state"] == "proposed" and not threads.is_blocked(thread)
        if waits:
            # Since it last began to ask: a thread that stopped waiting on another is new again.
            state_, since = "asked", max(version_at, threads._seconds(unblocked.get(thread["number"])) or 0)
        elif thread["state"] == "proposed":
            state_, since = "blocked", version_at
        elif thread["state"] == "decided":
            state_, since = "ruled", threads._seconds((thread["ruling"] or {}).get("at")) or version_at
        else:
            state_, since = thread["state"], closed or version_at
        head = card.get("action") if card.get("kind") == "go" and card.get("action") else card.get("question") or card.get("action")
        yield thread, {
            "agent": handle, "number": thread["number"], "kind": "go" if card.get("kind") == "go" else "ask",
            "title": " ".join(str(head or "").split()), "state": state_, "since": since, "proposed": proposed,
            # A thread that asks is pinned when it is, or when its agent is. An outcome is
            # ready only for a thread pinned itself: an agent's pin is not for every thread
            # it ever closed.
            "pinned_at": own if own is not None else pinned if waits else None,
            "pin": "thread" if own is not None else "agent" if waits and pinned is not None else None,
            "ready": waits or (closed is not None and own is not None), "session": held,
            # It stands in for an event, ThreadChanged: a reader that holds more of a thread than
            # its row reads it again when `rev` moves.
            "rev": revs.get(thread["number"], 0), "version": current["n"],
            "holds_up": held_up.get((handle, thread["number"]), [])}


def exchanges(key=None, requester=None):
    import consult
    policy = consult.view_policy()
    if not policy.is_file() or first(adapters(), "caller_session", os.environ)[0]:
        return []
    try:
        if requester is not None:
            return consult.targets(index.read(), policy, requester)
        return consult.review(index.read(), policy, key)
    except (ValueError, OSError, consult.sqlite3.Error, KeyError, TypeError, IndexError):
        return None


def cmd_overview(observed=False):
    doc = overview(observed)
    import consult
    policy = consult.view_policy()
    if policy.with_name("consultation-request.json").is_file() and not first(adapters(), "caller_session", os.environ)[0]:
        try:
            grants = consult.requesters(policy)
            for agent in doc["agents"]:
                if agent["session"] and (agent["workspace"], agent["handle"]) in grants:
                    agent["can_request"] = True
        except (ValueError, OSError):
            doc["requests_unavailable"] = True
    rows = exchanges()
    if rows:
        doc["consultations"] = rows
    elif rows is None:
        doc["consultations_unavailable"] = True
    print(json.dumps(doc))
    return 0


def cmd_inherited():
    """The variables of the caller's environment that a surface sets for its own panes, as each
    surface's adapter names them. The terminal host starts its programs without them."""
    names = {name for mod in adapters() for name in getattr(mod, "inherited", lambda env: [])(os.environ)}
    print(json.dumps({"version": 1, "names": sorted(names)}))
    return 0


CARD_VERSION = 1
LINE_VERSION = 1
# A card's fields that `card` gives a place of their own, or that are the store's own.
CARD_PLACED = ("id", "kind", "question", "action", "options", "created_at", "status", "agent", "answer_with", "waits_on")


def card(handle, number):
    """One thread, whole, as facts: its row of `overview`, then what the agent wrote and what
    became of it. None when there is no such thread. How it is laid out is the screen's.
    A query: it reads the store and never writes."""
    idx = index.read()
    if handle not in idx["instances"]:
        return None
    logs = _logs(idx)
    found = next((pair for pair in _thread_rows(idx, handle, logs[handle], _held_up(logs)) if pair[0]["number"] == number), None)
    if not found:
        return None
    thread, row = found
    written = threads.current(thread)["card"]
    on = thread["blocked_by"] or written.get("waits_on")
    named = _named(on, handle) or (None, None)
    ruling = thread["ruling"]
    options = written.get("options") if isinstance(written.get("options"), list) else []
    # The line a drop was typed as is on its event, beside the replay: a thread's shape is as it was.
    dropped = [ev for ev in logs[handle][0] if ev.get("event") == "ThreadDropped" and ev.get("thread") == number]
    return {
        "version": CARD_VERSION, "thread": row,
        "options": [{"key": None if o.get("key") is None else str(o["key"]),
                     "label": None if o.get("label") is None else str(o["label"])} for o in options if isinstance(o, dict)],
        "text": [{"name": name, "text": value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}
                 for name, value in written.items()
                 if name not in CARD_PLACED and not name.startswith("_") and value not in (None, "", [], {})],
        "context": [{"at": threads._seconds(c.get("at")), "text": c.get("text")} for c in thread["context"]],
        "ruling": ruling and {"at": threads._seconds(ruling.get("at")), "version": ruling.get("version"),
                              "choice": ruling.get("choice"), "note": ruling.get("note"), "said": ruling.get("said")},
        "dropped": {"by": thread["dropped_by"], "reason": thread["drop_reason"],
                    "said": dropped[-1].get("said") if dropped else None} if thread["state"] == "dropped" else None,
        "waits_on": {"text": str(on), "agent": named[0], "number": named[1]} if on else None,
        "outcome": thread["outcome"]}


def cmd_card(handle, number):
    if not threads.HANDLE.fullmatch(handle) or not ingest.NUMBER.fullmatch(number):
        print("boxstep: card takes an agent's handle and a thread's number", file=sys.stderr)
        return 2
    doc = card(handle, number)
    if not doc:
        print("boxstep: there is no thread %s#%s" % (handle, number), file=sys.stderr)
        return 1
    print(json.dumps(doc))
    return 0


LAUNCH_VERSION = 1


def launch(mods, handle, again=False, bound=False):
    """What starts a session for an instance that has none, or with `again` for one whose session the
    caller ends before it runs this: the command, and where it runs. It is
    called what its last session was, and runs in the instance's workspace, or else in the folder
    that session started in. Raises Refused.
    A query: whoever has the terminals starts it, and the session's own hooks put it in the index."""
    idx = index.read()
    instance = idx["instances"][handle]
    if index.writer(idx, handle) and not again:
        raise threads.Refused("a session is running in %s" % handle)
    last = idx["sessions"].get(index.last_session(idx, handle)) or {}
    selected = binding.resolve(mods, idx, handle)
    workspace = instance.get("workspace")
    folder = ((idx.get("workspaces") or {}).get(workspace) or {}).get("folder")
    if not folder:
        was = next((m for m in mods if getattr(m, "NAME", None) == last.get("harness")), None)
        folder = last.get("folder") or getattr(was, "session_folder", lambda path: None)(last.get("transcript_path"))
    if not folder:
        raise threads.Refused("the folder %s ran in is not known" % handle)
    if not os.path.isdir(folder):
        raise threads.Refused("there is no folder %s any more" % folder)
    name = last.get("title") or handle
    executable, args = selected.adapter.launch(instance["role"], handle if name.startswith("-") else name)
    plan = {"version": LAUNCH_VERSION, "handle": handle, "run": [executable, *args],
            "workspace": workspace, "folder": os.path.realpath(folder)}
    plan = binding.prepare(plan, selected, instance.get("binding"), bound, member=instance.get("member"))
    return identity.prepare(plan, instance.get("git_identity"))


def launch_new(mods, role, folder, explicit=None, bound=False, expected=None):
    """What starts a new session in a role, in a folder. Raises Refused. Which instance it is in is
    decided when it starts: a new one, when the surface says that is what was asked for."""
    member = spec = None
    if role.startswith("@"):
        if not bound:
            raise threads.Refused("roster launches require --bound")
        member = role[1:]
        spec = roster.get(roster.read(), member)
        role = spec["selector"]
        if explicit is not None:
            raise threads.Refused("use roster set to change a member identity")
        explicit = spec.get("identity")
    selected = catalog.select(mods, role)
    role = selected.role
    path = os.path.realpath(os.path.expanduser(folder))
    if not os.path.isdir(path):
        raise threads.Refused("there is no folder %s" % folder)
    executable, args = selected.adapter.launch(role, name_in(member or role, path))
    plan = {"version": LAUNCH_VERSION, "handle": None, "run": [executable, *args],
            "workspace": None, "folder": path}
    plan = binding.prepare(plan, selected, None, bound, expected, member, spec)
    return identity.prepare(plan, explicit=explicit)


def cmd_launch_new(role, folder, explicit=None, bound=False, expected=None):
    try:
        print(json.dumps(launch_new(adapters(), role, folder, explicit, bound, expected)))
    except threads.Refused as e:
        return refused(e)
    return 0


def cmd_launch(handle, again=False, bound=False):
    if handle not in index.read()["instances"]:
        print("boxstep: there is no agent called %s" % handle, file=sys.stderr)
        return 1
    try:
        print(json.dumps(launch(adapters(), handle, again, bound)))
    except threads.Refused as e:
        return refused(e)
    return 0


LINE_VERBS = ("go", "no", "answer", "discuss", "drop")


def cmd_line(argv):
    """The operator's, from a terminal or through a surface's key: it types nothing itself, and
    whoever shows the thread types the line into the session it names."""
    text = None
    if "--" in argv:
        text = " ".join(argv[argv.index("--") + 1:])
        argv = argv[:argv.index("--")]
    ref = re.fullmatch(r"(%s)@(%s)" % (ingest.NUMBER.pattern, ingest.NUMBER.pattern), argv[1]) if len(argv) == 4 else None
    if not ref or argv[3] != "--json" or not threads.HANDLE.fullmatch(argv[0]) or argv[2] not in LINE_VERBS \
            or (text is not None and argv[2] in ("go", "no")):
        print("boxstep: line takes <handle> <number>@<version>, then go, no, answer, discuss or drop, then --json; "
              "after --, the words of an answer, a discuss or a drop", file=sys.stderr)
        return 2
    handle, number, version, verb = argv[0], ref.group(1), int(ref.group(2)), argv[2]
    sid, _ = first(adapters(), "caller_session", os.environ)
    if sid:
        return refused("an answer is the operator's, made from a terminal, not from a session")
    idx = index.read()
    if handle not in idx["instances"]:
        print("boxstep: there is no agent called %s" % handle, file=sys.stderr)
        return 1
    holder = index.writer(idx, handle)
    try:
        line = answer_line(handle, number, version, verb, text)
    except threads.Refused as e:
        return refused(e)
    if not holder:
        return refused("no session holds %s, so there is nowhere to type it" % handle)
    print(json.dumps({"version": LINE_VERSION, "line": line, "session": holder}))
    return 0


def cmd_ready():
    """What is ready for the operator, as the store knows it, and what is pinned: the part of
    `overview` that is ready, in the shape this command has always had."""
    doc = overview()
    print(json.dumps({
        "version": READY_VERSION, "pins": doc["pins"],
        "threads": [{"agent": t["agent"], "number": t["number"], "state": t["state"], "title": t["title"],
                     "pinned_at": t["pinned_at"], "since": t["proposed"], "session": t["session"]}
                    for t in doc["threads"] if t["ready"]],
        "agents": [{"handle": a["handle"], "session": a["session"], "pinned_at": a["pinned_at"], "asked": a["asked"]}
                   for a in doc["agents"] if a["session"] or a["pinned_at"] is not None]}))
    return 0


def cmd_pin(verb, handle, number=None):
    """The operator's, from a terminal: nothing pins itself."""
    if not threads.HANDLE.fullmatch(handle) or (number is not None and not ingest.NUMBER.fullmatch(number)):
        print("boxstep: %s takes an agent's handle, and a thread's number after it for a thread" % verb, file=sys.stderr)
        return 2
    sid, _ = first(adapters(), "caller_session", os.environ)
    if sid:
        return refused("a pin is the operator's, made from a terminal, not from a session")
    name = handle if number is None else "%s #%s" % (handle, number)
    with index.changing() as idx:
        if handle not in idx["instances"]:
            print("boxstep: there is no agent called %s" % handle, file=sys.stderr)
            return 1
        key = handle if number is None else "%s#%s" % (handle, number)
        thread = None if number is None else state_of(handle)["threads"].get(number)
        if number is not None and not thread:
            return refused("%s has no #%s" % (handle, number))
        if verb == "pin" and thread and not threads.is_open(thread):
            return refused("%s is closed (%s): there is nothing left for a pin to tell" % (name, thread["state"]))
        if verb == "seen" and (threads.is_open(thread) or not index.pin_at(idx, key)):
            return refused("%s has no outcome that is pinned and not yet seen" % name)
        if not index.pinned(idx, key, verb == "pin"):
            return refused("%s is %s pinned" % (name, "already" if verb == "pin" else "not"))
    print("%s %s" % (name, {"pin": "pinned", "unpin": "unpinned", "seen": "seen"}[verb]))
    return 0


def main(argv):
    if argv[:1] == ["review"]:
        import review
        mods = adapters()
        try:
            return review.command(argv[1:], mods, first(mods, "caller_session", os.environ)[0])
        except (threads.Refused, OSError, ValueError, review.sqlite3.Error) as error:
            print("review: %s" % error, file=sys.stderr)
            return 3
    if len(argv) == 2 and argv[0] == "request":
        if first(adapters(), "caller_session", os.environ)[0]:
            return refused("only the operator can compose a request")
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            return refused("an interactive terminal is required")
        import request
        try:
            return request.run(argv[1])
        except (EOFError, KeyboardInterrupt):
            return 0
    if argv[:1] == ["consult"]:
        import consult
        args = consult.parse(argv[1:])
        text = stdin_text() if args.kind in ("send", "reply", "complete", "cancel") else ""
        sid, _ = first(adapters(), "caller_session", os.environ)
        try:
            result = consult.command(args, sid, text)
        except (threads.Refused, index.Contended, index.Unplaced) as error:
            return refused(error)
        print(json.dumps(dict(result, version=1)))
        return 0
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
    if argv[:1] == ["role"] and len(argv) == 3:
        return cmd_role(argv[1], argv[2])
    if argv[:1] == ["ui"]:
        rest = [a for a in argv[1:] if a not in ("--paint-once", "--filter", "--here")]
        if rest == [] or (len(rest) == 2 and rest[0] == "--kind"):
            if "--here" in argv and rest and rest[1] != "agents":
                print("boxstep: --here opens an agent's view, so it goes with --kind agents", file=sys.stderr)
                return 2
            return cmd_ui(rest[1] if rest else "agents", "--paint-once" in argv, "--filter" in argv, "--here" in argv)
    if argv[:1] == ["item-hash"] and (len(argv) == 3 or (len(argv) == 5 and argv[3] == "--version")):
        return cmd_item_hash(argv[1], argv[2], argv[4] if len(argv) == 5 else "1")
    number = len(argv) > 1 and bool(ingest.NUMBER.fullmatch(argv[1]))
    if argv in (["list", "--json"], ["propose"]) or (number and len(argv) == 2 and argv[0] in ("show", "context", "outcome", "drop")) \
            or (len(argv) == 3 and argv[:2] == ["propose", "--thread"] and ingest.NUMBER.fullmatch(argv[2])) \
            or (number and argv[0] == "blocked" and (argv[2:] == ["--clear"] or (len(argv) == 4 and argv[2] == "--by"))):
        return cmd_thread(["propose", argv[2]] if argv[:2] == ["propose", "--thread"] else argv)
    if argv == ["threads", "--json"]:
        return cmd_threads()
    if argv == ["waiting"]:
        return cmd_waiting()
    if argv == ["ready", "--json"]:
        return cmd_ready()
    if argv in (["overview", "--json"], ["overview", "--observed", "--json"]):
        return cmd_overview("--observed" in argv)
    if argv == ["inherited", "--json"]:
        return cmd_inherited()
    if len(argv) == 3 and argv[0] in ("exchange", "exchange-targets") and argv[2] == "--json":
        result = exchanges(argv[1]) if argv[0] == "exchange" else exchanges(requester=argv[1])
        if not result:
            return refused("unavailable consultation")
        print(json.dumps(result))
        return 0
    if argv[:1] == ["card"] and len(argv) == 4 and argv[3] == "--json":
        return cmd_card(argv[1], argv[2])
    if argv[:1] == ["binding"] and argv[-1:] == ["--json"]:
        mods = adapters()
        try:
            if len(argv) == 3:
                result = binding.inspect(mods, index.read(), argv[1])
            elif len(argv) == 5 and argv[2] == "--confirm":
                if first(mods, "caller_session", os.environ)[0]:
                    return refused("only the operator can confirm a binding")
                with index.changing() as idx:
                    result = binding.inspect(mods, idx, argv[1], argv[3])
            else:
                return 2
            print(json.dumps(result))
            return 0
        except threads.Refused as e:
            return refused(e)
    if argv[:1] == ["resolve"] and argv[-1:] == ["--json"]:
        if len(argv) not in (5, 7) or argv[2] != "--profile" or (len(argv) == 7 and argv[4] != "--harness"):
            return 2
        try:
            result = portable.resolve(argv[1], argv[3], argv[5] if len(argv) == 7 else None, adapters)
        except threads.Refused as e:
            return refused(e)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    if argv in (["roles", "--json"], ["roles", "--bound", "--json"]):
        try:
            rows = catalog.discover(adapters())
            result = {"version": 1, "roles": catalog.selectors(rows)}
            if "--bound" in argv:
                result["fingerprints"] = [binding.fingerprint(binding.describe(row)) for row in rows]
                roster.extend(result, rows)
            if os.path.lexists(identity.config()):
                result["identities"] = identity.query("list")
        except threads.Refused as e:
            return refused(e)
        print(json.dumps(result))
        return 0
    if argv[:1] == ["roster"]:
        try:
            mods = adapters()
            sid, _ = first(mods, "caller_session", os.environ)
            print(json.dumps(roster.command(argv[1:], sid, mods), indent=2, sort_keys=True))
            return 0
        except threads.Refused as e:
            return refused(e)
    if argv[:1] == ["identity"]:
        try:
            sid, _ = first(adapters(), "caller_session", os.environ)
            print(json.dumps(identity.command(argv[1:], sid), indent=2))
            return 0
        except threads.Refused as e:
            return refused(e)
    if argv[:1] == ["launch"] and argv[-1:] == ["--json"]:
        args = argv[1:-1]
        bound = args[-1:] == ["--bound"]
        if bound:
            args.pop()
        expected = None
        if bound and args[-2:-1] == ["--expect"]:
            expected = args[-1]
            args = args[:-2]
        if args[:1] == ["--role"] and len(args) in (4, 6) and args[2] == "--in":
            if len(args) == 4 or args[4] == "--identity":
                return cmd_launch_new(args[1], args[3], args[5] if len(args) == 6 else None, bound, expected)
        if expected is None and args and not args[0].startswith("-") and args[1:] in ([], ["--again"]):
            return cmd_launch(args[0], again=len(args) == 2, bound=bound)
    if argv[:1] == ["line"]:
        return cmd_line(argv[1:])
    if (argv[:1] in (["pin"], ["unpin"]) and len(argv) in (2, 3)) or (argv[:1] == ["seen"] and len(argv) == 3):
        return cmd_pin(*argv)
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
