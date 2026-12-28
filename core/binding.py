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


def prepare(plan, selected, saved, bound, expected=None):
    if not bound and not saved:
        return plan
    current = describe(selected)
    if expected is not None and expected != fingerprint(current):
        raise Refused("role changed; reopen the role picker")
    if saved and current != saved:
        raise Refused("binding changed; run boxstep binding " + plan["handle"] + " --json")
    if not bound:
        return plan
    if not shutil.which(plan["run"][0]):
        raise Refused("harness executable unavailable for " + selected.selector)
    # This envelope goes to this process only. No shared pending slot, argv, or secrets in the store.
    receipt = {"id": secrets.token_hex(16), "handle": plan["handle"], "binding": current}
    plan["binding"] = current
    plan["run"] = ["/usr/bin/env", "BOXSTEP_LAUNCH=" + json.dumps(receipt, separators=(",", ":")), *plan["run"]]
    return plan


def record(idx, event):
    """Consume once under the index lock. Markers are observations, never grants."""
    raw = os.environ.get("BOXSTEP_LAUNCH")
    sid = event["session_id"]
    session = idx["sessions"].get(sid)
    if not raw or not session or not session.get("instance") or event.get("source") in ("fork", "clear"):
        return
    handle = session["instance"]
    if index.writer(idx, handle) != sid:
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
