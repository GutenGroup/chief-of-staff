#!/usr/bin/env python3
"""cos_outbox.py - outward actions of a shared instance (docs/SHARED-INSTANCE.md section 5, build step 3).

An action is claimed, and the claim pushed under the loop lease, before it runs; the result is recorded after. A claim
with no result is unknown: it is never repeated until a principal signs what happened.
"""
import hashlib
import json
import time

import cos_orders as O
import cos_shared as S

UNKNOWN_AFTER = 1800
CLAIMS = "outbox/claims/"
RESULTS = "outbox/results/"
RESOLUTIONS = "outbox/resolutions/"


def action_key(kind, what, ref):
    return hashlib.sha256(json.dumps([kind, what, ref]).encode("utf-8")).hexdigest()[:40]


def claims(store, now=None):
    """{claim path: {data, state}}. state: running, unknown, sent, failed, not sent, again."""
    now = time.time() if now is None else now
    out = {}
    for r in sorted(store.records(CLAIMS), key=lambda r: r["seq"]):
        was = O._as_written(r)  # a claim keeps blocking however its record is treated afterwards
        d = was["data"] if was and isinstance(was["data"], dict) else None
        if not (d and was["signer"].startswith("computers/") and isinstance(d.get("key"), str)):
            continue
        age = now - d["claimed"] if isinstance(d.get("claimed"), (int, float)) else UNKNOWN_AFTER
        out[r["path"]] = {"data": d, "computer": was["signer"], "state": "running" if age < UNKNOWN_AFTER else "unknown"}
    for r in sorted(store.records(RESULTS), key=lambda r: r["seq"]):
        d = r["data"] if isinstance(r["data"], dict) else {}
        c = out.get(d.get("claim")) if isinstance(d.get("claim"), str) else None
        if c and not r["finding"] and r["signer"] == c["computer"] and d.get("outcome") in ("sent", "failed"):
            c["state"] = d["outcome"]
    active = store.principals(store.refresh())
    for r in sorted(store.records(RESOLUTIONS), key=lambda r: r["seq"]):
        d = r["data"] if isinstance(r["data"], dict) else {}
        c = out.get(d.get("claim")) if isinstance(d.get("claim"), str) else None
        if not c or r["finding"] or not O._who(r, active) or d.get("outcome") not in ("sent", "not sent", "again"):
            continue
        if _needs_presence(c["data"].get("kind")) and not r["signer"].endswith("/presence"):
            continue
        c["state"] = d["outcome"]
    return out


def _needs_presence(kind):
    return kind in O.APPROVAL_CLASSES or kind in O.ACCESS_KINDS


def _blocking(store, key):
    for path, c in claims(store).items():
        if c["data"]["key"] == key and c["state"] not in ("failed", "not sent", "again"):
            return path, c["state"]
    return None


def claim(lease, kind, what, order=None, item=None):
    """Claim one outward step before running it. Returns the claim's path; raises when it must not run."""
    store = lease.store
    number = lease.held()
    if not number:
        raise S.StoreError("this computer does not hold the loop lease; nothing runs")
    def allowed():
        """Raises unless the step may run now, as the store stands."""
        if kind in O.APPROVAL_CLASSES:
            data = O._item(store, item) if item else None
            if not (data and data["class"] == kind and data["packet"] == what and O.approved(store, item)):
                raise S.StoreError("a [%s] step needs an approved item with exactly this packet" % kind)
            return item
        ok, why = O.authorize(store, order, kind, what) if order else (False, "no order named")
        if not ok:
            raise S.StoreError("not claimed: %s" % why)
        return order

    ref = allowed()
    key = action_key(kind, what, ref)
    taken = _blocking(store, key)
    if taken:
        raise S.Conflict("already claimed (%s): %s" % (taken[1], taken[0]))
    current = lease.current()
    if not current or current["number"] != number:
        raise S.Conflict("the loop lease moved; nothing claimed")
    path = "%s%s-%s.json" % (CLAIMS, time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()), key)
    body = json.dumps({"by": store.signer, "key": key, "kind": kind, "what": what, "ref": ref, "lease": number,
                       "claimed": time.time()}, sort_keys=True) + "\n"

    def unused(state):
        if path in store.tree(state["head"], path):
            raise S.Conflict("this step was just claimed")
        allowed()  # again on every head the claim is pushed onto: a stop that just landed wins

    lease.publish(current, lease._next(current, store.signer), {path: body}, "claim %s" % key, unused)
    return path


def result(store, claim_path, outcome):
    """What the claiming computer saw: sent or failed. Recorded even if the lease has moved since."""
    if outcome not in ("sent", "failed"):
        raise S.StoreError("a result is sent or failed")
    return store.add_record(RESULTS.rstrip("/"), {"claim": claim_path, "outcome": outcome})


def resolve(store, claim_path, outcome):
    """A principal says what happened to an unknown action: sent, not sent, or again (run it once more)."""
    if outcome not in ("sent", "not sent", "again"):
        raise S.StoreError("a resolution is sent, not sent or again")
    c = claims(store).get(claim_path)
    if not c:
        raise S.StoreError("no such claim")
    signed = store.with_presence() if _needs_presence(c["data"].get("kind")) else store
    return signed.add_record(RESOLUTIONS.rstrip("/"), {"claim": claim_path, "outcome": outcome})
