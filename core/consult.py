"""Private local mailboxes. Hold the index lock through the mailbox commit."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess

import index
import threads
from threads import Refused

HELPER = Path(__file__).resolve().parents[1] / ".boxstep-bin" / "consult"


def parse(args):
    parser = argparse.ArgumentParser(prog="boxstep consult")
    commands = parser.add_subparsers(dest="kind", required=True)
    commands.add_parser("receive")
    for kind in ("send", "show", "ack", "reply", "complete", "cancel"):
        cmd = commands.add_parser(kind)
        if kind == "send":
            cmd.add_argument("to")
            cmd.add_argument("--thread", metavar="N@V")
        cmd.add_argument("conversation")
        if kind not in ("send", "show"):
            cmd.add_argument("message")
        if kind == "complete":
            cmd.add_argument("--artifact", action="append")
    return parser.parse_args(args)


def participants(idx, sid, actor):
    workspace = idx["sessions"][sid].get("workspace")
    if not workspace:
        raise Refused("consultations require a named workspace")
    root = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    try:
        policy = json.loads((Path(root) / "boxstep/consultations.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Refused("configure permitted participants in boxstep/consultations.json") from error
    allowed = policy.get(workspace) if isinstance(policy, dict) else None
    if not isinstance(allowed, list) or not all(isinstance(h, str) for h in allowed):
        raise Refused("no participant list for this workspace")

    members = workspace_members(idx, workspace, allowed)
    if actor not in members:
        raise Refused("instance not permitted here")
    return workspace, members


def workspace_members(idx, workspace, allowed):
    def belongs(handle):
        writer = index.writer(idx, handle)
        record = idx["sessions"][writer] if writer else idx["instances"].get(handle, {})
        return record.get("workspace") == workspace

    return {h for h in allowed if isinstance(h, str) and belongs(h)}


def link_status(owner, ref):
    if not ref:
        return None
    if not re.fullmatch(r"[1-9][0-9]*@[1-9][0-9]*", ref):
        raise Refused("expected thread N@V")
    number, version = ref.split("@")
    if not threads.HANDLE.fullmatch(owner):
        return "missing"
    thread = threads.state_of(owner)["threads"].get(number)
    if not thread:
        return "missing"
    if str(threads.current(thread)["n"]) != version:
        return "stale"
    return "current" if threads.is_open(thread) else "closed"


def apply(doc, action):
    try:
        result = subprocess.run([HELPER], input=json.dumps({"conversation": doc, "action": action}),
                                capture_output=True, encoding="utf-8", timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Refused("consultation helper unavailable, see README") from error
    if result.returncode:
        raise Refused(result.stderr.strip() or "consultation refused")
    return json.loads(result.stdout)


def exchange(db, workspace, members, actor, args, text):
    db.execute("""CREATE TABLE IF NOT EXISTS conversations (
        workspace TEXT, id TEXT, requester TEXT, recipient TEXT, body TEXT,
        PRIMARY KEY (workspace, id))""")
    query = "SELECT body FROM conversations WHERE workspace=? AND (requester=? OR recipient=?)"
    params = (workspace, actor, actor)
    if args.kind == "receive":
        pending = []
        for (body,) in db.execute(query + " ORDER BY rowid", params):
            doc = json.loads(body)
            if {doc["requester"], doc["recipient"]} <= members:
                for message in doc["messages"]:
                    if message["to"] == actor and not message["acknowledged"]:
                        pending.append({"conversation": doc["id"], "message": message,
                                        "requester": doc["requester"], "thread": doc.get("thread"),
                                        "thread_status": link_status(doc["requester"], doc.get("thread"))})
        return {"messages": pending}

    cid = args.conversation
    row = db.execute(query + " AND id=?", (*params, cid)).fetchone()
    doc = json.loads(row[0]) if row else {}
    if row and not {doc["requester"], doc["recipient"]} <= members:
        raise Refused("unavailable consultation")
    if args.kind == "send":
        if args.to not in members:
            raise Refused("recipient not permitted here")
        if args.thread is not None and not row:
            status = link_status(actor, args.thread)
            if status != "current":
                raise Refused("thread is " + (status or "missing"))
        action = {"kind": "send", "id": cid, "to": args.to, "thread": args.thread}
    elif not row:
        raise Refused("unavailable consultation")
    elif args.kind == "show":
        return dict(doc, thread_status=link_status(doc["requester"], doc.get("thread")))
    else:
        action = {"kind": args.kind, "id": args.message, "artifacts": getattr(args, "artifact", None)}

    updated = apply(doc, dict(action, actor=actor, text=text))
    if updated != doc:
        body = json.dumps(updated)
        if row:
            db.execute("UPDATE conversations SET body=? WHERE workspace=? AND id=?", (body, workspace, cid))
        else:
            try:
                db.execute("INSERT INTO conversations VALUES (?,?,?,?,?)", (workspace, cid, actor, args.to, body))
            except sqlite3.IntegrityError as error:
                raise Refused("unavailable consultation") from error
    return updated


def command(args, sid, text):
    # Reject malformed input before Go's JSON decoder can replace invalid
    # code points and make distinct retries appear identical.
    try:
        text.encode("utf-8")
    except UnicodeError as error:
        raise Refused("expected UTF-8 message text") from error
    with index.changing() as idx:
        if not sid or sid not in idx["sessions"]:
            raise Refused("an indexed writer is required")
        actor = index.require_writer(idx, sid)
        workspace, members = participants(idx, sid, actor)
        return persist(workspace, members, actor, args, text)


def persist(workspace, members, actor, args, text):
    """Caller holds the index lock and has checked grants and writer identity."""
    folder = Path(index.STATE_DIR) / "consultations"
    try:
        folder.mkdir(mode=0o700, exist_ok=True)
        with closing(sqlite3.connect(folder / "v1.sqlite3")) as db, db:
            return exchange(db, workspace, members, actor, args, text)
    except (OSError, sqlite3.Error, ValueError) as error:
        raise Refused("could not access consultation storage") from error


def view_policy():
    root = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(root) / "boxstep/consultation-view.json"


def requesters(policy):
    """Read the separate operator grant once per overview or send attempt."""
    grants = json.loads(policy.with_name("consultation-request.json").read_text(encoding="utf-8"))
    views = json.loads(policy.read_text(encoding="utf-8"))
    allowed = json.loads(policy.with_name("consultations.json").read_text(encoding="utf-8"))
    if not isinstance(grants, dict) or not isinstance(views, list) or not isinstance(allowed, dict):
        raise ValueError("invalid consultation settings")
    result = set()
    for workspace, names in grants.items():
        members = allowed.get(workspace)
        if workspace in views and all(isinstance(group, list) and all(isinstance(h, str) for h in group)
                                      for group in (members, names)):
            result.update((workspace, h) for h in set(names).intersection(members))
    return result


def targets(idx, policy, handle):
    """Read-only picker data. A visible peer is never a grant to send."""
    sid = index.writer(idx, handle)
    if not sid:
        return None
    workspaces = json.loads(policy.read_text(encoding="utf-8"))
    if not isinstance(workspaces, list) or idx["sessions"][sid].get("workspace") not in workspaces:
        return None
    try:
        workspace, members = participants(idx, sid, handle)
    except Refused:
        return None
    peers = [{"handle": peer, "running": index.writer(idx, peer) is not None}
             for peer in sorted(members - {handle})]
    return {"version": 1, "workspace": workspace, "requester": handle, "targets": peers}


def review(idx, policy, key=None):
    """Operator projection. Recheck both grants and workspace on every read."""
    import hashlib

    workspaces = json.loads(policy.read_text(encoding="utf-8"))
    allowed = json.loads(policy.with_name("consultations.json").read_text(encoding="utf-8"))
    if not isinstance(workspaces, list) or not isinstance(allowed, dict):
        raise ValueError("invalid review policy")
    db_path = Path(index.STATE_DIR) / "consultations/v1.sqlite3"
    if not db_path.is_file():
        return []
    rows = []
    with closing(sqlite3.connect(db_path.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
        for workspace in dict.fromkeys(w for w in workspaces if isinstance(w, str)):
            handles = allowed.get(workspace)
            if not isinstance(workspace, str) or not isinstance(handles, list):
                continue
            members = workspace_members(idx, workspace, handles)
            for cid, owner, peer, body in db.execute(
                    "SELECT id, requester, recipient, body FROM conversations WHERE workspace=? ORDER BY rowid DESC",
                    (workspace,)):
                if owner not in members or peer not in members:
                    continue
                token = hashlib.sha256(json.dumps([workspace, cid]).encode()).hexdigest()[:32]
                if key is not None and key != token:
                    continue
                doc = json.loads(body)
                messages = doc["messages"]
                state = {"complete": "completed", "cancel": "cancelled"}.get(messages[-1]["kind"], "open")
                row = dict(key=token, id=cid, workspace=workspace, requester=owner, recipient=peer,
                           state=state, count=len(messages),
                           delivery="acknowledged" if messages[0]["acknowledged"] else "queued")
                if key is not None:
                    return dict(row, version=1, messages=messages, thread=doc.get("thread"),
                                thread_status=link_status(owner, doc.get("thread")))
                rows.append(row)
    return rows
