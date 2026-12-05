#!/usr/bin/env python3
"""Build the herdr-inbox cache from a decision-inbox query saved with out_dir.

Usage:
  herdr-inbox-ingest [--source NAME] <out_dir>            out_dir holds decisions/<slug>.json
  herdr-inbox-ingest [--source NAME] <out_dir> --empty    the query returned zero cards
  herdr-inbox-ingest [--source NAME] --error "<message>"  the query failed
  herdr-inbox-ingest --agent NAME --stdin                 an agent's whole Waiting on you list: a JSON
                                                          list of its open items on stdin, [] when none
                                                          are open. Writes the source agent-NAME.
  herdr-inbox-ingest --agent NAME --list                  reads only: prints the agent's open items as
                                                          that same JSON list, and the next free number
                                                          on stderr.
  herdr-inbox-ingest --agent NEW --adopt OLD              a session renamed from OLD to NEW: moves OLD's
                                                          items and its numbering to NEW, and retires
                                                          OLD. Refused when NEW already has open items.

--list is how a session learns its list: the open items it must send again
unchanged, and the number its next item takes. To add an item, pipe --list
through jq into --stdin.

An agent list's ids are its item numbers. Ingest holds the numbering rule
rather than trusting the agent's memory: a new number must be above every
number the list has used (its high water), and an open item's content may not
change under its number. Either refusal exits 3 and names the next free number.
The cache records the writing session's CLAUDE_CODE_SESSION_ID, so the pane can
tell a list written by an earlier session. Agent lists never notify.

Without --source the cache is ~/.cache/herdr-inbox, as the coordinator has
always written it. With --source it is ~/.cache/herdr-inbox/NAME, one folder
per inbox, such as personal. The pane shows every source it finds. See CARD.md.

Reads local files and writes the cache only. It never reaches the inbox or the
network. Card content is copied as data and never executed. Standard library
only.

The query is expected to return open cards only. Ingest learns that a card
closed by comparing with its previous cards.json: a card that was open there
and is now closed, or missing from the query, is stamped closed_seen_at at
that moment. It is kept for 24 hours from the stamp, then dropped. The stamp
belongs to ingest. Card time fields such as answered_at are not used for it.
A card that comes back open loses its stamp.

Renaming a session would orphan its list: the numbering lives in the agent-<name> folder, so the new
name would start at #1 and reuse numbers the operator has seen. --adopt moves the list instead. The
old folder keeps only retired.json, which names the new list, so the pane stops showing it, and
--stdin and --list under the old name are refused and point at the new one.
"""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

CACHE_DIR = os.path.join(
    os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "herdr-inbox"
)
CONFIG = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "herdr-inbox", "config.json"
)
SLUG = re.compile(r"[A-Za-z0-9_\-.~:@+]{1,200}")
# A source names a folder under the cache. answers/ is the default source's own.
SOURCE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
RESERVED = {"answers"}
MAX_FILE_BYTES = 1 << 20
CLOSED_FOR_S = 24 * 3600
STAMP = "closed_seen_at"


def parse_time(iso):
    if not iso or not isinstance(iso, str):
        return None
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.timestamp()


def iso_at(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_open(card):
    return (card.get("status") or "open") == "open" and STAMP not in card


def merge(previous, current, now):
    """The cards to cache, given the last cache and this query.

    Open cards in the query are kept as they are. A card that was open in the
    last cache and is now closed or missing is stamped closed now. A card
    already stamped keeps its stamp until it is 24 hours old. A closed card
    never seen open is dropped.
    """
    prev = {c["id"]: c for c in previous}
    out, seen = [], set()
    for card in current:
        card.pop(STAMP, None)  # the stamp is ingest's own; the query cannot set it
        seen.add(card["id"])
        if is_open(card):
            out.append(card)
            continue
        before = prev.get(card["id"])
        if before is None:
            continue
        stamp = before.get(STAMP) if not is_open(before) else iso_at(now)
        if stamp:
            card[STAMP] = stamp
            out.append(card)
    for card in previous:
        if card["id"] in seen:
            continue
        if is_open(card):
            card = dict(card)
            card[STAMP] = iso_at(now)
        if card.get(STAMP):
            out.append(card)
    return [c for c in out if is_open(c) or (parse_time(c.get(STAMP)) or 0) >= now - CLOSED_FOR_S]


def cache_for(source):
    return os.path.join(CACHE_DIR, source) if source else CACHE_DIR


def read_previous(cache):
    """Cards from the last cache, or None when there is no readable cache."""
    try:
        with open(os.path.join(cache, "cards.json")) as f:
            cards = json.load(f).get("cards", [])
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(cards, list):
        return None
    return [c for c in cards if isinstance(c, dict) and isinstance(c.get("id"), str) and SLUG.fullmatch(c["id"])]


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_atomic(cache, name, doc):
    os.makedirs(cache, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=cache, prefix="." + name)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(doc, f, indent=1)
        os.replace(tmp, os.path.join(cache, name))
    except BaseException:
        os.unlink(tmp)
        raise


def read_cards(out_dir, empty):
    """Load decisions/<slug>.json from out_dir. Refuses symlinks and anything not a plain file."""
    root = os.path.realpath(out_dir)
    st = os.lstat(out_dir)
    if not stat.S_ISDIR(st.st_mode):
        raise SystemExit("not a directory (or a symlink): %s" % out_dir)
    folder = os.path.join(root, "decisions")
    try:
        st = os.lstat(folder)
    except FileNotFoundError:
        if empty:
            return []
        raise SystemExit("no decisions/ in %s; pass --empty only when the query returned zero cards" % out_dir)
    if not stat.S_ISDIR(st.st_mode):
        raise SystemExit("decisions is not a directory (or is a symlink)")

    cards = []
    for entry in sorted(os.listdir(folder)):
        path = os.path.join(folder, entry)
        st = os.lstat(path)
        slug = entry[:-5] if entry.endswith(".json") else None
        if not stat.S_ISREG(st.st_mode) or not slug or not SLUG.fullmatch(slug):
            raise SystemExit("unexpected entry, refusing: %s" % entry)
        if st.st_size > MAX_FILE_BYTES:
            raise SystemExit("card file too large: %s" % entry)
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd) as f:
            card = json.load(f)
        if not isinstance(card, dict):
            raise SystemExit("card is not an object: %s" % entry)
        card["id"] = slug
        cards.append(card)
    if not cards and not empty:
        raise SystemExit("decisions/ is empty; pass --empty only when the query returned zero cards")
    return cards


AGENT_PREFIX = "agent-"
NUMBER = re.compile(r"[1-9][0-9]{0,8}")


class Refused(Exception):
    """An agent list that breaks the numbering rule. Nothing is written."""


def read_high_water(cache):
    try:
        with open(os.path.join(cache, "cards.json")) as f:
            hw = json.load(f).get("high_water")
    except (OSError, ValueError, AttributeError):
        return 0
    return hw if isinstance(hw, int) and hw > 0 else 0


def check_numbering(previous, current, high_water):
    """Returns the new high water, or raises Refused.

    A number open in the last list may come again only with the same content.
    Any other number must be above the high water: numbers are never reused.
    """
    prev_open = {c["id"]: c for c in previous if is_open(c)}
    top = max([high_water] + [int(c["id"]) for c in previous if NUMBER.fullmatch(c["id"])])
    next_free = top + 1
    for card in current:
        before = prev_open.get(card["id"])
        if before is not None:
            if {k: v for k, v in before.items() if k != STAMP} != card:
                raise Refused("#%s changed while open: close it and give the new content #%d" % (card["id"], next_free))
        elif int(card["id"]) <= top:
            raise Refused("#%s was already used: new items take #%d or above" % (card["id"], next_free))
    return max([top] + [int(c["id"]) for c in current])


def read_stdin_cards(text, numbered=False):
    """Cards from a JSON list on stdin. Each needs an id that is a valid slug, a number when numbered; ids must not repeat."""
    if len(text.encode()) > MAX_FILE_BYTES:
        raise SystemExit("stdin too large")
    try:
        cards = json.loads(text)
    except ValueError as e:
        raise SystemExit("stdin is not JSON: %s" % e)
    if not isinstance(cards, list):
        raise SystemExit("stdin must be a JSON list of cards; [] when none are open")
    seen = set()
    for card in cards:
        if not isinstance(card, dict):
            raise SystemExit("a card is not an object")
        card_id = card.get("id")
        if not isinstance(card_id, str) or not SLUG.fullmatch(card_id):
            raise SystemExit("card id missing or invalid: %r" % (card_id,))
        if numbered and not NUMBER.fullmatch(card_id):
            raise SystemExit("an agent list's ids are item numbers, as strings such as \"3\": %r" % (card_id,))
        if card_id in seen:
            raise SystemExit("card id repeats: %s" % card_id)
        seen.add(card_id)
    return cards


def next_free(cache, cards):
    """The number a new item in an agent list takes."""
    return max([read_high_water(cache)] + [int(c["id"]) for c in cards if NUMBER.fullmatch(c["id"])]) + 1


RETIRED = "retired.json"


def item_text_hash(card):
    """The hash of an item's headline, in the form ledger-check compares a grant's `Said:` in (#28)."""
    text = str(card.get("question") or card.get("action") or "")
    text = re.sub(r"\s+", " ", text.strip().strip('"\u201c\u201d').strip()).casefold()
    return hashlib.sha256(text.encode()).hexdigest()


def read_item_hashes(cache):
    try:
        with open(os.path.join(cache, "cards.json")) as f:
            hashes = json.load(f).get("item_hashes")
    except (OSError, ValueError, AttributeError):
        return {}
    return hashes if isinstance(hashes, dict) else {}


def keep_hashes(hashes, cards):
    """Every item a list has held keeps its hash for good, so an answer by number stays checkable
    after the item closes and drops out of the list."""
    out = dict(hashes)
    for c in cards:
        if NUMBER.fullmatch(c["id"]):
            out.setdefault(c["id"], item_text_hash(c))
    return out


def retired_to(cache):
    """The name a retired agent list moved to, or None."""
    try:
        with open(os.path.join(cache, RETIRED)) as f:
            return json.load(f).get("adopted_by")
    except (OSError, ValueError, AttributeError):
        return None


def adopt(new, old):
    """Move agent list OLD to NEW: its cards, its high water, and its retirement. Returns an exit code."""
    new_cache, old_cache = cache_for(AGENT_PREFIX + new), cache_for(AGENT_PREFIX + old)
    if new == old:
        print("--adopt needs a different old name", file=sys.stderr)
        return 2
    moved = retired_to(old_cache)
    if moved:
        print("%s was already adopted by %s" % (old, moved), file=sys.stderr)
        return 3 if moved != new else 0
    old_cards = read_previous(old_cache)
    if old_cards is None:
        print("%s has no list to adopt" % old, file=sys.stderr)
        return 1
    try:
        with open(os.path.join(new_cache, "cards.json")) as f:
            new_doc = json.load(f)
    except (OSError, ValueError):
        new_doc = {}
    new_cards = read_previous(new_cache) or []
    if any(is_open(c) for c in new_cards) and new_doc.get("adopted_from") != old:
        print("refused, nothing written: %s already has open items; close them first" % new, file=sys.stderr)
        return 3
    high_water = max([read_high_water(old_cache), read_high_water(new_cache)]
                     + [int(c["id"]) for c in old_cards + new_cards if NUMBER.fullmatch(c["id"])])
    hashes = keep_hashes({**read_item_hashes(new_cache), **read_item_hashes(old_cache)}, old_cards)
    write_atomic(new_cache, "cards.json", {
        "written_at": now_iso(), "writer": AGENT_PREFIX + new, "high_water": high_water, "item_hashes": hashes,
        "session_id": os.environ.get("CLAUDE_CODE_SESSION_ID") or None,
        "adopted_from": old, "cards": old_cards})
    write_atomic(old_cache, RETIRED, {"adopted_by": new, "at": now_iso(), "high_water": high_water})
    for name in ("cards.json", "last_error.json"):
        try:
            os.unlink(os.path.join(old_cache, name))
        except FileNotFoundError:
            pass
    n_open = sum(1 for c in old_cards if is_open(c))
    print("herdr-inbox %s%s: adopted %d open from %s, next free #%d" % (
        AGENT_PREFIX, new, n_open, old, high_water + 1))
    return 0


def list_agent(cache):
    """Print the open items as the JSON list --stdin takes, and the list's state on stderr."""
    path = os.path.join(cache, "cards.json")
    try:
        with open(path) as f:
            doc = json.load(f)
    except FileNotFoundError:
        doc = {}
    except (OSError, ValueError) as e:
        print("cannot read %s: %s" % (path, e), file=sys.stderr)
        return 1
    if not isinstance(doc, dict):
        print("cannot read %s: not an object" % path, file=sys.stderr)
        return 1
    previous = read_previous(cache) or []
    items = [c for c in previous if is_open(c)]
    print(json.dumps(items, indent=1))
    print("open %d, next free #%d, written %s by session %s" % (
        len(items), next_free(cache, previous), doc.get("written_at") or "never",
        doc.get("session_id") or "unknown"), file=sys.stderr)
    return 0


def notify(new_cards, source=""):
    """Raise one herdr notification for new cards, when config.json sets notify to true."""
    try:
        with open(CONFIG) as f:
            enabled = json.load(f).get("notify") is True
    except (OSError, ValueError, AttributeError):
        enabled = False
    if not enabled or not new_cards:
        return
    first = new_cards[0]
    body = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(first.get("question") or first.get("action") or ""))[:200]
    title = "Inbox%s: %d new card%s" % (" (%s)" % source if source else "", len(new_cards), "" if len(new_cards) == 1 else "s")
    herdr = os.environ.get("HERDR_BIN_PATH")
    if not herdr or not os.access(herdr, os.X_OK):
        herdr = shutil.which("herdr") or os.path.expanduser("~/.local/bin/herdr")
    try:
        subprocess.run([herdr, "notification", "show", title, "--body", body, "--sound", "request"],
                       capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass  # a notification is best effort; the cache is already written


def main(argv):
    source, agent = "", False
    if argv[:1] == ["--agent"]:
        name = AGENT_PREFIX + argv[1] if len(argv) > 1 else ""
        if SOURCE.fullmatch(name) and len(argv) == 4 and argv[2] == "--adopt" \
                and SOURCE.fullmatch(AGENT_PREFIX + argv[3]):
            return adopt(argv[1], argv[3])
        moved = retired_to(cache_for(name)) if SOURCE.fullmatch(name) else None
        if moved:
            print("this list was renamed to %s: use --agent %s" % (moved, moved), file=sys.stderr)
            return 3
        if SOURCE.fullmatch(name) and argv[2:] == ["--list"]:
            return list_agent(cache_for(name))
        if not SOURCE.fullmatch(name) or argv[2:] != ["--stdin"]:
            print("usage: --agent NAME --stdin, --list or --adopt OLD, where NAME is your session's name: lowercase letters, digits,"
                  " - and _, up to %d characters" % (32 - len(AGENT_PREFIX)), file=sys.stderr)
            return 2
        source, agent, argv = name, True, argv[2:]
    elif argv[:1] == ["--source"]:
        if len(argv) < 2 or not SOURCE.fullmatch(argv[1]) or argv[1] in RESERVED or argv[1].startswith(AGENT_PREFIX):
            print("--source takes a name of lowercase letters, digits, - and _, not answers or agent-*", file=sys.stderr)
            return 2
        source, argv = argv[1], argv[2:]
    cache = cache_for(source)
    if len(argv) == 2 and argv[0] == "--error":
        write_atomic(cache, "last_error.json", {"at": now_iso(), "message": argv[1][:500]})
        return 0
    if agent:
        current = read_stdin_cards(sys.stdin.read(), numbered=True)
    elif len(argv) not in (1, 2) or (len(argv) == 2 and argv[1] != "--empty"):
        print(__doc__, file=sys.stderr)
        return 2
    else:
        current = read_cards(argv[0], len(argv) == 2)

    now = datetime.now(timezone.utc).timestamp()
    previous = read_previous(cache)
    doc = {"written_at": now_iso(), "writer": source or "coordinator"}
    if agent:
        try:
            doc["high_water"] = check_numbering(previous or [], current, read_high_water(cache))
        except Refused as e:
            print("refused, nothing written: %s" % e, file=sys.stderr)
            return 3
        doc["session_id"] = os.environ.get("CLAUDE_CODE_SESSION_ID") or None
        doc["item_hashes"] = keep_hashes(read_item_hashes(cache), current)
    cards = merge(previous or [], current, now)
    seen = None if previous is None else {c["id"] for c in previous}
    doc["cards"] = cards
    write_atomic(cache, "cards.json", doc)
    try:
        os.unlink(os.path.join(cache, "last_error.json"))
    except FileNotFoundError:
        pass
    if seen is not None and not agent:
        notify([c for c in cards if is_open(c) and c["id"] not in seen], source)
    n_open = sum(1 for c in cards if is_open(c))
    print("herdr-inbox%s: cached %d open, %d closed in the last 24h%s" % (
        " " + source if source else "", n_open, len(cards) - n_open,
        ", next free #%d" % (doc["high_water"] + 1) if agent else ""))
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
