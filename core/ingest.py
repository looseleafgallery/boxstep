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

An agent's list is its instance's open threads, which boxstep keeps (see
docs/agent-model.md). The three --agent forms are kept for the sessions that
use them. A session that boxstep has indexed reads and writes its own
instance's list, whatever NAME it gives; any other caller gets the instance
whose handle is NAME. The numbering rule holds as before: a new number must be
above every number the list has used, and an open item's content may not change
under its number. Either refusal exits 3 and names the next free number. Agent
lists never notify. agent-<handle>/cards.json in the cache is a view boxstep
derives for the pane; nothing else writes it.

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

A renamed session keeps its instance and so its list: --adopt from an indexed session does nothing
and exits 0. From any other caller it moves OLD's open items and numbering to NEW, as it always did;
OLD's folder then keeps only retired.json, which names the new list.
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import threads  # noqa: E402

CACHE_DIR = os.path.join(
    os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "herdr-inbox"
)
CONFIG = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "herdr-inbox", "config.json"
)
SLUG = re.compile(r"[A-Za-z0-9_\-.~:@+]{1,200}")
# A source names a folder under the cache. answers/ is the default source's own.
# A dot is allowed after the first character: an instance's handle can be `dev.2`.
SOURCE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,31}")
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


RETIRED = "retired.json"


def item_text_hash(card):
    """The hash of an item's headline, in the form a recorded answer is compared with."""
    return threads.text_hash(card)


def retired_to(cache):
    """The name a retired agent list moved to, or None."""
    try:
        with open(os.path.join(cache, RETIRED)) as f:
            return json.load(f).get("adopted_by")
    except (OSError, ValueError, AttributeError):
        return None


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
    source = ""
    if argv[:1] == ["--agent"]:
        name = argv[1] if len(argv) > 1 else ""
        usable = bool(SOURCE.fullmatch(AGENT_PREFIX + name)) and "." not in name
        ok = usable and (argv[2:] in (["--list"], ["--stdin"]) or (
            len(argv) == 4 and argv[2] == "--adopt" and SOURCE.fullmatch(AGENT_PREFIX + argv[3])))
        if not ok:
            print("usage: --agent NAME --stdin, --list or --adopt OLD, where NAME is your session's name: lowercase letters, digits,"
                  " - and _, up to %d characters" % (32 - len(AGENT_PREFIX)), file=sys.stderr)
            return 2
        import boxstep  # the list is the instance's threads; boxstep keeps them
        return boxstep.agent_list(name, argv[2:])
    if argv[:1] == ["--source"]:
        if len(argv) < 2 or not SOURCE.fullmatch(argv[1]) or argv[1] in RESERVED or argv[1].startswith(AGENT_PREFIX):
            print("--source takes a name of lowercase letters, digits, - and _, not answers or agent-*", file=sys.stderr)
            return 2
        source, argv = argv[1], argv[2:]
    cache = cache_for(source)
    if len(argv) == 2 and argv[0] == "--error":
        write_atomic(cache, "last_error.json", {"at": now_iso(), "message": argv[1][:500]})
        return 0
    if len(argv) not in (1, 2) or (len(argv) == 2 and argv[1] != "--empty"):
        print(__doc__, file=sys.stderr)
        return 2
    else:
        current = read_cards(argv[0], len(argv) == 2)

    now = datetime.now(timezone.utc).timestamp()
    previous = read_previous(cache)
    doc = {"written_at": now_iso(), "writer": source or "coordinator"}
    cards = merge(previous or [], current, now)
    seen = None if previous is None else {c["id"] for c in previous}
    doc["cards"] = cards
    write_atomic(cache, "cards.json", doc)
    try:
        os.unlink(os.path.join(cache, "last_error.json"))
    except FileNotFoundError:
        pass
    if seen is not None:
        notify([c for c in cards if is_open(c) and c["id"] not in seen], source)
    n_open = sum(1 for c in cards if is_open(c))
    print("herdr-inbox%s: cached %d open, %d closed in the last 24h" % (
        " " + source if source else "", n_open, len(cards) - n_open))
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
