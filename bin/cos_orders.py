#!/usr/bin/env python3
"""cos_orders.py - who may order what in a shared Chief of Staff (docs/SHARED-INSTANCE.md section 4, build step 2).

Everything is read from verified records (cos_shared.Store); nothing here trusts a name inside a file.

  give(...)       an order, signed with the ordinary key, or the presence key when it holds an access step
  stop(...)       any principal stops work in a scope
  withdraw / done / conflict   ordinary confirmations (no prompt)
  ledger(store)   every order with who gave it and whether it is open
  authorize(...)  checked again when a step is about to run
  item / approve / approved    [legal], [money] and [big] items, approved only with a presence key
"""
import hashlib
import json
import re

import cos_shared as S

# What counts as an access step: granting, changing or removing any of these.
ACCESS_KINDS = ("access",      # membership, sharing, roles, who can see or reach something
                "account",     # creating, closing or changing an account or identity
                "permission",  # scopes, send permissions, settings that widen or narrow what may be done
                "key")         # keys, tokens, passwords and other credentials
STEP_KINDS = ("ordinary",) + ACCESS_KINDS
APPROVAL_CLASSES = ("legal", "money", "big")
PRINCIPAL_SIGNER = re.compile(r"^principals/([^/]+)/(ordinary|presence)$")


def _scope(scope):
    scope = str(scope).strip().strip("/")
    if not scope:
        raise S.StoreError("a scope is needed (\"*\" for everything)")
    return scope


def covers(outer, inner):
    return outer == "*" or outer == inner or inner.startswith(outer + "/")


def give(store, words, scope, steps=None, replaces=None):
    """Record an order. steps: [{"kind": one of STEP_KINDS, "what": the exact words for that step}]."""
    steps = list(steps or [{"kind": "ordinary", "what": words}])
    for step in steps:
        if not (isinstance(step, dict) and step.get("kind") in STEP_KINDS and str(step.get("what") or "").strip()):
            raise S.StoreError("each step needs a kind (%s) and what it is" % ", ".join(STEP_KINDS))
    if not str(words).strip():
        raise S.StoreError("an order needs its words")
    signed = store.with_presence() if any(s["kind"] in ACCESS_KINDS for s in steps) else store
    return signed.add_record("orders", {"type": "order", "words": words, "scope": _scope(scope), "steps": steps,
                                        "replaces": replaces, "source": "typed"})


def stop(store, scope, words="stop"):
    return store.add_record("orders", {"type": "stop", "words": words, "scope": _scope(scope)})


def _event(store, order, status, **extra):
    return store.add_record("order-events", dict(extra, type=status, order=order))


def withdraw(store, order):
    """Counts only from the principal who gave the order."""
    return _event(store, order, "withdrawn")


def done(store, order):
    return _event(store, order, "done")


def conflict(store, order, other, why):
    """The instance or a principal records that two principals' orders cannot both be carried out."""
    return _event(store, order, "conflict", other=other, why=why)


def _signed_by(record):
    """The principal whose key signed a record when it was written, active now or not, else ""."""
    m = PRINCIPAL_SIGNER.match(record["signer"])
    return m.group(1) if m else ""


def _who(record, active):
    """The active principal who signed a record, else ""."""
    m = PRINCIPAL_SIGNER.match(record["signer"])
    return m.group(1) if m and m.group(1) in active else ""


def _as_written(record):
    """A record as it was validly written: the record itself, or the original of one since edited or deleted."""
    if not record["finding"]:
        return record
    first = record.get("first")
    return dict(record, data=first["data"], signer=first["signer"], finding="") if first else None


def ledger(store):
    """{path: entry} for every record under orders/. state: open, held, stopped, withdrawn, replaced, done,
    or finding (not an order at all).

    Editing or deleting an order takes its effect away. Whatever only makes less run (a stop, a withdrawal,
    "done", a conflict, a replacement) keeps its effect however the record is treated afterwards."""
    orders = store.records("orders/")
    events = store.records("order-events/")
    active = store.principals(store.refresh())
    out, stops, known = {}, [], {}
    for r in sorted(orders, key=lambda r: r["seq"]):
        was = _as_written(r)
        w = was["data"] if was and isinstance(was["data"], dict) else {}
        if was and _signed_by(was) and w.get("type") == "stop" and isinstance(w.get("scope"), str):
            stops.append((r["seq"], w["scope"], _signed_by(was)))  # removing someone never undoes their stop
            continue
        if was and _signed_by(was) and w.get("type") == "order":  # who gave it, however it was treated since
            known[r["path"]] = {"principal": _signed_by(was), "seq": r["seq"], "replaces": w.get("replaces"),
                                "withdrawn": False}
        d = r["data"] if isinstance(r["data"], dict) else {}
        who = _who(r, active)
        why = r["finding"] or ("" if who else "not signed by an active principal")
        steps = d.get("steps")
        if not why and not (d.get("type") == "order" and isinstance(d.get("scope"), str) and isinstance(steps, list)
                            and steps and all(isinstance(s, dict) and s.get("kind") in STEP_KINDS for s in steps)):
            why = "not a complete order"
        out[r["path"]] = {"principal": who, "key": r["signer"].rsplit("/", 1)[-1] if who else "", "seq": r["seq"],
                          "words": d.get("words"), "scope": d.get("scope"), "steps": [] if why else steps,
                          "state": "finding" if why else "open", "why": why}
    real = {p: e for p, e in out.items() if e["state"] == "open"}
    for path, e in known.items():  # a newer order replaces only the same principal's older one
        target = e["replaces"] if isinstance(e["replaces"], str) else None
        old = known.get(target)
        if old and old["principal"] == e["principal"] and old["seq"] < e["seq"]:
            old["withdrawn"] = True
            if target in real:
                real[target].update(state="replaced", why=path)
    conflicts = []
    for r in events:
        was = _as_written(r)
        d = was["data"] if was and isinstance(was["data"], dict) else {}
        order = d.get("order") if isinstance(d.get("order"), str) else None
        if order not in known:
            continue
        who = _signed_by(was)  # what was done, withdrawn or found in conflict stays so after a removal
        listed = who or was["signer"].startswith("computers/")
        target = real.get(order)
        if d.get("type") == "withdrawn" and who == known[order]["principal"]:
            known[order]["withdrawn"] = True
            if target:
                target.update(state="withdrawn", why=r["path"])
        elif d.get("type") == "done" and listed:
            known[order]["withdrawn"] = True
            if target and target["state"] == "open":
                target.update(state="done", why=r["path"])
        elif d.get("type") == "conflict" and listed and d.get("other") in known:
            conflicts.append((order, d["other"], str(d.get("why") or "")))
    for seq, scope, who in stops:
        for path, e in real.items():
            if e["state"] == "open" and e["seq"] < seq and covers(scope, e["scope"]):
                e.update(state="stopped", why="stopped by %s" % who)
                known[path]["withdrawn"] = True
    standing = {p for p, e in known.items() if not e["withdrawn"]}
    for a, b, why in conflicts:  # held for as long as both stand; nothing expires into a yes
        if a in standing and b in standing and known[a]["principal"] != known[b]["principal"]:
            for path, other in ((a, b), (b, a)):
                if path in real:
                    real[path].update(state="held", why="conflicts with %s: %s" % (other, why))
    return out


def authorize(store, order, kind, what):
    """(allowed, reason) for one step of an order, checked when it is about to run. A refused step holds only
    itself: the order's other steps are checked on their own. Any exception (the store unreachable, rewritten,
    unreadable) is a refusal: a caller runs a step only on a returned True."""
    if kind in APPROVAL_CLASSES:
        return False, "a [%s] step needs an approved item, never an order alone" % kind
    if kind not in STEP_KINDS:
        return False, "unknown kind of step: %r" % kind
    e = ledger(store).get(order)
    if not e:
        return False, "no such order"
    if e["state"] != "open":
        return False, "order is %s: %s" % (e["state"], e["why"])
    if kind in ACCESS_KINDS and e["key"] != "presence":
        return False, "an %s step needs an order signed with the presence key" % kind
    if not any(s["kind"] == kind and s.get("what") == what for s in e["steps"]):
        return False, "not at the exact scope the order quotes"
    return True, "order %s by %s" % (order, e["principal"])


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def item(store, cls, packet):
    """A [legal], [money] or [big] item shown to every principal."""
    if cls not in APPROVAL_CLASSES:
        raise S.StoreError("an item is %s" % ", ".join(APPROVAL_CLASSES))
    return store.add_record("approvals/items", {"type": "item", "class": cls, "packet": packet})


def _item(store, path):
    for r in store.records("approvals/items/"):
        if r["path"] == path and not r["finding"] and isinstance(r["data"], dict) and r["data"].get("type") == "item":
            return r["data"]
    return None


def approve(store, path):
    """Approve one item with this principal's presence key."""
    data = _item(store, path)
    if data is None:
        raise S.StoreError("no valid item at %r" % path)
    return store.with_presence().add_record("approvals/approve", {"type": "approval", "item": path,
                                                                  "digest": _digest(data)})


def approved(store, path):
    """The id of an active principal who approved this item with a presence key, else ""."""
    data = _item(store, path)
    if data is None:
        return ""
    active = store.principals(store.refresh())
    shown = next((r["seq"] for r in store.records("approvals/items/") if r["path"] == path), 0)
    for r in sorted(store.records("approvals/approve/"), key=lambda r: r["seq"]):
        d = r["data"] if isinstance(r["data"], dict) else {}
        if not r["finding"] and r["seq"] > shown and r["signer"].endswith("/presence") and d.get("item") == path \
                and d.get("digest") == _digest(data) and _who(r, active):
            return _who(r, active)
    return ""
