"""Operator composer in a temporary host terminal. Never type into a harness."""
import argparse
import secrets

import consult
import index
from threads import Refused


def snapshot(idx, policy, handle):
    sid = index.writer(idx, handle)
    if not sid or (idx["sessions"][sid].get("workspace"), handle) not in consult.requesters(policy):
        raise Refused("Request unavailable. Check workspace access and the active writer.")
    menu = consult.targets(idx, policy, handle)
    if not menu:
        raise Refused("Request unavailable. Check consultation permissions.")
    return menu["workspace"], {name: index.writer(idx, name) for name in
                               [handle] + [peer["handle"] for peer in menu["targets"]]}


def submit(policy, handle, peer, before, question, cid):
    with index.changing() as idx:
        workspace, writers = snapshot(idx, policy, handle)
        old_workspace, previous = before
        if (workspace != old_workspace or peer == handle or
                any(not writers.get(name) or writers[name] != previous.get(name) for name in (handle, peer))):
            raise Refused("Participants changed. Reopen the picker.")
        args = argparse.Namespace(kind="send", conversation=cid, to=peer, thread=None)
        return consult.persist(workspace, set(writers), handle, args, "[Operator request] " + question)


def compose(handle):
    policy = consult.view_policy()
    before = snapshot(index.read(), policy, handle)
    workspace, writers = before
    peers = [name for name in writers if name != handle]
    if not all(name.isprintable() for name in [workspace, *writers]):
        raise Refused("Invalid workspace or participant name.")
    print("Request consultation · %s · %s" % (workspace, handle))
    if not peers:
        raise Refused("No permitted teammates in this workspace.")
    for n, name in enumerate(peers, 1):
        print("  %d  %s  %s" % (n, name, "running" if writers[name] else "offline"))
    while True:
        choice = input("Teammate number (Enter cancels): ").strip()
        if not choice:
            return
        if choice in [str(n) for n in range(1, len(peers) + 1)]:
            peer = peers[int(choice) - 1]
            if writers[peer]:
                break
        print("Choose a running teammate.")
    question = input("Question (Enter cancels): ").strip()
    if not question:
        return
    if not question.isprintable():
        raise Refused("Use a single line of printable text.")
    print("Pending approval · %s → %s\n%s" % (handle, peer, question))
    if input("Send? [y/N] ").strip().lower() != "y":
        return
    cid = "req-" + secrets.token_hex(8)
    submit(policy, handle, peer, before, question, cid)
    print("Queued for %s · %s" % (peer, cid))
    print("Waiting for mailbox pickup. Follow replies under either agent.")
    input("Enter to return ")


def run(handle):
    try:
        compose(handle)
    except (ValueError, OSError, Refused) as error:
        print("Request failed:", error if isinstance(error, Refused) else "check consultation settings")
        input("Enter to return ")
        return 3
    else:
        return 0
