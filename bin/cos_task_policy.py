"""Provider-agnostic model/effort selection by task class. Pure logic: no network, UI or file writes.

Task classes never name model ids; the policy (templates/task-policy.json) maps class -> ordered
(model, effort) preferences per surface. Selection only ever uses what a fresh catalog proves is
available and supported. New models/efforts are candidates until a matching validation receipt exists.
"""
import hashlib
import json
import math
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


def _scoped_pairs(entries):
    return {(x["model"], e, x["task_class"]) for x in (entries or []) if x.get("task_class")
            for e in x["efforts"]}


def _group_scoped(pairs):
    by = {}
    for model, effort, task_class in sorted(pairs):
        by.setdefault((model, task_class), []).append(effort)
    return [{"model": m, "task_class": c, "efforts": e} for (m, c), e in by.items()]


def reconcile_catalog(previous, observed, validation_receipts, policy, now=None):
    """previous: an earlier reconcile result (or None). Returns {active, candidates, retired, changes, ...}.
    New pairs are candidates until fresh quality evidence matches the surface/model/effort/task class/catalog version.
    Approved pairs stay active until they disappear or retire. Mutable preferences cannot approve a pair."""
    now = _utc(now) or datetime.now(timezone.utc)
    max_age = policy["max_catalog_age_hours"] * 3600
    if not _fresh(observed.get("observed_at"), now, max_age):
        raise ValueError("catalog evidence is stale, future-dated or invalid")
    prev = previous or {}
    if prev and prev.get("surface") != observed["surface"]:
        raise ValueError("previous reconciliation belongs to another surface")
    scoped = prev.get("approval_schema") == 3
    p_active = _scoped_pairs(prev.get("active")) if scoped else set()
    p_cand, p_ret = (_scoped_pairs(prev.get(k)) if scoped else set() for k in ("candidates", "retired"))
    usable = {(model, effort, task_class) for model, effort in _usable_pairs(observed, now)
              for task_class in policy["classes"]}
    validated = {(r["model"], r["effort"], r.get("task_class") or r["task"]) for r in (validation_receipts or [])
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
    for model, effort, task_class in retired:
        m = known.get(model)
        reasons[(model, effort, task_class)] = ("task_class_removed" if task_class not in policy["classes"] else
                                    "disappeared" if not m else "retired" if _retired(m, now)
                                    else "unavailable" if not m["available"] else "effort_removed")
    old = {**{p: "candidate" for p in p_cand}, **{p: "retired" for p in p_ret}, **{p: "active" for p in p_active}}
    new = {**{p: "candidate" for p in cand}, **{p: "retired" for p in retired}, **{p: "active" for p in active}}
    changes = {}
    for pair, state in new.items():
        before = old.get(pair, "none")
        if before != state:
            key = (pair[0], pair[2], before, state, reasons.get(pair) or ("validated" if state == "active" and pair in validated else None))
            changes.setdefault(key, []).append(pair[1])
    return {
        "approval_schema": 3, "surface": observed["surface"], "catalog_version": observed["version"], "observed_at": observed["observed_at"],
        "valid_until": _iso(_stamp(observed["observed_at"]) + timedelta(seconds=max_age)),
        "active": _group_scoped(active), "candidates": _group_scoped(cand),
        "retired": _retired_entries(retired, reasons),
        "changes": [{"model": k[0], "task_class": k[1], "from": k[2], "to": k[3], "reason": k[4], "efforts": sorted(v)}
                    for k, v in sorted(changes.items(), key=lambda kv: (*kv[0][:4], kv[0][4] or ""))],
    }


def _retired_entries(retired, reasons):
    by = {}
    for (model, effort, task_class) in sorted(retired):
        by.setdefault((model, task_class, reasons[(model, effort, task_class)]), []).append(effort)
    return [{"model": m, "task_class": c, "efforts": e, "reason": r} for (m, c, r), e in by.items()]


def _gap(reason, **extra):
    return {"reason": reason, **extra}


def _result(status, task_class, catalog, **kw):
    base = {"status": status, "task_class": task_class, "effective_class": task_class, "surface": catalog["surface"],
            "model": None, "aliases": [], "effort": None, "effort_support": None, "service_tier": None,
            "source": None, "fallback": False, "escalated": False, "owner_pick": False, "pricing": "unknown",
            "catalog_version": catalog["version"], "catalog_observed_at": catalog["observed_at"],
            "gap": None, "intent": None, "notes": [], "ranking": None}
    base.update(kw)
    return base


def select_task(task_class, surface, catalog, policy, owner_pick=None, verification_failures=0, now=None,
                reconciliation=None, validation_receipts=None, comparable_observations=None, ranking_context=None):
    """Pick a validated model/effort for a task class. service_tier is always None (no Fast/priority default).
    verification_failures counts real quality failures only (never transport/auth). Returns a result whose
    model is None with a `gap` when nothing valid exists — it never invents or silently switches.

    comparable_observations / ranking_context (optional, see _rank): only run AFTER every existing gate (owner
    pick, fresh catalog + reconciliation, class approval, availability, effort caps). They may only reorder the
    pairs that already passed those gates, and only on a COMPLETE comparable cost ranking; otherwise policy
    order is kept and result["ranking"] says why no cheapest claim is made."""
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
    if not reconciliation or reconciliation.get("approval_schema") != 3 or reconciliation.get("surface") != surface or reconciliation.get("catalog_version") != catalog["version"]:
        return _result("gap", task_class, catalog, gap=_gap("catalog_not_reconciled"))
    if not _fresh(reconciliation.get("observed_at"), now, policy["max_catalog_age_hours"] * 3600):
        return _result("gap", task_class, catalog, gap=_gap("stale_reconciliation"))
    active = _scoped_pairs(reconciliation.get("active"))
    allow_max = effective in policy["max_effort_classes"] or task_class in policy["max_effort_classes"]
    skipped, eligible = [], []
    rank_wanted = comparable_observations is not None or ranking_context is not None
    for i, p in enumerate(prefs):
        why = _unusable(catalog, p["model"], p["effort"], now)
        m = _find(catalog, p["model"])
        if not why and (m["id"], p["effort"], effective) not in active:
            why = "pair_not_validated_for_class"
        if not why and p["effort"] in policy.get("never_automatic_efforts", ["ultra"]):
            why = "effort_requires_explicit_owner"
        if not why and p["effort"] in policy["never_default_efforts"] and not allow_max:
            why = "max_effort_not_allowed_for_class"
        if why:
            skipped.append({**p, "reason": why})
            continue
        if not any(e[1]["model"] == m["id"] and e[1]["effort"] == p["effort"] for e in eligible):
            eligible.append((i, {**p, "model": m["id"]}, m))
        if not rank_wanted:
            break
    if eligible:
        pick, ranking = 0, None
        if rank_wanted:
            pick, ranking = _rank(eligible, comparable_observations, ranking_context, catalog, surface, effective, now, policy)
        i, p, m = eligible[pick]
        by_cost = pick != 0
        extra = [f"preferred choice unavailable: {skipped[0]['reason']}"] if i and skipped and not by_cost else []
        if by_cost:
            extra = ["lowest measured comparable cost among eligible policy pairs; policy-order choice was "
                     f"{eligible[0][1]['model']}/{eligible[0][1]['effort']}"]
        return _result("selected", task_class, catalog, effective_class=effective, escalated=effective != task_class,
                       model=m["id"], aliases=[m["canonical_id"], *m["aliases"]] if m["canonical_id"] else m["aliases"],
                       effort=p["effort"], effort_support="catalog",
                       source="cost_ranking" if by_cost else "fallback" if i else "policy",
                       fallback=bool(i) and not by_cost, selected_at=_iso(now), notes=notes + extra,
                       pricing="observed_comparable" if ranking and ranking["claim"] else "unknown", ranking=ranking)
    return _result("gap", task_class, catalog, effective_class=effective, escalated=effective != task_class,
                   gap=_gap("no_valid_choice", tried=skipped), notes=notes)


def _rank(eligible, observations, context, catalog, surface, effective, now, policy):
    """-> (index into `eligible`, ranking record). Ranks ONLY the already-eligible canonical policy pairs.

    ranking_context (all required, else no ranking): {"account", "contract_digest" (classify_assignment's),
    "input_group", "unit", "currency" (None allowed for non-currency units such as credits)}.
    Each observation: {"observation_id", "source", "observed_at" (tz-aware, fresh), "surface", "account",
    "model", "effort", "task_class", "contract_digest", "input_group", "cost" (finite, >= 0), "cost_basis" (optional "measured" for cost > 0;
    "measured_zero" REQUIRED for cost == 0), "unit", "currency"}.
    Everything must match the context exactly; nothing is converted (currency, credits, accounts, classes,
    contracts, input groups). A missing, null, negative, non-finite or unlabelled-zero cost is unknown, never a price.
    A zero ranks only as an explicit source-backed measured zero (cost_basis "measured_zero", same source/time/
    account/unit/currency/class/contract/input-group gates as any price); it is never inferred from a missing value or
    an unknown, and no free price is invented or converted. Retry counts, elapsed time and
    token/credit usage are separate observations and are ignored here. Observations for pairs that did not
    pass the existing gates are ignored, so a cheaper unvalidated model can never win. Ties keep policy order."""
    limits, ignored, rows = [], [], {}
    ctx = context if isinstance(context, dict) else {}
    missing = [k for k in ("account", "contract_digest", "input_group", "unit")
               if not isinstance(ctx.get(k), str) or not ctx[k].strip()]
    if "currency" not in ctx or (ctx["currency"] is not None and (not isinstance(ctx["currency"], str) or not ctx["currency"].strip())):
        missing.append("currency")
    if missing:
        limits.append(_gap("ranking_context_incomplete", fields=missing))
    if not isinstance(observations, list) or not observations:
        limits.append(_gap("no_comparable_observations"))
    pairs = {(m["id"], p["effort"]): n for n, (_, p, m) in enumerate(eligible)}
    max_age = (policy.get("cost_ranking") or {}).get("max_observation_age_hours", 24) * 3600
    for o in (observations if isinstance(observations, list) and not missing else []):
        oid = o.get("observation_id") if isinstance(o, dict) else None
        why = None
        if not isinstance(o, dict):
            why = "malformed_observation"
        elif not oid or not isinstance(o.get("source"), str) or not o["source"].strip():
            why = "source_or_id_missing"
        elif not _fresh(o.get("observed_at"), now, max_age):
            why = "stale_future_or_invalid_timestamp"
        else:
            for field, want in (("surface", surface), ("account", ctx["account"]), ("task_class", effective),
                                ("contract_digest", ctx["contract_digest"]), ("input_group", ctx["input_group"]),
                                ("unit", ctx["unit"]), ("currency", ctx["currency"])):
                if o.get(field) != want:
                    why = field + "_mismatch"
                    break
        if not why:
            m = _find(catalog, o.get("model"))
            cost = o.get("cost")
            if m is None or (m["id"], o.get("effort")) not in pairs:
                why = "not_eligible_policy_pair"
            elif isinstance(cost, bool) or not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0 \
                    or o.get("cost_basis", "measured") != ("measured_zero" if cost == 0 else "measured"):
                why = "cost_unknown_or_invalid"  # incl. a zero without an explicit measured_zero basis
            else:
                rows.setdefault((m["id"], o["effort"]), []).append(
                    (_stamp(o["observed_at"]), float(cost), oid, "measured_zero" if cost == 0 else "measured"))
        if why:
            ignored.append({"observation_id": oid, "reason": why})
    candidates, complete = [], bool(eligible)
    for n, (_, p, m) in enumerate(eligible):
        got = sorted(rows.get((m["id"], p["effort"]), []), key=lambda r: r[0], reverse=True)
        if got and len(got) > 1 and got[0][0] == got[1][0] and got[0][1] != got[1][1]:
            limits.append(_gap("conflicting_observations", model=m["id"], effort=p["effort"]))
            got = []
        elif not got:
            limits.append(_gap("no_comparable_observation", model=m["id"], effort=p["effort"]))
        complete = complete and bool(got)
        candidates.append({"model": m["id"], "effort": p["effort"], "cost": got[0][1] if got else None,
                           "unit": ctx.get("unit"), "currency": ctx.get("currency"),
                           "cost_basis": got[0][3] if got else None,
                           "observation_id": got[0][2] if got else None})
    record = {"status": "not_ranked", "claim": None, "candidates": candidates, "ignored_observations": ignored,
              "limitations": limits, "evidence_ids": [], "selected_observation_id": None}
    if missing or not complete:
        record["limitations"].append(_gap("incomplete_comparable_ranking",
                                          detail="policy order preserved; no cheapest-cost claim can be made"))
        return 0, record
    pick = min(range(len(candidates)), key=lambda n: (candidates[n]["cost"], n))
    record.update(status="ranked", claim="lowest_measured_cost", selected_observation_id=candidates[pick]["observation_id"],
                  evidence_ids=[c["observation_id"] for c in candidates])
    return pick, record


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
        if f == "effort" and exp is None:
            fields[f] = "unverified"
            continue  # No effort target was selected; never invent a corrective set(None).
        same = (str(got).lower() in {str(exp).lower(), *(str(a).lower() for a in want.get("aliases", []))}) if f == "model" \
            else (got is None or got == "default") if f == "service_tier" and exp is None else got == exp
        fields[f] = "match" if same else "drift"
        if not same:
            intents.append({"field": f, "action": "set" if can_sel.get(f) else "route_intent_only", "to": exp,
                            "reason": "restore owner pick" if protected else "restore expected"})
    status = "drift" if "drift" in fields.values() else "unverified" if "unverified" in fields.values() else "verified"
    return {"status": status, "fields": fields, "corrections": intents, "effectiveObserved": observed,
            "owner_pick_protected": protected}


# --- assignment classification: route by the actual work, never by role, title, provider or model -------------

CONTRACT_SCHEMA = "assignment-contract/1"
RESULT_SCHEMA = "assignment-classification/1"
_IDENTITY_FIELDS = ("role", "title", "job_title", "provider", "model", "effort", "surface", "task_id", "task_class",
                    "class", "executor", "name", "owner", "seat", "account")
_ENUMS = {
    "intent": ("lookup", "research", "implement", "design", "replay", "verify", "security_review", "judge",
               "triage", "routine_operation", "plan", "prioritize"),
    "evidence_breadth": ("known", "multi_source"),
    "complexity": ("bounded", "multi_component", "architecture"),
    "judgment": ("none", "bounded", "high_stakes"),
    "risk": ("none", "low", "material"),
    "workstreams": ("single", "cross"),
}
_BOOLS = ("conflict_synthesis", "independent_verification", "trust_boundary")
_EFFECTS = ("legal", "money", "irreversible")
_KEYS = {"schema", "intent", "source", "replay", "reserved_effects", "metadata", *_ENUMS, *_BOOLS}
_NEEDS = {"lookup": ("evidence_breadth",), "research": ("evidence_breadth", "conflict_synthesis"),
          "implement": ("complexity",), "design": ("complexity",), "replay": ("replay",),
          "verify": ("independent_verification",), "security_review": ("trust_boundary",),
          "judge": ("judgment", "risk"), "triage": (), "routine_operation": (),
          "plan": ("workstreams",), "prioritize": ("workstreams",)}


def contract_digest(task_contract):
    """sha256 of the canonical contract without `metadata` (the one nonsemantic, ignored container)."""
    body = {k: v for k, v in task_contract.items() if k != "metadata"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def classify_assignment(task_contract, policy):
    """Classify one assignment by its ACTUAL WORK -> {schema, task_class, executor, evidence, gaps, contract_digest}.

    Pure and a PLAN only: it does not prove a script ran and is never permission, a grant, host consent or approval
    of an effect. Role, title, provider, model and task id never drive the result: those keys at the top level are
    rejected as a gap; the same labels inside `metadata` (an optional free-form dict) are ignored and excluded from
    the digest, so they cannot change the result.

    Accepted contract (closed; unknown keys are a gap), schema "assignment-contract/1":
      schema   "assignment-contract/1"                       required
      source   {"source": str, "record_id": str}             required, the record the features come from
      intent   lookup | research | implement | design | replay | verify | security_review | judge | triage |
               routine_operation | plan | prioritize            required
      evidence_breadth  known | multi_source                   lookup: known;  research: multi_source
      conflict_synthesis bool                                  research: true (independent conflict/trade-off synthesis)
      complexity  bounded | multi_component | architecture     implement: bounded|multi_component;  design: architecture
      replay   {"kind": "script"|"tool", "ref": str (no whitespace), "model_judgment": false}   replay only
      judgment none | bounded | high_stakes                    judge (required); must be none/absent for replay
      risk     none | low | material                           judge (required)
      independent_verification bool                            verify: true;  must not be true for replay
      trust_boundary bool                                      security_review: true
      workstreams single | cross                               plan / prioritize (required)
      reserved_effects  [legal|money|irreversible]             optional; recorded as owner-reserved, never approved
    Mapping: lookup -> simple_search (domain, e.g. financial data, never upgrades it); research -> advanced_research;
    implement bounded -> coding, multi_component -> complex_coding; design -> pure_design; verify -> verification;
    security_review -> security_review; judge: bounded -> judgment, high_stakes with material risk or a reserved
    effect -> risk_high; a non-judge intent (not replay, which has its own gap) declaring judgment high_stakes is a
    contradictory_features gap (split or clarify), never silently routed; triage -> triage; routine_operation -> coo_routine; plan single -> coo_planning, cross -> chief;
    prioritize cross -> chief; replay -> executor "deterministic", task_class None. Missing or contradictory features
    give an actionable gap and no class; there is no role default and no blanket strongest class."""
    gaps = []

    def gap(reason, field, action):
        gaps.append({"reason": reason, "field": field, "action": action})

    def done(task_class=None, executor=None, evidence=None):
        return {"schema": RESULT_SCHEMA, "task_class": task_class, "executor": executor, "evidence": evidence or [],
                "gaps": gaps, "contract_digest": digest}

    if not isinstance(task_contract, dict):
        gap("contract_not_an_object", None, "pass a structured assignment contract")
        digest = None
        return done()
    digest = contract_digest(task_contract)
    c = task_contract
    if c.get("schema") != CONTRACT_SCHEMA:
        gap("unsupported_schema", "schema", f"declare schema {CONTRACT_SCHEMA}")
    for k in sorted(c):
        if k in _IDENTITY_FIELDS:
            gap("forbidden_identity_field", k, "remove it: role, title, provider, model and task id never route work; "
                "put labels under `metadata` or state the actual work features")
        elif k not in _KEYS:
            gap("unknown_field", k, "remove it or use a documented feature")
    src = c.get("source")
    if not (isinstance(src, dict) and all(isinstance(src.get(k), str) and src[k].strip() for k in ("source", "record_id"))):
        gap("source_missing", "source", "cite the source record the features come from: {source, record_id}")
    for k, allowed in _ENUMS.items():
        if k in c and c[k] not in allowed:
            gap("invalid_value", k, f"use one of {list(allowed)}")
    for k in _BOOLS:
        if k in c and not isinstance(c[k], bool):
            gap("invalid_value", k, "use true or false")
    effects = c.get("reserved_effects", [])
    if not isinstance(effects, list) or any(e not in _EFFECTS for e in effects):
        gap("invalid_value", "reserved_effects", f"use a list drawn from {list(_EFFECTS)}")
        effects = []
    intent = c.get("intent")
    if intent in _NEEDS:
        for k in _NEEDS[intent]:
            if k not in c:
                gap("missing_feature", k, f"declare {k} for intent {intent}; no default is assumed")
    elif "intent" not in c:
        gap("missing_feature", "intent", "declare the actual work intent")
    if gaps:
        return done()

    breadth, comp, judg = c.get("evidence_breadth"), c.get("complexity"), c.get("judgment")
    risk = c.get("risk")
    task_class, executor, rule = None, "model", None
    if judg == "high_stakes" and intent not in ("judge", "replay"):
        # declared actual high-stakes decision work must never vanish under a cheaper intent
        gap("contradictory_features", "judgment", f"high_stakes judgment conflicts with intent {intent}: split the "
            "decision into its own judge assignment (risk_high) or clarify the judgment as none or bounded")
    elif intent == "lookup":
        if breadth != "known" or c.get("conflict_synthesis") or judg in ("bounded", "high_stakes"):
            gap("contradictory_features", "intent", "a lookup needs known evidence, no conflict synthesis and no "
                "judgment; declare research or judge instead")
        else:
            task_class, rule = "simple_search", "known evidence lookup"
    elif intent == "research":
        if breadth != "multi_source" or c["conflict_synthesis"] is not True:
            gap("contradictory_features", "evidence_breadth", "research needs multi_source evidence and "
                "conflict_synthesis true; a known single lookup is intent lookup")
        else:
            task_class, rule = "advanced_research", "independent multi-source conflict or trade-off synthesis"
    elif intent == "implement":
        if comp == "architecture":
            gap("contradictory_features", "complexity", "architecture decisions are intent design")
        else:
            task_class = "coding" if comp == "bounded" else "complex_coding"
            rule = "bounded code edit" if comp == "bounded" else "multi-component implementation"
    elif intent == "design":
        if comp != "architecture":
            gap("contradictory_features", "complexity", "design means an architecture decision: declare "
                "complexity architecture, or use intent implement")
        else:
            task_class, rule = "pure_design", "architecture or design decision"
    elif intent == "replay":
        ref = c["replay"]
        ok = (isinstance(ref, dict) and set(ref) == {"kind", "ref", "model_judgment"} and ref["kind"] in ("script", "tool")
              and isinstance(ref["ref"], str) and ref["ref"].strip() and not any(ch.isspace() for ch in ref["ref"]))
        if not ok:
            gap("replay_reference_invalid", "replay", 'declare {"kind": "script"|"tool", "ref": <path or tool id, '
                'no whitespace>, "model_judgment": false}')
        elif ref["model_judgment"] is not False or judg not in (None, "none") or c.get("independent_verification") is True:
            gap("replay_requires_no_judgment", "replay", "a deterministic replay uses no model judgment or independent "
                "verification; classify the judgment or verification as its own assignment")
        else:
            task_class, executor, rule = None, "deterministic", "declared script/tool replay (plan only; not proof it ran)"
    elif intent == "verify":
        if c["independent_verification"] is not True:
            gap("missing_feature", "independent_verification", "verification must declare independent_verification true")
        else:
            task_class, rule = "verification", "independent quality verification"
    elif intent == "security_review":
        if c["trust_boundary"] is not True:
            gap("missing_feature", "trust_boundary", "security review must declare the trust boundary under review")
        else:
            task_class, rule = "security_review", "security / trust-boundary review"
    elif intent == "judge":
        if judg == "none":
            gap("contradictory_features", "judgment", "intent judge with judgment none: declare bounded or high_stakes, "
                "or use a non-judgment intent")
        elif judg == "bounded":
            task_class, rule = "judgment", "bounded judgment"
        elif risk == "material" or effects:
            task_class, rule = "risk_high", "high-stakes judgment with material risk or a reserved effect"
        else:
            gap("contradictory_features", "risk", "high_stakes judgment needs risk material or a reserved effect; "
                "otherwise declare judgment bounded")
    elif intent == "triage":
        if judg == "high_stakes":
            gap("contradictory_features", "judgment", "high_stakes judgment is intent judge, not triage")
        else:
            task_class, rule = "triage", "operational triage"
    elif intent == "routine_operation":
        task_class, rule = "coo_routine", "routine operational work"
    elif intent == "plan":
        task_class, rule = ("chief", "cross-workstream planning") if c["workstreams"] == "cross" else \
            ("coo_planning", "dependency / capacity planning")
    elif intent == "prioritize":
        if c["workstreams"] != "cross":
            gap("contradictory_features", "workstreams", "prioritizing within one workstream is intent plan")
        else:
            task_class, rule = "chief", "cross-workstream priorities"
    if not gaps and task_class and task_class not in (policy or {}).get("classes", {}):
        gap("class_not_in_policy", "task_class", f"the policy defines no class {task_class}")
    if gaps:
        return done()
    evidence = [{"rule": rule, "intent": intent, "task_class": task_class, "executor": executor,
                 "source": c["source"], "plan_only": True}]
    if effects:
        evidence.append({"rule": "owner_reserved_effects", "effects": sorted(set(effects)),
                         "note": "classification never approves an effect, expands a grant or answers host consent"})
    return done(task_class, executor, evidence)


# --- quality-failure deduplication ---------------------------------------------------------------------------

_QUALITY_KINDS = ("implementation_attempt", "independent_verification")
_NOT_QUALITY = ("auth", "transport", "infrastructure", "capability")


def count_quality_failures(observations, task_id):
    """count_quality_failures(observations, task_id) -> {"task_id", "count", "failures", "not_counted"}.

    `count` can be passed straight to select_task(verification_failures=...) (that numeric API is unchanged).
    One implementation attempt or one independent verification run is ONE failure however many checks, assertions
    or log snippets failed; every check is kept under that failure's `checks` as evidence, and replaying the same
    observation or attempt cannot add a count. Observation fields:
      task_id, kind ("implementation_attempt" | "independent_verification"), outcome ("failed" counts only when
      failure_class == "quality"), attempt_id (the implementation attempt under test) and/or run_id (a verification
      run), observation_id, source (required: no source means no quality proof), check (free text, kept).
    The unit counted is attempt_id when present (so a verification of attempt A and A's own failure are one), else
    run_id. Auth, transport, infrastructure and capability failures, unknown outcomes, unclassified failures,
    other kinds (e.g. pre-delivery internal TDD/fixture failures) and observations with no source or no
    attempt/run id are listed in `not_counted` with a reason and never count."""
    units, not_counted = {}, []
    for o in observations or []:
        if not isinstance(o, dict) or o.get("task_id") != task_id:
            continue
        oid = o.get("observation_id")
        if o.get("outcome") == "passed":
            continue
        why = None
        if o.get("kind") not in _QUALITY_KINDS:
            why = "not_a_delivered_attempt_or_independent_verification"
        elif o.get("outcome") != "failed":
            why = "unknown_outcome"
        elif o.get("failure_class") in _NOT_QUALITY:
            why = "non_quality_failure:" + o["failure_class"]
        elif o.get("failure_class") != "quality":
            why = "failure_not_classified_as_quality"
        elif not isinstance(o.get("source"), str) or not o["source"].strip():
            why = "no_source"
        elif not o.get("attempt_id") and not o.get("run_id"):
            why = "attempt_or_run_id_missing"
        elif any(o.get(k) is not None and (type(o[k]) is not str or not o[k].strip()
                    or len(o[k]) > 512) for k in ('attempt_id', 'run_id', 'observation_id')):
            why = "attempt_or_run_identity_invalid"
        if why:
            not_counted.append({"observation_id": oid, "reason": why})
            continue
        key = ("attempt", o["attempt_id"]) if o.get("attempt_id") else ("run", o["run_id"])
        unit = units.setdefault(key, {"unit": key[0], "id": key[1], "kinds": [], "checks": [], "_seen": set()})
        if o["kind"] not in unit["kinds"]:
            unit["kinds"].append(o["kind"])
        mark = oid if oid else json.dumps(o, sort_keys=True, default=str)
        if mark not in unit["_seen"]:
            unit["_seen"].add(mark)
            unit["checks"].append({"observation_id": oid, "source": o["source"], "check": o.get("check")})
    failures = [{k: v for k, v in u.items() if k != "_seen"} for u in units.values()]
    return {"task_id": task_id, "count": len(failures), "failures": failures, "not_counted": not_counted}
