"""Local named launch presets. Only the operator edits the roster."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import tempfile

import binding
import catalog
import identity
from threads import Refused


def path():
    return Path(identity.config()).with_name("roster.json")


def validate(name, spec):
    if not catalog.key(name) or len(name) > 63:
        raise Refused("expected a member name of 1-63 characters")
    if not isinstance(spec, dict) or spec.keys() - {"selector", "identity"}:
        raise Refused("invalid roster entry for " + name)
    selector = spec.get("selector")
    if not isinstance(selector, str) or selector.count(":") != 1 or not all(map(catalog.key, selector.split(":"))):
        raise Refused("expected HARNESS:ROLE for " + name)
    if "identity" in spec and not catalog.key(spec["identity"]):
        raise Refused("invalid identity for " + name)


def read():
    try:
        members = json.loads(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise Refused("cannot read roster.json: " + str(error)) from error
    if not isinstance(members, dict):
        raise Refused("expected a roster.json object")
    for name, spec in members.items():
        validate(name, spec)
    return members


def get(members, name):
    if name not in members:
        raise Refused("unknown roster member " + name)
    return members[name]


def command(args, caller, mods):
    parser = argparse.ArgumentParser(prog="boxstep roster")
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("list", "show", "set", "remove"):
        p = sub.add_parser(action)
        if action != "list":
            p.add_argument("name")
        if action == "set":
            p.add_argument("selector", metavar="HARNESS:ROLE")
            p.add_argument("--identity")
        p.add_argument("--json", action="store_true", help="JSON is the default")
    opt = parser.parse_args(args)
    if opt.action == "list":
        return read()
    if opt.action == "show":
        return get(read(), opt.name)
    if caller:
        raise Refused("only the operator can edit the roster")
    if opt.action == "set":
        spec = {"selector": opt.selector}
        if opt.identity is not None:
            spec["identity"] = opt.identity
        validate(opt.name, spec)
        catalog.select(mods, opt.selector)
        if opt.identity:
            identity.resolve(".", explicit=opt.identity)
    target = path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            members = read()
            if opt.action == "remove":
                get(members, opt.name)
                del members[opt.name]
            else:
                members[opt.name] = spec
            with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False) as tmp:
                json.dump(members, tmp, sort_keys=True, indent=2)
                tmp.write("\n")
            os.replace(tmp.name, target)
            return members
    except OSError as error:
        raise Refused("cannot update roster: " + str(error)) from error


def extend(result, rows):
    available = {row.selector: row for row in rows}
    for name, spec in sorted(read().items()):
        row = available.get(spec["selector"])
        if not row or row.missing:
            continue
        result["roles"].append("@" + name)
        result["fingerprints"].append(binding.fingerprint([spec, binding.describe(row)]))
