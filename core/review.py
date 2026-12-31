"""Operator-driven, bounded review of a local feature branch."""
import argparse
from contextlib import closing
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys

import index
from threads import Refused


def parse(argv):
    parser = argparse.ArgumentParser(prog="boxstep review")
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("start", help="implement a task, or review existing commits with --base")
    start.add_argument("task")
    start.add_argument("--base", help="start by reviewing BASE..HEAD instead of implementing")
    start.add_argument("--max-revisions", type=int, default=2, help="automatic fixes after review (default 2)")
    commands.add_parser("status", help="show the latest run in this worktree")
    for action in ("retry", "approve", "cancel", "show"):
        cmd = commands.add_parser(action)
        cmd.add_argument("id")
        if action == "approve":
            cmd.add_argument("commit", help="full reviewed commit ID")
            cmd.add_argument("--accept-findings", action="store_true")
    return parser.parse_args(argv)


def git(*args):
    result = subprocess.run(["git", *args], capture_output=True, text=True)
    if result.returncode:
        raise Refused("Git check failed: " + result.stderr.strip())
    return result.stdout.strip()


def commit(ref):
    return git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}")


def checkout(run, changed=False):
    if git("symbolic-ref", "--short", "HEAD") != run["branch"]:
        raise Refused("return to the original branch")
    head = commit("HEAD")
    if git("status", "--porcelain", "--untracked-files=normal"):
        raise Refused("worktree must be clean; inspect any partial edits")
    if changed:
        if head == run["head"] or git("merge-base", run["head"], head) != run["head"]:
            raise Refused("expected a new commit descending from the previous head")
        if git("rev-list", "--merges", run["head"] + ".." + head):
            raise Refused("unexpected merge in implementation")
        if git("rev-parse", run["head"] + "^{tree}") == git("rev-parse", head + "^{tree}"):
            raise Refused("implementation made no file changes")
        if not git("diff", "--name-only", run["base"], head, "--"):
            raise Refused("empty review scope")
    elif head != run["head"]:
        raise Refused("HEAD moved since the last checkpoint")
    return head


class Cancelled(Exception):
    pass


class Store:
    """One run at a time per worktree. Never hold a database transaction over a turn."""
    def __init__(self, db, root):
        self.db = db
        self.root = root
        self.previous = None
        db.execute("""CREATE TABLE IF NOT EXISTS runs (
            root TEXT, id TEXT PRIMARY KEY, body TEXT NOT NULL)""")

    def load(self, key=None):
        row = self.db.execute("""SELECT body FROM runs WHERE root=? AND (? IS NULL OR id=?)
                                 ORDER BY rowid DESC LIMIT 1""", (self.root, key, key)).fetchone()
        self.previous = row[0] if row else None
        return json.loads(self.previous) if row else None

    def save(self, run):
        body = json.dumps(run)
        with self.db:
            if self.previous is None:
                self.db.execute("INSERT INTO runs VALUES (?,?,?)", (self.root, run["id"], body))
            else:
                updated = self.db.execute("UPDATE runs SET body=? WHERE id=? AND body=?",
                                          (body, run["id"], self.previous))
                if not updated.rowcount:
                    raise Cancelled
        self.previous = body

    def check(self, run):
        if not self.db.execute("SELECT 1 FROM runs WHERE id=? AND body=?",
                               (run["id"], self.previous)).fetchone():
            raise Cancelled


def invoke(store, run, argv, prompt):
    store.check(run)
    env = dict(os.environ, BOXSTEP_REVIEW_RUN=run["id"])
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, env=env, start_new_session=True) as child:
        try:
            while True:
                try:
                    output, _ = child.communicate(prompt, timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    prompt = None
                    store.check(run)
        except BaseException:
            try:
                os.killpg(child.pid, signal.SIGTERM)
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise
        if child.returncode:
            detail = ": " + output.strip()[-1000:] if output.strip() else ""
            raise Refused(f"{argv[0]} exited with status {child.returncode}{detail}")
        return output.strip()


def validate(answer):
    if not isinstance(answer, dict) or set(answer) != {"verdict", "findings"}:
        raise Refused("invalid review response")
    items = answer["findings"]
    if (not isinstance(items, list) or not all(isinstance(x, str) and x.strip() for x in items)
            or answer["verdict"] != ("changes_requested" if items else "clean")):
        raise Refused("inconsistent review findings")


def drive(store, run, implement, inspect):
    def call(argv, prompt):
        return invoke(store, run, argv, prompt)

    try:
        while run["state"] == "running":
            phase = run["phase"]
            print(f"Review {run['id']} · {phase} · {run['revisions']}/{run['max_revisions']} revisions",
                  file=sys.stderr, flush=True)
            checkout(run)
            if phase in ("implement", "revise"):
                summary = implement(run, call)
                head = checkout(run, changed=True)
                run["implementations"].append({"commit": head, "summary": summary})
                run["head"] = head
                if phase == "revise":
                    run["revisions"] += 1
                run["phase"] = "review"
            else:
                answer = inspect(run, call)
                validate(answer)
                checkout(run)
                run["reviews"].append(dict(answer, commit=run["head"]))
                if not answer["findings"]:
                    run["state"] = "awaiting_approval"
                elif run["revisions"] >= run["max_revisions"]:
                    run["state"] = "limit_reached"
                else:
                    run["phase"] = "revise"
            store.save(run)
    except (OSError, ValueError, Refused, KeyboardInterrupt) as error:
        run["state"] = "cancelled" if isinstance(error, KeyboardInterrupt) else "failed"
        run["errors"].append({"phase": run["phase"], "message": str(error) or "interrupted"})
        store.save(run)


def preflight(implement, inspect, needs_writer):
    for adapter in ([inspect, implement] if needs_writer else [inspect]):
        if not shutil.which(adapter.REVIEW_BINARY):
            raise Refused(f"{adapter.REVIEW_BINARY} is missing from PATH")


def begin(args, store, implement, inspect):
    if not args.task.strip() or args.max_revisions < 0:
        raise Refused("provide a task and a nonnegative revision limit")
    current = store.load()
    if current and current["state"] not in ("approved", "cancelled"):
        raise Refused("finish or cancel the current run " + current["id"])
    branch = git("symbolic-ref", "--short", "HEAD")
    if branch in ("main", "master"):
        raise Refused("use a feature branch")
    head = commit("HEAD")
    base = commit(args.base) if args.base is not None else head
    run = dict(version=1, id=secrets.token_hex(8), task=args.task, branch=branch,
               base=base, head=head, max_revisions=args.max_revisions, revisions=0,
               phase="review" if args.base is not None else "implement", state="running",
               implementer=implement.NAME, reviewer=inspect.NAME, started=index.now_iso(),
               implementations=[], reviews=[], errors=[])
    checkout(run)
    if args.base is not None and (git("merge-base", base, head) != base or
                                  not git("diff", "--name-only", base, head, "--")):
        raise Refused("base must be an ancestor with a nonempty diff")
    preflight(implement, inspect, args.base is None or args.max_revisions > 0)
    store.previous = None
    store.save(run)
    return run


def approve(run, args):
    if run["state"] not in ("awaiting_approval", "limit_reached") or args.commit != run["head"]:
        raise Refused("approval requires the exact reviewed commit")
    if run["state"] == "limit_reached" and not args.accept_findings:
        raise Refused("unresolved findings require --accept-findings")
    if not sys.stdin.isatty():
        raise Refused("approval requires an interactive terminal")
    checkout(run)
    print(json.dumps(run["reviews"][-1], indent=2), file=sys.stderr)
    print("Type approve to record approval of " + run["head"] + ": ", file=sys.stderr, end="", flush=True)
    if sys.stdin.readline().strip() != "approve":
        raise Refused("approval declined")
    checkout(run)
    run["approval"] = dict(commit=run["head"], at=index.now_iso(),
                           accepted_findings=run["state"] == "limit_reached")
    run["state"] = "approved"


def execute(args, store, mods, lock):
    if args.action in ("start", "retry"):
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused("a review runner is already active")
        implement = next((m for m in mods if hasattr(m, "implement_review")), None)
        inspect = next((m for m in mods if hasattr(m, "inspect_review")), None)
        if not implement or not inspect:
            raise Refused("missing review adapter")
    if args.action == "start":
        run = begin(args, store, implement, inspect)
    else:
        run = store.load(getattr(args, "id", None))
        if not run:
            raise Refused("no matching run in this worktree")
        if args.action in ("status", "show"):
            return run
        if args.action == "cancel":
            if run["state"] in ("approved", "cancelled"):
                raise Refused("run already closed")
            run["state"] = "cancelled"
            store.save(run)
            return run
        if args.action == "approve":
            approve(run, args)
            store.save(run)
            return run
        if run["state"] not in ("failed", "running"):
            raise Refused("only failed or interrupted work can be retried")
        if (implement.NAME, inspect.NAME) != (run["implementer"], run["reviewer"]):
            raise Refused("review adapters changed")
        checkout(run)
        preflight(implement, inspect, run["phase"] != "review" or run["revisions"] < run["max_revisions"])
        run["state"] = "running"
        store.save(run)
    drive(store, run, implement.implement_review, inspect.inspect_review)
    return run


def command(argv, mods, caller):
    args = parse(argv)
    if caller or os.environ.get("BOXSTEP_REVIEW_RUN"):
        raise Refused("review commands are for the operator")
    root = git("rev-parse", "--show-toplevel")
    os.chdir(root)
    folder = Path(index.STATE_DIR) / "reviews"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = hashlib.sha256(os.fsencode(root)).hexdigest()
    with closing(sqlite3.connect(folder / "v1.sqlite3")) as db, (folder / key).open("a") as lock:
        store = Store(db, root)
        try:
            run = execute(args, store, mods, lock)
        except Cancelled:
            raise Refused("run changed or cancelled; check review status")
    print(json.dumps(run, indent=2))
    if args.action in ("start", "retry"):
        if run["state"] in ("failed", "cancelled"):
            print(json.dumps(run["errors"][-1]), file=sys.stderr)
            return 3
        print(f"Inspect with git diff {run['base']} {run['head']} --", file=sys.stderr)
        if run["state"] == "limit_reached":
            print("Revision limit reached. Review the remaining findings before deciding.", file=sys.stderr)
        else:
            print(f"To approve, run boxstep review approve {run['id']} {run['head']}", file=sys.stderr)
    return 0
