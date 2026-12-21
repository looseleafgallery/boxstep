"""Threads: what an instance has asked the operator, and what became of each.

A thread is one numbered item. It has versions (the item as proposed, then as revised), a state
(proposed, decided, done, dropped), and what was added along the way. Each instance has one
append-only log of events under the state folder; a thread's state is the replay of that log.
Nothing here is changed by a session starting or ending. See docs/agent-model.md and invariants.md.

Every event carries `at`, `by` (who acted: `agent`, `operator`, `import` or `adopt`) and `session`
(the acting session's id, when there was one). The log is permanent, so these names are too.

Standard library only; names no harness and no surface. Callers hold the index lock to append.
"""
import hashlib
import json
import os
import re
from datetime import datetime, timezone

import index

OPEN = ("proposed", "decided")
CLOSED_SHOWN_S = 24 * 3600
STAMP = "closed_seen_at"
HANDLE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,31}")
WRITER = "boxstep"  # the `writer` of a cards.json derived from a store; such a file is never imported


class Refused(Exception):
    """A change the rules don't allow. Nothing is written."""


def text_hash(card):
    """The hash of an item's headline, in the form a recorded answer is compared with."""
    text = str(card.get("question") or card.get("action") or "")
    text = re.sub(r"\s+", " ", text.strip().strip('"“”').strip()).casefold()
    return hashlib.sha256(text.encode()).hexdigest()


def _seconds(iso):
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


# ── the log ──────────────────────────────────────────────────────────────────

def folder(handle, state_dir=None):
    if not HANDLE.fullmatch(handle or ""):
        raise ValueError("not a handle: %r" % (handle,))
    return os.path.join(state_dir or index.STATE_DIR, "threads", handle)


def exists(handle, state_dir=None):
    return os.path.exists(os.path.join(folder(handle, state_dir), "events.jsonl"))


def load(handle, state_dir=None):
    """The instance's events, oldest first. A last line cut short by a crash mid-append is left
    out; any other line that isn't an event is an error, not skipped."""
    try:
        with open(os.path.join(folder(handle, state_dir), "events.jsonl")) as f:
            lines = f.read().split("\n")
    except FileNotFoundError:
        return []
    events = [json.loads(line) for line in lines[:-1] if line.strip()]
    if lines[-1].strip():  # no newline after it: the append never finished
        try:
            events.append(json.loads(lines[-1]))
        except ValueError:
            pass
    return events


def _repair(path, state_dir):
    """Cuts off a last line that a crash left unfinished, and says so once in the store's log."""
    try:
        with open(path, "rb+") as f:
            data = f.read()
            if not data or data.endswith(b"\n"):
                return
            last = data.rsplit(b"\n", 1)[-1]
            try:
                json.loads(last)
                f.write(b"\n")  # whole, only its newline is missing
                return
            except ValueError:
                f.truncate(len(data) - len(last))
    except FileNotFoundError:
        return
    try:
        with open(os.path.join(state_dir or index.STATE_DIR, "hook-errors.log"), "a") as log:
            log.write("%s %s ended in an unfinished event (%d bytes), removed\n" % (index.now_iso(), path, len(last)))
    except OSError:
        pass


def append(handle, events, state_dir=None):
    """Adds events to the instance's log. The caller holds the index lock."""
    if not events:
        return
    path = folder(handle, state_dir)
    os.makedirs(path, exist_ok=True)
    _repair(os.path.join(path, "events.jsonl"), state_dir)
    with open(os.path.join(path, "events.jsonl"), "a") as f:
        for event in events:
            f.write(json.dumps(event) + "\n")  # key order is kept: a card reads back as it was sent
        f.flush()
        os.fsync(f.fileno())


# ── replay ───────────────────────────────────────────────────────────────────

def empty():
    return {"high_water": 0, "threads": {}, "hashes": {}, "imported_from": []}


def replay(events):
    """The state the events add up to: every thread, the highest number used, and every hash kept.
    INVARIANT: I3. A number is in `hashes` and under `high_water` for good once used."""
    state = empty()
    for ev in events:
        kind, n, at = ev.get("event"), ev.get("thread"), ev.get("at")
        thread = state["threads"].get(n)
        if kind == "ListImported":
            state["high_water"] = max(state["high_water"], ev.get("high_water") or 0)
            state["imported_from"].append(ev.get("from"))
            for number, value in (ev.get("hashes") or {}).items():
                state["hashes"].setdefault(number, {}).setdefault("1", value)
        elif kind in ("ThreadProposed", "ThreadImported"):
            if thread:
                raise ValueError("thread #%s begins twice in one log: a number is never reused" % n)
            state["threads"][n] = thread = {
                "number": n, "state": "proposed", "versions": [], "blocked_by": None, "ruling": None,
                "outcome": None, "context": [], "closed_at": None, "dropped_by": None, "drop_reason": None,
                "asked_at": None}
            _version(state, thread, ev)
            state["high_water"] = max(state["high_water"], int(n))
            if ev.get("closed_at"):  # it closed before the import; nothing says who decided what
                thread.update(state="dropped", closed_at=ev["closed_at"], dropped_by="import")
        elif not thread:
            continue
        elif kind == "ThreadRevised":
            _version(state, thread, ev)
        elif kind == "ContextAdded":
            thread["context"].append({"at": at, "text": ev.get("text")})
            thread["asked_at"] = None  # what was asked for has arrived
        elif kind == "ContextRequested":
            thread["asked_at"] = at
        elif kind == "ThreadBlocked":
            thread["blocked_by"] = ev.get("on")
        elif kind == "ThreadUnblocked":
            thread["blocked_by"] = None
        elif kind == "ThreadRuled":
            if thread["state"] == "proposed":  # I5: a second ruling in a log changes nothing
                thread.update(state="decided", ruling={k: ev.get(k) for k in ("at", "version", "choice", "note", "said", "session")})
        elif kind == "OutcomeRecorded":
            thread.update(state="done", outcome=ev.get("text"), closed_at=at)
        elif kind == "ThreadDropped":
            thread.update(state="dropped", dropped_by=ev.get("by"), drop_reason=ev.get("reason"), closed_at=at)
    return state


def _version(state, thread, ev):
    number = len(thread["versions"]) + 1
    # Keys stay in the order they were given, so a list reads back exactly as it was sent.
    card = dict(ev["card"]) if ev["card"].get("id") == thread["number"] else dict({"id": thread["number"]}, **ev["card"])
    thread["versions"].append({"n": number, "created_at": ev.get("at"), "card": card, "hash": text_hash(card)})
    # A hash the list itself kept for a number stands: it was taken when the number was first used.
    state["hashes"].setdefault(thread["number"], {}).setdefault(str(number), text_hash(card))


def state_of(handle, state_dir=None):
    return replay(load(handle, state_dir))


# ── reading a state ──────────────────────────────────────────────────────────

def current(thread):
    return thread["versions"][-1]


def is_open(thread):
    return thread["state"] in OPEN


def is_blocked(thread):
    return bool(thread["blocked_by"]) or "waits_on" in current(thread)["card"]


def _by_number(threads):
    return sorted(threads, key=lambda t: int(t["number"]))


def card_of(thread):
    """The thread's current version as a card, as a list shows it."""
    card = dict(current(thread)["card"])
    if thread["blocked_by"] and "waits_on" not in card:
        card["waits_on"] = thread["blocked_by"]
    return card


def open_cards(state):
    return [card_of(t) for t in _by_number(state["threads"].values()) if is_open(t)]


def shown_cards(state, now):
    """The open cards, then those closed in the last 24 hours, stamped with when they closed."""
    out = open_cards(state)
    for t in _by_number(state["threads"].values()):
        closed = _seconds(t["closed_at"]) if not is_open(t) else None
        if closed is not None and closed >= now - CLOSED_SHOWN_S:
            out.append(dict(card_of(t), **{STAMP: t["closed_at"]}))
    return out


def waiting(state):
    """Threads the operator has yet to rule on and nothing else holds up: (count, oldest created_at)."""
    mine = [t for t in state["threads"].values() if t["state"] == "proposed" and not is_blocked(t)]
    times = sorted(c for c in (current(t)["card"].get("created_at") for t in mine) if isinstance(c, str))
    return len(mine), (times[0] if times else None)


def has_open(state):
    return any(is_open(t) for t in state["threads"].values())


def next_number(state):
    return state["high_water"] + 1


def item_hash(state, number, version="1"):
    return (state["hashes"].get(number) or {}).get(version)


def flat_hashes(state):
    """Each number's first hash: what a list has always kept as `item_hashes`."""
    return {n: v["1"] for n, v in state["hashes"].items() if "1" in v}


# ── events a session produces ────────────────────────────────────────────────

def _open_thread(state, number):
    thread = state["threads"].get(str(number))
    if not thread:
        raise Refused("there is no #%s; the next free number is #%d" % (number, next_number(state)))
    if not is_open(thread):
        raise Refused("#%s is closed (%s)" % (number, thread["state"]))
    return thread


def _card(card):
    if not isinstance(card, dict) or not str(card.get("question") or card.get("action") or "").strip():
        raise Refused("an item needs a `question` or an `action`")
    return {k: v for k, v in card.items() if k not in ("id", STAMP)}


def propose(state, card, now, session=None):
    """A new thread, under the next free number."""
    card = dict(_card(card))
    card.setdefault("created_at", now)
    card.setdefault("status", "open")
    return {"event": "ThreadProposed", "thread": str(next_number(state)), "at": now, "by": "agent",
            "session": session, "card": card}


def revise(state, number, card, now, session=None):
    """A new version of a thread the operator has not ruled on. A ruled thread is not revised: a
    change after a ruling is a new thread (I5)."""
    thread = _open_thread(state, number)
    if thread["state"] != "proposed":
        raise Refused("#%s is already decided: propose the change as a new item, #%d" % (number, next_number(state)))
    card = dict(_card(card))
    before = current(thread)["card"]
    for key in ("created_at", "status"):
        card.setdefault(key, before.get(key))
    if dict(card, id=thread["number"]) == before:
        raise Refused("#%s is already that" % number)
    return {"event": "ThreadRevised", "thread": thread["number"], "at": now, "by": "agent", "session": session,
            "card": card}


def add_context(state, number, text, now, session=None):
    thread = _open_thread(state, number)
    if not (text or "").strip():
        raise Refused("context needs text")
    return {"event": "ContextAdded", "thread": thread["number"], "at": now, "by": "agent", "session": session,
            "text": text.strip()}


def request_context(state, number, now):
    """The operator asked the thread's session for more context to decide it with."""
    thread = _open_thread(state, number)
    return {"event": "ContextRequested", "thread": thread["number"], "at": now, "by": "operator", "session": None}


def record_outcome(state, number, text, now, session=None):
    thread = _open_thread(state, number)
    if not (text or "").strip():
        raise Refused("an outcome needs text: what was done")
    return {"event": "OutcomeRecorded", "thread": thread["number"], "at": now, "by": "agent", "session": session,
            "text": text.strip()}


def drop(state, number, now, by="agent", reason=None, session=None, said=None):
    """A thread withdrawn or dropped. `said` is the operator's line as typed, as a ruling keeps
    its own; a drop that was not typed has none."""
    thread = _open_thread(state, number)
    return {"event": "ThreadDropped", "thread": thread["number"], "at": now, "by": by,
            "reason": (reason or "").strip() or None, "session": session, "said": said}


def choice_of(thread, verb, text):
    """(choice, note) for an answer to a thread: what was chosen, and anything said with it.

    `go` and `no` are their own choice. A go item has only those two answers, so text is refused.
    On a decision, text that is one of its option keys, alone or followed by `,` `.` `:` `;` or
    ` - `, chooses that option and the rest is the note. Any other text is a free answer and is
    the choice whole: "a mix of both" does not choose option a."""
    if verb in ("go", "no"):
        return verb, None
    number, card = thread["number"], current(thread)["card"]
    if card.get("kind") == "go":
        raise Refused("#%s is a go item: answer go %s or no %s" % (number, number, number))
    text = (text or "").strip()
    if not text:
        raise Refused("#%s: there is no answer after the colon" % number)
    keys = {str(o.get("key")).casefold(): str(o.get("key")) for o in card.get("options") or []
            if isinstance(o, dict) and o.get("key") is not None}
    first = re.match(r"([^\s,.:;]+)(.*)", text, re.S)
    if first and first.group(1).casefold() in keys and re.match(r"\s*$|[,.:;]|\s+-\s", first.group(2)):
        return keys[first.group(1).casefold()], first.group(2).lstrip(" ,.:;-").strip() or None
    return text, None


def rule(state, number, choice, said, now, session=None, note=None):
    """The operator's ruling on a thread, bound to the version current now. None when the thread
    is not waiting for one: it is closed, or already ruled.
    INVARIANT: I5. A ruling names one version, and a thread takes one ruling."""
    thread = state["threads"].get(str(number))
    if not thread or thread["state"] != "proposed":
        return None
    return {"event": "ThreadRuled", "thread": thread["number"], "at": now, "by": "operator", "session": session,
            "version": current(thread)["n"], "choice": choice, "note": note, "said": said}


def block(state, number, ref, now, session=None):
    thread = _open_thread(state, number)
    if not (ref or "").strip():
        raise Refused("blocked needs what it waits on")
    return {"event": "ThreadBlocked", "thread": thread["number"], "at": now, "by": "agent", "session": session,
            "on": ref.strip()}


def unblock(state, number, now, session=None):
    thread = _open_thread(state, number)
    if not thread["blocked_by"]:
        raise Refused("#%s is not blocked" % number)
    return {"event": "ThreadUnblocked", "thread": thread["number"], "at": now, "by": "agent", "session": session}


# ── a whole list at once, as agents have always sent it ──────────────────────

def from_list(state, cards, now, session=None):
    """The events that make the open threads equal `cards`, the instance's whole open list.

    A new number is proposed; it must be above every number used. An open number that is missing
    is done, "closed by list": a list can't say whether the operator answered it or the agent
    withdrew it, so it claims neither. An open number may not come back with different content."""
    events, seen = [], set()
    top = state["high_water"]
    for card in cards:
        number = card["id"]
        seen.add(number)
        thread = state["threads"].get(number)
        if thread and is_open(thread):
            # with or without the `waits_on` that `blocked` adds to what a list shows
            if card not in (card_of(thread), current(thread)["card"]):
                raise Refused("#%s changed while open: close it and give the new content #%d" % (number, top + 1))
        elif int(number) <= top:
            raise Refused("#%s was already used: new items take #%d or above" % (number, top + 1))
        else:
            events.append({"event": "ThreadProposed", "thread": number, "at": now, "by": "agent", "session": session,
                           "card": {k: v for k, v in card.items() if k != STAMP}})
    for thread in _by_number(state["threads"].values()):
        if not is_open(thread) or thread["number"] in seen:
            continue
        events.append({"event": "OutcomeRecorded", "thread": thread["number"], "at": now, "by": "agent",
                       "session": session, "text": "closed by list"})
    return events


# ── import of a list written before threads ──────────────────────────────────

def from_legacy(name, doc, now):
    """The events that carry a list's cards.json into a store: its numbering, every hash it kept,
    its open items as version 1 under their numbers, and those it closed in the last 24 hours."""
    cards = [c for c in doc.get("cards") or [] if isinstance(c, dict) and re.fullmatch(r"[1-9][0-9]{0,8}", str(c.get("id")))]
    hashes = doc.get("item_hashes") if isinstance(doc.get("item_hashes"), dict) else {}
    high = max([doc.get("high_water") if isinstance(doc.get("high_water"), int) else 0] + [int(c["id"]) for c in cards]
               + [int(n) for n in hashes if str(n).isdigit()])
    events = [{"event": "ListImported", "at": now, "by": "import", "session": None, "from": name, "high_water": high,
               "hashes": {n: h for n, h in hashes.items() if isinstance(h, str)}}]
    for card in sorted(cards, key=lambda c: int(c["id"])):
        closed = card.get(STAMP) if (card.get("status") or "open") != "open" or STAMP in card else None
        if (card.get("status") or "open") != "open" and not closed:
            continue
        event = {"event": "ThreadImported", "thread": card["id"], "at": now, "by": "import", "session": None, "from": name,
                 "card": {k: v for k, v in card.items() if k != STAMP}}
        if closed:
            event.update(closed_at=closed, reason="closed before import")
        events.append(event)
    return events
