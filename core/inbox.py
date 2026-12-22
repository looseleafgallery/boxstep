#!/usr/bin/env python3
"""herdr-inbox pane: lists open decision-inbox cards, and cards closed in the last 24h, from the local cache.

space opens a card's detail screen, which shows every field the card carries.
y copies a go card's reference. a drafts an answer to a decision card.

The cache at ~/.cache/herdr-inbox/cards.json is written by ingest.py, as is
one cards.json per named source in a folder under it, such as personal/. The
pane merges every source it finds and labels cards by source when there is
more than one. It writes only answer drafts, to answers/<id>.json in the card's
own source folder. Whoever applies that source's answers moves each to
answers/applied/ or answers/failed/. See CARD.md.
Nothing here talks to the network or writes to the inbox.
Card text is data: it is sanitized before display and never executed.
"""
import curses
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from datetime import datetime, timezone

CACHE_DIR = os.path.join(
    os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "herdr-inbox"
)
CARDS = "cards.json"
LAST_ERROR = "last_error.json"
ANSWERS = "answers"
# The card ids ingest accepts. An id is also a file name under answers/.
_ID = re.compile(r"[A-Za-z0-9_\-.~:@+]{1,200}")
# Source folder names ingest accepts. answers/ is the default source's own.
_SOURCE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,31}")
# The pane tags each card with its source under this key. Ingest never writes it.
SRC = "_inbox_source"
DEFAULT = "default"
STALE_AFTER_S = 600

# C0 and C1 control characters, so card text cannot drive the terminal.
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def clean(value):
    if value is None:
        return ""
    return _CONTROL.sub(" ", str(value)).strip()


def parse_time(iso):
    """ISO time to epoch seconds, or None, matching the page's Date.parse."""
    if not iso or not isinstance(iso, str):
        return None
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.timestamp()


def age(iso, now):
    """The page's age(): just now, Nh old, Nd old."""
    t = parse_time(iso)
    if t is None:
        return ""
    h = (now - t) / 3600
    if h < 1:
        return "just now"
    if h < 48:
        return "%dh old" % round(h)
    return "%dd old" % round(h / 24)


def ago(seconds):
    if seconds < 90:
        return "%ds ago" % seconds
    if seconds < 90 * 60:
        return "%dm ago" % round(seconds / 60)
    if seconds < 48 * 3600:
        return "%dh ago" % round(seconds / 3600)
    return "%dd ago" % round(seconds / 86400)


def countdown(card, now):
    """'defaults in 3h' for an open card with default_at, 'default passed 2h ago' once due. '' otherwise."""
    t = parse_time(card.get("default_at"))
    if t is None or not is_open(card):
        return ""
    left = int(t - now)
    if left <= 0:
        return "default passed %s" % ago(-left)
    if left < 90 * 60:
        return "defaults in %dm" % max(round(left / 60), 1)
    if left < 48 * 3600:
        return "defaults in %dh" % round(left / 3600)
    return "defaults in %dd" % round(left / 86400)


def rank_key(card, now):
    """The page's rank(): pinned, blocks_count desc, nearest default_at, oldest created_at."""
    default = parse_time(card.get("default_at"))
    hours = None if default is None else (default - now) / 3600
    return (
        0 if card.get("pinned") else 1,
        -(card.get("blocks_count") or 0),
        0 if hours is not None else 1,
        hours if hours is not None else 0,
        parse_time(card.get("created_at")) or 0,
    )


# Ingest stamps a card with this when it sees it close. Card time fields are not used.
STAMP = "closed_seen_at"


def is_open(card):
    return (card.get("status") or "open") == "open" and STAMP not in card


def closed_at(card):
    """When ingest saw the card close."""
    return parse_time(card.get(STAMP))


def state_tag(card, now):
    """'picked up 12m ago', or 'closed 12m ago' when the card has no closed status. '' for an open card."""
    if is_open(card):
        return ""
    status = card.get("status")
    word = clean(status).replace("_", " ") if status and status != "open" else "closed"
    t = closed_at(card)
    when = ago(max(int(now - t), 0)) if t is not None else "at an unknown time"
    return "%s %s" % (word, when)


def split_cards(cards, now):
    """Open decisions in rank order and open go cards oldest first, as the page lists them.

    Then closed cards, most recently closed first, unranked.
    """
    live = [c for c in cards if is_open(c)]
    decisions = sorted((c for c in live if c.get("kind") != "go"), key=lambda c: rank_key(c, now))
    gos = sorted((c for c in live if c.get("kind") == "go"), key=lambda c: parse_time(c.get("created_at")) or 0)
    closed = sorted((c for c in cards if not is_open(c)), key=lambda c: -(closed_at(c) or 0))
    return decisions, gos, closed


def load_cache(cache_dir=CACHE_DIR):
    """Return (cards, written_at, error). A cache problem is an error, never an empty inbox."""
    path = os.path.join(cache_dir, CARDS)
    cards, written_at, error = None, None, None
    try:
        with open(path) as f:
            doc = json.load(f)
        written_at = parse_time(doc.get("written_at"))
        cards = doc.get("cards")
        if written_at is None or not isinstance(cards, list):
            cards, error = None, "cache is malformed: %s" % path
    except FileNotFoundError:
        error = "no cache yet: the coordinator has not written %s" % path
    except (OSError, ValueError, AttributeError) as e:
        error = "cache unreadable: %s" % e

    try:
        with open(os.path.join(cache_dir, LAST_ERROR)) as f:
            last = json.load(f)
        at = parse_time(last.get("at"))
        if at is not None and (written_at is None or at >= written_at):
            error = "last refresh failed %s: %s" % (ago(int(time.time() - at)), clean(last.get("message")))
    except (OSError, ValueError, AttributeError):
        pass
    return cards, written_at, error


def _has_cache(folder):
    return any(os.path.isfile(os.path.join(folder, name)) for name in (CARDS, LAST_ERROR))


def sources(root=None):
    """[(name, folder)]: the default source at the root, "" by name, then each named folder, by name."""
    root = root or CACHE_DIR
    found = [("", root)] if _has_cache(root) else []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    for name in names:
        folder = os.path.join(root, name)
        if _SOURCE.fullmatch(name) and name != ANSWERS and os.path.isdir(folder) and _has_cache(folder):
            found.append((name, folder))
    return found


def load_all(root=None):
    """Return (cards, [(source, written_at)], error) across every source.

    Each card is tagged with its source under SRC. A source that fails to load
    adds to the error and no cards. Cards is None only when no source loaded.
    """
    found = sources(root)
    if not found:
        return None, [], "no cache yet: nothing has written %s" % os.path.join(root or CACHE_DIR, CARDS)
    cards, stamps, errors = None, [], []
    for name, folder in found:
        got, written_at, error = load_cache(folder)
        if error:
            errors.append("%s: %s" % (name, error) if name else error)
        if got is None:
            continue
        stamps.append((name, written_at))
        cards = cards or []
        for c in got:
            if isinstance(c, dict):
                c[SRC] = name
                cards.append(c)
    return cards, stamps, "; ".join(errors) or None


def source_of(card):
    name = card.get(SRC) or ""
    return name if _SOURCE.fullmatch(name) and name != ANSWERS else ""


def card_dir(card, root=None):
    """The folder holding the card's source, where its answers/ lives."""
    root = root or CACHE_DIR
    name = source_of(card)
    return os.path.join(root, name) if name else root


def card_key(card):
    return source_of(card), card.get("id")


def card_agent(card):
    """The session to focus: a go card's session, else the card's agent."""
    return clean(card.get("session") or card.get("agent"))


def index_panes(doc):
    """{name: pane} from what `boxstep agents --json` prints: an instance's handle to the pane of
    the live session that holds it, and a pane the index doesn't know to its title. A handle
    wins over a title, and a contended session's pane is nobody's."""
    names = {}
    for row in doc.get("agents") or []:
        if row.get("pane") and row.get("state") == "unindexed" and row.get("title"):
            names.setdefault(row["title"], row["pane"])
    for row in doc.get("agents") or []:
        if row.get("pane") and row.get("state") == "live" and row.get("handle"):
            names[row["handle"]] = row["pane"]
    return names


def session_panes(herdr):
    """Map an agent's name to its pane id. boxstep's index is asked first: it knows where a
    session is shown even when the surface reports no session for the pane. When it can't be
    asked, the names come from the transcripts of the sessions the surface reports."""
    try:
        out = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.realpath(__file__)), "boxstep.py"),
                              "agents", "--json"], capture_output=True, text=True, timeout=10)
        doc = json.loads(out.stdout) if out.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        doc = None
    if isinstance(doc, dict) and doc.get("surface") == "herdr":  # another surface's panes are no use to herdr
        return index_panes(doc)
    return transcript_panes(herdr)


def transcript_panes(herdr):
    """Map Claude session name to herdr pane id; `agent focus` takes pane ids, not terminal ids.

    herdr knows each pane's Claude session id, not its /rename name. The name
    is the last custom-title record in that session's transcript.
    """
    out = subprocess.run([herdr, "pane", "list"], capture_output=True, text=True, timeout=5)
    panes = json.loads(out.stdout)["result"]["panes"]
    names = {}
    for pane in panes:
        session = (pane.get("agent_session") or {}).get("value")
        if not session or not re.fullmatch(r"[0-9a-fA-F-]{36}", session):
            continue
        title = None
        for transcript in glob.glob(os.path.expanduser("~/.claude/projects/*/%s.jsonl" % session)):
            with open(transcript, errors="replace") as f:
                for line in f:
                    if '"custom-title"' in line:
                        try:
                            title = json.loads(line).get("customTitle") or title
                        except ValueError:
                            pass
        if title:
            names[title] = pane["pane_id"]
    return names


AGENT_PREFIX = "agent-"


def live_agents(herdr):
    """{name: herdr pane record} for every pane running a named Claude session. {} when herdr can't be read.

    The record carries pane_id, focused, agent_status and agent_session.
    """
    try:
        out = subprocess.run([herdr, "pane", "list"], capture_output=True, text=True, timeout=5)
        panes = {p.get("pane_id"): p for p in json.loads(out.stdout)["result"]["panes"]}
        names = session_panes(herdr)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return {}
    return {name: panes[pid] for name, pid in names.items() if pid in panes}


def focused_agent(agents):
    """The name of the agent in the focused pane, or None. The popup reads it once, when it opens."""
    return next((name for name, p in agents.items() if p.get("focused")), None)


def agent_of_source(card):
    """The agent whose own list holds the card, or None for an inbox source."""
    src = source_of(card)
    return src[len(AGENT_PREFIX):] if src.startswith(AGENT_PREFIX) else None


def for_agent(cards, agent):
    """One agent's own list: the cards in its agent-<name> source, and nothing else.

    Cards in other sources that name the agent are not its list: an inbox
    source can hold cards a past session left behind.
    """
    if not agent:
        return list(cards or [])
    return [c for c in cards or [] if agent_of_source(c) == agent]


def list_warning(agent, agents, list_session):
    """What the operator must know before trusting an agent's list, or ''.

    No age warning: an untouched list is current until the agent changes it.
    """
    pane = agents.get(agent)
    if pane is None:
        return "no live session: nothing will act on these"
    live = (pane.get("agent_session") or {}).get("value")
    if list_session and live and list_session != live:
        return "written by an earlier session: its numbers are not this session's"
    if pane.get("agent_status") == "working":
        return "agent is working: may change"
    return ""


def focus(herdr, agent):
    """Focus the agent's pane. Returns an error message, or None on success."""
    if not agent:
        return "card names no agent"
    try:
        pane = session_panes(herdr).get(agent)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        return "could not list herdr panes: %s" % e
    if not pane:
        return "%s isn't running in herdr" % agent
    res = subprocess.run([herdr, "agent", "focus", pane], capture_output=True, text=True, timeout=5)
    if res.returncode != 0:
        return "focus failed: %s" % clean(res.stderr or res.stdout)
    return None


def _tail(card, now, cache_dir):
    parts = [p for p in (countdown(card, now), answer_state(card, cache_dir)) if p]
    return "".join(" · " + p for p in parts)


def who(card, labels, live=None):
    """The card's agent, led by its source when the pane shows more than one.

    With live, the names of running sessions, an agent list whose session is
    gone says so: nothing will act on it.
    """
    agent = card_agent(card) or "?"
    text = "%s · %s" % (source_of(card) or DEFAULT, agent) if labels else agent
    owner = agent_of_source(card)
    if live is not None and owner and owner not in live:
        text += " (no live session)"
    return text


def item_number(card):
    """'#3' for an agent list's item, whose id is its number. None for an inbox card."""
    card_id = card.get("id")
    return "#%s" % card_id if agent_of_source(card) and isinstance(card_id, str) and card_id.isdigit() else None


def answer_meta(card, now, labels, live):
    """An agent item's meta row: what to type, then its age. Rank fields mean nothing on a list."""
    text, _ = go_reference(card)
    lead = "%s · " % who(card, labels, live) if labels or live is not None else ""
    return "     %stype %s · %s" % (lead, text.strip() or "?", age(card.get("created_at"), now))


def rows(decisions, gos, now, closed=(), cache_dir=None, labels=False, live=None):
    """Display rows: (text, card or None, style).

    An agent list's items are labelled by their number, never by rank: the
    operator answers by number, so a rank label invites answering the wrong item.
    """
    out = [("DECISIONS  %d open" % len(decisions), None, "head")]
    for i, c in enumerate(decisions):
        if item_number(c):
            out.append(("%-4s %s" % (item_number(c), clean(c.get("question")) or "(no question)"), c, "q"))
            out.append((answer_meta(c, now, labels, live), c, "meta"))
            continue
        tag = "next" if i == 0 else "%02d" % (i + 1)
        pin = "pinned  " if c.get("pinned") else ""
        out.append(("%-4s %s%s" % (tag, pin, clean(c.get("question")) or "(no question)"), c, "q"))
        meta = "     %s · blocks %d · %s" % (who(c, labels, live), c.get("blocks_count") or 0, age(c.get("created_at"), now))
        out.append((meta + _tail(c, now, cache_dir), c, "meta"))
    out.append(("", None, ""))
    out.append(("GO CARDS  %d waiting, oldest first" % len(gos), None, "head"))
    for c in gos:
        if item_number(c):
            out.append(("%-4s go: %s" % (item_number(c), clean(c.get("action")) or "(no action named)"), c, "go"))
            out.append((answer_meta(c, now, labels, live), c, "meta"))
            continue
        gated = clean(c.get("gated"))
        lead = "GATED %s  " % gated if gated else ""
        out.append(("go   %s%s" % (lead, clean(c.get("action")) or "(no action named)"), c, "go"))
        coord = c.get("coordinator") if isinstance(c.get("coordinator"), dict) else {}
        read = clean(coord.get("read")) or "no read yet"
        meta = "     %s · coordinator: %s · %s" % (who(c, labels, live), read, age(c.get("created_at"), now))
        out.append((meta + _tail(c, now, cache_dir), c, "meta"))
    if closed:
        out.append(("", None, ""))
        out.append(("CLOSED  %d in the last 24h, newest first" % len(closed), None, "head"))
    for c in closed:
        text = clean(c.get("action") if c.get("kind") == "go" else c.get("question")) or "(no text)"
        number = item_number(c)
        out.append(("%s  %s%s" % (state_tag(c, now), number + " " if number else "", text), c, "closed"))
        kind = "go card" if c.get("kind") == "go" else "decision"
        out.append(("     %s · %s · %s" % (who(c, labels, live), kind, age(c.get("created_at"), now)), c, "meta"))
    return out


# Fields the detail screen shows in its heading, or that only the cache uses.
_HEADLINE = ("question", "action")
_NOT_SHOWN = {"id", "status", "kind", STAMP, SRC} | set(_HEADLINE)


def _empty(value):
    return value is None or value == "" or value == [] or value == {}


def _scalar(value):
    return clean(value if isinstance(value, str) else json.dumps(value))


def value_lines(value, width, indent=""):
    """Render a card value as wrapped plain lines. Strings keep their line breaks."""
    out = []
    if isinstance(value, dict):
        for key, v in value.items():
            if _empty(v):
                continue
            key = clean(key)
            line = "%s%s: %s" % (indent, key, _scalar(v))
            nested = isinstance(v, (dict, list)) or (isinstance(v, str) and "\n" in v)
            if nested or len(line) > width:
                out.append("%s%s:" % (indent, key))
                out += value_lines(v, width, indent + "  ")
            else:
                out.append(line)
    elif isinstance(value, list):
        for item in value:
            if _empty(item):
                continue
            sub = value_lines(item, width, indent + "  ")
            out.append(indent + "- " + sub[0][len(indent) + 2:])
            out += sub[1:]
    else:
        text = value if isinstance(value, str) else json.dumps(value)
        for para in text.splitlines() or [""]:
            out += [indent + part for part in textwrap.wrap(clean(para), max(width - len(indent), 10)) or [""]]
    return out


def detail_lines(card, width, now, cache_dir=None):
    """The detail screen for one card: (text, style) rows, every field the card carries."""
    go = card.get("kind") == "go"
    label = "GO CARD" if go else "DECISION"
    if source_of(card):
        label += "  · %s" % source_of(card)
    gated = clean(card.get("gated"))
    if gated:
        label += "  GATED %s" % gated
    label += "  · %s" % (age(card.get("created_at"), now) or "age unknown")
    if not is_open(card):
        label += "  · %s" % state_tag(card, now)
    else:
        label += _tail(card, now, cache_dir).replace(" · ", "  · ")
    out = [(label, "closed" if not is_open(card) else "go" if go else "head")]
    headline = card.get("action") if go else card.get("question")
    out += [(line, "title") for line in value_lines(headline or "(none)", width)]
    for key, value in card.items():
        if key in _NOT_SHOWN or _empty(value):
            continue
        out.append(("", ""))
        out.append((clean(key).replace("_", " "), "head"))
        out += [(line, "") for line in value_lines(value, width, "  ")]
    return out


def marker(card):
    """The card's created_at in UTC as YYYYMMDDTHHMMSSZ, or None when missing or unparseable."""
    t = parse_time(card.get("created_at"))
    if t is None:
        return None
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def go_reference(card):
    """'go <id> @ <marker>' for a go card. Returns (reference, None) or (None, why not).

    Never the id alone: an id without a marker is not a go.
    """
    owner = agent_of_source(card)
    if owner:
        card_id = card.get("id") if isinstance(card.get("id"), str) else "?"
        text = clean(card.get("answer_with")) or ("go %s" % card_id if card.get("kind") == "go" else "%s: " % card_id)
        return text, None
    if card.get("kind") != "go":
        return None, "y copies go cards only"
    card_id, mark = card.get("id"), marker(card)
    if not isinstance(card_id, str) or not _ID.fullmatch(card_id):
        return None, "this card has no usable id"
    if mark is None:
        return None, "no go reference: the card has no valid created_at"
    return "go %s @ %s" % (card_id, mark), None


def copy_text(text):
    """Copy to the clipboard. Returns an error message, or None on success."""
    for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"]):
        if shutil.which(cmd[0]) is None:
            continue
        if cmd[0] == "wl-copy" and not os.environ.get("WAYLAND_DISPLAY"):
            continue
        try:
            res = subprocess.run(cmd, input=text, text=True, capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as e:
            return "copy failed: %s" % e
        if res.returncode == 0:
            return None
        return "copy failed: %s" % clean(res.stderr or res.stdout or cmd[0])
    return "no clipboard tool: install pbcopy, wl-copy or xclip"


def answer_options(card):
    """Returns ([(key, label)], None), or ([], why the card can't be answered)."""
    owner = agent_of_source(card)
    if owner:
        return [], "answer in %s's session: y copies what to type" % owner
    if card.get("kind") == "go":
        return [], "a answers decision cards only"
    if not is_open(card):
        return [], "this card is closed"
    if not isinstance(card.get("id"), str) or not _ID.fullmatch(card["id"]):
        return [], "this card has no usable id"
    if marker(card) is None:
        return [], "can't answer: the card has no valid created_at"
    opts = card.get("options")
    out = []
    for o in opts if isinstance(opts, list) else []:
        if isinstance(o, dict) and isinstance(o.get("key"), str) and clean(o["key"]):
            out.append((o["key"], clean(o.get("label"))))
    if not out:
        return [], "can't answer: the card has no options"
    return out, None


def write_answer(card, choice, note, cache_dir=None):
    """Write answers/<id>.json atomically, replacing any earlier draft. Returns the path."""
    opts, err = answer_options(card)
    if err:
        raise ValueError(err)
    if choice not in [k for k, _ in opts]:
        raise ValueError("%r is not one of the card's options" % choice)
    folder = os.path.join(cache_dir or card_dir(card), ANSWERS)
    os.makedirs(folder, exist_ok=True)
    body = {"id": card["id"], "marker": marker(card), "choice": choice, "note": note or ""}
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".draft-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(body, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        path = os.path.join(folder, card["id"] + ".json")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def answer_state(card, cache_dir=None):
    """'answer pending' when a draft waits in answers/, 'answer failed: <error>' when answers/failed/ has it.

    A pending draft wins over an old failure. answers/applied/ is not read.
    A failure for an earlier posting of the card, with another marker, is not shown.
    """
    card_id = card.get("id")
    if not isinstance(card_id, str) or not _ID.fullmatch(card_id) or not is_open(card):
        return ""
    folder = os.path.join(cache_dir or card_dir(card), ANSWERS)
    if os.path.isfile(os.path.join(folder, card_id + ".json")):
        return "answer pending"
    try:
        with open(os.path.join(folder, "failed", card_id + ".json")) as f:
            failed = json.load(f)
    except FileNotFoundError:
        return ""
    except (OSError, ValueError):
        return "answer failed: unreadable failure record"
    if not isinstance(failed, dict) or failed.get("marker") != marker(card):
        return ""
    return "answer failed: %s" % (clean(failed.get("error")) or "no error given")


def find_card(cards, key):
    """The card with this card_key, so equal ids from two sources stay apart."""
    for c in cards or []:
        if card_key(c) == key:
            return c
    return None


def _line_input(stdscr, y, prompt, w):
    """Read one line of text. Enter returns it, esc returns None."""
    curses.curs_set(1)
    stdscr.timeout(-1)
    text = ""
    try:
        while True:
            shown = (prompt + text)[-(w - 1):]
            stdscr.move(y, 0)
            stdscr.clrtoeol()
            stdscr.addnstr(y, 0, shown, w - 1)
            stdscr.refresh()
            ch = stdscr.get_wch()
            if ch in ("\n", "\r", curses.KEY_ENTER):
                return text
            if ch == "\x1b":
                return None
            if ch in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                text = text[:-1]
            elif isinstance(ch, str) and ch.isprintable() and len(text) < 2000:
                text += ch
    finally:
        curses.curs_set(0)
        stdscr.timeout(2000)


def answer_dialog(stdscr, card, options):
    """Pick one option, then an optional note. Returns (key, note), or None when cancelled."""
    sel = 0
    stdscr.timeout(-1)
    try:
        while True:
            h, w = stdscr.getmaxyx()
            stdscr.erase()
            stdscr.addnstr(0, 0, "ANSWER  " + (clean(card.get("question")) or "(no question)"), w - 1, curses.A_BOLD)
            stdscr.addnstr(1, 0, "A draft. Nothing is sent until its source's applier picks it up.", w - 1, curses.A_DIM)
            view = max(h - 5, 1)
            start = max(0, min(sel - view // 2, len(options) - view))
            for y, i in enumerate(range(start, min(len(options), start + view))):
                key, label = options[i]
                text = "%-12s %s" % (clean(key), label)
                stdscr.addnstr(3 + y, 0, text, w - 1, curses.A_REVERSE if i == sel else 0)
            stdscr.addnstr(h - 1, 0, "j/k move · enter pick · esc cancel", w - 1, curses.A_DIM)
            stdscr.refresh()
            k = stdscr.getch()
            if k in (27, ord("q")):
                return None
            if k in (ord("j"), curses.KEY_DOWN):
                sel = min(sel + 1, len(options) - 1)
            elif k in (ord("k"), curses.KEY_UP):
                sel = max(sel - 1, 0)
            elif k in (10, 13, curses.KEY_ENTER):
                note = _line_input(stdscr, h - 2, "note for %s (optional, enter saves, esc cancels): " % clean(options[sel][0]), w)
                if note is None:
                    continue
                return options[sel][0], note.strip()
    finally:
        stdscr.timeout(2000)


def act(stdscr, key, card):
    """Handle y and a on a card. Returns the status message, or None when key is neither."""
    if key == ord("y"):
        ref, err = go_reference(card)
        if err:
            return err
        return copy_text(ref) or "copied: %s" % ref
    if key == ord("a"):
        options, err = answer_options(card)
        if err:
            return err
        picked = answer_dialog(stdscr, card, options)
        if picked is None:
            return "answer cancelled"
        try:
            write_answer(card, *picked)
        except (OSError, ValueError) as e:
            return "answer not saved: %s" % e
        return "answer pending: %s saved as a draft" % clean(picked[0])
    return None


# What d and c submit to the agent's session. Only the item number comes from the
# card, and it must be digits, so card text never reaches the agent as a prompt.
PROMPTS = {
    "drop": "drop #%s: I dropped it from the Waiting on you popup. Close it without acting on it, "
            "rewrite your list, and confirm in one line.",
    "discuss": "discuss #%s: re-explain it from scratch, as if I had not seen it: what it is, why it "
               "waits on me, the options and their consequences, your recommendation, and the exact "
               "text to type.",
}


def send_to_agent(herdr, agents, card, verb):
    """Submit drop or discuss for an agent's item to that agent's session. Returns (pane, error)."""
    owner, card_id = agent_of_source(card), card.get("id")
    if not owner or not isinstance(card_id, str) or not card_id.isdigit():
        return None, "d and c work on an agent's numbered items only"
    if not is_open(card):
        return None, "#%s is already closed" % card_id
    pane = (agents.get(owner) or {}).get("pane_id")
    if not pane:
        return None, "%s has no live session to tell" % owner
    try:
        res = subprocess.run([herdr, "agent", "prompt", pane, PROMPTS[verb] % card_id],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        return None, "could not reach %s: %s" % (owner, e)
    if res.returncode != 0:
        out = clean(res.stderr or res.stdout)
        if "agent_blocked" in out:
            return None, "%s is waiting on a prompt of its own: answer that first" % owner
        return None, "%s did not take it: %s" % (owner, out or "herdr agent prompt failed")
    return pane, None


def confirm(stdscr, h, w, text):
    """True only on y. Any other key cancels."""
    stdscr.move(h - 2, 0)
    stdscr.clrtoeol()
    stdscr.addnstr(h - 2, 0, text, w - 1, curses.color_pair(2) | curses.A_BOLD)
    stdscr.refresh()
    stdscr.timeout(-1)
    try:
        return stdscr.getch() == ord("y")
    finally:
        stdscr.timeout(2000)


def run(stdscr, herdr, agent=None, agents=None):
    curses.curs_set(0)
    curses.use_default_colors()
    for n, fg in ((1, curses.COLOR_RED), (2, curses.COLOR_YELLOW), (3, curses.COLOR_CYAN)):
        curses.init_pair(n, fg, -1)
    stdscr.timeout(2000)
    sel, message, mtime = 0, "", None
    detail, scroll = None, 0
    agents = agents if agents is not None else {}
    all_cards, stamps, error = load_all()
    scope = agent  # None shows every agent; t toggles

    while True:
        m = watch_key()
        if m != mtime:
            mtime = m
            all_cards, stamps, error = load_all()
        cards = None if all_cards is None else for_agent(all_cards, scope)

        now = time.time()
        h, w = stdscr.getmaxyx()
        stdscr.erase()

        if scope:
            header, warning = agent_header(scope, agents, now)
            attr = curses.A_BOLD | (curses.color_pair(2) if warning == "agent is working: may change"
                                    else curses.color_pair(1) if warning else 0)
        else:
            header, stale = header_text(stamps, now)
            if agent:
                header = "Waiting on you: every agent  · " + header
            if stale is None:
                attr = curses.color_pair(1) | curses.A_BOLD
            else:
                attr = curses.color_pair(2) | curses.A_BOLD if stale > STALE_AFTER_S else curses.A_BOLD
        stdscr.addnstr(0, 0, header, w - 1, attr)
        top = 1
        if error:
            stdscr.addnstr(top, 0, "ERROR " + error, w - 1, curses.color_pair(1) | curses.A_BOLD)
            top += 1

        body, selectable, lines, view = [], [], [], 1
        card = find_card(cards, detail) if detail is not None else None
        if detail is not None and card is None:
            detail, message = None, "that card is no longer open"
        if card is not None:
            lines = detail_lines(card, w - 2, now)
            view = max(h - top - 3, 1)
            scroll = max(0, min(scroll, len(lines) - view))
            styles = {"head": curses.A_BOLD, "title": curses.A_BOLD, "go": curses.color_pair(3) | curses.A_BOLD,
                      "closed": curses.A_DIM | curses.A_BOLD}
            for y, (text, style) in enumerate(lines[scroll:scroll + view]):
                stdscr.addnstr(top + 1 + y, 0, text, w - 1, styles.get(style, 0))
            footer = "j/k scroll · space/b page · enter focus agent · %s · esc back   %d-%d of %d" % (
                "y copy answer · c discuss · d drop" if agent_of_source(card)
                else "y copy ref" if card.get("kind") == "go" else "a answer",
                scroll + 1, min(scroll + view, len(lines)), len(lines))
        elif cards is not None:
            decisions, gos, closed = split_cards(cards, now)
            body = rows(decisions, gos, now, closed, labels=len(stamps) > 1 and not scope,
                        live=None if scope or not agents else set(agents))
            selectable = [i for i, r in enumerate(body) if r[2] in ("q", "go", "closed")]
            sel = min(sel, max(len(selectable) - 1, 0))
            cur = selectable[sel] if selectable else -1
            view = h - top - 3
            start = max(0, min(cur - view // 2, len(body) - view)) if cur >= 0 else 0
            for y, i in enumerate(range(start, min(len(body), start + view))):
                text, _, style = body[i]
                a = {"head": curses.A_BOLD, "meta": curses.A_DIM, "go": curses.color_pair(3),
                     "closed": curses.A_DIM}.get(style, 0)
                if i == cur or (i == cur + 1 and style == "meta"):
                    a |= curses.A_REVERSE
                stdscr.addnstr(top + 1 + y, 0, text, w - 1, a)
            if scope:
                footer = ("j/k move · space open · enter focus agent · y copy answer · c discuss · d drop · "
                          "t every agent · r reload · q quit")
            else:
                footer = "j/k move · space open · enter focus agent · y copy go ref · a answer · %sr reload · q quit" % (
                    "t only %s · " % agent if agent else "")
        else:
            footer = "r reload · q quit"

        if message:
            stdscr.addnstr(h - 2, 0, message, w - 1, curses.color_pair(2))
        stdscr.addnstr(h - 1, 0, footer, w - 1, curses.A_DIM)
        stdscr.refresh()

        key = stdscr.getch()
        if key == ord("r"):
            mtime, message = None, ""
            agents = live_agents(herdr)
            continue
        if key == ord("t") and agent and card is None:
            scope, sel = (None if scope else agent), 0
            continue
        target = card if card is not None else (body[selectable[sel]][1] if selectable else None)
        if key == ord("d") and target is not None:
            if not agent_of_source(target):
                message = "d works on an agent's numbered items only"
            elif confirm(stdscr, h, w, "drop #%s? %s closes it without acting. y to confirm, any other key cancels"
                         % (clean(target.get("id")), agent_of_source(target))):
                _, err = send_to_agent(herdr, agents, target, "drop")
                message = err or "sent: drop #%s to %s. It leaves the list when %s rewrites it" % (
                    clean(target.get("id")), agent_of_source(target), agent_of_source(target))
            else:
                message = "drop cancelled"
            continue
        if key == ord("c") and target is not None:
            pane, err = send_to_agent(herdr, agents, target, "discuss")
            if err:
                message = err
                continue
            subprocess.run([herdr, "agent", "focus", pane], capture_output=True, timeout=5)
            return
        if key in (ord("y"), ord("a")) and target is not None:
            message = act(stdscr, key, target)
            continue
        if card is not None:
            page = max(view - 1, 1)
            if key in (27, ord("q"), ord("h"), curses.KEY_LEFT, curses.KEY_BACKSPACE, 127):
                detail = None
            elif key in (ord("j"), curses.KEY_DOWN):
                scroll += 1
            elif key in (ord("k"), curses.KEY_UP):
                scroll -= 1
            elif key in (ord(" "), ord("f"), curses.KEY_NPAGE):
                scroll += page
            elif key in (ord("b"), curses.KEY_PPAGE):
                scroll -= page
            elif key in (ord("g"), curses.KEY_HOME):
                scroll = 0
            elif key in (ord("G"), curses.KEY_END):
                scroll = len(lines)
            elif key in (10, 13, curses.KEY_ENTER):
                err = focus(herdr, card_agent(card))
                if err is None:
                    return
                message = err
            continue
        if key in (ord("q"), 27):
            return
        if key in (ord("j"), curses.KEY_DOWN):
            sel = min(sel + 1, max(len(selectable) - 1, 0))
        elif key in (ord("k"), curses.KEY_UP):
            sel = max(sel - 1, 0)
        elif key in (ord(" "), ord("l"), curses.KEY_RIGHT) and selectable:
            detail, scroll, message = card_key(body[selectable[sel]][1]), 0, ""
            if detail[1] is None:
                detail, message = None, "that card has no id"
        elif key in (10, 13, curses.KEY_ENTER) and selectable:
            err = focus(herdr, card_agent(body[selectable[sel]][1]))
            if err is None:
                return
            message = err


def watch_key(root=None):
    """Changes when any source's cache files change, or a source appears or goes."""
    key = []
    for name, folder in sources(root):
        for f in (CARDS, LAST_ERROR):
            try:
                key.append((name, f, os.stat(os.path.join(folder, f)).st_mtime))
            except OSError:
                pass
    return tuple(key)


def header_text(stamps, now):
    """(header, age in seconds of the stalest source), or (header, None) with no data.

    One unnamed source keeps the coordinator's wording. Several list each by name.
    """
    if not stamps:
        return "Inbox: no data", None
    # An agent list is current until its agent changes it, so its age never warns.
    inbox_ages = [now - t for name, t in stamps if not name.startswith(AGENT_PREFIX)]
    stale = max(inbox_ages) if inbox_ages else 0
    if stamps == [("", stamps[0][1])]:
        return "Inbox as of %s, written by the coordinator" % ago(int(now - stamps[0][1])), stale
    parts = ["%s %s" % (name or DEFAULT, ago(int(now - t))) for name, t in stamps]
    return "Inbox as of: %s" % ", ".join(parts), stale


def list_session(agent, root=None):
    """The session id that last wrote the agent's list, or None."""
    try:
        with open(os.path.join(root or CACHE_DIR, AGENT_PREFIX + agent, CARDS)) as f:
            value = json.load(f).get("session_id")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) else None


def agent_header(agent, agents, now, root=None):
    """(header, warning) for one agent's list. The age is stated, never warned about."""
    path = os.path.join(root or CACHE_DIR, AGENT_PREFIX + agent)
    cards, written_at, error = load_cache(path)
    if written_at is None:
        return "Waiting on you: %s  · no list written yet" % agent, ""
    warning = list_warning(agent, agents, list_session(agent, root))
    header = "Waiting on you: %s  · list written %s" % (agent, ago(max(int(now - written_at), 0)))
    return header + ("  · " + warning.upper() if warning else ""), warning


def herdr_bin():
    """HERDR_BIN_PATH names the server's own binary, which can be gone after an upgrade."""
    path = os.environ.get("HERDR_BIN_PATH")
    if path and os.access(path, os.X_OK):
        return path
    return shutil.which("herdr") or os.path.expanduser("~/.local/bin/herdr")


def main(argv=None):
    """inbox.py [--agent NAME | --all]. By default, the focused pane's agent."""
    argv = sys.argv[1:] if argv is None else argv
    herdr = herdr_bin()
    agents = live_agents(herdr)
    if argv[:1] == ["--agent"] and len(argv) == 2:
        agent = clean(argv[1]) or None
    elif argv[:1] == ["--all"]:
        agent = None
    else:
        agent = focused_agent(agents)
    os.environ.setdefault("ESCDELAY", "25")
    curses.wrapper(run, herdr, agent, agents)


if __name__ == "__main__":
    sys.exit(main())
