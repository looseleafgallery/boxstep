"""Resolve inert role snapshots. Only local adapters describe harness capabilities."""
import hashlib
import json
import os
import stat

import catalog
from threads import Refused

LIMIT = 1024 * 1024


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Refused("duplicate portable field")
    return result


def load(path):
    # Avoid blocking on a FIFO even when the file changes between lookup and open.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise Refused("expected a regular role file")
            raw = stream.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise Refused("portable role exceeds 1 MiB")
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except (OSError, ValueError, RecursionError) as error:
        raise Refused("cannot read portable role JSON") from error


def fields(value, *keys):
    if not isinstance(value, dict) or value.keys() != set(keys):
        raise Refused("invalid portable fields")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def revision(text):
    if not isinstance(text, str) or not text.strip():
        raise Refused("expected nonempty portable text")
    try:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()
    except UnicodeError as error:
        raise Refused("invalid portable text") from error


def resolve(path, profile, harness, mods):
    return resolve_data(load(path), profile, harness, mods)


def resolve_data(data, profile, harness=None, mods=None):
    """Validate and fingerprint the exact snapshot an adapter will consume."""
    fields(data, "version", "role", "instructions", "standards", "requires", "profiles")
    if type(data["version"]) is not int or data["version"] != 1 or not catalog.key(data["role"]):
        raise Refused("invalid portable version or role")
    profiles = data["profiles"]
    if not isinstance(profiles, dict) or profile not in profiles:
        raise Refused("missing portable profile")
    for name, options in profiles.items():
        fields(options, "model", "effort")
        if not all(map(catalog.key, (name, options["model"], options["effort"]))):
            raise Refused("invalid portable profile")
    if not isinstance(data["standards"], list) or not isinstance(data["requires"], list):
        raise Refused("expected portable standards and requirements lists")
    standards = {}
    for item in data["standards"]:
        fields(item, "name", "text")
        name = item["name"]
        if not catalog.key(name) or name in standards:
            raise Refused("invalid or duplicate standard")
        standards[name] = revision(item["text"])
    required = catalog.capabilities(data["requires"])
    result = {"version": 1, "role": data["role"], "role_revision": revision(data["instructions"]),
              "standards": [{"name": k, "revision": v} for k, v in standards.items()],
              "profile": profile, "defaults": profiles[profile], "requires": sorted(required)}
    result["revision"] = digest(result)
    if harness is not None:
        matches = [m for m in mods() if getattr(m, "NAME", None) == harness and callable(getattr(m, "launch", None))]
        if len(matches) != 1 or not catalog.key(harness):
            raise Refused("expected one named harness")
        missing = required - catalog.capabilities(getattr(matches[0], "CAPABILITIES", []))
        if missing:
            raise Refused(harness + " lacks " + ", ".join(sorted(missing)))
        result["harness"] = harness
    return result
