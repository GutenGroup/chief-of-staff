"""Provider-agnostic model/effort selection by task class. Pure logic: no network, UI or file writes.

Task classes never name model ids; the policy (templates/task-policy.json) maps class -> ordered
(model, effort) preferences per surface. Selection only ever uses what a fresh catalog proves is
available and supported. New models/efforts are candidates until a matching validation receipt exists.
"""
import hashlib
import json
import os
from datetime import datetime, timezone, timedelta

DEFAULT_POLICY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "task-policy.json")


def load_policy(path=None):
    with open(path or DEFAULT_POLICY) as f:
        return json.load(f)


def _utc(value):
    """datetime | ISO string | epoch seconds | None -> aware UTC datetime (None stays None)."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc)
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def _stamp(value):
    """Evidence timestamps must identify a timezone; do not guess one from a host."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if isinstance(value, datetime) and value.tzinfo is None:
        raise ValueError("evidence timestamp needs timezone")
    stamp = _utc(value)
    if stamp is None:
        raise ValueError("evidence timestamp is missing")
    return stamp


def _fresh(value, now, seconds, not_before=None):
    try:
        stamp = _stamp(value)
        return 0 <= (now - stamp).total_seconds() <= seconds and (not_before is None or stamp >= _stamp(not_before))
    except (ValueError, TypeError, AttributeError, OverflowError):
        return False


def _explicit_owner(pick, now):
    return bool(pick and pick.get("origin") in ("owner", "explicit_owner") and pick.get("source")
                and pick.get("record_id") and _fresh(pick.get("observed_at"), now, float("inf")))


def _efforts(raw):
    """Efforts as a sorted-stable list; None when the raw model does not say (unknown, not empty)."""
    for key in ("supportedReasoningEfforts", "supported_efforts", "efforts"):
        if key in raw and raw[key] is not None:
            out = []
            for e in raw[key]:
                v = e.get("reasoningEffort") or e.get("effort") if isinstance(e, dict) else e
                if v and v not in out:
                    out.append(v)
            return out
    return None


def normalize_catalog(surface, raw_models, observed_at, source):
    """Raw provider model list -> versioned catalog. The version hashes content only, so a refresh
    with unchanged models keeps the same version (observed_at is recorded, not hashed)."""
    if not isinstance(source, str) or not source.strip():
        raise ValueError("catalog observation source is required")
    observed = _stamp(observed_at)
    rows = raw_models.get("data", []) if isinstance(raw_models, dict) else (raw_models or [])
    models = []
    for r in rows:
        original_id = r.get("id") or r.get("model") or r.get("name") or r.get("alias")
        mid = r.get("canonical_id") or r.get("canonicalId") or original_id
        if not mid:
            continue
        up = r.get("upgradeInfo") or {}
        aliases = sorted({a for a in ([original_id, r.get("alias")] + list(r.get("aliases") or [])) if a and a != mid})
        tiers = r.get("serviceTiers") if r.get("serviceTiers") is not None else r.get("service_tiers")
        models.append({
            "id": mid,
            "aliases": aliases,
            "canonical_id": r.get("canonical_id") or r.get("canonicalId"),
            "supported_efforts": _efforts(r),
            "default_effort": r.get("defaultReasoningEffort") or r.get("default_effort"),
            "service_tiers": sorted((t.get("id") if isinstance(t, dict) else t) for t in (tiers or [])),
            "hidden": bool(r.get("hidden", False)),
            "available": not r.get("hidden", False) and r.get("available", True) is not False,
            "is_default": bool(r.get("isDefault", r.get("is_default", False))),
            "retirement_at": _iso(_utc(up.get("retirementAt") or r.get("retirement_at"))),
            "replacement": up.get("model"),
        })
    models.sort(key=lambda m: m["id"])
    digest = hashlib.sha256(json.dumps(models, sort_keys=True).encode()).hexdigest()[:12]
    return {"schema": 1, "surface": surface, "source": source, "observed_at": _iso(observed),
            "version": f"cat-{digest}", "models": models}


def _find(catalog, name):
    if not isinstance(name, str) or not name.strip():
        return None
    n = (name or "").lower()
    for m in catalog["models"]:
        if n in {m["id"].lower(), (m["canonical_id"] or "").lower(), *(a.lower() for a in m["aliases"])}:
            return m
    return None


def _retired(m, now):
    r = _utc(m["retirement_at"])
    return bool(r and r <= now)


def _usable_pairs(catalog, now):
    """{(model_id, effort)} the catalog says can be selected right now. Unknown effort lists give no pairs."""
    return {(m["id"], e) for m in catalog["models"] if m["available"] and not _retired(m, now)
            for e in (m["supported_efforts"] or [])}


def _group(pairs):
    by = {}
    for model, effort in sorted(pairs):
        by.setdefault(model, []).append(effort)
    return [{"model": m, "efforts": e} for m, e in by.items()]


def _pairs(entries):
    return {(x["model"], e) for x in (entries or []) for e in x["efforts"]}


def reconcile_catalog(previous, observed, validation_receipts, policy, now=None):
    """previous: an earlier reconcile result (or None). Returns {active, candidates, retired, changes, ...}.
    New pairs are candidates until fresh quality evidence matches the surface/model/effort/catalog version.
    Approved pairs stay active until they disappear or retire. Mutable preferences cannot approve a pair."""
    now = _utc(now) or datetime.now(timezone.utc)
    max_age = policy["max_catalog_age_hours"] * 3600
    if not _fresh(observed.get("observed_at"), now, max_age):
        raise ValueError("catalog evidence is stale, future-dated or invalid")
    prev = previous or {}
    if prev and prev.get("surface") != observed["surface"]:
        raise ValueError("previous reconciliation belongs to another surface")
    p_active = _pairs(prev.get("active")) if prev.get("approval_schema") == 2 else set()
    p_cand, p_ret = _pairs(prev.get("candidates")), _pairs(prev.get("retired"))
    usable = _usable_pairs(observed, now)
    validated = {(r["model"], r["effort"]) for r in (validation_receipts or [])
                 if r.get("provider") == observed["surface"] and r.get("test_passed") is True
                 and r.get("catalog_version") == observed["version"] and r.get("source")
                 and r.get("validation_id") and r.get("evidence_kind") == "quality_verification"
                 and (r.get("task_class") or r.get("task")) in policy["classes"]
                 and _fresh(r.get("observed_at"), now, policy.get("max_validation_age_hours", policy["max_catalog_age_hours"]) * 3600)}
    active, cand, retired, reasons = set(), set(), {}, {}
    for pair in usable:
        if pair in p_active:
            active.add(pair)
        elif pair in validated:
            active.add(pair)
        else:
            cand.add(pair)
    for pair in (p_active | p_cand | p_ret) - usable:
        retired[pair] = None
    known = {m["id"]: m for m in observed["models"]}
    for model, effort in retired:
        m = known.get(model)
        reasons[(model, effort)] = ("disappeared" if not m else "retired" if _retired(m, now)
                                    else "unavailable" if not m["available"] else "effort_removed")
    old = {**{p: "candidate" for p in p_cand}, **{p: "retired" for p in p_ret}, **{p: "active" for p in p_active}}
    new = {**{p: "candidate" for p in cand}, **{p: "retired" for p in retired}, **{p: "active" for p in active}}
    changes = {}
    for pair, state in new.items():
        before = old.get(pair, "none")
        if before != state:
            key = (pair[0], before, state, reasons.get(pair) or ("validated" if state == "active" and pair in validated else None))
            changes.setdefault(key, []).append(pair[1])
    return {
        "approval_schema": 2, "surface": observed["surface"], "catalog_version": observed["version"], "observed_at": observed["observed_at"],
        "valid_until": _iso(_stamp(observed["observed_at"]) + timedelta(seconds=max_age)),
        "active": _group(active), "candidates": _group(cand),
        "retired": _retired_entries(retired, reasons),
        "changes": [{"model": k[0], "from": k[1], "to": k[2], "reason": k[3], "efforts": sorted(v)}
                    for k, v in sorted(changes.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2], kv[0][3] or ""))],
    }


def _retired_entries(retired, reasons):
    by = {}
    for (model, effort) in sorted(retired):
        by.setdefault((model, reasons[(model, effort)]), []).append(effort)
    return [{"model": m, "efforts": e, "reason": r} for (m, r), e in by.items()]


def _gap(reason, **extra):
    return {"reason": reason, **extra}


def _result(status, task_class, catalog, **kw):
    base = {"status": status, "task_class": task_class, "effective_class": task_class, "surface": catalog["surface"],
            "model": None, "aliases": [], "effort": None, "effort_support": None, "service_tier": None,
            "source": None, "fallback": False, "escalated": False, "owner_pick": False, "pricing": "unknown",
            "catalog_version": catalog["version"], "catalog_observed_at": catalog["observed_at"],
            "gap": None, "intent": None, "notes": []}
    base.update(kw)
    return base


def select_task(task_class, surface, catalog, policy, owner_pick=None, verification_failures=0, now=None,
                reconciliation=None, validation_receipts=None):
    """Pick a validated model/effort for a task class. service_tier is always None (no Fast/priority default).
    verification_failures counts real quality failures only (never transport/auth). Returns a result whose
    model is None with a `gap` when nothing valid exists — it never invents or silently switches."""
    now = _utc(now) or datetime.now(timezone.utc)
    cls = policy["classes"].get(task_class)
    if cls is None:
        return _result("gap", task_class, catalog, gap=_gap("unknown_task_class"))
    if catalog.get("surface") != surface:
        return _result("gap", task_class, catalog, gap=_gap("catalog_surface_mismatch", catalog_surface=catalog.get("surface")))
    fresh = _fresh(catalog.get("observed_at"), now, policy["max_catalog_age_hours"] * 3600)
    age_h = (now - _utc(catalog["observed_at"])).total_seconds() / 3600 if fresh else None
    stale = not fresh

    if owner_pick and owner_pick.get("origin") in ("owner", "explicit_owner") and not _explicit_owner(owner_pick, now):
        return _result("gap", task_class, catalog, owner_pick=True, intent=owner_pick,
                       gap=_gap("owner_pick_provenance_missing"), notes=["owner claim kept as intent; do not substitute another model"])
    if _explicit_owner(owner_pick, now):
        result = _owner(task_class, catalog, owner_pick, cls, stale, now)
        result["selected_at"] = _iso(now)
        return result

    effective = task_class
    notes = []
    need = policy["escalation"]["min_quality_failures"]
    if verification_failures >= need and cls.get("escalate_to"):
        effective = cls["escalate_to"]
        notes.append(f"escalated after {verification_failures} quality verification failures")
    prefs = policy["classes"][effective]["preferences"].get(surface, [])
    intent = prefs[0] if prefs else None
    if stale:
        return _result("stale", task_class, catalog, effective_class=effective, escalated=effective != task_class,
                       gap=_gap("stale_catalog", age_hours=age_h, max_hours=policy["max_catalog_age_hours"]),
                       intent=intent, notes=notes + ["intent only; not verified against a fresh catalog"])
    if not reconciliation or reconciliation.get("approval_schema") != 2 or reconciliation.get("surface") != surface or reconciliation.get("catalog_version") != catalog["version"]:
        return _result("gap", task_class, catalog, gap=_gap("catalog_not_reconciled"))
    if not _fresh(reconciliation.get("observed_at"), now, policy["max_catalog_age_hours"] * 3600):
        return _result("gap", task_class, catalog, gap=_gap("stale_reconciliation"))
    active = _pairs(reconciliation.get("active"))
    allow_max = effective in policy["max_effort_classes"] or task_class in policy["max_effort_classes"]
    skipped = []
    for i, p in enumerate(prefs):
        why = _unusable(catalog, p["model"], p["effort"], now)
        m = _find(catalog, p["model"])
        if not why and (m["id"], p["effort"]) not in active:
            why = "pair_not_validated"
        if not why and p["effort"] in policy.get("never_automatic_efforts", ["ultra"]):
            why = "effort_requires_explicit_owner"
        if not why and p["effort"] in policy["never_default_efforts"] and not allow_max:
            why = "max_effort_not_allowed_for_class"
        if why:
            skipped.append({**p, "reason": why})
            continue
        m = _find(catalog, p["model"])
        return _result("selected", task_class, catalog, effective_class=effective, escalated=effective != task_class,
                       model=m["id"], aliases=[m["canonical_id"], *m["aliases"]] if m["canonical_id"] else m["aliases"],
                       effort=p["effort"], effort_support="catalog", source="fallback" if i else "policy",
                       fallback=bool(i), selected_at=_iso(now), notes=notes + ([f"preferred choice unavailable: {skipped[0]['reason']}"] if i else []))
    return _result("gap", task_class, catalog, effective_class=effective, escalated=effective != task_class,
                   gap=_gap("no_valid_choice", tried=skipped), notes=notes)


def _unusable(catalog, model, effort, now):
    m = _find(catalog, model)
    if m is None:
        return "model_not_in_catalog"
    if _retired(m, now):
        return "retired"
    if not m["available"]:
        return "unavailable"
    if effort is not None:
        if m["supported_efforts"] is None:
            return "effort_support_unknown"
        if effort not in m["supported_efforts"]:
            return "unsupported_effort"
    return None


def _owner(task_class, catalog, pick, cls, stale, now):
    m = _find(catalog, pick.get("model"))
    why = _unusable(catalog, pick.get("model"), pick.get("effort"), now)
    tier = pick.get("service_tier")
    if not why and tier and tier not in m["service_tiers"]:
        why = "unsupported_service_tier"
    if why:
        return _result("gap", task_class, catalog, owner_pick=True, gap=_gap("owner_pick_invalid", detail=why, pick=pick),
                       notes=["owner pick kept as stated; no automatic switch"])
    r = _result("owner_pick_unverified_stale" if stale else "selected", task_class, catalog, model=m["id"],
                aliases=m["aliases"], effort=pick.get("effort"), effort_support="catalog" if pick.get("effort") else None,
                service_tier=tier, source="owner_pick", owner_pick=True, notes=["owner pick preserved"])
    if stale:
        r["gap"] = _gap("stale_catalog")
    return r


def audit_effective(expected, effective, capabilities, owner_pick=None, now=None, max_age_seconds=300, not_before=None):
    """Compare what was requested with what was ACTUALLY observed (model/effort/service_tier).
    effective: {model, effort, service_tier, source, observed_at} or None. capabilities: {"select": {...},
    "observe": {...}} of booleans per field. A field with no observation capability or no source+timestamp is
    "unverified" — never a pass. An owner pick outranks `expected`; drift from it is corrected toward the pick."""
    want = dict(expected)
    now = _utc(now) or datetime.now(timezone.utc)
    protected = _explicit_owner(owner_pick, now)
    if protected:
        expected_names = [expected.get("model"), *expected.get("aliases", [])]
        normalized_aliases = expected_names if str(owner_pick.get("model")).lower() in {str(v).lower() for v in expected_names} else []
        want = {"model": owner_pick.get("model"), "effort": owner_pick.get("effort"), "service_tier": owner_pick.get("service_tier"),
                "aliases": normalized_aliases}
    eff = effective or {}
    stamped = bool(eff.get("source") and eff.get("evidence_kind") == "runtime_observation"
                   and want.get("model") and eff.get("model") and expected.get("status", "selected") == "selected"
                   and _fresh(eff.get("observed_at"), now, max_age_seconds, not_before or expected.get("selected_at")))
    can_obs, can_sel = capabilities.get("observe", {}), capabilities.get("select", {})
    fields, intents, observed = {}, [], {}
    for f in ("model", "effort", "service_tier"):
        exp = want.get(f)
        if not can_obs.get(f) or not stamped or f not in eff:
            fields[f] = "unverified"
            if not can_sel.get(f):
                intents.append({"field": f, "action": "route_intent_only", "to": exp,
                                "note": "cannot select or observe; recorded intent, not a pass"})
            continue
        got = eff[f]
        observed[f] = {"value": got, "source": eff["source"], "observed_at": eff["observed_at"]}
        same = (str(got).lower() in {str(exp).lower(), *(str(a).lower() for a in want.get("aliases", []))}) if f == "model" \
            else got == exp
        fields[f] = "match" if same else "drift"
        if not same:
            intents.append({"field": f, "action": "set" if can_sel.get(f) else "route_intent_only", "to": exp,
                            "reason": "restore owner pick" if protected else "restore expected"})
    status = "drift" if "drift" in fields.values() else "unverified" if "unverified" in fields.values() else "verified"
    return {"status": status, "fields": fields, "corrections": intents, "effectiveObserved": observed,
            "owner_pick_protected": protected}
