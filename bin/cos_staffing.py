"""Source-backed staffing discovery and assignment PROPOSALS. Pure: no files, clock, network, provider, session or lock.

plan_staffing() reads bounded trusted JSON snapshots and returns a deterministic plan; grade_staffing() checks
source-backed readbacks against that plan. Neither creates, resumes, archives, binds, dispatches or approves anything.
A plan, a receipt or a flag is never proof that an effect happened; a classification is never a model selection,
approval, grant or host consent (the host applies the task-policy catalog, class approval and effort gates later).

Snapshot shape (every input except `config`, `now`): {"source": {id, revision, observed_at, scope},
"complete": bool, "items": [...]}. Missing, stale, oversized, non-JSON, wrong-scope or incomplete data is unknown, never 0.
Unrecognised keys on any item are carried through under `extra`, not dropped.

Schema additions (review-fix batch 1; all optional inputs, all fail closed when absent):
- plan: `identity_scope`, `max_age_seconds`, `validity {not_before, not_after}` (not_after = oldest source or grant-validation
  observed_at + max age), `guard {known_session_ids, complete}` (every current, mirror, historical, archived and
  doNotRestore identity seen in inventory/relationships/claims; a NEW session id must not be in it), `inventory_archived`.
- grade_staffing(plan, observations, *, now=None): `now=None` -> status "pending", never passed. Observations must be in the
  plan's identity_scope, fresh (0..max_age before `now`), not older than the plan, `complete: true`, and the plan must be
  valid at `now` with status "ok" and no unobserved proposals before status can be "passed". Statuses: passed | failed |
  pending | rejected (error set). `passed` is true only for status "passed".
- task grant: {grant_id, source, status: "active", validation: {receipt_id, source, owner_role, task_id, project_root, cwd,
  observed_at, allowed: true}}. validation is HOST-SUPPLIED resolver proof; validation.source must equal grant.source. Only
  validated grants are proposed; a readback must contain every required grant and no grant outside the proposal.
- qa claim: needs accepted:true, state accepted|executing, receipt_id, source {source, record_id}, liveness {live: true,
  observed_at} fresh, and expires_at (if supplied) in the future. No expiry is invented.
- relationship: `persistent` (bool) + `persistence_source` {source, record_id}; `doNotRestore`/`do_not_restore`. Inventory
  items may carry state "archived" / archived / doNotRestore, which override a stale relationship state.
- task claim: `receipt_id`, `owner_identity`; two live claims with different (owner_identity, receipt_id) are a conflict.
"""
import copy
import hashlib
import json
import os
import posixpath
import sys
from datetime import datetime, timedelta, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import cos_task_policy  # noqa: E402  the frozen classifier, used as-is

PLAN_SCHEMA = "staffing-plan/1"
GRADE_SCHEMA = "staffing-grade/1"
MAX_ITEMS = 200
MAX_STR = 256
MAX_EXTRA = 4000
DEFAULT_MAX_AGE = 900
MAX_QA_CHECKS = 3
KINDS = ("executive_mirror", "task_worker", "on_demand_subagent", "executor_service")
STATES = ("active", "idle", "paused", "offline", "archived", "unknown")
PROVENANCE = ("startedBy", "accepted_claim", "source_relationship")
ROLE_STATES = ("active", "paused", "offline", "unknown")
HEALTH = ("healthy", "degraded", "offline", "paused", "unknown")
CLAIM_STATES = ("proposed", "accepted", "executing", "completed", "released", "unknown")
RECEIPT_OUTCOMES = ("proposed", "completed", "unknown", "dispatch_unknown")
SNAPSHOTS = ("roster", "relationships", "executor_services", "task_contracts", "claims", "inventory", "prior_receipts")


# --- small helpers ---------------------------------------------------------------------------------------------

def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _json_ok(obj):
    try:
        json.dumps(obj, allow_nan=False)
        return True
    except (TypeError, ValueError):
        return False


def _s(v):
    return isinstance(v, str) and bool(v.strip()) and len(v) <= MAX_STR


def _ts(v):
    if not isinstance(v, str):
        return None
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else None


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _extra(item, known):
    out = {k: copy.deepcopy(v) for k, v in item.items() if k not in known}
    if out and len(json.dumps(out, sort_keys=True, default=str)) > MAX_EXTRA:
        return {"truncated": True, "digest": _digest(out), "keys": sorted(out)}
    return out


def _path_ok(p):
    if not isinstance(p, str) or not p.startswith("/") or "\x00" in p or len(p) > 1024 or p == "/":
        return False
    return ".." not in p.split("/") and posixpath.normpath(p) == p


def _within(parent, child):
    return child == parent or child.startswith(parent + "/")


class _Gaps:
    def __init__(self):
        self.rows = []

    def add(self, scope, reason, ident=None, detail=None):
        row = {"scope": scope, "reason": reason}
        if ident is not None:
            row["id"] = ident
        if detail is not None:
            row["detail"] = detail
        if row not in self.rows:
            self.rows.append(row)

    def sorted(self):
        return sorted(self.rows, key=lambda r: json.dumps(r, sort_keys=True, default=str))


def _load(name, snap, scope, now, max_age, gaps):
    """-> (items, meta). An unusable snapshot yields no items: absence is unknown, never evidence of none."""
    meta = {"present": snap is not None, "usable": False, "complete": None, "source": None}
    if snap is None:
        gaps.add(name, "snapshot_missing")
        return [], meta
    if not isinstance(snap, dict) or not _json_ok(snap):
        gaps.add(name, "snapshot_not_a_json_object")
        return [], meta
    src, items = snap.get("source"), snap.get("items")
    if not (isinstance(src, dict) and all(_s(src.get(k)) for k in ("id", "revision", "observed_at", "scope"))):
        gaps.add(name, "source_missing", detail="need source {id, revision, observed_at, scope}")
        return [], meta
    meta["source"] = {k: src[k] for k in ("id", "revision", "observed_at", "scope")}
    meta["complete"] = snap["complete"] if isinstance(snap.get("complete"), bool) else None
    if not isinstance(items, list) or any(not isinstance(i, dict) for i in items):
        gaps.add(name, "items_invalid")
        return [], meta
    if len(items) > MAX_ITEMS:
        gaps.add(name, "bounded_overflow", detail=f"more than {MAX_ITEMS} items; whole snapshot rejected")
        return [], meta
    if scope is None or src["scope"] != scope:
        gaps.add(name, "identity_scope_mismatch", detail="snapshot scope differs from config identity_scope")
        return [], meta
    observed = _ts(src["observed_at"])
    if observed is None:
        gaps.add(name, "observed_at_invalid")
        return [], meta
    if now is not None and not (0 <= (now - observed).total_seconds() <= max_age):
        gaps.add(name, "snapshot_stale_or_future")
        return [], meta
    if meta["complete"] is not True:
        gaps.add(name, "snapshot_incomplete" if meta["complete"] is False else "completeness_unstated")
    meta["usable"] = True
    return copy.deepcopy(items), meta


def _count_ok(meta):
    return bool(meta["usable"] and meta["complete"] is True)


# --- identities, roles, services -------------------------------------------------------------------------------

def _roles(items, gaps):
    roles = {}
    for it in items:
        rid = it.get("role_id")
        if not _s(rid):
            gaps.add("roster", "role_id_invalid")
            continue
        state = it.get("state") if it.get("state") in ROLE_STATES else "unknown"
        if it.get("state") not in ROLE_STATES:
            gaps.add("roster", "role_state_unsupported", rid)
        rec = {"role_id": rid, "state": state, "extra": _extra(it, {"role_id", "state"})}
        if rid in roles and roles[rid] != rec:
            roles[rid]["state"] = "unknown"
            gaps.add("roster", "conflicting_role_records", rid)
            continue
        roles[rid] = rec
    return roles


def _services(items, roles, gaps):
    out = {}
    for it in items:
        sid = it.get("service_id")
        if not _s(sid):
            gaps.add("executor_services", "service_id_invalid")
            continue
        health = it.get("health") if it.get("health") in HEALTH else "unknown"
        if it.get("health") not in HEALTH:
            gaps.add("executor_services", "health_unsupported", sid)
        users = it.get("used_by_roles")
        users = sorted({u for u in users if _s(u)}) if isinstance(users, list) else []
        qual = it.get("qualified_for")
        qual = sorted({q for q in qual if _s(q)}) if isinstance(qual, list) else []
        appr = it.get("new_task_session")
        approved = bool(isinstance(appr, dict) and appr.get("approved") is True and _s(appr.get("ref")))
        rec = {"service_id": sid, "kind": it.get("kind") if _s(it.get("kind")) else None, "health": health,
               "used_by_roles": users, "qualified_for": qual, "new_task_session_approved": approved,
               "new_task_session_ref": appr.get("ref") if approved else None,
               "extra": _extra(it, {"service_id", "kind", "health", "used_by_roles", "qualified_for", "new_task_session"})}
        if sid in out:
            prev = out[sid]
            if (prev["health"], prev["kind"], prev["qualified_for"], prev["new_task_session_approved"]) != \
                    (rec["health"], rec["kind"], rec["qualified_for"], rec["new_task_session_approved"]):
                prev["health"], prev["new_task_session_approved"] = "unknown", False
                gaps.add("executor_services", "conflicting_service_records", sid)
            prev["used_by_roles"] = sorted(set(prev["used_by_roles"]) | set(users))
            continue
        out[sid] = rec
    for rec in out.values():
        for u in rec["used_by_roles"]:
            if u not in roles:
                gaps.add("executor_services", "service_user_role_unknown", rec["service_id"], u)
    return out


def _dnr(item):
    return item.get("do_not_restore") is True or item.get("doNotRestore") is True


def _identities(items, roles, claims_by_id, inv_items, gaps):
    """Ownership is established only by a supported provenance whose owner agrees; never by title, pin, model or name."""
    grouped = {}
    for it in items:
        iid = it.get("id")
        if not _s(iid):
            gaps.add("relationships", "identity_id_invalid")
            continue
        grouped.setdefault(iid, []).append(it)
    inv_arch = {}
    for i in inv_items:
        if _s(i.get("id")) and (i.get("state") == "archived" or i.get("archived") is True or _dnr(i)):
            inv_arch[i["id"]] = _dnr(i)
    out = {}
    for iid, rows in grouped.items():
        first = rows[0]
        kind, owner = first.get("kind"), first.get("owner_role")
        if len(rows) > 1 and any((r.get("kind"), r.get("owner_role")) != (kind, owner) for r in rows[1:]):
            gaps.add("relationships", "conflicting_ownership", iid)
            out[iid] = {"id": iid, "kind": None, "owner_role": None, "ownership": "conflicting", "state": "unknown",
                        "do_not_restore": False, "persistence": None, "held": False, "state_conflict": False, "extra": {}}
            continue
        if len(rows) > 1:
            gaps.add("relationships", "duplicate_identity_record", iid)
        prov = first.get("provenance")
        state = first.get("state") if first.get("state") in STATES else "unknown"
        if first.get("state") not in STATES:
            gaps.add("relationships", "identity_state_unsupported", iid)
        ownership = "established"
        if kind not in KINDS:
            ownership = "unsupported_kind"
            gaps.add("relationships", "unsupported_kind", iid)
        elif not (isinstance(prov, dict) and prov.get("type") in PROVENANCE and _s(prov.get("ref"))):
            ownership = "unestablished"
            gaps.add("relationships", "ownership_unestablished", iid,
                     "title, pin, model and name never establish ownership")
        elif prov.get("owner_role") != owner:
            ownership = "conflicting"
            gaps.add("relationships", "conflicting_ownership", iid)
        elif owner not in roles:
            ownership = "unknown_owner_role"
            gaps.add("relationships", "unknown_owner_role", iid)
        elif prov["type"] == "accepted_claim":
            c = claims_by_id.get(prov["ref"])
            if not (c and c.get("accepted") is True and c.get("owner_role") == owner):
                ownership = "unestablished"
                gaps.add("relationships", "accepted_claim_not_observed", iid)
        persist, psrc, held = None, None, False
        if kind == "on_demand_subagent":
            persist = "transient"
            if first.get("persistent") is True:
                held = True
                gaps.add("relationships", "on_demand_subagent_marked_persistent", iid, "contradictory; held, not counted")
        elif kind == "task_worker":
            ok_src = isinstance(first.get("persistence_source"), dict) and _s(first["persistence_source"].get("source")) \
                and _s(first["persistence_source"].get("record_id"))
            if isinstance(first.get("persistent"), bool) and ok_src:
                persist = "persistent" if first["persistent"] else "not_persistent"
                psrc = copy.deepcopy(first["persistence_source"])
            else:
                persist = "unknown"
                if "persistent" in first:
                    gaps.add("relationships", "persistence_unsourced_or_invalid", iid)
        dnr = _dnr(first)
        conflict = False
        if iid in inv_arch:  # authoritative inventory outranks a stale relationship state; never restore anything
            if state != "archived":
                conflict = True
                gaps.add("relationships", "inventory_archived_overrides_relationship_state", iid)
            state, dnr = "archived", dnr or inv_arch[iid]
        out[iid] = {"id": iid, "kind": kind if kind in KINDS else None,
                    "owner_role": owner if ownership == "established" else None, "ownership": ownership,
                    "state": state, "do_not_restore": dnr, "persistence": persist, "persistence_source": psrc,
                    "held": held, "state_conflict": conflict,
                    "provenance": copy.deepcopy(prov) if ownership == "established" else None,
                    "extra": _extra(first, {"id", "kind", "owner_role", "provenance", "state", "do_not_restore",
                                            "doNotRestore", "persistent", "persistence_source"})}
    return out


# --- per-task decision -----------------------------------------------------------------------------------------

def _fresh(ts, now, max_age):
    dt = _ts(ts)
    return bool(dt is not None and now is not None and 0 <= (now - dt).total_seconds() <= max_age)


def _src_ok(src):
    return isinstance(src, dict) and _s(src.get("source")) and _s(src.get("record_id"))


def _live_claim(c):
    return c.get("accepted") is True and c.get("state") in ("accepted", "executing")


def _qa_live_gaps(c, ctx):
    g = []
    if c.get("accepted") is not True:
        g.append("claim_not_accepted")
    if c.get("state") not in ("accepted", "executing"):
        g.append("claim_not_live")
    if not (_s(c.get("receipt_id")) and _src_ok(c.get("source"))):
        g.append("claim_receipt_or_source_missing")
    lv = c.get("liveness")
    if not (isinstance(lv, dict) and lv.get("live") is True and _fresh(lv.get("observed_at"), ctx["now"], ctx["max_age"])):
        g.append("claim_liveness_unproven")
    if c.get("expires_at") is not None:
        exp = _ts(c["expires_at"])
        if exp is None:
            g.append("claim_expiry_invalid")
        elif ctx["now"] is None or exp <= ctx["now"]:
            g.append("claim_expired")
    return g


def _qa(task, claims, authors, gaps, ctx):
    cfg = task.get("qa")
    if cfg is None:
        return {"required_checks": 0, "checks": []}
    n = cfg.get("required_checks") if isinstance(cfg, dict) else None
    if not (isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= MAX_QA_CHECKS and _s(cfg.get("basis"))):
        gaps.add("task_contracts", "qa_config_invalid", task["task_id"], f"required_checks 1..{MAX_QA_CHECKS} and basis")
        return {"required_checks": None, "checks": [], "status": "gap"}
    by_check = {}
    for c in claims:
        if c.get("kind") == "qa" and c.get("task_id") == task["task_id"]:
            by_check.setdefault(c.get("check_id"), []).append(c)
    seen, checks = set(), []
    for i in range(1, n + 1):
        cid = f"c{i}"
        rows = by_check.get(cid, [])
        entry = {"check_id": cid, "reviewer": None, "claim_id": None, "status": "due_unassigned", "gaps": []}
        if len(rows) > 1:
            entry.update(status="gap", gaps=["conflicting_reviewer_claims"])
        elif rows:
            c = rows[0]
            rev, ind = c.get("reviewer_identity"), c.get("independence")
            entry.update(reviewer=rev if _s(rev) else None, claim_id=c.get("claim_id"))
            g = _qa_live_gaps(c, ctx)
            if not _s(rev):
                g.append("reviewer_unknown")
            elif rev in authors:
                g.append("author_is_not_independent")
            elif rev in seen:
                g.append("reviewer_not_distinct")
            if c.get("qualified") is not True:
                g.append("qualification_unknown" if c.get("qualified") is None else "reviewer_unqualified")
            indep_ok = (isinstance(ind, dict) and _s(ind.get("source")) and isinstance(ind.get("independent_of"), list)
                        and all(a in ind["independent_of"] for a in authors) and bool(authors))
            if not indep_ok:
                g.append("independence_unknown")
            if _s(rev):
                seen.add(rev)
            entry.update(status="gap" if g else "satisfied_by_existing_claim", gaps=g)
        checks.append(entry)
    for e in checks:
        for g in e["gaps"]:
            gaps.add("qa", g, f"{task['task_id']}:{e['check_id']}")
    return {"required_checks": n, "basis": cfg["basis"], "checks": checks}


def _grant_gaps(g, task, ctx):
    """Host-supplied resolver proof only: nothing is generated from a class, role title or model self-report."""
    if not (isinstance(g, dict) and _s(g.get("grant_id")) and _s(g.get("source"))):
        return ["grant_malformed"]
    out = []
    if g.get("status") != "active":
        out.append("grant_not_active")
    v = g.get("validation")
    if not isinstance(v, dict):
        return out + ["grant_validation_missing"]
    if not (_s(v.get("receipt_id")) and v.get("allowed") is True):
        out.append("grant_validation_unproven")
    if v.get("source") != g["source"]:
        out.append("grant_validation_source_mismatch")
    if (v.get("owner_role"), v.get("task_id"), v.get("project_root"), v.get("cwd")) != \
            (task.get("owner_role"), task.get("task_id"), task.get("project_root"), task.get("cwd")):
        out.append("grant_validation_wrong_scope")
    if not _fresh(v.get("observed_at"), ctx["now"], ctx["max_age"]):
        out.append("grant_validation_stale_or_invalid")
    return out


def _decide(task, ctx):
    gaps, roles, services, policy = ctx["gaps"], ctx["roles"], ctx["services"], ctx["policy"]
    tid = task.get("task_id")
    dec = {"task_id": tid, "owner_role": task.get("owner_role"), "status": "hold", "reasons": [],
           "due": None, "receipt": "none", "task_digest": _digest({k: v for k, v in task.items() if k != "metadata"}),
           "extra": _extra(task, {"task_id", "owner_role", "due_at", "contract", "project_root", "cwd", "grants",
                                  "required_grants", "pauses", "blockers", "host_consent", "source_guard",
                                  "expected_proof", "qa", "source", "authors"})}
    reasons = dec["reasons"]
    if not _s(tid):
        reasons.append("task_id_invalid")
        dec["task_id"] = None
        return dec
    if tid in ctx["seen_tasks"]:
        ctx["conflicts"].add(tid)
    ctx["seen_tasks"].add(tid)
    src = task.get("source")
    if not (isinstance(src, dict) and _s(src.get("source")) and _s(src.get("record_id"))):
        reasons.append("no_source_evidence")
    owner = task.get("owner_role")
    if owner not in roles:
        reasons.append("owner_role_unknown")
    elif roles[owner]["state"] != "active":
        reasons.append(f"owner_role_{roles[owner]['state']}")
    due = _ts(task.get("due_at"))
    if ctx["now"] is None:
        reasons.append("now_invalid")
    elif due is None:
        reasons.append("due_unknown")
    else:
        dec["due"] = due <= ctx["now"]
    authors = {a for a in task.get("authors", []) if _s(a)} if isinstance(task.get("authors"), list) else set()
    mine = [c for c in ctx["claims"] if c.get("task_id") == tid]
    task_claims = [c for c in mine if c.get("kind", "task") == "task"]
    for c in task_claims:
        if _s(c.get("owner_identity")):
            authors.add(c["owner_identity"])
    dec["qa"] = _qa(task, mine, authors, gaps, ctx) if dec["due"] else {"required_checks": None, "checks": [],
                                                                    "status": "not_due_or_unknown"}
    if dec["due"] is False:
        dec["status"], dec["reasons"] = "not_due", []
        return dec
    # an existing claim is preserved verbatim; never stolen, cancelled, reopened or re-proposed
    if task_claims:
        states = {c.get("state") for c in task_claims}
        dec["existing_claims"] = [{"claim_id": c.get("claim_id"), "state": c.get("state"),
                                   "owner_role": c.get("owner_role"), "owner_identity": c.get("owner_identity")}
                                  for c in task_claims]
        keys = {}
        for c in task_claims:
            if _live_claim(c):
                keys.setdefault((c.get("owner_identity"), c.get("receipt_id")), []).append(c.get("claim_id"))
        dec["execution_claims"] = [{"owner_identity": k[0], "receipt_id": k[1], "claim_ids": v}
                                   for k, v in sorted(keys.items(), key=lambda kv: str(kv[0]))]
        if len(task_claims) > 1 and len({c.get("owner_role") for c in task_claims}) > 1:
            reasons.append("conflicting_claim_ownership")
        elif len(keys) > 1:  # different actors or receipts; every original claim id stays listed, none is touched
            reasons.append("competing_execution_claims")
            gaps.add("claims", "competing_execution_claims", tid)
        elif states & {"accepted", "executing", "completed", "proposed"} and states <= {"accepted", "executing",
                                                                                         "completed", "proposed"}:
            dec["status"] = "preserved_claim"
            return dec
        elif states == {"released"}:
            reasons.append("prior_claim_released_not_reopened")
        else:
            reasons.append("claim_outcome_unknown")
    if not ctx["claims_known"]:
        reasons.append("claims_incomplete")
    if not ctx["receipts_known"]:
        reasons.append("receipts_incomplete")
    rec = [r for r in ctx["receipts"] if r.get("task_id") == tid]
    if rec:
        r = rec[0]
        out = r.get("outcome")
        if len(rec) > 1 or out not in RECEIPT_OUTCOMES:
            reasons.append("receipt_outcome_unknown")
        elif out in ("unknown", "dispatch_unknown"):
            reasons.append("prior_outcome_unknown")
        elif out == "completed":
            dec["receipt"] = "completed"
            dec["status"] = "preserved_claim"
            dec["reasons"] = []
            return dec
        else:
            dec["receipt"] = "unchanged" if r.get("task_digest") == dec["task_digest"] else "changed"
            dec["carried_receipt_id"] = r.get("receipt_id")
    if tid in ctx["conflicts"]:
        reasons.append("conflicting_task_contract")
    if task.get("pauses"):
        reasons.append("paused")
    if task.get("blockers"):
        reasons.append("blocked")
    hc = task.get("host_consent")
    hc_state = hc.get("state") if isinstance(hc, dict) else None
    dec["host_consent"] = copy.deepcopy(hc) if isinstance(hc, dict) else None
    if hc_state not in ("granted", "not_required") or not (isinstance(hc, dict) and _s(hc.get("source"))):
        reasons.append("host_consent_missing_or_unknown")
    root, cwd = task.get("project_root"), task.get("cwd")
    if not (_path_ok(root) and _path_ok(cwd) and _within(root, cwd)):
        reasons.append("cwd_invalid")
    elif not any(_within(a, root) for a in ctx["approved_roots"]):
        reasons.append("project_root_not_approved")
    dec["project_root"], dec["cwd"] = root, cwd
    raw_grants = task.get("grants") if isinstance(task.get("grants"), list) else []
    grants, rejected = [], []
    for g in raw_grants:
        why = _grant_gaps(g, task, ctx)
        if why:
            rejected.append({"grant_id": g.get("grant_id") if isinstance(g, dict) else None, "reasons": why})
        else:
            grants.append(g)
    have = {g["grant_id"] for g in grants}
    req = task.get("required_grants")
    if not isinstance(req, list) or any(not _s(g) for g in req):
        reasons.append("required_grants_unstated")
        req = []
    dec["grants"] = copy.deepcopy(grants)
    dec["grants_rejected"] = rejected
    dec["required_grants"] = sorted(req)
    present = {g.get("grant_id") for g in raw_grants if isinstance(g, dict)}
    if set(req) - present:
        reasons.append("missing_grant")
    if set(req) & present - have:
        reasons.append("grant_not_active_or_unverified")
    guard = task.get("source_guard")
    if not (isinstance(guard, dict) and guard.get("ok") is True and _s(guard.get("ref"))):
        reasons.append("source_guard_missing_or_failed")
    proof = task.get("expected_proof")
    if not (_s(proof) or (isinstance(proof, dict) and proof)):
        reasons.append("expected_proof_missing")
    dec["expected_proof"] = copy.deepcopy(proof)
    dec["pauses"], dec["blockers"] = copy.deepcopy(task.get("pauses") or []), copy.deepcopy(task.get("blockers") or [])
    # actual classification of the structured contract; role and title never route work
    cls = None
    if not isinstance(policy, dict) or not policy.get("classes"):
        reasons.append("policy_missing")
    else:
        cls = cos_task_policy.classify_assignment(task.get("contract"), policy)
        dec["classification"] = {"task_class": cls["task_class"], "executor": cls["executor"],
                                 "evidence": cls["evidence"], "gaps": cls["gaps"],
                                 "contract_digest": cls["contract_digest"], "plan_only": True}
        if cls["gaps"] or (cls["task_class"] is None and cls["executor"] != "deterministic"):
            reasons.append("classification_gap")
        eff = [e for e in cls["evidence"] if e.get("rule") == "owner_reserved_effects"]
        dec["owner_reserved_effects"] = eff[0]["effects"] if eff else []
    # shared executor service for a NEW task-specific session; the host still owns model/effort approval
    if cls and not cls["gaps"] and (cls["task_class"] or cls["executor"] == "deterministic"):
        need = "deterministic" if cls["executor"] == "deterministic" else cls["task_class"]
        cand = sorted(s["service_id"] for s in services.values()
                      if s["health"] == "healthy" and s["new_task_session_approved"] and owner in s["used_by_roles"]
                      and need in s["qualified_for"])
        if not cand:
            reasons.append("no_qualified_healthy_service")
        elif len(cand) > 1:
            reasons.append("ambiguous_service")
            dec["service_candidates"] = cand
        else:
            dec["service_id"] = cand[0]
    if reasons:
        dec["reasons"] = sorted(set(reasons))
        return dec
    dec["status"] = "propose"
    dec["reasons"] = []
    return dec


def _proposal(dec):
    body = {"kind": "new_task_session_request", "task_id": dec["task_id"], "owner_role": dec["owner_role"],
            "service_id": dec["service_id"], "project_root": dec["project_root"], "cwd": dec["cwd"],
            "grants": dec["grants"], "required_grants": dec["required_grants"], "host_consent": dec["host_consent"], "pauses": dec["pauses"],
            "blockers": dec["blockers"], "owner_reserved_effects": dec["owner_reserved_effects"],
            "expected_proof": dec["expected_proof"], "classification": dec["classification"],
            "task_digest": dec["task_digest"], "rebind_existing_session": False,
            "executes": False, "authorizes": False, "model_selection": None,
            "host_requirements": ["task-policy catalog, class approval and effort gates",
                                  "atomic canonical-binding CAS plus readback for any role/session switch",
                                  "native registration only from trusted observed identity with native readback"]}
    body["proposal_id"] = "prop-" + _digest({k: v for k, v in body.items() if k != "host_requirements"})[:16]
    return body


def _work(ident, claims, claims_known):
    """open | none | unknown: is this identity actually carrying an accepted claim? UI idleness never decides it."""
    if not claims_known:
        return "unknown"
    mine = [c for c in claims if ident in (c.get("owner_identity"), c.get("reviewer_identity"))]
    if any(_live_claim(c) for c in mine):
        return "open"
    if any(c.get("state") in ("accepted", "executing", "proposed", "unknown") for c in mine):
        return "unknown"
    return "none"


# --- public API ------------------------------------------------------------------------------------------------

def plan_staffing(*, roster, relationships, executor_services, task_contracts, claims, inventory, prior_receipts,
                  config, now):
    gaps = _Gaps()
    cfg = config if isinstance(config, dict) and _json_ok(config) else {}
    if not cfg:
        gaps.add("config", "config_missing_or_not_json")
    scope = cfg.get("identity_scope") if _s(cfg.get("identity_scope")) else None
    if scope is None:
        gaps.add("config", "identity_scope_missing")
    now_dt = _ts(now)
    if now_dt is None:
        gaps.add("now", "now_invalid", detail="need an ISO-8601 timestamp with timezone")
    max_age = cfg.get("max_age_seconds") if isinstance(cfg.get("max_age_seconds"), int) and \
        not isinstance(cfg.get("max_age_seconds"), bool) and cfg["max_age_seconds"] > 0 else DEFAULT_MAX_AGE
    snaps, metas = {}, {}
    for name, snap in (("roster", roster), ("relationships", relationships), ("executor_services", executor_services),
                       ("task_contracts", task_contracts), ("claims", claims), ("inventory", inventory),
                       ("prior_receipts", prior_receipts)):
        snaps[name], metas[name] = _load(name, snap, scope, now_dt, max_age, gaps)
    roles = _roles(snaps["roster"], gaps)
    services = _services(snaps["executor_services"], roles, gaps)
    claim_rows = [c for c in snaps["claims"]]
    claims_by_id = {c["claim_id"]: c for c in claim_rows if _s(c.get("claim_id"))}
    for c in claim_rows:
        if c.get("state") not in CLAIM_STATES:
            gaps.add("claims", "claim_state_unsupported", c.get("claim_id"))
            c["state"] = "unknown"
    idents = _identities(snaps["relationships"], roles, claims_by_id, snaps["inventory"], gaps)
    for it in snaps["relationships"]:
        if it.get("kind") == "executor_service" and it.get("id") not in services:
            gaps.add("relationships", "service_link_not_in_executor_services", it.get("id"))
    inv_ids = {i.get("id") for i in snaps["inventory"] if _s(i.get("id"))}
    inv_known = _count_ok(metas["inventory"])
    rel_known = _count_ok(metas["relationships"])
    claims_known = _count_ok(metas["claims"])
    if inv_known:
        for iid, rec in idents.items():
            if iid not in inv_ids and rec["kind"] in ("task_worker", "on_demand_subagent", "executive_mirror"):
                gaps.add("inventory", "identity_not_in_inventory", iid)

    configured = cfg.get("configured_workers") if isinstance(cfg.get("configured_workers"), dict) else {}
    if not isinstance(cfg.get("configured_workers"), dict):
        gaps.add("config", "configured_workers_missing", detail="configured capacity is unknown, not 0")
    role_rows = []
    for rid in sorted(roles):
        raw = configured.get(rid)
        cap = raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else None
        if rid in configured and cap is None and raw is not None:
            gaps.add("config", "configured_capacity_invalid", rid)
        mine = [r for r in idents.values() if r["owner_role"] == rid]
        staff_kinds = ("task_worker", "on_demand_subagent")
        assigned, idle_none, unknown_work, open_work, held = [], [], [], [], []
        cleanup_readback, cleanup_unknown = [], []
        for r in sorted(mine, key=lambda x: x["id"]):
            if r["kind"] not in staff_kinds:
                continue
            if r["held"]:
                held.append(r["id"])
                continue
            if inv_known and r["id"] not in inv_ids:
                continue
            if r["state"] in ("active", "paused", "offline"):
                assigned.append(r)
            elif r["state"] == "idle":
                w = _work(r["id"], claim_rows, claims_known)
                if w == "open":  # idle UI with an accepted open task is still assigned, never historical
                    assigned.append(r)
                    open_work.append(r["id"])
                elif w == "none":
                    observations = [i for i in snaps["inventory"] if i.get("id") == r["id"]]
                    fields = ("pinned", "substantive", "ambiguous", "changed", "registered_role", "claim_protected")
                    ready = inv_known and len(observations) == 1 and observations[0].get("initial_ready_only") is True \
                        and all(observations[0].get(k) is False for k in fields)
                    # A source-protected relationship always wins over an apparently clean inventory row.
                    relationships_ = [i for i in snaps["relationships"] if i.get("id") == r["id"]]
                    ready = ready and r.get("persistence") != "persistent" and not any(i.get(k) is True for i in relationships_ for k in fields)
                    cleanup_readback.append({"id": r["id"], "source": copy.deepcopy(metas["inventory"]["source"]),
                                             "observations": copy.deepcopy(observations), "eligible": bool(ready)})
                    (idle_none if ready else cleanup_unknown).append(r["id"])
                else:
                    unknown_work.append(r["id"])
        counts_ok = rel_known and inv_known and not unknown_work
        tw = [r for r in assigned if r["kind"] == "task_worker"]
        od = [r for r in assigned if r["kind"] == "on_demand_subagent"]
        persist_ok = counts_ok and not held and all(r["persistence"] in ("persistent", "not_persistent") for r in tw)
        busy = sorted({c.get("task_id") for c in claim_rows if c.get("kind", "task") == "task" and
                       c.get("state") == "executing" and c.get("accepted") is True and c.get("owner_role") == rid
                       and _s(c.get("task_id"))})
        role_rows.append({
            "role_id": rid, "state": roles[rid]["state"], "configured_capacity": cap,
            "assigned_identities": sorted(r["id"] for r in assigned) if counts_ok else None,
            "assigned_count": len(assigned) if counts_ok else None,
            "task_worker_count": len(tw) if counts_ok else None, "on_demand_count": len(od) if counts_ok else None,
            "persistent_count": sum(1 for r in tw if r["persistence"] == "persistent") if persist_ok else None,
            "open_work_identities": open_work, "held_identities": held,
            "busy_claims": busy if claims_known else None, "busy_count": len(busy) if claims_known else None,
            "mirrors": sorted(r["id"] for r in mine if r["kind"] == "executive_mirror"),
            "archive_candidates": idle_none, "archive_unknown": sorted(set(unknown_work + cleanup_unknown)),
            "cleanup_readback": cleanup_readback,
            "archived": [{"id": r["id"], "do_not_restore": r["do_not_restore"]}
                         for r in sorted(mine, key=lambda x: x["id"]) if r["state"] == "archived"],
            "state_conflicts": sorted(r["id"] for r in mine if r["state_conflict"]),
            "state_unknown": sorted(r["id"] for r in mine if r["state"] == "unknown"),
            "services": sorted(s["service_id"] for s in services.values() if rid in s["used_by_roles"]),
            "extra": roles[rid]["extra"]})
    unowned = [{"id": r["id"], "ownership": r["ownership"], "state": r["state"]}
               for r in sorted(idents.values(), key=lambda x: x["id"]) if r["ownership"] != "established"]
    svc_rows = sorted(({k: v for k, v in s.items()} for s in services.values()), key=lambda s: s["service_id"])
    roles_known = _count_ok(metas["roster"]) and rel_known and inv_known
    def total(key):
        vals = [r[key] for r in role_rows]
        return sum(vals) if roles_known and all(v is not None for v in vals) else None

    staff = {"persistent_subordinate_workers_assigned": total("persistent_count"),
             "task_workers_assigned": total("task_worker_count"), "on_demand_subagents_assigned": total("on_demand_count"),
             "assigned_help_total": total("assigned_count"),
             "executing_claims": sum(r["busy_count"] for r in role_rows) if claims_known and metas["roster"]["usable"] else None,
             "configured_capacity_total": (sum(r["configured_capacity"] for r in role_rows)
                                           if role_rows and all(r["configured_capacity"] is not None for r in role_rows) else None),
             "executor_services_total": len(svc_rows) if _count_ok(metas["executor_services"]) else None,
             "executor_services_healthy": sum(1 for s in svc_rows if s["health"] == "healthy")
             if _count_ok(metas["executor_services"]) else None,
             "services_counted_as_staff": False}

    ctx = {"gaps": gaps, "roles": roles, "services": services, "policy": cfg.get("task_policy"), "now": now_dt,
           "max_age": max_age,
           "claims": claim_rows, "claims_known": claims_known, "receipts": snaps["prior_receipts"],
           "receipts_known": _count_ok(metas["prior_receipts"]),
           "approved_roots": [], "seen_tasks": set(), "conflicts": set()}
    for a in cfg.get("approved_project_roots") if isinstance(cfg.get("approved_project_roots"), list) else []:
        if isinstance(a, dict) and _path_ok(a.get("root")) and _s(a.get("source")):
            ctx["approved_roots"].append(a["root"])
        else:
            gaps.add("config", "approved_project_root_invalid")
    tasks = snaps["task_contracts"]
    tids = [t.get("task_id") for t in tasks]
    ctx["conflicts"] = {t for t in tids if t is not None and tids.count(t) > 1 and
                        len({_digest(x) for x in tasks if x.get("task_id") == t}) > 1}
    decisions = [_decide(t, ctx) for t in tasks]
    decisions.sort(key=lambda d: (str(d["task_id"]), d["task_digest"]))
    proposals = [_proposal(d) for d in decisions if d["status"] == "propose"]
    dep = cfg.get("dependency_provenance")
    stamps = [_ts(m["source"]["observed_at"]) for m in metas.values() if m["usable"]]
    for pr in proposals:
        stamps += [_ts(g["validation"]["observed_at"]) for g in pr["grants"]]
    validity = None
    if now_dt is not None and scope is not None and stamps and None not in stamps:
        validity = {"not_before": _iso(now_dt), "not_after": _iso(min(stamps) + timedelta(seconds=max_age))}
    guard_ids = {i["id"] for i in snaps["relationships"] if _s(i.get("id"))}
    guard_ids |= {i[k] for i in snaps["inventory"] for k in ("id", "session_id") if _s(i.get(k))}
    guard_ids |= {c[k] for c in claim_rows for k in ("owner_identity", "reviewer_identity") if _s(c.get(k))}
    plan = {
        "schema": PLAN_SCHEMA, "plan_only": True, "effects_performed": [], "as_of": now if now_dt else None,
        "identity_scope": scope, "max_age_seconds": max_age, "validity": validity,
        "guard": {"known_session_ids": sorted(guard_ids), "complete": bool(rel_known and inv_known and claims_known)},
        "inventory_archived": [{"id": i["id"], "do_not_restore": _dnr(i), "in_relationships": i["id"] in idents,
                                "extra": _extra(i, {"id", "state", "archived", "do_not_restore", "doNotRestore"})}
                               for i in sorted((x for x in snaps["inventory"] if _s(x.get("id")) and
                                                (x.get("state") == "archived" or x.get("archived") is True or _dnr(x))),
                                               key=lambda x: x["id"])],
        "status": "ok" if all(m["usable"] and m["complete"] is True for m in metas.values()) and not gaps.rows
        else "incomplete",
        "roles": role_rows, "unowned_identities": unowned, "services": svc_rows, "staff": staff,
        "tasks": decisions, "proposals": proposals,
        "holds": [{"task_id": d["task_id"], "reasons": d["reasons"]} for d in decisions if d["status"] == "hold"],
        "gaps": gaps.sorted(),
        "provenance": {
            "snapshots": metas,
            "classifier": {"module": "cos_task_policy.classify_assignment", "contract_schema": cos_task_policy.CONTRACT_SCHEMA,
                           "result_schema": cos_task_policy.RESULT_SCHEMA,
                           "dependency": copy.deepcopy(dep) if isinstance(dep, dict) and _json_ok(dep) else None,
                           "policy_digest": _digest(cfg["task_policy"]) if isinstance(cfg.get("task_policy"), dict) else None}}}
    plan["plan_digest"] = _digest(plan)
    return plan


def grade_staffing(plan, observations, *, now=None):
    """Check source-backed readbacks against a plan. A plan, a receipt or a bare flag never counts as an effect.

    `now` is the host's current time. Without it nothing can be fresh, so the grade is "pending", never "passed".
    "passed" needs: a valid plan in scope, a complete fresh matching-scope observation, every proposal observed and verified.
    """
    out = {"schema": GRADE_SCHEMA, "plan_digest": None, "passed": False, "status": "rejected", "pending_reasons": [],
           "results": [], "unobserved_proposals": [], "failures": 0}
    if not (isinstance(plan, dict) and plan.get("schema") == PLAN_SCHEMA and _json_ok(plan)):
        out["error"] = "plan_invalid"
        return out
    body = {k: v for k, v in plan.items() if k != "plan_digest"}
    if _digest(body) != plan.get("plan_digest"):
        out["error"] = "plan_digest_mismatch"
        return out
    out["plan_digest"] = plan["plan_digest"]
    if not (isinstance(observations, dict) and _json_ok(observations) and isinstance(observations.get("items"), list)
            and len(observations["items"]) <= MAX_ITEMS and isinstance(observations.get("source"), dict)
            and all(_s(observations["source"].get(k)) for k in ("id", "revision", "observed_at", "scope"))):
        out["error"] = "observations_invalid"
        return out
    if observations.get("plan_digest") != plan["plan_digest"]:
        out["error"] = "observations_for_a_different_plan"
        return out
    props = {p["proposal_id"]: p for p in plan["proposals"]}
    out["unobserved_proposals"] = sorted(props)
    now_dt = _ts(now)
    if now_dt is None:
        out["status"], out["pending_reasons"] = "pending", ["now_missing_or_invalid"]
        return out
    scope, valid = plan.get("identity_scope"), plan.get("validity")
    pending = out["pending_reasons"]
    if not _s(scope):
        pending.append("plan_scope_unknown")
    elif observations["source"]["scope"] != scope:
        out["error"] = "observations_scope_mismatch"
        return out
    if not isinstance(valid, dict):
        pending.append("plan_validity_unknown")
    else:
        lo, hi = _ts(valid.get("not_before")), _ts(valid.get("not_after"))
        if lo is None or hi is None or now_dt < lo:
            out["error"] = "plan_not_yet_valid_or_invalid"
            return out
        if now_dt > hi:
            out["error"] = "plan_expired"
            return out
    ob_at, as_of = _ts(observations["source"]["observed_at"]), _ts(plan.get("as_of"))
    if ob_at is None:
        out["error"] = "observations_timestamp_invalid"
        return out
    if not (0 <= (now_dt - ob_at).total_seconds() <= plan.get("max_age_seconds", DEFAULT_MAX_AGE)):
        out["error"] = "observations_stale_or_future"
        return out
    if as_of is None or ob_at < as_of:
        out["error"] = "observations_predate_plan"
        return out
    out["status"] = "pending"
    tasks = {d["task_id"]: d for d in plan["tasks"]}
    roles = {r["role_id"]: r for r in plan["roles"]}
    guard = plan.get("guard") if isinstance(plan.get("guard"), dict) else {}
    known_ids, guard_complete = set(guard.get("known_session_ids") or []), guard.get("complete") is True
    seen_sessions, observed = set(), set()
    for ob in observations["items"]:
        oid = ob.get("observation_id") if isinstance(ob, dict) else None
        res = {"observation_id": oid, "task_id": ob.get("task_id") if isinstance(ob, dict) else None, "status": None,
               "reasons": []}
        out["results"].append(res)
        fail, unverified = res["reasons"], False
        if not (isinstance(ob, dict) and _s(oid)):
            res["status"], fail[:] = "failed", ["observation_id_invalid"]
            continue
        src = ob.get("source")
        if not (isinstance(src, dict) and _s(src.get("source")) and _s(src.get("record_id"))):
            res["status"], fail[:] = "failed", ["unsourced_observation"]  # a flag alone proves nothing
            continue
        kind = ob.get("kind")
        if kind == "session_started":
            p = props.get(ob.get("proposal_id"))
            if p is None:
                d = tasks.get(ob.get("task_id"))
                fail.append("no_such_proposal" if d is None or d["status"] == "propose" else "effect_without_proposal")
            else:
                observed.add(p["proposal_id"])
                for key in ("task_id", "owner_role", "service_id"):
                    if ob.get(key) != p[key]:
                        fail.append(f"{key}_mismatch")
                if ob.get("cwd") != p["cwd"]:
                    fail.append("cwd_mismatch")
                allowed = {g["grant_id"] for g in p["grants"] if isinstance(g, dict)}
                got = ob.get("grants")
                if not isinstance(got, list) or not set(got) <= allowed:
                    fail.append("grants_expanded_or_unstated")
                elif not set(p["required_grants"]) <= set(got):
                    fail.append("required_grants_not_in_readback")
                if ob.get("host_consent_state") != (p["host_consent"] or {}).get("state"):
                    fail.append("host_consent_changed")
                if ob.get("rebound_from") not in (None, ""):
                    fail.append("old_chat_rebound")
                sid = ob.get("session_id")
                if not _s(sid):
                    fail.append("session_id_missing")
                else:
                    if sid in known_ids:  # omitting rebound_from never authorises reuse of a known identity
                        fail.append("session_id_not_new")
                    elif not guard_complete:
                        unverified = True
                        res["reasons"].append("new_session_unproven_guard_incomplete")
                    if sid in seen_sessions or ("s", p["proposal_id"]) in seen_sessions:
                        fail.append("duplicate_session")
                seen_sessions.update({ob.get("session_id"), ("s", p["proposal_id"])})
        elif kind == "headcount_claim":
            r = roles.get(ob.get("role_id"))
            if r is None:
                fail.append("role_unknown")
            elif r["assigned_count"] is None:
                res["status"] = "unsupported"
                res["reasons"] = ["plan_count_unknown"]
                continue
            elif ob.get("count") != r["assigned_count"]:
                fail.append("count_mismatch")
        else:
            res["status"], res["reasons"] = "unsupported", ["unsupported_kind"]
            continue
        res["status"] = "failed" if fail else ("unverified" if unverified else "verified")
    out["failures"] = sum(1 for r in out["results"] if r["status"] == "failed")
    out["unobserved_proposals"] = sorted(set(props) - observed)
    if observations.get("complete") is not True:
        pending.append("observations_incomplete")
    if plan.get("status") != "ok":
        pending.append("plan_source_coverage_incomplete")
    if out["unobserved_proposals"]:
        pending.append("proposals_unobserved")
    for st_, why in (("unsupported", "unsupported_observations"), ("unverified", "unverified_observations")):
        if any(r["status"] == st_ for r in out["results"]):
            pending.append(why)
    out["status"] = "failed" if out["failures"] else ("pending" if pending else "passed")
    out["passed"] = out["status"] == "passed"
    return out
