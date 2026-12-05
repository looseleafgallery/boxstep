"""boxstep ui: one full-screen view of boxstep's kinds, a list at a time.

  :agents    every instance and every agent pane; enter goes to its pane

Keys: j/k or the arrows move, g/G jump to the ends, enter goes to the pane, / filters,
: switches kind, r reloads, ? shows the keys, esc goes back, q quits.

This file draws and reads keys. It is given two functions by its caller: `load()` returns what
`boxstep agents --json` prints, and `focus(row)` shows a row's pane and returns None or why it
couldn't. It names no surface and no harness, and writes nothing.
Text from the store and the surface is data: it is cleaned before display and never executed.

Standard library only.
"""
import curses
import re
import time
from datetime import datetime, timezone

KINDS = ("agents",)
LATER = {"threads": "the :threads view isn't built yet"}
RELOAD_S = 2  # the surface is asked again this often; stands in for subscribing to its changes
KEYS = [
    ("j / k, arrows", "move"),
    ("g / G", "first / last"),
    ("enter", "go to the agent's pane"),
    ("/", "filter this list; enter keeps it, esc clears it"),
    (":", "switch kind: agents"),
    ("r", "reload now"),
    ("?", "these keys"),
    ("esc", "back: close this, clear the filter, then quit"),
    ("q", "quit"),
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
        self.rows = []        # the kind's rows, as loaded
        self.surface = None
        self.filter = ""
        self.selected = None  # the key of the selected row
        self.entry = None     # (":" or "/", text typed so far) while a line is being typed
        self.help = False
        self.message = ""

    def visible(self, now):
        """[(row, cells)] the filter lets through."""
        shown = [(row, agent_cells(row, now)) for row in self.rows]
        return [(row, cells) for row, cells in shown if matches(cells, self.filter)]

    def index(self, visible):
        keys = [agent_key(row) for row, _ in visible]
        return keys.index(self.selected) if self.selected in keys else 0

    def loaded(self, data, now):
        """Takes a fresh load. The selection stays on the same row while that row exists, else
        on the row now at its place."""
        before = self.index(self.visible(now))
        self.rows = list((data or {}).get("agents") or [])
        self.surface = (data or {}).get("surface")
        visible = self.visible(now)
        keys = [agent_key(row) for row, _ in visible]
        if self.selected not in keys:
            self.selected = keys[min(before, len(keys) - 1)] if keys else None


def switch(state, name):
    """`:name`. Returns "quit" for :q."""
    name = name.strip().lstrip(":").casefold()
    if name in ("q", "quit"):
        return "quit"
    found = [k for k in KINDS if name and k.startswith(name)]
    if found:
        state.kind, state.message = found[0], ""
    elif name:
        later = [k for k in LATER if k.startswith(name)]
        state.message = LATER[later[0]] if later else "no kind called %s; there is: %s" % (clean(name), ", ".join(KINDS))
    return None


def press(state, key, now):
    """One key. `key` is a character, or a name: UP, DOWN, ENTER, ESC, BACKSPACE.
    Returns None, "quit", "reload" or ("focus", row)."""
    if state.entry is not None:
        mark, text = state.entry
        if key == "ESC":
            state.entry = None
            if mark == "/":
                state.filter = ""
        elif key == "ENTER":
            state.entry = None
            if mark == ":":
                return switch(state, text)
        elif key == "BACKSPACE":
            state.entry = (mark, text[:-1]) if text else None
        elif len(key) == 1 and key.isprintable():
            state.entry = (mark, text + key)
        if state.entry and state.entry[0] == "/":
            state.filter = state.entry[1]  # the list narrows as it is typed
        if mark == "/":
            keep(state, now)
        return None
    if state.help:
        state.help = False
        return None
    state.message = ""
    visible = state.visible(now)
    at = state.index(visible)
    if key in ("q",):
        return "quit"
    if key == "ESC":
        if state.filter:
            state.filter = ""
            keep(state, now)
            return None
        return "quit"
    if key == "?":
        state.help = True
    elif key == ":":
        state.entry = (":", "")
    elif key == "/":
        state.entry = ("/", state.filter)
    elif key == "r":
        return "reload"
    elif key in ("j", "DOWN", "k", "UP", "g", "G") and visible:
        at = {"j": at + 1, "DOWN": at + 1, "k": at - 1, "UP": at - 1, "g": 0, "G": len(visible) - 1}[key]
        state.selected = agent_key(visible[max(0, min(at, len(visible) - 1))][0])
    elif key == "ENTER" and visible:
        row = visible[at][0]
        if not row.get("pane"):
            name = clean(row.get("handle") or row.get("title")) or "it"
            state.message = ("%s isn't shown in a pane boxstep can find" % name if row.get("state") in ("live", "contended")
                             else "%s has no pane to go to (%s)" % (name, clean(row.get("state"))))
            return None
        return ("focus", row)
    return None


def keep(state, now):
    """After the filter changes: the selection stays if its row is still shown, else the first."""
    keys = [agent_key(row) for row, _ in state.visible(now)]
    if state.selected not in keys:
        state.selected = keys[0] if keys else None


# ── drawing ──────────────────────────────────────────────────────────────────

def screen(state, now, width, height):
    """The whole screen as [(text, style)], style one of "", "head", "selected", "dim"."""
    visible = state.visible(now)
    count = "%d" % len(visible) if not state.filter else "%d of %d" % (len(visible), len(state.rows))
    title = ":%s  %s" % (state.kind, count)
    if state.filter:
        title += "  /%s" % clean(state.filter)
    lines = [(title[:width], "head")]
    if state.help:
        lines += [("", "")] + [("  %-16s %s" % pair, "") for pair in KEYS]
        return lines[:height]
    head, body = table(AGENT_HEAD, [cells for _, cells in visible], width)
    lines.append((head, "dim"))
    room = max(height - 3, 0)
    at = state.index(visible)
    top = max(0, min(at - room + 1, len(body) - room)) if at >= room else 0
    for i, text in list(enumerate(body))[top:top + room]:
        lines.append((text, "selected" if i == at else ""))
    if not body:
        lines.append(("  nothing matches the filter" if state.rows else "  no agents", "dim"))
    while len(lines) < height - 1:
        lines.append(("", ""))
    if state.entry is not None:
        foot = state.entry[0] + state.entry[1]
    else:
        foot = clean(state.message) or (
            "enter go to pane   / filter   : kind   ? keys   q quit" + ("" if state.surface else "   (no surface: panes unknown)"))
    lines = lines[:max(height - 1, 0)] + [(foot[:width], "" if state.entry is not None or state.message else "dim")]
    return lines[:height]


NAMES = {curses.KEY_UP: "UP", curses.KEY_DOWN: "DOWN", curses.KEY_ENTER: "ENTER", 10: "ENTER", 13: "ENTER",
         27: "ESC", curses.KEY_BACKSPACE: "BACKSPACE", 127: "BACKSPACE", 8: "BACKSPACE"}


def run(stdscr, load, focus, kind="agents", paint_once=False):
    curses.curs_set(0)
    try:
        curses.use_default_colors()
    except curses.error:
        pass
    curses.set_escdelay(25)
    styles = {"": 0, "head": curses.A_BOLD, "selected": curses.A_REVERSE, "dim": curses.A_DIM}
    state = State(kind)
    stdscr.timeout(RELOAD_S * 1000)

    def reload():
        try:
            state.loaded(load(), time.time())
        except Exception as exc:  # the view stays up and says what failed
            state.message = "could not load: %s" % clean(exc)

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
    while True:
        paint()
        if paint_once:
            return 0
        code = stdscr.getch()
        if code == -1:  # the timer
            if state.entry is None and not state.help:
                reload()
            continue
        if code == curses.KEY_RESIZE:
            continue
        key = NAMES.get(code) or (chr(code) if 32 <= code < 0x110000 else None)
        if key is None:
            continue
        result = press(state, key, time.time())
        if result == "quit":
            return 0
        if result == "reload":
            reload()
        elif result:
            why = focus(result[1])
            if not why:
                return 0
            state.message = why


def main(load, focus, kind="agents", paint_once=False):
    if kind not in KINDS:
        raise ValueError(LATER.get(kind) or "no kind called %s; there is: %s" % (kind, ", ".join(KINDS)))
    return curses.wrapper(run, load, focus, kind, paint_once)
