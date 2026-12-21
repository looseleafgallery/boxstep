"""boxstep ui: one full-screen view of boxstep's kinds, a list at a time.

  :agents    every instance and every agent pane; enter goes to its pane, l opens its own view,
             d closes its pane, or takes a row with no session off the list, n starts an agent
  :terminals every pane with no agent in it; enter goes to it, l shows its screen, n opens a
             new one, d closes it
  :threads   what waits on the operator, ranked; enter opens a thread, y copies its answer,
             a answers it, p asks its agent for a printout, c asks it to explain again,
             d drops it, f shows only the selected thread's agent, g sends go to a go item

Keys: j/k or the arrows move, g/G jump to the ends, / filters, : switches kind, r reloads,
? shows the keys, esc goes back, q quits.

This file draws and reads keys. Its caller gives it eleven functions: `roles()` lists the roles an
agent can be started in and `start(role, folder)` starts one, `new()` opens a terminal,
`close(row)` closes a row's pane and `hide(row)` takes a row with no session off the list, each
returning None or why it couldn't, `load(kind)` returns the
kind's rows, `focus(row)` shows a row's pane, `read(row)` returns the recent screen of a row's
pane, `copy(text)` puts text on the clipboard, `tell(row, verb)` sends printout, discuss or drop
about a thread to its agent, and `rule(row, version, answer)` sends the operator's answer, giving (what to say, a check for
what was recorded or None, what to say when nothing is recorded in time), to
the version they were shown; the last two return what to say. It names no surface and no harness,
and writes nothing itself. Text from the store and the surface is data: it is cleaned before display and never
executed.

Standard library only.
"""
import curses
import locale
import re
import textwrap
import time
import unicodedata
from datetime import datetime, timezone

import answers

KINDS = ("agents", "threads", "terminals")  # `:t` is threads: the first that starts so
WATCH_S = 5  # how long a sent answer is watched for its ruling
RELOAD_S = 2  # everything is read again this often; stands in for subscribing to changes
KEYS = [
    ("j / k, arrows", "move, or scroll an open thread or screen"),
    ("G, space / b", "last; a page down / up, in an open thread or screen"),
    ("enter", ":agents :terminals go to the pane.  :threads open the thread; again, go to its agent's pane"),
    ("l, right", ":agents the agent's own view.  :terminals a pane's recent screen.  :threads open it"),
    ("tab / shift-tab", "in an agent's view: its next / previous part, 1-9 that one; a part has its list's keys"),
    ("n", ":agents start an agent: its role, then its folder.  :terminals, or an agent's view: a new terminal"),
    ("L / u", ":terminals link the terminal to an agent you pick / make a linked one yours alone again"),
    ("g", ":threads on a go item in the list: send go at once.  elsewhere: first"),
    ("a", ":threads answer the thread: g or n on a go item, or type your answer to a decision; it is sent"),
    ("", "  to the agent's session for the version on screen, and recorded there"),
    ("y", ":threads copy the answer to type in the agent's session"),
    ("Y", "in an open thread: copy a command or a line of its text, whole; with several, pick one"),
    ("p / c", ":threads ask its agent to write what you need to decide it / to explain it again"),
    ("d", ":threads drop it.  :agents :terminals close the pane, or remove a row with no session (y)"),
    ("v", "in an open thread: show or fold its earlier versions"),
    ("f", ":threads only the selected thread's agent; again, or esc, every agent"),
    ("/ and :", "filter this list (enter keeps it, esc clears it; arrows work) / switch kind: agents, threads, terminals"),
    ("r / ?", "reload now / these keys"),
    ("esc / q", "back: close this, clear the filter, then quit / quit"),
]

# C0 and C1 control characters, so text cannot drive the terminal.
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def clean(value):
    return "" if value is None else _CONTROL.sub(" ", str(value)).strip()


def age(iso, now):
    """How long ago an ISO time was: 40s, 12m, 3h, 2d. Empty when there is none."""
    if not iso:
        return ""
    try:
        then = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if then.tzinfo is None:
            then = then.replace(tzinfo=timezone.utc)
    except ValueError:
        return ""
    secs = max(0, int(now - then.timestamp()))
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if secs >= size:
            return "%d%s" % (secs // size, unit)
    return "%ds" % secs


# ── :agents ──────────────────────────────────────────────────────────────────

AGENT_HEAD = ["AGENT", "ROLE", "STATE", "OBSERVED", "WAITING", "OLDEST", "TASK", "PLACE"]


def agent_key(row):
    """What stays the same about a row from one load to the next."""
    return (row.get("handle"), row.get("session_id"), row.get("pane"))


def agent_cells(row, now):
    name = clean(row.get("handle") or row.get("title")) or "?"
    if row.get("state") == "contended":
        name = "  " + name  # under its instance's row, which comes just before it
    waiting = row.get("waiting") or 0
    return [
        name, clean(row.get("role")) or "-", clean(row.get("state")), clean(row.get("observed")) or "-",
        str(waiting) if waiting else "-", age(row.get("oldest_waiting"), now) or "-",
        clean(row.get("task")) or "-", clean(row.get("place")) or "-",
    ]


# ── :terminals ───────────────────────────────────────────────────────────────

TERMINAL_HEAD = ["TERMINAL", "TITLE", "AGENT", "PLACE"]


def terminal_cells(row, now):
    """A terminal is named by its folder; its own title is shown when it has one. One linked to an
    agent carries that agent's handle; one with none is the operator's own."""
    folder, title = clean(row.get("dir")), clean(row.get("title"))
    return [folder or title or "terminal", title if title and title != folder else "-",
            clean(row.get("linked_to")) or "-", clean(row.get("place")) or "-"]


# ── :threads ─────────────────────────────────────────────────────────────────

THREAD_HEAD = ["THREAD", "KIND", "STATE", "AGE", "V", "HEADLINE"]
# A card's fields the open thread shows in a place of their own, or not at all.
PLACED = ("id", "kind", "question", "action", "options", "created_at", "status", "agent", "answer_with", "waits_on")


def thread_key(row):
    return (row.get("handle"), row.get("number"))


def thread_name(row):
    return "%s#%s" % (clean(row.get("handle")) or "?", clean(row.get("number")) or "?")


def thread_state(row):
    """waiting, ruled <choice>, blocked: <what it waits on>, done, or dropped by <whom>."""
    thread = row.get("thread") or {}
    if row.get("group") == "closed":
        return "done" if thread.get("state") == "done" else "dropped by %s" % (clean(thread.get("dropped_by")) or "?")
    if row.get("group") == "ruled":
        return "ruled %s" % clean(((row.get("thread") or {}).get("ruling") or {}).get("choice"))
    if row.get("group") == "blocked":
        return "blocked: %s" % (clean(row.get("blocked_by")) or "?")
    return "waiting"


def thread_cells(row, now):
    version = row.get("version") or 1
    when = row.get("closed_at") if row.get("group") == "closed" else row.get("created_at")
    return [thread_name(row), clean(row.get("kind")) or "decision", thread_state(row),
            age(when, now) or "-", str(version) if version > 1 else "-",
            clean(row.get("headline")) or "-"]


def answer_text(row):
    """(the text to type in the agent's session, None), or (None, why there is none). Only the
    thread's number, version and kind are used: nothing a card says is copied. It names the
    version shown, so pasted after the thread was revised it rules nothing."""
    number = str(row.get("number") or "")
    if not number.isdigit():
        return None, "this thread has no usable number"
    if row.get("group") == "closed":
        return None, "%s is closed" % thread_name(row)
    if row.get("group") == "ruled":
        return None, "%s is already ruled; a change after a ruling is a new item" % thread_name(row)
    ref = "%s@%d" % (number, row.get("version") or 1)
    return ("go %s" % ref) if row.get("kind") == "go" else ("%s: " % ref), None


SPAN = re.compile(r"`([^`\n]+)`")


def pieces(row):
    """(the backtick spans, then the lines) of an open thread's current version and its context,
    each whole and as written, for copying: wrapping on screen cuts a long command, this does
    not. Nothing is repeated."""
    thread = row.get("thread") or {}
    card = ((thread.get("versions") or [{}])[-1].get("card")) or {}
    texts = [card.get("question") or card.get("action")]
    texts += [o.get("label") for o in card.get("options") or [] if isinstance(o, dict)]
    texts += [v for k, v in card.items() if k not in PLACED and not k.startswith("_") and isinstance(v, str)]
    texts += [e.get("text") for e in reversed(thread.get("context") or []) if isinstance(e, dict)]
    lines = [line.replace("\t", "    ").strip() for text in texts if isinstance(text, str) for line in text.splitlines()]
    spans, rest = [], []
    for line in lines:
        for span in SPAN.findall(line):
            if span.strip() and span.strip() not in spans:
                spans.append(span.strip())
    for line in lines:
        bare = line.strip("`").strip()
        if bare and line not in rest and bare not in spans and set(line) != {"`"}:
            rest.append(line)
    return spans, rest


def not_copyable(text):
    """Why a piece of a thread's text is not copied, or None. A line pasted into a session counts
    as typed there, so text that reads as an answer would rule; and a control or format character
    can act as a key where it is pasted."""
    for line in text.splitlines():
        found = answers.line_answers(line)
        if found:
            return "not copied: this reads as an answer to #%s; type it yourself" % found[0][0]
    odd = next((ch for ch in text if unicodedata.category(ch).startswith("C")), None)
    if odd:
        return "not copied: it holds a control character (U+%04X)" % ord(odd)
    return None


def _wrap(text, width, indent=""):
    """Text as cleaned lines no wider than `width`; its own line breaks are kept."""
    out = []
    for part in str("" if text is None else text).splitlines() or [""]:
        part = clean(part)
        out += textwrap.wrap(part, max(width - len(indent), 10), break_long_words=True) or [""]
    return [indent + line for line in out]


def _card_lines(card, width):
    """A card's headline, options and other fields."""
    lines = [(t, "head") for t in _wrap(card.get("question") or card.get("action") or "(no headline)", width)]
    options = card.get("options")
    if isinstance(options, list) and options:
        lines.append(("", ""))
        for option in options:
            if isinstance(option, dict):
                key, label = clean(option.get("key")), option.get("label")
                first, *rest = _wrap(label, width, "      ") if label else ["      "]
                lines.append(("  %-3s %s" % (key, first.strip()), ""))
                lines += [(t, "") for t in rest]
    for name, value in card.items():
        if name in PLACED or name.startswith("_") or value in (None, "", [], {}):
            continue
        lines.append(("", ""))
        lines.append((clean(name), "dim"))
        lines += [(t, "") for t in _wrap(value if isinstance(value, str) else repr(value), width, "  ")]
    return lines


def thread_lines(row, now, width, unfold=False):
    """An open thread as [(text, style)]: what to decide first, then what was said about it."""
    thread = row.get("thread") or {}
    versions = thread.get("versions") or [{}]
    lines = [("%s   %s   %s   asked %s ago%s%s" % (
        thread_name(row), clean(row.get("kind")) or "decision", thread_state(row), age(row.get("created_at"), now) or "?",
        "   closed %s ago" % (age(row.get("closed_at"), now) or "?") if row.get("group") == "closed" else "",
        "   version %d" % len(versions) if len(versions) > 1 else ""), "dim"), ("", "")]
    lines += _card_lines(versions[-1].get("card") or {}, width)
    if thread.get("asked_at"):
        lines += [("", ""), ("printout asked %s ago; it appears under context when the agent writes it" % (
            age(thread["asked_at"], now) or "?"), "dim")]
    answer, why = answer_text(row)
    lines += [("", ""), ("answer", "dim")]
    if answer:
        lines.append(("  a answers it from here, for this version", ""))
        how = "go %s or no %s" % (row.get("number"), row.get("number")) if row.get("kind") == "go" else "%s: and your choice" % row.get("number")
        lines.append(("  or type %s in %s's session; y copies it" % (how, clean(row.get("handle")) or "its agent"), ""))
    else:
        lines.append(("  " + why, ""))
    ruling = thread.get("ruling")
    if ruling:
        lines += [("", ""), ("ruling", "dim")]
        lines += [(t, "") for t in _wrap("%s, %s ago, on version %s; typed: %s" % (
            clean(ruling.get("choice")), age(ruling.get("at"), now) or "?", clean(ruling.get("version")), clean(ruling.get("said"))), width, "  ")]
        if ruling.get("note"):
            lines += [(t, "") for t in _wrap(ruling["note"], width, "  ")]
    if row.get("blocked_by") or row.get("blocks"):
        lines += [("", ""), ("waits", "dim")]
        if row.get("blocked_by"):
            lines.append(("  blocked by %s" % clean(row["blocked_by"]), ""))
        if row.get("blocks"):
            lines.append(("  blocks %s" % ", ".join(clean(b) for b in row["blocks"]), ""))
    if thread.get("outcome"):
        lines += [("", ""), ("outcome", "dim")] + [(t, "") for t in _wrap(thread["outcome"], width, "  ")]
    if thread.get("state") == "dropped":
        lines += [("", ""), ("dropped by %s" % (clean(thread.get("dropped_by")) or "?"), "dim")]
        lines += [(t, "") for t in _wrap(thread.get("drop_reason") or "no reason was given", width, "  ")]
    entries = [e for e in thread.get("context") or [] if isinstance(e, dict)]
    if entries:
        lines += [("", ""), ("context, newest first", "dim")]
        for entry in reversed(entries):
            lines.append(("  %s ago" % (age(entry.get("at"), now) or "?"), "dim"))
            lines += [(t, "") for t in _wrap(entry.get("text"), width, "    ")]
    if len(versions) > 1:
        lines += [("", ""), ("earlier versions%s" % ("" if unfold else " (v shows them)"), "dim")]
        for version in reversed(versions[:-1]):
            card = version.get("card") or {}
            head = "  version %s, %s ago" % (clean(version.get("n")), age(version.get("created_at"), now) or "?")
            if unfold:
                lines.append((head, "dim"))
                lines += [("    " + t, s if s != "head" else "") for t, s in _card_lines(card, width - 4)]
            else:
                lines.append(("%s: %s" % (head, clean(card.get("question") or card.get("action")))[:max(width, 0)], ""))
    return lines


# ── lists ────────────────────────────────────────────────────────────────────

# kind: (header, a row's key, a row's cells, the columns that narrow first)
LISTS = {
    "agents": (AGENT_HEAD, agent_key, agent_cells, (6, 7)),
    "terminals": (TERMINAL_HEAD, agent_key, terminal_cells, (0, 3)),
    "threads": (THREAD_HEAD, thread_key, thread_cells, (5, 2)),
}


def matches(cells, text):
    """True when every word of the filter is somewhere in the row."""
    hay = " ".join(cells).casefold()
    return all(word in hay for word in text.casefold().split())


def table(head, body, width, give=(6, 7)):
    """The header and each row as one line no wider than `width`. Columns are as wide as their
    widest cell. When the line doesn't fit, the columns named in `give` narrow first, in that
    order, and then whichever is widest."""
    widths = [max(len(r[i]) for r in [head] + body) for i in range(len(head))]
    over = sum(widths) + 2 * (len(widths) - 1) - width
    for i in give:
        cut = min(max(over, 0), max(widths[i] - 10, 0)) if i < len(widths) else 0
        widths[i if cut else 0] -= cut
        over -= cut
    while over > 0 and max(widths) > 6:
        widths[widths.index(max(widths))] -= 1
        over -= 1

    def line(cells):
        out = []
        for cell, w in zip(cells, widths):
            out.append((cell if len(cell) <= w else cell[:max(w - 1, 0)] + "…").ljust(w))
        return "  ".join(out).rstrip()[:max(width, 0)]

    return line(head), [line(r) for r in body]


# ── state and keys ───────────────────────────────────────────────────────────

class State:
    def __init__(self, kind="agents"):
        self.kind = kind
        self.data = {k: [] for k in KINDS}       # each kind's rows, as loaded
        self.chosen = {k: None for k in KINDS}   # each kind's selected row, by key
        self.surface = None
        self.filter = ""
        self.only = None      # the handle of the one agent whose threads are listed, or None for all
        self.shifted = False  # a reload took the selected row away and chose another: the next g only says so
        self.entry = None     # (":" or "/", text typed so far) while a line is being typed
        self.quick = False    # the view opened on its filter: enter there goes straight to the selected row
        self.detail = None    # an open thread or screen: {"type", "scroll", ...}
        self.confirm = None   # (the question, {key: what it returns}) while one of those keys is waited for
        self.answering = None  # (row, version) while an answer to a decision is being typed
        self.picking = None   # {"name", "pieces", "at"} while a piece of a thread's text is picked to copy
        self.starting = None  # {"roles", "at", "role"} while a new agent's role, then its folder, is chosen
        self.desk = None      # {"handle", "part", "back", "lines", "scroll"} while one agent's own view is open, over :agents
        self.linking = None   # {"row", "handles", "at"} while the agent a terminal is linked to is picked
        self.again = None     # the thread whose one command Y just copied: the next key, if Y, lists the rest
        self.help = False
        self.message = ""
        self.top, self.room = 0, 10  # where the open thread or screen was last drawn from, and its height

    @property
    def rows(self):
        return self.data[self.kind]

    @property
    def selected(self):
        return self.chosen[self.kind]

    @selected.setter
    def selected(self, key):
        self.chosen[self.kind] = key

    def key(self, row):
        return LISTS[self.kind][1](row)

    def visible(self, now):
        """[(row, cells)] the filter lets through."""
        cells = LISTS[self.kind][2]
        shown = [(row, cells(row, now)) for row in self.of_agent()]
        return [(row, c) for row, c in shown if matches(c, self.filter)]

    def of_agent(self):
        """The rows, or in :threads those of the one agent chosen with f. In an agent's view,
        only that agent's."""
        if self.desk:
            field = "linked_to" if self.kind == "terminals" else "handle"
            return [row for row in self.rows if row.get(field) == self.desk["handle"]]
        if self.kind != "threads" or not self.only:
            return self.rows
        return [row for row in self.rows if row.get("handle") == self.only]

    def index(self, visible):
        keys = [self.key(row) for row, _ in visible]
        return keys.index(self.selected) if self.selected in keys else 0

    def opened(self):
        """The row of the open thread, or None."""
        if not self.detail or self.detail["type"] != "thread":
            return None
        return next((row for row in self.data["threads"] if thread_key(row) == self.detail["key"]), None)

    def loaded(self, data, now):
        """Takes a fresh load of the current kind. The selection stays on the same row while that
        row exists, else on the row now at its place. An open thread that is no longer on the
        list closes, and the view says so."""
        before = self.index(self.visible(now))
        self.data[self.kind] = list((data or {}).get(self.kind) or [])
        for kind in KINDS:  # a load can carry more than was asked for: an agent's view needs all three
            if kind != self.kind and kind in (data or {}):
                self.data[kind] = list(data[kind] or [])
        self.surface = (data or {}).get("surface")
        visible = self.visible(now)
        keys = [self.key(row) for row, _ in visible]
        if self.selected not in keys:
            self.shifted = self.selected is not None and bool(keys)
            self.selected = keys[min(before, len(keys) - 1)] if keys else None
        if self.detail and self.detail["type"] == "thread" and (self.kind == "threads" or self.desk) and not self.opened():
            self.message = "%s#%s is closed or gone" % tuple(clean(part) for part in self.detail["key"])
            self.detail = self.picking = None
        if self.desk and desk_part(self)[0] != self.desk["part"]:  # the part shown is gone: the first one
            show_part(self, desk_part(self)[0])


def switch(state, name):
    """`:name`. Returns "quit" for :q, "reload" when the kind changed."""
    name = name.strip().lstrip(":").casefold()
    if name in ("q", "quit"):
        return "quit"
    found = [k for k in KINDS if name and k.startswith(name)]
    if found:
        changed = state.kind != found[0]
        state.kind, state.message, state.filter = found[0], "", state.filter if not changed else ""
        return "reload" if changed else None
    if name:
        state.message = "no kind called %s; there is: %s" % (clean(name), ", ".join(KINDS))
    return None


def _go(state, row):
    """Enter on a row: to its pane, or why not."""
    if not row.get("pane"):
        name = clean(row.get("handle") or row.get("title")) or "it"
        state.message = ("%s isn't shown in a pane boxstep can find" % name if row.get("state") in ("live", "contended")
                         else "%s has no pane to go to (%s)" % (name, clean(row.get("agent_state") or row.get("state")) or "not shown"))
        return None
    return ("focus", row)


def _copy(state, row):
    text, why = answer_text(row)
    if why:
        state.message = why
        return None
    who = clean(row.get("handle")) or "its agent"
    said = "type it in %s's session" % who if row.get("kind") == "go" else "add your choice and type it in %s's session" % who
    return ("copy", text, 'copied "%s": %s' % (text, said))


def _copy_piece(state, text):
    why = not_copyable(text)
    if why:
        state.message = why
        return None
    return ("copy", text, "copied: %s" % clean(text))


def _pieces(state, row, again=False):
    """Y on an open thread: its one command is copied at once, and a second Y straight after
    lists everything; otherwise its commands and lines are listed to pick from."""
    spans, lines = pieces(row)
    if len(spans) == 1 and not again:
        result = _copy_piece(state, spans[0])
        if lines:  # said before the text, which the bottom line may cut
            state.again = thread_key(row)
            if result:
                result = result[:2] + ("copied (Y again for the rest): %s" % clean(spans[0]),)
            else:
                state.message += "; Y again for the rest"
        return result
    if not spans and not lines:
        state.message = "%s has no text to copy" % thread_name(row)
        return None
    state.picking = {"name": thread_name(row), "pieces": spans + lines, "at": 0}
    return None


def _pick(state, key):
    picking = state.picking
    if key in ("j", "DOWN", "k", "UP", "g", "G"):
        at = {"j": picking["at"] + 1, "DOWN": picking["at"] + 1, "k": picking["at"] - 1, "UP": picking["at"] - 1,
              "g": 0, "G": len(picking["pieces"]) - 1}[key]
        picking["at"] = max(0, min(at, len(picking["pieces"]) - 1))
        return None
    state.picking = None
    if key == "ENTER":
        return _copy_piece(state, picking["pieces"][picking["at"]])
    if key == "q":
        return "quit"
    state.message = "nothing copied"
    return None


def start_with(state, roles):
    """n in :agents, once the roles are known: lists them to pick from."""
    if not roles:
        state.message = "nothing here has a role to start an agent in"
    else:
        state.starting = {"roles": list(roles), "at": 0, "role": None}


def _start(state, key):
    """A key while a new agent's role is picked: enter asks for its folder, on a line that
    begins as home."""
    starting = state.starting
    if key in ("j", "DOWN", "k", "UP", "g", "G"):
        at = {"j": starting["at"] + 1, "DOWN": starting["at"] + 1, "k": starting["at"] - 1, "UP": starting["at"] - 1,
              "g": 0, "G": len(starting["roles"]) - 1}[key]
        starting["at"] = max(0, min(at, len(starting["roles"]) - 1))
    elif key == "ENTER":
        starting["role"] = starting["roles"][starting["at"]]
        state.entry = ("@", "~")
    elif key == "q":
        state.starting = None
        return "quit"
    else:
        state.starting, state.message = None, "cancelled: nothing started"
    return None


def desk_panes(state):
    """The agent's rows in :agents: its instance, then any other pane a session of it is in."""
    return [row for row in state.data["agents"] if row.get("handle") == state.desk["handle"]]


def desk_agent(state):
    """The row that stands for the agent: one with a pane when there is one. None when it is not listed."""
    rows = desk_panes(state)
    return next((row for row in rows if row.get("pane")), rows[0] if rows else None)


def _waiting(state):
    return sum(1 for row in state.data["threads"] if row.get("handle") == state.desk["handle"] and row.get("group") == "waiting")


def _linked(state):
    return sum(1 for row in state.data["terminals"] if row.get("linked_to") == state.desk["handle"])


# An agent's view is these parts, in tab order: (name, the list it narrows to the agent, or None
# for text; when it is shown; the number on its tab, or None; what it says when empty; its keys).
# A new part is one more entry.
PARTS = (
    ("threads", "threads", lambda state: True, _waiting, "nothing open",
     "enter open   g go   a answer   y copy   p printout   c discuss   d drop"),
    ("terminals", "terminals", lambda state: True, _linked, "none linked to it; n opens one",
     "enter go to it   l its screen   n new terminal   u unlink   d close"),
    ("screen", None, lambda state: bool((desk_agent(state) or {}).get("pane")), None, "",
     "enter go to pane   r read again   j/k scroll   n new terminal"),
    ("panes", "agents", lambda state: len(desk_panes(state)) > 1, lambda state: len(desk_panes(state)), "",
     "enter go to pane   l its screen   d close"),
)


def desk_parts(state):
    """The parts this agent has now."""
    return [part for part in PARTS if part[2](state)]


def desk_part(state):
    """The part shown: the one last chosen while the agent has it, else the first."""
    parts = desk_parts(state)
    return next((part for part in parts if part[0] == state.desk["part"]), parts[0])


def show_part(state, name):
    """Shows a part. Its list keeps the row last selected there, when that row is this agent's."""
    part = next(part for part in desk_parts(state) if part[0] == name)
    state.desk["part"], state.desk["scroll"], state.filter = name, None, ""
    if part[1]:
        state.kind = part[1]
        keys = [state.key(row) for row in state.of_agent()]
        if state.selected not in keys:
            state.selected = keys[0] if keys else None


def open_desk(state, handle):
    """Opens an agent's view over :agents, on its first part. The list's filter waits for the way back."""
    state.desk = {"handle": handle, "part": PARTS[0][0], "back": state.filter, "lines": None, "scroll": None}
    show_part(state, PARTS[0][0])


def leave_desk(state):
    state.kind, state.filter, state.desk = "agents", state.desk["back"], None


def desk_wants(state):
    """The row whose pane's screen the part shown needs read, or None."""
    if state.desk is None or desk_part(state)[1] is not None:
        return None
    return desk_agent(state)


def desk_filled(state, text, why):
    """What was read for the part shown, or why it couldn't be."""
    state.desk["lines"] = [clean(why)] if why else [clean(line.rstrip()) for line in str(text or "").splitlines()] or ["(nothing on its screen)"]


PASS = object()  # a key the agent's view leaves to the list its part shows


def _in_desk(state, key):
    """A key in an agent's view: its own, or PASS for one that belongs to the list shown."""
    parts = desk_parts(state)
    name, kind = desk_part(state)[:2]
    if key in ("h", "LEFT", "BACKSPACE") or (key == "ESC" and not state.filter):
        leave_desk(state)
        return "reload"
    if key in ("TAB", "BTAB") or (key.isdigit() and 1 <= int(key) <= len(parts)):
        at = [part[0] for part in parts].index(name)
        to = parts[int(key) - 1 if key.isdigit() else (at + (1 if key == "TAB" else -1)) % len(parts)]
        show_part(state, to[0])
        return "fill" if to[1] is None else None
    if key == "n":
        shown = desk_agent(state)
        return ("beside", shown if shown and shown.get("pane") else {"handle": state.desk["handle"]})
    if kind == "threads" and key == "f":
        state.message = "these are only %s's threads; :threads lists every agent's" % clean(state.desk["handle"])
        return None
    if kind == "agents" and key == "l":
        row = next((r for r in state.of_agent() if state.key(r) == state.selected), None)
        return ("read", row) if row and row.get("pane") else None
    if kind is not None:
        return PASS
    if key == "q":
        return "quit"
    if key == "?":
        state.help = True
    elif key == "r":
        return "reload"
    elif key == "ENTER":
        return _go(state, desk_agent(state) or {"handle": state.desk["handle"]})
    elif key in ("j", "DOWN", "k", "UP", " ", "f", "PGDN", "b", "PGUP", "g"):
        page = max(state.room - 1, 1)
        move = {"j": 1, "DOWN": 1, "k": -1, "UP": -1, " ": page, "f": page, "PGDN": page, "b": -page, "PGUP": -page}
        at = state.top if state.desk["scroll"] is None else state.desk["scroll"]
        state.desk["scroll"] = 0 if key == "g" else max(at + move[key], 0)
    elif key == "G":
        state.desk["scroll"] = None
    return None


def link_with(state, row):
    """L on a terminal: lists the agents to pick the one it is linked to."""
    handles = []
    for agent in state.data["agents"]:
        if agent.get("handle") and agent["handle"] not in handles:
            handles.append(agent["handle"])
    if not row.get("id"):
        state.message = "this terminal can't be told from another, so it can't be linked"
    elif not handles:
        state.message = "there is no agent to link it to"
    else:
        at = handles.index(row["linked_to"]) if row.get("linked_to") in handles else 0
        state.linking = {"row": row, "handles": handles, "at": at}


def _link(state, key):
    """A key while the agent a terminal is linked to is picked."""
    linking = state.linking
    if key in ("j", "DOWN", "k", "UP", "g", "G"):
        at = {"j": linking["at"] + 1, "DOWN": linking["at"] + 1, "k": linking["at"] - 1, "UP": linking["at"] - 1,
              "g": 0, "G": len(linking["handles"]) - 1}[key]
        linking["at"] = max(0, min(at, len(linking["handles"]) - 1))
    elif key == "ENTER":
        state.linking = None
        return ("link", linking["row"], linking["handles"][linking["at"]])
    elif key == "q":
        state.linking = None
        return "quit"
    else:
        state.linking, state.message = None, "cancelled: nothing linked"
    return None


END = 10 ** 9  # a scroll past any text: drawing brings it back to the last page


def _close(state, row):
    """d on an agent or a terminal: asks for a y, then its pane is closed. An instance with no
    session and nothing waiting is taken off the list instead. Any other row with no pane is
    left as it is."""
    name = clean(row.get("handle") or row.get("title")) or "it"
    if not row.get("pane") and row.get("state") == "idle" and row.get("handle"):
        state.confirm = ("take %s off this list? No session runs in it; it is back when one does. y to confirm, any other key cancels" % name,
                         {"y": ("hide", row)}, "cancelled: nothing changed")
    elif not row.get("pane") and row.get("state") == "orphan":
        state.message = "%s has no session but %s waiting on you: answer or drop those first" % (name, row.get("waiting") or "threads")
    elif not row.get("pane"):
        state.message = "%s has no pane to close (%s)" % (name, clean(row.get("state")) or "not shown")
    elif row.get("state") == "terminal":
        state.confirm = ("close the terminal %s? y to confirm, any other key cancels" % name,
                         {"y": ("close", row)}, "cancelled: nothing closed")
    else:
        state.confirm = ("close %s's pane? Its session ends. y to confirm, any other key cancels" % name,
                         {"y": ("close", row)}, "cancelled: nothing closed")
    return None


def _tell(state, row, key):
    """p, c or d on a thread: what to send, or why nothing is sent. d asks for a y first."""
    verb, name = {"p": "printout", "c": "discuss", "d": "drop"}[key], thread_name(row)
    if row.get("group") == "closed":
        state.message = "nothing sent: %s is closed" % name
    elif not row.get("pane"):
        state.message = "nothing sent: no session that holds %s is shown in a pane (%s)" % (
            clean(row.get("handle")) or "it", clean(row.get("agent_state")) or "not shown")
    elif verb == "drop":
        state.confirm = ("drop %s? It closes without a ruling. y to confirm, any other key cancels" % name,
                         {"y": ("tell", row, verb)})
    else:
        return ("tell", row, verb)
    return None


def _answer(state, row):
    """a on a thread: asks for g or n on a go item, or opens a line to type the answer on. What
    is sent is bound to the version on screen now."""
    name, version = thread_name(row), row.get("version") or 1
    if row.get("group") == "closed":
        state.message = "nothing sent: %s is closed" % name
    elif row.get("group") == "ruled":
        state.message = "%s is already ruled; a change after a ruling is a new item" % name
    elif not row.get("pane"):
        state.message = "nothing sent: no session that holds %s is shown in a pane (%s)" % (
            clean(row.get("handle")) or "it", clean(row.get("agent_state")) or "not shown")
    elif row.get("kind") == "go":
        state.confirm = ("%s version %d: g sends go, n sends no, any other key cancels" % (name, version),
                         {"g": ("rule", row, version, "go"), "n": ("rule", row, version, "no")})
    else:
        state.answering, state.entry = (row, version), ("=", "")
    return None


def _go_now(state, row, shifted):
    """g on a thread in the list: go to a go item at once, for the version on screen. It sends
    nothing to a decision, or when the selection is one the list chose after its row went away."""
    name, version = thread_name(row), row.get("version") or 1
    if row.get("kind") != "go":
        state.message = "%s is a decision, not a go item: a answers it" % name
    elif shifted:
        state.message = "the list changed and %s is now selected: g again sends go to it" % name
    else:
        _answer(state, row)  # says why not, or asks g or n
        if state.confirm is not None:
            (_, results), state.confirm = state.confirm, None
            return results["g"]
    return None


def _in_detail(state, key, again=None):
    detail, row = state.detail, state.opened()
    if key in ("ESC", "h", "LEFT", "BACKSPACE"):
        state.detail = None
    elif key == "q":
        return "quit"
    elif key == "?":
        state.help = True
    elif key in ("j", "DOWN", "k", "UP", " ", "f", "PGDN", "b", "PGUP", "g"):
        page = max(state.room - 1, 1)
        move = {"j": 1, "DOWN": 1, "k": -1, "UP": -1, " ": page, "f": page, "PGDN": page, "b": -page, "PGUP": -page}
        at = state.top if detail["scroll"] is None else detail["scroll"]
        detail["scroll"] = 0 if key == "g" else max(at + move[key], 0)  # drawing stops it at the end
    elif key == "G":
        detail["scroll"] = END
    elif key == "r":
        return ("read", detail["row"]) if detail["type"] == "screen" else "reload"
    elif key == "ENTER":
        return _go(state, row if detail["type"] == "thread" else detail["row"])
    elif detail["type"] == "thread" and key == "y":
        return _copy(state, row)
    elif detail["type"] == "thread" and key == "Y":
        return _pieces(state, row, again == thread_key(row))
    elif detail["type"] == "thread" and key in ("p", "c", "d"):
        return _tell(state, row, key)
    elif detail["type"] == "thread" and key == "a":
        return _answer(state, row)
    elif detail["type"] == "thread" and key == "v":
        detail["unfold"] = not detail["unfold"]
    return None


def press(state, key, now):
    """One key. `key` is a character, or a name: UP, DOWN, LEFT, PGUP, PGDN, ENTER, ESC, BACKSPACE.
    Returns None, "quit", "reload", "fill" (the part of an agent's view now shown needs its text read), ("new",), ("roles",), ("start", role, folder), ("close", row), ("hide", row), ("focus", row), ("read", row), ("copy", text, what to say),
    ("tell", row, verb), ("rule", row, version, answer), ("beside", agent row), ("link", row, handle) or ("unlink", row)."""
    if state.confirm is not None:
        (_, results, *cancelled), state.confirm = state.confirm, None
        state.message = "" if key in results else (cancelled or ["cancelled: nothing sent"])[0]
        return results.get(key)
    if state.entry is not None:
        mark, text = state.entry
        if state.quick:
            state.message = ""  # what the view opened with is said until the first key
        if mark == "/" and key in ("UP", "DOWN"):
            visible = state.visible(now)
            if visible:
                at = state.index(visible) + (1 if key == "DOWN" else -1)
                state.selected = state.key(visible[max(0, min(at, len(visible) - 1))][0])
            return None
        if mark == "/" and (key == "RIGHT" or (key == "ENTER" and state.quick)):
            # The filter stays and the key acts on the selected row, as it does in the list.
            state.entry, state.quick = None, False
            return press(state, key, now)
        if key in ("ESC", "ENTER"):
            state.quick = False
        if key == "ESC":
            state.entry = None
            if mark == "/":
                state.filter = ""
        elif key == "ENTER":
            state.entry = None
            if mark == ":":
                state.detail = None
                if state.desk is not None:
                    leave_desk(state)
                return switch(state, text)
            if mark == "=":
                (row, version), state.answering = state.answering, None
                if not text.strip():
                    state.message = "cancelled: nothing sent"
                    return None
                return ("rule", row, version, text.strip())
            if mark == "@":
                role, state.starting = state.starting["role"], None
                if not text.strip():
                    state.message = "cancelled: nothing started"
                    return None
                return ("start", role, text.strip())
        elif key == "BACKSPACE":
            state.entry = (mark, text[:-1]) if text else None
        elif len(key) == 1 and key.isprintable():
            state.entry = (mark, text + key)
        if state.entry is None and mark == "=" and state.answering is not None:
            state.answering, state.message = None, "cancelled: nothing sent"
        if state.entry is None and mark == "@" and state.starting is not None:
            state.starting, state.message = None, "cancelled: nothing started"
        if state.entry and state.entry[0] == "/":
            state.filter = state.entry[1]  # the list narrows as it is typed
        if mark == "/":
            keep(state, now)
        return None
    if state.help:
        state.help = False
        return None
    state.message = ""
    again, state.again = state.again, None
    shifted, state.shifted = state.shifted, False
    if state.picking is not None:
        return _pick(state, key)
    if state.starting is not None:
        return _start(state, key)
    if state.linking is not None:
        return _link(state, key)
    if key == "RIGHT":
        key = "l"
    if key == ":":
        state.entry = (":", "")
        return None
    if state.detail is not None and (state.detail["type"] != "thread" or state.opened()):
        return _in_detail(state, key, again)
    state.detail = None
    if state.desk is not None:
        result = _in_desk(state, key)
        if result is not PASS:
            return result
    visible = state.visible(now)
    at = state.index(visible)
    row = visible[at][0] if visible else None
    if key in ("q",):
        return "quit"
    if key == "ESC":
        if state.filter:
            state.filter = ""
            keep(state, now)
            return None
        if state.kind == "threads" and state.only:
            state.only = None
            keep(state, now)
            return None
        return "quit"
    if key == "?":
        state.help = True
    elif key == "/":
        state.entry = ("/", state.filter)
    elif key == "r":
        return "reload"
    elif state.kind == "terminals" and key == "n":
        return ("new",)
    elif state.kind == "agents" and key == "n":
        return ("roles",)
    elif state.kind == "threads" and key == "g" and row is not None:
        return _go_now(state, row, shifted)
    elif key in ("j", "DOWN", "k", "UP", "g", "G") and visible:
        at = {"j": at + 1, "DOWN": at + 1, "k": at - 1, "UP": at - 1, "g": 0, "G": len(visible) - 1}[key]
        state.selected = state.key(visible[max(0, min(at, len(visible) - 1))][0])
    elif state.kind == "threads" and key == "f":
        state.only = None if state.only or row is None else row.get("handle")
        keep(state, now)
    elif row is None:
        pass
    elif state.kind == "threads" and key in ("ENTER", "l"):
        state.detail = {"type": "thread", "key": thread_key(row), "scroll": 0, "unfold": False}
    elif state.kind == "threads" and key == "y":
        return _copy(state, row)
    elif state.kind == "threads" and key in ("p", "c", "d"):
        return _tell(state, row, key)
    elif state.kind == "threads" and key == "a":
        return _answer(state, row)
    elif key == "ENTER":
        return _go(state, row)
    elif state.kind in ("agents", "terminals") and key == "d":
        return _close(state, row)
    elif state.kind == "agents" and key == "l" and row.get("handle"):
        open_desk(state, row["handle"])
        return "reload"
    elif state.kind == "terminals" and key == "L":
        link_with(state, row)
    elif state.kind == "terminals" and key == "u":
        if not row.get("linked_to"):
            state.message = "%s is linked to no agent" % (clean(row.get("dir") or row.get("title")) or "it")
            return None
        return ("unlink", row)
    elif state.kind in ("agents", "terminals") and key == "l":
        if not row.get("pane"):
            state.message = "%s has no pane to read (%s)" % (clean(row.get("handle") or row.get("title")) or "it", clean(row.get("state")))
            return None
        return ("read", row)
    return None


def keep(state, now):
    """After the filter changes: the selection stays if its row is still shown, else the first."""
    keys = [state.key(row) for row, _ in state.visible(now)]
    if state.selected not in keys:
        state.selected = keys[0] if keys else None


def show_screen(state, row, text):
    """Opens what a row's pane last showed, at its end."""
    state.detail = {"type": "screen", "row": row, "scroll": None,
                    "lines": [clean(line.rstrip()) for line in str(text or "").splitlines()] or ["(nothing on its screen)"]}


# ── drawing ──────────────────────────────────────────────────────────────────

FOOT = {
    "agents": "enter go to pane   l its view   n new agent   d close or remove   / filter   : kind   ? keys   q quit",
    "terminals": "enter go to it   n new terminal   l its screen   L link to an agent   u unlink   d close   / filter   : kind   ? keys   q quit",
    "desk": "tab next part   esc back   %s   / filter   ? keys   q quit",
    "link": "enter link it   j/k move   esc back",
    "threads": "enter open   g go   a answer   y copy   p printout   c discuss   d drop   f its agent only   / filter   : kind   ? keys   q quit",
    "thread": "a answer   y/Y copy   p printout   c discuss   d drop   enter go to pane   v versions   esc back",
    "pick": "enter copy it   j/k move   esc back",
    "start": "enter choose its folder   j/k move   esc back",
    "screen": "enter go to pane   r read again   j/k scroll   esc back",
}


def _foot(state, usual, width, height, lines):
    """Pads to the screen's height and puts the bottom line on: what is being typed, the message,
    or the keys."""
    while len(lines) < height - 1:
        lines.append(("", ""))
    if state.confirm is not None:
        foot = state.confirm[0]
    elif state.entry is not None and state.entry[0] == "=":
        row, version = state.answering
        foot = "%s@%d: %s" % (thread_name(row), version, state.entry[1])
    elif state.entry is not None and state.entry[0] == "@":
        foot = "start %s in (enter starts it, esc cancels): %s" % (clean(state.starting["role"]), state.entry[1])
    elif state.entry is not None:
        foot = state.entry[0] + state.entry[1]
        if state.quick:
            foot += "     " + (clean(state.message) or "type to filter   enter go to it   up/down move   right its view   esc for the keys")
    else:
        foot = clean(state.message) or usual
    plain = state.confirm is not None or state.entry is not None or state.message
    lines = lines[:max(height - 1, 0)] + [(foot[:width], "" if plain else "dim")]
    return lines[:height]


def _pick_screen(state, width, height):
    picking = state.picking
    room = max(height - 3, 0)
    at = picking["at"]
    top = max(0, at - room + 1) if at >= room else 0
    lines = [((":threads  %s  copy what?   %d of %d" % (picking["name"], at + 1, len(picking["pieces"])))[:width], "head"), ("", "")]
    for i, text in list(enumerate(picking["pieces"]))[top:top + room]:
        lines.append((("  " + clean(text))[:max(width, 0)], "selected" if i == at else ""))
    return _foot(state, FOOT["pick"], width, height, lines)


def _start_screen(state, width, height):
    starting = state.starting
    room = max(height - 3, 0)
    at = starting["at"]
    top = max(0, at - room + 1) if at >= room else 0
    lines = [((":agents  start an agent in which role?   %d of %d" % (at + 1, len(starting["roles"])))[:width], "head"), ("", "")]
    for i, role in list(enumerate(starting["roles"]))[top:top + room]:
        lines.append((("  " + clean(role))[:max(width, 0)], "selected" if i == at else ""))
    return _foot(state, FOOT["start"], width, height, lines)


def _link_screen(state, width, height):
    linking = state.linking
    room = max(height - 3, 0)
    at = linking["at"]
    top = max(0, at - room + 1) if at >= room else 0
    name = clean(linking["row"].get("dir") or linking["row"].get("title")) or "terminal"
    lines = [((":terminals  link %s to which agent?   %d of %d" % (name, at + 1, len(linking["handles"])))[:width], "head"), ("", "")]
    for i, handle in list(enumerate(linking["handles"]))[top:top + room]:
        lines.append((("  " + clean(handle))[:max(width, 0)], "selected" if i == at else ""))
    return _foot(state, FOOT["link"], width, height, lines)


def _desk_top(state, width):
    """An agent's view begins with the agent on one line, then its parts with the one shown marked."""
    row, handle = desk_agent(state) or {}, clean(state.desk["handle"])
    said = [clean(row.get("state")) or "not listed"]
    if row.get("pane"):
        said.append(clean(row.get("observed")))
    elif row:
        said.append("no session" if row.get("state") in ("idle", "orphan") else "no pane found")
    if len(desk_panes(state)) > 1:
        said.append("%d panes" % len(desk_panes(state)))
    role = clean(row.get("role"))
    bits = [":agents", handle, role if role != handle else "", ", ".join(b for b in said if b),
            clean(row.get("task")), clean(row.get("place")) if row.get("pane") else "",
            "/%s" % clean(state.filter) if state.filter else ""]
    shown, tabs = desk_part(state)[0], []
    for name, _, _, count, _, _ in desk_parts(state):
        label = name if count is None else "%s %d" % (name, count(state))
        tabs.append("[%s]" % label if name == shown else " %s " % label)
    return [("  ".join(b for b in bits if b)[:width], "head"), ("  ".join(tabs)[:width], "")]


def _desk_foot(state, row):
    keys = desk_part(state)[5]
    if desk_part(state)[1] == "threads" and (row or {}).get("kind") != "go":
        keys = keys.replace("g go   ", "")
    foot = FOOT["desk"] % keys
    if desk_part(state)[1] is None:
        foot = foot.replace("/ filter   ", "")
    return ("" if state.surface else "no surface: panes unknown   ") + foot


def _desk_text(state, width, height):
    """A part of an agent's view that is text: drawn from its end until it is scrolled."""
    desk, lines = state.desk, _desk_top(state, width)
    body = desk["lines"] or ["reading its screen"]
    state.room = room = max(height - len(lines) - 1, 1)
    last = max(len(body) - room, 0)
    state.top = top = last if desk["scroll"] is None else min(desk["scroll"], last)
    if desk["scroll"] is not None and top == last:
        desk["scroll"] = None  # at its end again: it follows what is read next
    lines += [(line[:max(width, 0)], "") for line in body[top:top + room]]
    return _foot(state, _desk_foot(state, None), width, height, lines)


def _detail_screen(state, now, width, height):
    detail = state.detail
    if detail["type"] == "thread":
        row = state.opened()
        title = ":threads  %s" % thread_name(row)
        body = thread_lines(row, now, width, detail["unfold"])
    else:
        row = detail["row"]
        title = ":%s  %s  its recent screen" % (state.kind, clean(row.get("handle") or row.get("title")) or "?")
        body = [(line[:max(width, 0)], "") for line in detail["lines"]]
    state.room = room = max(height - 2, 1)
    last = max(len(body) - room, 0)
    state.top = top = last if detail["scroll"] is None else min(detail["scroll"], last)
    detail["scroll"] = top
    where = "   %d-%d of %d" % (top + 1, min(top + room, len(body)), len(body)) if last else ""
    lines = [((title + where)[:width], "head")] + [(text[:max(width, 0)], style) for text, style in body[top:top + room]]
    return _foot(state, FOOT[detail["type"]], width, height, lines)


def screen(state, now, width, height):
    """The whole screen as [(text, style)], style one of "", "head", "selected", "dim"."""
    if state.help:
        lines = [((":%s  keys" % ("agents" if state.desk else state.kind))[:width], "head"), ("", "")] + [(("  %-16s %s" % pair)[:width], "") for pair in KEYS]
        return lines[:height]
    if state.picking is not None:
        return _pick_screen(state, width, height)
    if state.starting is not None:
        return _start_screen(state, width, height)
    if state.linking is not None:
        return _link_screen(state, width, height)
    if state.detail is not None and (state.detail["type"] != "thread" or state.opened()):
        return _detail_screen(state, now, width, height)
    if state.desk is not None and desk_part(state)[1] is None:
        return _desk_text(state, width, height)
    visible = state.visible(now)
    if state.desk is not None:
        count = ""
    elif state.filter:
        count = "%d of %d" % (len(visible), len(state.of_agent()))
    elif state.kind == "threads":
        groups = [row.get("group") for row in state.of_agent()]
        held, closed = groups.count("ruled") + groups.count("blocked"), groups.count("closed")
        count = "%d waiting on you" % groups.count("waiting") + (", %d ruled or blocked" % held if held else "") + (
            ", %d closed in the last 24 h" % closed if closed else "")
    else:
        count = "%d" % len(visible)
    title = ":%s  %s" % (state.kind, count)
    if state.kind == "threads" and state.only:
        title += "  only %s" % clean(state.only)
    if state.filter:
        title += "  /%s" % clean(state.filter)
    lines = [(title[:width], "head")] if state.desk is None else _desk_top(state, width)
    head, _, _, give = LISTS[state.kind]
    head, body = table(head, [cells for _, cells in visible], width, give)
    lines.append((head, "dim"))
    room = max(height - len(lines) - 1, 0)
    at = state.index(visible)
    top = max(0, min(at - room + 1, len(body) - room)) if at >= room else 0
    for i, text in list(enumerate(body))[top:top + room]:
        quiet = state.kind == "threads" and visible[i][0].get("group") != "waiting"
        lines.append((text, "selected" if i == at else "dim" if quiet else ""))
    if not body:
        nothing = {"agents": "no agents; n starts one", "threads": "nothing waits on you", "terminals": "no terminals; n opens one"}[state.kind]
        if state.desk is not None:
            nothing = desk_part(state)[4]
        elif state.kind == "threads" and state.only and not state.filter:
            nothing = "nothing from %s; f shows every agent" % clean(state.only)
        lines.append(("  nothing matches the filter" if state.filter and state.of_agent() else "  " + nothing, "dim"))
    usual = ("" if state.surface else "no surface: panes unknown   ") + FOOT[state.kind]
    if state.desk is not None:
        usual = _desk_foot(state, visible[at][0] if visible else None)
    return _foot(state, usual, width, height, lines)


NAMES = {curses.KEY_UP: "UP", curses.KEY_DOWN: "DOWN", curses.KEY_LEFT: "LEFT", curses.KEY_RIGHT: "RIGHT", curses.KEY_NPAGE: "PGDN",
         curses.KEY_PPAGE: "PGUP", curses.KEY_ENTER: "ENTER", 10: "ENTER", 13: "ENTER",
         27: "ESC", curses.KEY_BACKSPACE: "BACKSPACE", 127: "BACKSPACE", 8: "BACKSPACE", 9: "TAB", curses.KEY_BTAB: "BTAB"}


def key_of(got):
    """The key a read from the terminal stands for, or None. A character comes as text, so one
    outside ASCII arrives whole; a function key comes as a number and is a key only when named,
    never text."""
    if isinstance(got, int):
        return NAMES.get(got)
    if len(got) != 1:
        return None
    return NAMES.get(ord(got)) or (got if got >= " " else None)


def watch(check, late, wait=WATCH_S, clock=time.time, sleep=time.sleep):
    """Asks `check` until it gives (what was recorded, whether it is what was sent) or `wait`
    seconds pass. Returns what to say: an answer recorded other than as sent is marked."""
    until = clock() + wait
    while True:
        try:
            got = check()
        except Exception as exc:  # the answer was sent; say what couldn't be read
            return "sent; could not read what was recorded: %s" % clean(exc)
        if got:
            return got[0] if got[1] else "NOT AS SENT: %s" % got[0]
        if clock() >= until:
            return late
        sleep(0.2)


NOT_LISTED = 4  # what `run` returns when it was asked for one thread's card and the thread is not listed


def open_only(state, key):
    """Opens on one thread's card, for a caller that shows nothing else. False when it is not listed."""
    if not any(thread_key(row) == key for row in state.data["threads"]):
        return False
    state.detail = {"type": "thread", "key": key, "scroll": 0, "unfold": False}
    return True


def run(stdscr, load, focus, read, copy, tell, rule, kind="agents", paint_once=False, new=None, close=None, hide=None,
        roles=None, start=None, link=None, unlink=None, beside=None, quick=False, desk=None, message="", thread=None):
    curses.curs_set(0)
    try:
        curses.use_default_colors()
    except curses.error:
        pass
    curses.set_escdelay(25)
    styles = {"": 0, "head": curses.A_BOLD, "selected": curses.A_REVERSE, "dim": curses.A_DIM}
    state = State(kind)
    if desk and kind == "agents":
        open_desk(state, desk)
    else:
        state.message = message
        if quick:
            state.entry, state.quick = ("/", ""), True
    stdscr.timeout(RELOAD_S * 1000)

    def reload():
        try:
            state.loaded(load("desk" if state.desk else state.kind), time.time())
        except Exception as exc:  # the view stays up and says what failed
            state.message = "could not load: %s" % clean(exc)
        fill()

    def fill():
        row = desk_wants(state)
        if row is not None:
            desk_filled(state, *(read(row) if row.get("pane") else (None, "no session runs in it")))

    def paint():
        height, width = stdscr.getmaxyx()
        stdscr.erase()
        for y, (text, style) in enumerate(screen(state, time.time(), width - 1, height)):
            try:
                stdscr.addstr(y, 0, text, styles[style])
            except curses.error:
                pass
        stdscr.refresh()

    reload()
    if thread and not open_only(state, thread):
        return NOT_LISTED
    while True:
        if thread and state.detail is None:  # the card was left: there is no list under it here
            return 0
        paint()
        if paint_once:
            return 0
        try:
            got = stdscr.get_wch()
        except curses.error:  # the timer
            if state.entry is None and not state.help and state.picking is None and state.starting is None and state.linking is None:
                reload()
            continue
        key = key_of(got)
        if key is None:
            continue
        result = press(state, key, time.time())
        if result == "quit":
            return 0
        if result == "reload":
            reload()
        elif result == "fill":
            fill()
        elif result and result[0] == "new":
            why = new() if new else "nothing here can open a terminal"
            if not why:
                return 0
            state.message = why
        elif result and result[0] == "roles":
            start_with(state, roles() if roles else [])
        elif result and result[0] == "beside":
            why = beside(result[1]) if beside else "nothing here can open a terminal"
            if not why:
                return 0
            state.message = why
        elif result and result[0] == "link":
            why = link(result[1], result[2]) if link else "nothing here can link a terminal"
            reload()
            state.message = why or "linked to %s" % clean(result[2])
        elif result and result[0] == "unlink":
            why = unlink(result[1]) if unlink else "nothing here can unlink a terminal"
            reload()
            state.message = why or "unlinked from %s: it is yours alone again" % clean(result[1].get("linked_to"))
        elif result and result[0] == "start":
            state.message = "starting %s" % clean(result[1])
            paint()
            why = start(result[1], result[2]) if start else "nothing here can start an agent"
            if not why:
                return 0
            state.message = why
        elif result and result[0] == "close":
            row = result[1]
            why = close(row) if close else "nothing here can close a pane"
            reload()
            state.message = why or "closed %s" % (clean(row.get("handle") or row.get("title")) or "it")
        elif result and result[0] == "hide":
            row = result[1]
            why = hide(row) if hide else "nothing here can take a row off the list"
            reload()
            state.message = why or "%s is off the list until a session runs in it" % clean(row.get("handle"))
        elif result and result[0] == "focus":
            why = focus(result[1])
            if not why:
                return 0
            state.message = why
        elif result and result[0] == "read":
            text, why = read(result[1])
            if why:
                state.message = why
            else:
                show_screen(state, result[1], text)
        elif result and result[0] == "copy":
            state.message = copy(result[1]) or result[2]
        elif result and result[0] == "tell":
            said = tell(result[1], result[2])
            reload()
            state.message = said
        elif result and result[0] == "rule":
            said, check, late = rule(result[1], result[2], result[3])
            if check:
                state.message = "%s; watching for the ruling" % said
                paint()
                said = watch(check, late)
            reload()
            state.message = said


def main(load, focus, read, copy, tell, rule, kind="agents", paint_once=False, new=None, close=None, hide=None,
         roles=None, start=None, link=None, unlink=None, beside=None, quick=False, desk=None, message="", thread=None):
    if kind not in KINDS:
        raise ValueError("no kind called %s; there is: %s" % (kind, ", ".join(KINDS)))
    locale.setlocale(locale.LC_ALL, "")  # so the terminal's characters are read whole
    return curses.wrapper(run, load, focus, read, copy, tell, rule, kind, paint_once, new, close, hide, roles, start,
                          link, unlink, beside, quick, desk, message, thread)
