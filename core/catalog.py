"""Resolve roles advertised by local harness adapters. Discovery never calls launch."""
from collections import Counter
from dataclasses import dataclass
import os
import re
from typing import Optional

from threads import Refused

KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


def key(value):
    return isinstance(value, str) and KEY.fullmatch(value)


def capabilities(values):
    if not isinstance(values, (list, tuple, set, frozenset)) or not all(map(key, values)):
        raise Refused("invalid role capabilities")
    return frozenset(values)


@dataclass(frozen=True)
class Entry:
    source: Optional[str]
    role: str
    adapter: object
    revision: Optional[str] = None
    profile: str = "native"
    required: frozenset = frozenset()
    missing: frozenset = frozenset()

    @property
    def selector(self):
        return self.source + ":" + self.role if self.source else self.role


def valid_revision(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and bool(value.strip()) and value.isprintable()


def entry(adapter, item):
    source = getattr(adapter, "NAME", None)
    if isinstance(item, str):
        item = {"role": item}
    if not isinstance(item, dict) or item.keys() - {"role", "revision", "requires", "profile"} or not key(item.get("role")):
        raise Refused("invalid role entry from %s" % (source or "unnamed harness"))
    revision = item.get("revision")
    if revision is not None and not valid_revision(revision):
        raise Refused("invalid role revision")
    profile = item.get("profile", "native")
    if not key(profile):
        raise Refused("invalid role profile")
    required = capabilities(item.get("requires", []))
    offered = capabilities(getattr(adapter, "CAPABILITIES", []))
    return Entry(source, item["role"], adapter, revision, profile, required, required - offered)


def discover(mods):
    found = {}
    sources = set()
    for adapter in mods:
        if not callable(getattr(adapter, "launch", None)) or not callable(getattr(adapter, "roles", None)):
            continue
        source = getattr(adapter, "NAME", None)
        if source is not None:
            if not key(source) or source in sources:
                raise Refused("invalid or duplicate harness name")
            sources.add(source)
        items = adapter.roles(os.environ)
        if items is None:
            continue
        if not isinstance(items, (list, tuple)):
            raise Refused("expected a list of roles")
        for item in items:
            row = entry(adapter, item)
            if row.selector in found:
                raise Refused("duplicate role selector " + row.selector)
            found[row.selector] = row
    return sorted(found.values(), key=lambda row: (row.role, row.selector))


def selectors(rows):
    counts = Counter(row.role for row in rows)
    if any(not row.source and counts[row.role] > 1 for row in rows):
        raise Refused("a shared role needs named harnesses")
    return [row.selector if counts[row.role] > 1 else row.role for row in rows]


def select(mods, selector, previous=None):
    rows = discover(mods)
    if previous:
        matches = [row for row in rows if row.source == previous and row.role == selector]
    else:
        matches = [row for row in rows if selector in (row.role, row.selector)]
    if not matches:
        if previous and any(row.role == selector for row in rows):
            raise Refused("%s no longer offers %s; refusing to switch harnesses" % (previous, selector))
        raise Refused("no harness here has a role called %s" % selector)
    if len(matches) > 1:
        raise Refused("ambiguous role %s; choose %s" % (selector, " or ".join(row.selector for row in matches)))
    chosen = matches[0]
    if chosen.missing:
        raise Refused("%s lacks %s" % (chosen.selector, ", ".join(sorted(chosen.missing))))
    return chosen
