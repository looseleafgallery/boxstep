"""A launch is a read-only plan. Only a registered writer can establish a binding."""
import hashlib
import json
import os
import re
import secrets
import shutil

import catalog
import index
from threads import Refused


def describe(row):
    if not row.source:
        raise Refused("a bound launch requires a named harness")
    revision = row.revision
    if hasattr(row.adapter, "role_revision"):
        try:
            revision = row.adapter.role_revision(os.environ, row.role)
        except OSError as error:
            raise Refused("cannot read definition for " + row.selector) from error
    if revision is not None and not catalog.valid_revision(revision):
        raise Refused("invalid role revision")
    return {"source": row.source, "role": row.role, "harness": row.adapter.NAME,
            "profile": row.profile, "revision": revision, "requires": sorted(row.required)}


def fingerprint(binding):
    return hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()


def resolve(mods, idx, handle):
    instance = idx["instances"][handle]
    saved = instance.get("binding")
    last = idx["sessions"].get(index.last_session(idx, handle)) or {}
    previous = saved["harness"] if saved else last.get("harness")
    return catalog.select(mods, instance["role"], previous=previous)


def prepare(plan, selected, saved, bound, expected=None, member=None, spec=None):
    if not bound and not saved:
        return plan
    current = describe(selected)
    if expected is not None and expected != fingerprint([spec, current] if spec else current):
        raise Refused("role changed; reopen the role picker")
    if saved and current != saved:
        raise Refused("binding changed; run boxstep binding " + plan["handle"] + " --json")
    if not bound:
        return plan
    if not shutil.which(plan["run"][0]):
        raise Refused(os.path.basename(plan["run"][0]) + " could not be run")
    # This envelope goes to this process only. No shared pending slot, argv, or secrets in the store.
    receipt = {"id": secrets.token_hex(16), "handle": plan["handle"], "binding": current}
    if member:
        receipt["member"] = plan["member"] = member
    plan["binding"] = current
    plan["run"] = ["/usr/bin/env", "BOXSTEP_LAUNCH=" + json.dumps(receipt, separators=(",", ":")), *plan["run"]]
    return plan


def receipt_for(idx, event, handle):
    raw = os.environ.get("BOXSTEP_LAUNCH")
    if not raw or event.get("source") in ("fork", "clear"):
        return
    try:
        receipt = json.loads(raw)
    except ValueError:
        return
    if not isinstance(receipt, dict) or receipt.get("handle") not in (None, handle):
        return
    token, data = receipt.get("id"), receipt.get("binding")
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token) or not isinstance(data, dict):
        return
    if any(s.get("launch_id") == token for s in idx["sessions"].values()):
        return
    if set(data) != {"source", "role", "harness", "profile", "revision", "requires"}:
        return
    if not all(catalog.key(data[k]) for k in ("source", "role", "harness", "profile")):
        return
    if data["revision"] is not None and not catalog.valid_revision(data["revision"]):
        return
    if not isinstance(data["requires"], list) or not all(map(catalog.key, data["requires"])):
        return
    return receipt


def fresh_member(idx, event):
    receipt = receipt_for(idx, event, None)
    if receipt and catalog.key(receipt.get("member")):
        data = receipt["binding"]
        if data["role"] == event.get("role") and data["source"] == data["harness"] == event.get("harness"):
            return receipt["member"]


def record(idx, event):
    """Only consume the receipt for the writer that actually registered."""
    sid = event["session_id"]
    session = idx["sessions"].get(sid)
    handle = session and session.get("instance")
    if not handle or index.writer(idx, handle) != sid:
        return
    receipt = receipt_for(idx, event, handle)
    if not receipt:
        return
    token, data = receipt["id"], receipt["binding"]
    instance = idx["instances"][handle]
    if (data["harness"] != session["harness"] or data["source"] != data["harness"]
            or data["role"] != instance["role"] or data["role"] != session["role"]):
        return
    session.update(launch_id=token, binding=data)
    instance.setdefault("binding", data)


def inspect(mods, idx, handle, confirm=None):
    if handle not in idx["instances"]:
        raise Refused("unknown instance " + handle)
    agent = idx["instances"][handle]
    saved = agent.get("binding")
    sid = index.writer(idx, handle)
    result = {"version": 1, "binding": saved, "session": sid,
              "observed": idx["sessions"][sid].get("binding") if sid else None}
    if agent.get("member"):
        result["member"] = agent["member"]
    try:
        current = describe(resolve(mods, idx, handle))
    except Refused as error:
        if confirm is not None:
            raise
        return dict(result, unavailable=str(error))
    digest = fingerprint(current)
    if confirm is not None:
        if confirm != digest:
            raise Refused("binding changed; preview again")
        agent["binding"] = current
        result["binding"] = current
    return dict(result, available=current, fingerprint=digest)
