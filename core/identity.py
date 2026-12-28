"""Bind a local Git attribution to an instance. The Go helper owns YAML and exec."""
import argparse
import json
import os
import re
import subprocess

import index
import threads

HELPER = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), ".boxstep-bin", "identity")


def config():
    root = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.abspath(os.path.join(root, "boxstep", "identities.yaml"))


def query(command, *args):
    try:
        result = subprocess.run([HELPER, command, config(), *args], capture_output=True, text=True)
    except OSError as e:
        raise threads.Refused("identity helper unavailable; build it with Go (see README)") from e
    if result.returncode:
        raise threads.Refused(result.stderr.strip() or "could not resolve identity")
    return json.loads(result.stdout)


def binding(selection):
    return {key: selection[key] for key in ("ref", "revision")}


def resolve(folder, saved=None, explicit=None):
    if explicit == "":
        raise threads.Refused("empty identity")
    if not os.path.lexists(config()):
        if saved or explicit:
            raise threads.Refused("missing identities.yaml")
        return {"origin": "inherited"}
    selection = query("resolve", os.path.realpath(folder), explicit or (saved or {}).get("ref", ""))
    if saved and not explicit:
        selection["origin"] = "instance"
    if saved:
        selection["confirmation_required"] = binding(selection) != saved
    return selection


def prepare(plan, saved=None, explicit=None):
    """Validate before the host ends a writer. Pass references only, never the full environment."""
    chosen = resolve(plan["folder"], saved, explicit)
    if chosen.get("confirmation_required"):
        raise threads.Refused("identity changed; run boxstep identity preview " + plan["handle"])
    if chosen.get("ref"):
        plan["run"] = [HELPER, "exec", config(), chosen["ref"], chosen["revision"], *plan["run"]]
        plan["identity"] = dict(binding(chosen), origin=chosen["origin"])
    return plan


def record(idx, event):
    """Markers are observations, never evidence of a grant. Don't rebind an existing instance."""
    sid = event["session_id"]
    session = idx["sessions"].get(sid)
    if not session or event.get("source") == "prompt":
        return
    ref = os.environ.get("BOXSTEP_GIT_IDENTITY", "")
    rev = os.environ.get("BOXSTEP_GIT_REVISION", "")
    session.pop("git_identity", None)
    if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", ref) and re.fullmatch(r"[0-9a-f]{64}", rev):
        seen = {"ref": ref, "revision": rev}
        session["git_identity"] = seen
        handle = session.get("instance")
        if handle and index.writer(idx, handle) == sid:
            idx["instances"][handle].setdefault("git_identity", seen)


def instance(idx, handle):
    if handle not in idx["instances"]:
        raise threads.Refused("unknown instance " + handle)
    return idx["instances"][handle]


def command(argv, caller):
    parser = argparse.ArgumentParser(prog="boxstep identity")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list")
    preview = commands.add_parser("preview")
    preview.add_argument("handle", nargs="?")
    preview.add_argument("--in", dest="folder")
    preview.add_argument("--identity")
    commands.add_parser("status").add_argument("handle")
    apply = commands.add_parser("set")
    apply.add_argument("handle")
    apply.add_argument("name")
    apply.add_argument("--confirm", required=True, metavar="REVISION")
    args = parser.parse_args(argv)
    if args.action == "list":
        return query("list") if os.path.lexists(config()) else []
    if args.action == "set":
        if caller:
            raise threads.Refused("only the operator can set an identity")
        chosen = resolve(".", explicit=args.name)
        if chosen["revision"] != args.confirm:
            raise threads.Refused("revision does not match; preview again")
        with index.changing() as idx:
            instance(idx, args.handle)["git_identity"] = binding(chosen)
        return {"next_launch": binding(chosen)}
    if args.action == "preview" and not args.handle:
        return resolve(args.folder or ".", explicit=args.identity)
    idx = index.read()
    agent = instance(idx, args.handle)
    saved = agent.get("git_identity")
    if args.action == "status":
        sid = index.writer(idx, args.handle)
        observed = idx["sessions"][sid].get("git_identity") if sid else None
        status = "inactive" if not sid else "unverified" if not observed else "reported"
        return {"binding": saved, "session": sid, "observed": observed, "status": status}
    if args.folder:
        parser.error("choose a handle or --in")
    workspace = idx.get("workspaces", {}).get(agent.get("workspace")) or {}
    last = idx["sessions"].get(index.last_session(idx, args.handle)) or {}
    folder = workspace.get("folder") or last.get("folder")
    if not folder and not (saved or args.identity):
        raise threads.Refused("no known workspace folder")
    return resolve(folder or ".", saved, args.identity)
