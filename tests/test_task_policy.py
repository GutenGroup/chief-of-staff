"""Tests for bin/cos_task_policy.py. Run: python3 -m unittest discover -s tests"""
import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "bin"))
import cos_task_policy as tp  # noqa: E402

NOW = "2026-11-29T12:00:00Z"
POLICY = tp.load_policy()
ALL = ["low", "medium", "high", "xhigh", "max", "ultra"]


def cx(mid, efforts=ALL, **kw):
    r = {"id": mid, "model": mid, "hidden": False, "isDefault": False, "defaultReasoningEffort": "low",
         "supportedReasoningEfforts": [{"reasoningEffort": e} for e in efforts],
         "serviceTiers": [{"id": "priority"}, {"id": "ultrafast"}], "upgradeInfo": None}
    r.update(kw)
    return r


def codex_raw():
    return {"data": [cx("gpt-6-luna", ALL[:5]), cx("gpt-6.1-sol"), cx("gpt-6.2-sol", isDefault=True),
                     cx("gpt-6.2-astra"), cx("gpt-6-astra")]}


def cat(raw=None, at=NOW, surface="codex"):
    return tp.normalize_catalog(surface, raw or codex_raw(), at, "test")


def reconcile(*args, **kwargs):
    kwargs.setdefault("now", NOW)
    return tp.reconcile_catalog(*args, **kwargs)


def quality_receipts(catalog, policy=POLICY):
    pairs = {(m["id"], pref["effort"], name) for name, cls in policy["classes"].items()
             for pref in cls["preferences"].get(catalog["surface"], [])
             if (m := tp._find(catalog, pref["model"])) is not None}
    return [{"provider": catalog["surface"], "model": mid, "effort": effort,
             "catalog_version": catalog["version"], "task": task, "test_passed": True,
             "validation_id": "fixture-" + mid + "-" + effort, "source": "quality test fixture",
             "evidence_kind": "quality_verification", "observed_at": catalog["observed_at"]}
            for mid, effort, task in pairs]


def seeded(catalog, policy=POLICY, **kwargs):
    return reconcile(None, catalog, quality_receipts(catalog, policy), policy, **kwargs)


def audit(*args, **kwargs):
    kwargs.setdefault("now", NOW)
    return tp.audit_effective(*args, **kwargs)


def owner(model, effort=None, **kwargs):
    return {"model": model, "effort": effort, "origin": "owner", "source": "owner record",
            "record_id": "owner-message-1", "observed_at": NOW, **kwargs}


def sel(task, catalog=None, **kw):
    catalog = catalog or cat()
    kw.setdefault("reconciliation", seeded(catalog, now=catalog["observed_at"]))
    return tp.select_task(task, "codex", catalog, POLICY, now=NOW, **kw)


class Catalog(unittest.TestCase):
    def test_versioned_and_refresh_idempotent(self):
        a, b = cat(at="2026-11-29T11:00:00Z"), cat(at=NOW)
        self.assertEqual(a["version"], b["version"])
        self.assertNotEqual(a["version"], cat({"data": [cx("x")]})["version"])
        first = seeded(a)
        again = reconcile(first, b, [], POLICY)
        self.assertEqual(again["changes"], [])
        for k in ("active", "candidates", "retired"):
            self.assertEqual(first[k], again[k])

    def test_claude_and_codex_shapes(self):
        c = tp.normalize_catalog("claude", [{"id": "opus", "alias": "opus", "efforts": ["low", "medium", "high", "max"]},
                                            {"id": "haiku", "efforts": None}], NOW, "cli help")
        self.assertIsNone(_m(c, "opus")["canonical_id"])  # never invent canonical resolution
        self.assertIsNone(_m(c, "haiku")["supported_efforts"])
        r = tp.select_task("chief", "claude", c, POLICY, now=NOW, reconciliation=seeded(c))
        self.assertEqual((r["model"], r["effort"], r["service_tier"]), ("opus", "medium", None))
        r = tp.select_task("simple_search", "claude", c, POLICY, now=NOW, reconciliation=seeded(c))  # haiku effort unknown -> sonnet absent -> gap
        self.assertEqual(r["status"], "gap")
        self.assertEqual(sel("chief")["model"], "gpt-6.2-astra")

    def test_retirement_date_from_upgrade_info(self):
        raw = {"data": [cx("gpt-5.6-sol", upgradeInfo={"model": "gpt-6.2-sol", "retirementAt": 1798056000})]}
        self.assertEqual(_m(cat(raw), "gpt-5.6-sol")["retirement_at"], "2026-12-23T20:00:00Z")


def _m(c, mid):
    return next(m for m in c["models"] if m["id"] == mid)


class Reconcile(unittest.TestCase):
    def setUp(self):
        self.prev = seeded(cat())

    def test_baseline_active_new_model_and_effort_are_candidates(self):
        self.assertIn("gpt-6.2-astra", [a["model"] for a in self.prev["active"]])
        raw = codex_raw()
        raw["data"].append(cx("gpt-7-sol"))
        raw["data"][1] = cx("gpt-6.1-sol", ALL + ["turbo"])
        r = reconcile(self.prev, cat(raw), [], POLICY)
        cands = {c["model"]: c["efforts"] for c in r["candidates"]}
        self.assertIn("turbo", cands["gpt-6.1-sol"])
        self.assertNotIn(("gpt-6.1-sol", "turbo"), tp._pairs(r["active"]))
        self.assertIn(("gpt-6.1-sol", "low"), tp._pairs(r["active"]))
        self.assertIn("gpt-7-sol", cands)
        self.assertNotIn("gpt-7-sol", [a["model"] for a in r["active"]])
        self.assertEqual(sel("coding", cat(raw))["model"], "gpt-6.1-sol")  # no blind newest-upgrade

    def test_receipt_promotes_only_when_it_matches(self):
        raw = codex_raw()
        raw["data"].append(cx("gpt-7-sol"))
        c = cat(raw)
        rec = {"provider": "codex", "model": "gpt-7-sol", "catalog_version": c["version"], "effort": "low",
               "task": "coding", "test_passed": True, "source": "mac-probe", "validation_id": "probe-1", "evidence_kind": "quality_verification", "observed_at": NOW}
        for bad in ({"test_passed": False}, {"catalog_version": "cat-old"}, {"effort": "high"}, {"provider": "claude"}):
            r = reconcile(self.prev, c, [{**rec, **bad}], POLICY)
            self.assertNotIn(("gpt-7-sol", "low"), tp._pairs(r["active"]), bad)
        r = reconcile(self.prev, c, [rec], POLICY)
        self.assertIn(("gpt-7-sol", "low"), tp._pairs(r["active"]))
        self.assertEqual(reconcile(r, c, [rec], POLICY)["changes"], [])

    def test_disappearance_and_retirement(self):
        raw = codex_raw()
        raw["data"] = [m for m in raw["data"] if m["id"] != "gpt-6.1-sol"]
        r = reconcile(self.prev, cat(raw), [], POLICY)
        self.assertEqual({x["reason"] for x in r["retired"] if x["model"] == "gpt-6.1-sol"}, {"disappeared"})
        raw = codex_raw()
        raw["data"][4] = cx("gpt-6-astra", upgradeInfo={"retirementAt": 1}) 
        r = reconcile(self.prev, cat(raw), [], POLICY, now=NOW)
        self.assertIn("retired", {x["reason"] for x in r["retired"] if x["model"] == "gpt-6-astra"})


class Select(unittest.TestCase):
    def test_cheap_vs_judgment_classes(self):
        self.assertEqual((sel("simple_search")["model"], sel("simple_search")["effort"]), ("gpt-6-luna", "low"))
        self.assertEqual((sel("chief")["model"], sel("chief")["effort"]), ("gpt-6.2-astra", "medium"))
        self.assertEqual((sel("verification")["model"], sel("verification")["effort"]), ("gpt-6.2-sol", "high"))
        self.assertEqual((sel("coding")["model"], sel("coding")["effort"]), ("gpt-6.1-sol", "low"))

    def test_no_default_priority_and_unknown_prices(self):
        for t in POLICY["classes"]:
            r = sel(t)
            self.assertIsNone(r["service_tier"])
            self.assertEqual(r["pricing"], "unknown")

    def test_max_only_for_explicit_classes(self):
        self.assertEqual(sel("security_review")["effort"], "max")
        self.assertEqual(sel("risk_high")["effort"], "max")
        p = copy.deepcopy(POLICY)
        p["classes"]["coding"]["preferences"]["codex"] = [{"model": "gpt-6.1-sol", "effort": "max"}]
        r = tp.select_task("coding", "codex", cat(), p, now=NOW, reconciliation=seeded(cat(), p))
        self.assertEqual(r["status"], "gap")
        self.assertEqual(r["gap"]["tried"][0]["reason"], "max_effort_not_allowed_for_class")

    def test_unsupported_effort_falls_back_then_gaps(self):
        raw = {"data": [cx("gpt-6.1-sol", ["medium"]), cx("gpt-6.2-sol", ["low"])]}
        r = sel("coding", cat(raw))  # 6.1-sol has no low -> approved fallback 6.2-sol low
        self.assertEqual((r["model"], r["effort"], r["fallback"]), ("gpt-6.2-sol", "low", True))
        raw = {"data": [cx("gpt-6.1-sol", ["medium"]), cx("gpt-6.2-sol", ["medium"])]}
        r = sel("coding", cat(raw))
        self.assertEqual((r["status"], r["model"]), ("gap", None))

    def test_retired_uses_fallback_else_gap(self):
        raw = codex_raw()
        raw["data"][1] = cx("gpt-6.1-sol", upgradeInfo={"retirementAt": 1})
        self.assertEqual(sel("coding", cat(raw))["model"], "gpt-6.2-sol")
        raw["data"][2] = cx("gpt-6.2-sol", hidden=True)
        self.assertEqual(sel("coding", cat(raw))["gap"]["reason"], "no_valid_choice")

    def test_stale_catalog_claims_no_fresh_choice(self):
        r = sel("coding", cat(at="2026-11-27T12:00:00Z"))
        self.assertEqual((r["status"], r["model"]), ("stale", None))
        self.assertEqual(r["intent"]["model"], "gpt-6.1-sol")
        self.assertEqual(r["gap"]["reason"], "stale_catalog")

    def test_owner_pick_kept_or_gap_never_switched(self):
        r = sel("chief", owner_pick=owner("gpt-6.1-sol", "xhigh"))
        self.assertEqual((r["model"], r["effort"], r["source"], r["owner_pick"]), ("gpt-6.1-sol", "xhigh", "owner_pick", True))
        r = sel("chief", owner_pick=owner("gpt-9", "low"))
        self.assertEqual((r["status"], r["model"], r["gap"]["reason"]), ("gap", None, "owner_pick_invalid"))
        r = sel("chief", owner_pick=owner("gpt-6-luna", "ultra"))
        self.assertEqual(r["gap"]["detail"], "unsupported_effort")
        r = sel("chief", owner_pick={"model": "gpt-6.1-sol", "effort": "low", "origin": "host_default"})
        self.assertEqual(r["model"], "gpt-6.2-astra")  # inherited host default is not an owner pick
        r = sel("coding", cat(at="2026-11-20T12:00:00Z"), owner_pick=owner("gpt-6.1-sol"))
        self.assertEqual((r["status"], r["model"]), ("owner_pick_unverified_stale", "gpt-6.1-sol"))

    def test_escalation_is_bounded_and_quality_only(self):
        self.assertFalse(sel("coding", verification_failures=1)["escalated"])
        r = sel("coding", verification_failures=2)
        self.assertEqual((r["effective_class"], r["model"], r["effort"], r["escalated"]), ("complex_coding", "gpt-6.2-sol", "medium", True))
        r = sel("coding", verification_failures=9)  # one step only, no loop to the top
        self.assertEqual(r["effective_class"], "complex_coding")
        self.assertEqual(sel("verification", verification_failures=5)["effective_class"], "verification")
        self.assertEqual(sel("coding", owner_pick=owner("gpt-6.1-sol", "low"), verification_failures=5)["model"], "gpt-6.1-sol")

    def test_unknown_class_and_surface_mismatch(self):
        self.assertEqual(sel("nonsense")["gap"]["reason"], "unknown_task_class")
        r = tp.select_task("coding", "claude", cat(), POLICY, now=NOW)
        self.assertEqual(r["gap"]["reason"], "catalog_surface_mismatch")


class Audit(unittest.TestCase):
    CAP = {"select": {"model": True, "effort": True, "service_tier": True},
           "observe": {"model": True, "effort": True, "service_tier": True}}

    def exp(self):
        return sel("coding")

    def eff(self, **kw):
        return {"model": "gpt-6.1-sol", "effort": "low", "service_tier": None, "source": "session log", "observed_at": NOW, "evidence_kind": "runtime_observation", **kw}

    def test_match_verified(self):
        a = audit(self.exp(), self.eff(), self.CAP)
        self.assertEqual(a["status"], "verified")
        self.assertEqual(a["effectiveObserved"]["model"]["source"], "session log")

    def test_drift_on_model_effort_and_priority_tier(self):
        a = audit(self.exp(), self.eff(model="gpt-6.2-sol", effort="high", service_tier="priority"), self.CAP)
        self.assertEqual(a["status"], "drift")
        self.assertEqual({c["field"] for c in a["corrections"]}, {"model", "effort", "service_tier"})
        self.assertTrue(all(c["action"] == "set" for c in a["corrections"]))

    def test_missing_capability_or_observation_is_unverified_not_pass(self):
        cap = {"select": {}, "observe": {}}
        a = audit(self.exp(), self.eff(), cap)
        self.assertEqual(a["status"], "unverified")
        self.assertTrue(all(c["action"] == "route_intent_only" for c in a["corrections"]))
        self.assertEqual(audit(self.exp(), None, self.CAP)["status"], "unverified")
        self.assertEqual(audit(self.exp(), self.eff(source=None), self.CAP)["status"], "unverified")

    def test_owner_pick_protected(self):
        pick = owner("gpt-6.2-astra", "xhigh")
        a = audit(self.exp(), self.eff(), self.CAP, owner_pick=pick)
        self.assertTrue(a["owner_pick_protected"])
        self.assertEqual(a["status"], "drift")
        self.assertEqual([c["to"] for c in a["corrections"] if c["field"] == "model"], ["gpt-6.2-astra"])

    def test_model_only_owner_pick_has_no_invented_effort_correction(self):
        pick = owner("gpt-6.1-sol")
        expected = sel("coding", owner_pick=pick)
        checked = audit(expected, self.eff(), self.CAP, owner_pick=pick)
        self.assertEqual(checked["status"], "unverified")
        self.assertEqual(checked["fields"]["effort"], "unverified")
        self.assertEqual(checked["effectiveObserved"]["effort"]["value"], "low")
        self.assertFalse(any(item["field"] == "effort" for item in checked["corrections"]))

    def test_observed_default_tier_matches_standard_intent_but_absence_is_unverified(self):
        expected = self.exp()
        explicit = audit(expected, self.eff(service_tier="default"), self.CAP)
        self.assertEqual(explicit["status"], "verified")
        self.assertEqual(explicit["effectiveObserved"]["service_tier"]["value"], "default")
        absent = self.eff()
        del absent["service_tier"]
        checked = audit(expected, absent, self.CAP)
        self.assertEqual(checked["status"], "unverified")
        self.assertNotIn("service_tier", checked["effectiveObserved"])


class EvidenceGuards(unittest.TestCase):
    def test_catalog_normalization_cannot_launder_missing_source_or_naive_time(self):
        with self.assertRaises(ValueError):
            tp.normalize_catalog("codex", codex_raw(), "2026-11-29T12:00:00", "native model/list")
        with self.assertRaises(ValueError):
            tp.normalize_catalog("codex", codex_raw(), NOW, "")

    def test_missing_state_and_mutable_preferences_cannot_approve_first_sight(self):
        raw = codex_raw()
        raw["data"].append(cx("gpt-7-sol"))
        catalog = cat(raw)
        policy = copy.deepcopy(POLICY)
        policy["classes"]["coding"]["preferences"]["codex"] = [{"model": "gpt-7-sol", "effort": "low"}]
        state = reconcile(None, catalog, [], policy)
        self.assertEqual(state["active"], [])
        blocked = tp.select_task("coding", "codex", catalog, policy, now=NOW, reconciliation=state)
        self.assertEqual(blocked["gap"]["tried"][0]["reason"], "pair_not_validated_for_class")

    def test_pre_fix_approval_state_does_not_carry_unproved_baseline_pairs(self):
        state = {"surface": "codex", "catalog_version": cat()["version"],
                 "active": [{"model": "gpt-6.1-sol", "efforts": ["low"]}]}
        updated = reconcile(state, cat(), [], POLICY)
        self.assertNotIn(("gpt-6.1-sol", "low"), tp._pairs(updated["active"]))

    def test_observed_canonical_identity_is_dispatched_and_alias_upgrade_becomes_candidate(self):
        first = cat({"data": [cx("sonnet", canonical_id="canonical-sonnet-one")]}, surface="claude")
        state = seeded(first)
        selected = tp.select_task("coding", "claude", first, POLICY, now=NOW, reconciliation=state)
        self.assertEqual(selected["model"], "canonical-sonnet-one")
        self.assertIn("sonnet", selected["aliases"])
        second = cat({"data": [cx("sonnet", canonical_id="canonical-sonnet-two")]}, surface="claude")
        upgraded = reconcile(state, second, [], POLICY)
        self.assertNotIn(("canonical-sonnet-two", "low"), tp._pairs(upgraded["active"]))
        self.assertIsNone(tp.select_task("coding", "claude", second, POLICY, now=NOW, reconciliation=upgraded)["model"])

    def test_selection_requires_reconciled_active_pair_even_after_policy_edit(self):
        previous = seeded(cat())
        raw = codex_raw()
        raw["data"].append(cx("gpt-7-sol"))
        catalog = cat(raw)
        state = reconcile(previous, catalog, [], POLICY)
        edited = copy.deepcopy(POLICY)
        edited["classes"]["coding"]["preferences"]["codex"] = [{"model": "gpt-7-sol", "effort": "low"}]
        missing = tp.select_task("coding", "codex", catalog, edited, now=NOW)
        self.assertEqual(missing["gap"]["reason"], "catalog_not_reconciled")
        blocked = tp.select_task("coding", "codex", catalog, edited, now=NOW, reconciliation=state)
        self.assertEqual(blocked["gap"]["tried"][0]["reason"], "pair_not_validated_for_class")
        self.assertIsNone(blocked["model"])

    def test_future_or_invalid_catalog_is_never_fresh(self):
        for stamp in ("2040-01-01T00:00:00Z", "not-a-time", "2026-11-29T12:00:00"):
            catalog = cat()
            catalog["observed_at"] = stamp
            selected = tp.select_task("coding", "codex", catalog, POLICY, now=NOW)
            self.assertIsNone(selected["model"])
            with self.assertRaises(ValueError):
                reconcile(None, catalog, [], POLICY)

    def test_promotion_requires_fresh_classified_identified_quality_evidence(self):
        previous = seeded(cat())
        raw = codex_raw()
        raw["data"].append(cx("gpt-7-sol"))
        catalog = cat(raw)
        receipt = {"provider": "codex", "model": "gpt-7-sol", "effort": "low", "catalog_version": catalog["version"],
                   "task": "coding", "test_passed": True, "validation_id": "quality-1", "source": "test run log",
                   "evidence_kind": "quality_verification", "observed_at": NOW}
        for bad in ({"observed_at": None}, {"observed_at": "2026-11-20T12:00:00Z"},
                    {"observed_at": "2040-01-01T00:00:00Z"}, {"observed_at": "invalid"},
                    {"validation_id": None}, {"evidence_kind": "transport_result"}, {"task": "invented"}):
            state = reconcile(previous, catalog, [{**receipt, **bad}], POLICY)
            self.assertNotIn(("gpt-7-sol", "low"), tp._pairs(state["active"]))
        valid = reconcile(previous, catalog, [receipt], POLICY)
        self.assertIn(("gpt-7-sol", "low"), tp._pairs(valid["active"]))

    def test_missing_or_inherited_provenance_cannot_claim_an_owner_override(self):
        for origin in (None, "inherited", "host_default", "provider_default"):
            selected = sel("chief", owner_pick={"model": "gpt-6.1-sol", "effort": "low", "origin": origin})
            self.assertFalse(selected["owner_pick"])
            self.assertEqual(selected["model"], "gpt-6.2-astra")
        unverified = sel("chief", owner_pick={"model": "gpt-6.1-sol", "effort": "low", "origin": "owner"})
        self.assertEqual(unverified["gap"]["reason"], "owner_pick_provenance_missing")
        self.assertIsNone(unverified["model"])

    def test_effective_audit_rejects_stale_preselection_or_requested_only_evidence(self):
        expected = sel("coding")
        effective = {"model": expected["model"], "effort": expected["effort"], "service_tier": None,
                     "source": "native turn receipt", "evidence_kind": "runtime_observation", "observed_at": NOW}
        for bad in ({"observed_at": "2026-11-28T12:00:00Z"}, {"observed_at": "2040-01-01T00:00:00Z"},
                    {"observed_at": "invalid"}, {"observed_at": "2026-11-29T11:59:59Z"},
                    {"evidence_kind": "cli_arguments_accepted"}):
            checked = audit(expected, {**effective, **bad}, Audit.CAP)
            self.assertEqual(checked["status"], "unverified")
        self.assertEqual(audit(expected, effective, Audit.CAP)["status"], "verified")

    def test_ultra_is_never_automatic_even_for_a_security_class(self):
        policy = copy.deepcopy(POLICY)
        policy["classes"]["security_review"]["preferences"]["codex"] = [{"model": "gpt-6.2-astra", "effort": "ultra"}]
        state = seeded(cat(), policy)
        selected = tp.select_task("security_review", "codex", cat(), policy, now=NOW, reconciliation=state)
        self.assertEqual(selected["gap"]["tried"][0]["reason"], "effort_requires_explicit_owner")
        self.assertEqual(sel("security_review", owner_pick=owner("gpt-6.2-astra", "ultra"))["effort"], "ultra")

    def test_owner_alias_can_match_the_catalog_normalized_runtime_model(self):
        catalog = cat({"data": [cx("canonical-opus", aliases=["opus"])]}, surface="claude")
        pick = owner("opus", "medium")
        selected = tp.select_task("chief", "claude", catalog, POLICY, owner_pick=pick, now=NOW)
        self.assertEqual(selected["model"], "canonical-opus")
        effective = {"model": "canonical-opus", "effort": "medium", "service_tier": None,
                     "source": "native turn receipt", "evidence_kind": "runtime_observation", "observed_at": NOW}
        self.assertEqual(audit(selected, effective, Audit.CAP, owner_pick=pick)["status"], "verified")


class ClassScopedApprovals(unittest.TestCase):
    def setUp(self):
        self.catalog = cat()
        self.policy = copy.deepcopy(POLICY)
        for task_class in ("simple_search", "chief"):
            self.policy["classes"][task_class]["preferences"]["codex"] = [{"model": "gpt-6.1-sol", "effort": "low"}]

    def receipt(self, task_class, model="gpt-6.1-sol", effort="low"):
        return {"provider": "codex", "model": model, "effort": effort,
                "catalog_version": self.catalog["version"], "task_class": task_class,
                "test_passed": True, "validation_id": "probe-" + task_class,
                "source": "class-specific quality test fixture", "evidence_kind": "quality_verification", "observed_at": NOW}

    def select(self, task_class, state, **kwargs):
        return tp.select_task(task_class, "codex", self.catalog, self.policy, now=NOW,
                              reconciliation=state, **kwargs)

    def test_search_only_pass_does_not_approve_coding_or_judgment(self):
        state = reconcile(None, self.catalog, [self.receipt("simple_search")], self.policy)
        self.assertEqual(tp._scoped_pairs(state["active"]), {("gpt-6.1-sol", "low", "simple_search")})
        self.assertEqual(self.select("simple_search", state)["status"], "selected")
        for task_class in ("coding", "chief"):
            denied = self.select(task_class, state)
            self.assertIsNone(denied["model"])
            self.assertEqual(denied["gap"]["tried"][0]["reason"], "pair_not_validated_for_class")

    def test_escalation_requires_approval_for_effective_target_class(self):
        receipts = [self.receipt("coding"), self.receipt("coding", "gpt-6.2-sol", "medium")]
        state = reconcile(None, self.catalog, receipts, self.policy)
        denied = self.select("coding", state, verification_failures=2)
        self.assertEqual(denied["effective_class"], "complex_coding")
        self.assertIsNone(denied["model"])
        receipts.append(self.receipt("complex_coding", "gpt-6.2-sol", "medium"))
        state = reconcile(state, self.catalog, receipts, self.policy)
        allowed = self.select("coding", state, verification_failures=2)
        self.assertEqual((allowed["status"], allowed["effective_class"], allowed["model"]),
                         ("selected", "complex_coding", "gpt-6.2-sol"))

    def test_refresh_preserves_the_original_class_scope(self):
        state = reconcile(None, self.catalog, [self.receipt("simple_search")], self.policy)
        refreshed = cat(at="2026-11-29T13:00:00Z")
        state = reconcile(state, refreshed, [], self.policy, now=refreshed["observed_at"])
        self.assertEqual(tp._scoped_pairs(state["active"]), {("gpt-6.1-sol", "low", "simple_search")})
        denied = tp.select_task("coding", "codex", refreshed, self.policy, now=refreshed["observed_at"], reconciliation=state)
        self.assertIsNone(denied["model"])

    def test_legacy_unscoped_state_and_unscoped_rows_are_not_broadened(self):
        for schema in (2, 3):
            previous = {"approval_schema": schema, "surface": "codex", "catalog_version": self.catalog["version"],
                        "observed_at": NOW, "active": [{"model": "gpt-6.1-sol", "efforts": ["low"]}]}
            state = reconcile(previous, self.catalog, [], self.policy)
            self.assertEqual(state["active"], [])
            self.assertIn(("gpt-6.1-sol", "low", "coding"), tp._scoped_pairs(state["candidates"]))
            self.assertIsNone(self.select("coding", state)["model"])


SRC = {"source": "assignment record", "record_id": "rec-1"}


def ac(**kw):
    c = {"schema": "assignment-contract/1", "source": dict(SRC)}
    c.update(kw)
    return c


def classify(**kw):
    return tp.classify_assignment(ac(**kw), POLICY)


REPLAY = {"kind": "script", "ref": "tools/nightly_reconcile.py", "model_judgment": False}


class AssignmentClassification(unittest.TestCase):
    CASES = [
        ("simple_search", dict(intent="lookup", evidence_breadth="known")),
        ("simple_search", dict(intent="lookup", evidence_breadth="known", metadata={"domain": "financial data"})),
        ("advanced_research", dict(intent="research", evidence_breadth="multi_source", conflict_synthesis=True)),
        ("coding", dict(intent="implement", complexity="bounded")),
        ("complex_coding", dict(intent="implement", complexity="multi_component")),
        ("pure_design", dict(intent="design", complexity="architecture")),
        ("verification", dict(intent="verify", independent_verification=True)),
        ("security_review", dict(intent="security_review", trust_boundary=True)),
        ("judgment", dict(intent="judge", judgment="bounded", risk="low")),
        ("risk_high", dict(intent="judge", judgment="high_stakes", risk="material")),
        ("risk_high", dict(intent="judge", judgment="high_stakes", risk="low", reserved_effects=["money"])),
        ("triage", dict(intent="triage")),
        ("coo_routine", dict(intent="routine_operation")),
        ("coo_planning", dict(intent="plan", workstreams="single")),
        ("chief", dict(intent="plan", workstreams="cross")),
        ("chief", dict(intent="prioritize", workstreams="cross")),
    ]

    def test_mapping_by_actual_work(self):
        for want, kw in self.CASES:
            r = classify(**kw)
            self.assertEqual((r["task_class"], r["executor"], r["gaps"]), (want, "model", []), kw)
            self.assertIn(want, POLICY["classes"])
            self.assertEqual(r["schema"], "assignment-classification/1")
            self.assertEqual(len(r["contract_digest"]), 64)
            self.assertTrue(r["evidence"][0]["plan_only"])

    def test_financial_data_is_search_but_scripted_replay_and_quality_judgment_differ(self):
        self.assertEqual(classify(intent="lookup", evidence_breadth="known")["task_class"], "simple_search")
        replay = classify(intent="replay", replay=REPLAY)
        self.assertEqual((replay["executor"], replay["task_class"], replay["gaps"]), ("deterministic", None, []))
        self.assertEqual(classify(intent="verify", independent_verification=True)["task_class"], "verification")
        # financial DATA alone never reaches risk_high; only judgment plus risk/effect does
        self.assertEqual(classify(intent="lookup", evidence_breadth="known", metadata={"domain": "money"})["task_class"], "simple_search")
        r = classify(intent="judge", judgment="high_stakes", risk="low")
        self.assertIsNone(r["task_class"])
        self.assertEqual(r["gaps"][0]["field"], "risk")

    def test_role_title_provider_cannot_change_classification(self):
        labels = {"role": "Chief Operating Officer", "title": "VP", "provider": "claude", "model": "opus", "task_id": "chief-1"}
        for want, kw in self.CASES:
            bare = {k: v for k, v in kw.items() if k != "metadata"}
            base = classify(**bare)
            self.assertEqual(base["task_class"], want)
            for label in (labels, {"role": "chief"}, {"title": "COO"}, {"provider": "codex"}):
                other = classify(**{**bare, "metadata": label})
                self.assertEqual(other, base, (kw, label))  # class, executor, evidence and digest all identical
        for field in ("role", "title", "job_title", "provider", "model", "task_id", "task_class"):
            r = classify(intent="triage", **{field: "x"})
            self.assertEqual((r["task_class"], r["gaps"][0]["reason"], r["gaps"][0]["field"]), (None, "forbidden_identity_field", field))

    def test_missing_and_contradictory_contracts_are_actionable_gaps(self):
        r = tp.classify_assignment({"schema": "assignment-contract/1", "source": SRC}, POLICY)
        self.assertEqual((r["task_class"], r["gaps"][0]["field"]), (None, "intent"))
        bad = [dict(intent="lookup"), dict(intent="research", evidence_breadth="known", conflict_synthesis=False),
               dict(intent="research", evidence_breadth="multi_source", conflict_synthesis=False),
               dict(intent="lookup", evidence_breadth="multi_source"),
               dict(intent="implement", complexity="architecture"), dict(intent="design", complexity="bounded"),
               dict(intent="verify", independent_verification=False), dict(intent="security_review", trust_boundary=False),
               dict(intent="judge", judgment="none", risk="low"), dict(intent="prioritize", workstreams="single"),
               dict(intent="plan"), dict(intent="triage", judgment="high_stakes"), dict(intent="bogus"),
               dict(intent="triage", surprise=1), dict(intent="triage", risk="huge"), dict(intent="triage", reserved_effects=["x"])]
        for kw in bad:
            r = classify(**kw)
            self.assertIsNone(r["task_class"], kw)
            self.assertIsNone(r["executor"], kw)
            self.assertTrue(r["gaps"] and all(g["action"] for g in r["gaps"]), kw)
        self.assertIsNone(tp.classify_assignment({"intent": "triage"}, POLICY)["task_class"])  # no schema, no source
        self.assertIsNone(tp.classify_assignment("chief", POLICY)["task_class"])
        self.assertIsNone(tp.classify_assignment(ac(intent="triage"), {"classes": {}})["task_class"])  # class absent from policy

    def test_deterministic_replay_needs_real_reference_and_no_judgment(self):
        for ref in (None, {}, {**REPLAY, "ref": ""}, {**REPLAY, "ref": "run the thing"}, {**REPLAY, "kind": "model"},
                    {**REPLAY, "model_judgment": True}, {"kind": "script", "ref": "a.py"}, "a.py"):
            r = classify(intent="replay", replay=ref)
            self.assertEqual((r["executor"], r["task_class"]), (None, None), ref)
            self.assertTrue(r["gaps"], ref)
        self.assertEqual(classify(intent="replay")["gaps"][0]["reason"], "missing_feature")
        for extra in (dict(judgment="bounded"), dict(independent_verification=True)):
            r = classify(intent="replay", replay=REPLAY, **extra)
            self.assertEqual((r["executor"], r["gaps"][0]["reason"]), (None, "replay_requires_no_judgment"))
        self.assertTrue(classify(intent="replay", replay=REPLAY)["evidence"][0]["plan_only"])

    def test_owner_reserved_effects_are_recorded_never_approved(self):
        r = classify(intent="implement", complexity="bounded", reserved_effects=["legal", "money", "irreversible", "money"])
        self.assertEqual(r["task_class"], "coding")
        eff = [e for e in r["evidence"] if e["rule"] == "owner_reserved_effects"][0]
        self.assertEqual(eff["effects"], ["irreversible", "legal", "money"])
        self.assertIn("never approves", eff["note"])
        self.assertTrue(all("approved" not in e and "grant" not in e for e in r["evidence"][:1]))
        self.assertEqual(sel("coding", owner_pick=owner("gpt-6.1-sol", "low"))["source"], "owner_pick")

    def test_classification_uses_existing_classes_and_leaves_selection_unchanged(self):
        used = {want for want, _ in self.CASES}
        self.assertTrue(used <= set(POLICY["classes"]))
        before = {t: (sel(t)["model"], sel(t)["effort"], sel(t)["status"]) for t in POLICY["classes"]}
        for _, kw in self.CASES:
            classify(**kw)
        self.assertEqual(before, {t: (sel(t)["model"], sel(t)["effort"], sel(t)["status"]) for t in POLICY["classes"]})
        self.assertEqual(sel("security_review")["effort"], "max")
        self.assertEqual(sel("coding")["effort"], "low")

    def test_declared_high_stakes_judgment_cannot_hide_under_another_intent(self):
        hs = dict(judgment="high_stakes", risk="material")
        for kw in (dict(intent="routine_operation"), dict(intent="implement", complexity="bounded"),
                   dict(intent="implement", complexity="multi_component"), dict(intent="plan", workstreams="single"),
                   dict(intent="plan", workstreams="cross"), dict(intent="prioritize", workstreams="cross"),
                   dict(intent="triage"), dict(intent="lookup", evidence_breadth="known"),
                   dict(intent="verify", independent_verification=True), dict(intent="security_review", trust_boundary=True),
                   dict(intent="research", evidence_breadth="multi_source", conflict_synthesis=True),
                   dict(intent="design", complexity="architecture"), dict(intent="replay", replay=REPLAY)):
            for extra in (hs, dict(judgment="high_stakes")):
                r = classify(**kw, **extra)
                self.assertEqual((r["task_class"], r["executor"], r["evidence"]), (None, None, []), (kw, extra))
                self.assertTrue(r["gaps"] and all(g["action"] for g in r["gaps"]), (kw, extra))
                if kw["intent"] != "replay":
                    self.assertEqual((r["gaps"][0]["reason"], r["gaps"][0]["field"]), ("contradictory_features", "judgment"), kw)
                    self.assertIn("split", r["gaps"][0]["action"])
        # reserved effects never make it permission or hide the conflict
        r = classify(intent="routine_operation", reserved_effects=["money"], **hs)
        self.assertEqual((r["task_class"], r["gaps"][0]["reason"]), (None, "contradictory_features"))

    def test_high_stakes_conflict_does_not_upgrade_data_lookups_or_ordinary_judgment(self):
        # positive controls: nothing here declares high-stakes judgment against a non-judge intent
        controls = [("simple_search", dict(intent="lookup", evidence_breadth="known", metadata={"domain": "financial data"})),
                    ("simple_search", dict(intent="lookup", evidence_breadth="known", judgment="none", risk="material")),
                    ("verification", dict(intent="verify", independent_verification=True, judgment="bounded", risk="low",
                                          metadata={"domain": "read-only accounting"})),
                    ("verification", dict(intent="verify", independent_verification=True, judgment="bounded", risk="material")),
                    ("coding", dict(intent="implement", complexity="bounded", judgment="bounded", risk="low")),
                    ("coo_routine", dict(intent="routine_operation", judgment="none", risk="none")),
                    ("judgment", dict(intent="judge", judgment="bounded", risk="material", metadata={"domain": "financial QA"})),
                    ("risk_high", dict(intent="judge", judgment="high_stakes", risk="material"))]
        for want, kw in controls:
            r = classify(**kw)
            self.assertEqual((r["task_class"], r["executor"], r["gaps"]), (want, "model", []), kw)
        r = classify(intent="replay", replay=REPLAY, judgment="none", risk="material")
        self.assertEqual((r["executor"], r["task_class"], r["gaps"]), ("deterministic", None, []))
        r = classify(intent="replay", replay=REPLAY, judgment="high_stakes", risk="material")
        self.assertEqual((r["executor"], r["gaps"][0]["reason"]), (None, "replay_requires_no_judgment"))

    def test_reserved_effects_stay_owner_reserved_for_every_class_and_executor(self):
        for kw in (dict(intent="judge", judgment="high_stakes", risk="material"), dict(intent="implement", complexity="bounded"),
                   dict(intent="lookup", evidence_breadth="known"), dict(intent="replay", replay=REPLAY),
                   dict(intent="verify", independent_verification=True)):
            r = classify(reserved_effects=["legal", "money", "irreversible"], **kw)
            self.assertTrue(r["task_class"] or r["executor"] == "deterministic", kw)
            effects = [e for e in r["evidence"] if e["rule"] == "owner_reserved_effects"]
            self.assertEqual(effects[0]["effects"], ["irreversible", "legal", "money"], kw)
            self.assertIn("never approves", effects[0]["note"])
            self.assertTrue(all(e.get("plan_only") is not False and "approved" not in e for e in r["evidence"]))

def ctx(**kw):
    c = {"account": "acct-a", "contract_digest": "d" * 64, "input_group": "grp-1", "unit": "usd", "currency": "USD"}
    c.update(kw)
    return c


def ob(model, effort, cost, n=None, **kw):
    o = {"observation_id": "obs-%s-%s" % (model, effort) if n is None else n, "source": "billing export fixture",
         "observed_at": NOW, "surface": "codex", "account": "acct-a", "model": model, "effort": effort,
         "task_class": "coding", "contract_digest": "d" * 64, "input_group": "grp-1", "cost": cost, "unit": "usd",
         "currency": "USD"}
    o.update(kw)
    return o


class CostRanking(unittest.TestCase):
    def rank(self, observations, context=None, task="coding", **kw):
        return sel(task, comparable_observations=observations, ranking_context=ctx() if context is None else context, **kw)

    def complete(self, a, b):
        return [ob("gpt-6.1-sol", "low", a), ob("gpt-6.2-sol", "low", b)]

    def test_no_observations_is_exactly_the_old_behaviour(self):
        r = sel("coding")
        self.assertEqual((r["model"], r["source"], r["pricing"], r["ranking"]), ("gpt-6.1-sol", "policy", "unknown", None))

    def test_complete_known_costs_choose_cheaper_valid_pair_and_keep_evidence(self):
        r = self.rank(self.complete(5.0, 2.5))
        self.assertEqual((r["status"], r["model"], r["effort"], r["source"], r["fallback"]),
                         ("selected", "gpt-6.2-sol", "low", "cost_ranking", False))
        self.assertEqual((r["ranking"]["claim"], r["pricing"], r["service_tier"]), ("lowest_measured_cost", "observed_comparable", None))
        self.assertEqual(r["ranking"]["selected_observation_id"], "obs-gpt-6.2-sol-low")
        self.assertEqual(sorted(r["ranking"]["evidence_ids"]), ["obs-gpt-6.1-sol-low", "obs-gpt-6.2-sol-low"])
        r = self.rank(self.complete(1.0, 2.5))
        self.assertEqual((r["model"], r["source"]), ("gpt-6.1-sol", "policy"))
        r = self.rank(self.complete(3, 3))  # tie -> policy order
        self.assertEqual(r["model"], "gpt-6.1-sol")
        self.assertEqual(r["ranking"]["claim"], "lowest_measured_cost")

    def test_unknown_or_unusable_costs_never_invent_a_ranking(self):
        bad_costs = [None, 0, -1, float("nan"), float("inf"), "2.5", True]
        for bad in bad_costs:
            r = self.rank([ob("gpt-6.1-sol", "low", 9.0), ob("gpt-6.2-sol", "low", bad)])
            self.assertEqual((r["model"], r["source"], r["pricing"]), ("gpt-6.1-sol", "policy", "unknown"), bad)
            rk = r["ranking"]
            self.assertEqual((rk["status"], rk["claim"]), ("not_ranked", None), bad)
            self.assertEqual([c["cost"] for c in rk["candidates"]], [9.0, None])
            reasons = {x["reason"] for x in rk["limitations"]}
            self.assertTrue({"incomplete_comparable_ranking", "no_comparable_observation"} <= reasons, bad)
            self.assertIn("cost_unknown_or_invalid", {x["reason"] for x in rk["ignored_observations"]})
        r = self.rank([ob("gpt-6.2-sol", "low", 1.0)])  # one pair unpriced: cheaper one cannot win on partial data
        self.assertEqual(r["model"], "gpt-6.1-sol")

    def test_measured_zero_ranks_but_unknown_or_unlabelled_zero_does_not(self):
        zero = dict(cost_basis="measured_zero")
        r = self.rank([ob("gpt-6.1-sol", "low", 9.0), ob("gpt-6.2-sol", "low", 0.0, **zero)])
        self.assertEqual((r["model"], r["source"], r["fallback"], r["pricing"]), ("gpt-6.2-sol", "cost_ranking", False, "observed_comparable"))
        rk = r["ranking"]
        self.assertEqual((rk["status"], rk["claim"], rk["selected_observation_id"]), ("ranked", "lowest_measured_cost", "obs-gpt-6.2-sol-low"))
        self.assertEqual([(c["cost"], c["cost_basis"]) for c in rk["candidates"]], [(9.0, "measured"), (0.0, "measured_zero")])
        self.assertEqual(rk["ignored_observations"], [])
        r = self.rank([ob("gpt-6.1-sol", "low", 0, **zero), ob("gpt-6.2-sol", "low", 0, **zero)])  # zero tie -> policy order
        self.assertEqual((r["model"], r["ranking"]["claim"]), ("gpt-6.1-sol", "lowest_measured_cost"))
        r = self.rank([ob("gpt-6.1-sol", "low", 0, **zero), ob("gpt-6.2-sol", "low", 0.5)])  # first-eligible zero stays cheapest
        self.assertEqual((r["model"], r["source"]), ("gpt-6.1-sol", "policy"))
        # unknown / unlabelled / mislabelled zero is still unranked, never a price
        for bad in (dict(), dict(cost_basis="measured"), dict(cost_basis="unknown"), dict(cost_basis=None), dict(cost_basis="measured_zero", cost=None),
                    dict(cost_basis="measured_zero", cost=-1), dict(cost_basis="measured_zero", cost=2.0), dict(cost_basis="estimated")):
            kw = {"cost": 0.0, **bad}
            cost_value = kw.pop("cost")
            r = self.rank([ob("gpt-6.1-sol", "low", 9.0), ob("gpt-6.2-sol", "low", cost_value, **kw)])
            self.assertEqual((r["model"], r["ranking"]["claim"], r["pricing"]), ("gpt-6.1-sol", None, "unknown"), bad)
            self.assertIn("cost_unknown_or_invalid", {x["reason"] for x in r["ranking"]["ignored_observations"]}, bad)
        # a positive measured cost keeps working with or without an explicit basis, and unknown stays null beside a zero
        r = self.rank([ob("gpt-6.1-sol", "low", 4.0, cost_basis="measured"), ob("gpt-6.2-sol", "low", 3.0)])
        self.assertEqual(r["model"], "gpt-6.2-sol")
        r = self.rank([ob("gpt-6.1-sol", "low", None), ob("gpt-6.2-sol", "low", 0.0, **zero)])  # one zero + one unknown: incomplete
        self.assertEqual((r["model"], r["ranking"]["claim"]), ("gpt-6.1-sol", None))
        self.assertEqual([c["cost"] for c in r["ranking"]["candidates"]], [None, 0.0])
        self.assertIn("incomplete_comparable_ranking", {x["reason"] for x in r["ranking"]["limitations"]})

    def test_measured_zero_obeys_every_comparability_and_protection_gate(self):
        zero = dict(cost_basis="measured_zero")
        for field, value in (("currency", "SEK"), ("unit", "credits"), ("account", "acct-b"), ("task_class", "triage"),
                             ("contract_digest", "e" * 64), ("input_group", "grp-2"), ("surface", "claude"),
                             ("observed_at", "2026-11-20T12:00:00Z"), ("observed_at", "2040-01-01T00:00:00Z"),
                             ("source", ""), ("observation_id", None)):
            r = self.rank([ob("gpt-6.1-sol", "low", 9.0), ob("gpt-6.2-sol", "low", 0.0, **zero, **{field: value})])
            self.assertEqual((r["model"], r["ranking"]["claim"]), ("gpt-6.1-sol", None), (field, value))
        r = self.rank([ob("gpt-6.2-sol", "low", 0.0, **zero)])  # incomplete comparable set
        self.assertEqual((r["model"], r["ranking"]["claim"]), ("gpt-6.1-sol", None))
        r = self.rank([ob("gpt-6.1-sol", "low", 9.0), ob("gpt-6.2-sol", "low", 0.0, n="a", **zero), ob("gpt-6.2-sol", "low", 7.0, n="b")])
        self.assertIn("conflicting_observations", {x["reason"] for x in r["ranking"]["limitations"]})  # same-time conflict -> unknown
        self.assertEqual(r["model"], "gpt-6.1-sol")
        pair = [ob("gpt-6.1-sol", "low", 9.0), ob("gpt-6.2-sol", "low", 0.0, **zero)]
        r = self.rank(pair, owner_pick=owner("gpt-6.1-sol", "low"))
        self.assertEqual((r["model"], r["source"], r["ranking"]), ("gpt-6.1-sol", "owner_pick", None))
        r = sel("coding", cat(at="2026-11-27T12:00:00Z"), comparable_observations=pair, ranking_context=ctx())
        self.assertEqual((r["status"], r["model"]), ("stale", None))
        raw = codex_raw()
        raw["data"].append(cx("gpt-7-sol"))
        catalog = cat(raw)
        policy = copy.deepcopy(POLICY)
        policy["classes"]["coding"]["preferences"]["codex"].append({"model": "gpt-7-sol", "effort": "low"})
        state = reconcile(None, catalog, quality_receipts(catalog, POLICY), policy)
        r = tp.select_task("coding", "codex", catalog, policy, now=NOW, reconciliation=state, ranking_context=ctx(),
                           comparable_observations=[*pair, ob("gpt-7-sol", "low", 0.0, **zero)])
        self.assertEqual((r["model"], r["ranking"]["claim"]), ("gpt-6.2-sol", "lowest_measured_cost"))  # unvalidated free pair cannot win
        self.assertIn("not_eligible_policy_pair", {x["reason"] for x in r["ranking"]["ignored_observations"]})

    def test_stale_future_malformed_or_sourceless_observations_are_ignored(self):
        for bad in ({"observed_at": "2026-11-20T12:00:00Z"}, {"observed_at": "2040-01-01T00:00:00Z"},
                    {"observed_at": "2026-11-29T11:00:00"}, {"observed_at": "invalid"}, {"observed_at": None},
                    {"source": ""}, {"source": None}, {"observation_id": None}):
            r = self.rank([ob("gpt-6.1-sol", "low", 9.0), ob("gpt-6.2-sol", "low", 1.0, **bad)])
            self.assertEqual((r["model"], r["ranking"]["status"]), ("gpt-6.1-sol", "not_ranked"), bad)
        r = self.rank([ob("gpt-6.1-sol", "low", 9.0), "junk", ob("gpt-6.2-sol", "low", 1.0)])
        self.assertEqual(r["ranking"]["ignored_observations"][0]["reason"], "malformed_observation")
        self.assertEqual(r["model"], "gpt-6.2-sol")  # junk is skipped; the rest is still complete

    def test_currency_unit_account_class_contract_input_mismatch_fall_back_with_gaps(self):
        for field, value in (("currency", "SEK"), ("unit", "credits"), ("account", "acct-b"), ("task_class", "triage"),
                             ("contract_digest", "e" * 64), ("input_group", "grp-2"), ("surface", "claude")):
            r = self.rank([ob("gpt-6.1-sol", "low", 9.0), ob("gpt-6.2-sol", "low", 1.0, **{field: value})])
            self.assertEqual((r["model"], r["ranking"]["claim"]), ("gpt-6.1-sol", None), field)
            self.assertIn(field + "_mismatch", {x["reason"] for x in r["ranking"]["ignored_observations"]})
            self.assertIn("no_comparable_observation", {x["reason"] for x in r["ranking"]["limitations"]})
        # nothing is converted: a credit unit with no currency only ranks against a matching context
        r = self.rank([ob("gpt-6.1-sol", "low", 9, unit="credits", currency=None),
                       ob("gpt-6.2-sol", "low", 1, unit="credits", currency=None)], ctx(unit="credits", currency=None))
        self.assertEqual((r["model"], r["ranking"]["claim"]), ("gpt-6.2-sol", "lowest_measured_cost"))

    def test_incomplete_context_or_no_observations_keep_policy_order(self):
        for bad_ctx in (None, {}, ctx(account=""), ctx(contract_digest=None), ctx(input_group=" "), ctx(unit=None),
                        {k: v for k, v in ctx().items() if k != "currency"}):
            r = self.rank(self.complete(9, 1), context=bad_ctx if bad_ctx is not None else {})
            self.assertEqual((r["model"], r["ranking"]["claim"]), ("gpt-6.1-sol", None))
            self.assertIn("ranking_context_incomplete", {x["reason"] for x in r["ranking"]["limitations"]})
        r = sel("coding", comparable_observations=[], ranking_context=ctx())
        self.assertIn("no_comparable_observations", {x["reason"] for x in r["ranking"]["limitations"]})
        self.assertEqual(r["model"], "gpt-6.1-sol")
        r = sel("coding", ranking_context=ctx())
        self.assertEqual((r["model"], r["ranking"]["status"]), ("gpt-6.1-sol", "not_ranked"))

    def test_conflicting_same_time_costs_for_one_pair_are_unknown_latest_wins_otherwise(self):
        r = self.rank([ob("gpt-6.1-sol", "low", 9.0), ob("gpt-6.2-sol", "low", 1.0, n="a"), ob("gpt-6.2-sol", "low", 8.0, n="b")])
        self.assertEqual((r["model"], r["ranking"]["claim"]), ("gpt-6.1-sol", None))
        self.assertIn("conflicting_observations", {x["reason"] for x in r["ranking"]["limitations"]})
        r = self.rank([ob("gpt-6.1-sol", "low", 9.0), ob("gpt-6.2-sol", "low", 8.0, n="old", observed_at="2026-11-29T10:00:00Z"),
                       ob("gpt-6.2-sol", "low", 1.0, n="new")])
        self.assertEqual((r["model"], r["ranking"]["selected_observation_id"]), ("gpt-6.2-sol", "new"))

    def test_unvalidated_retired_or_unsupported_cheaper_pairs_cannot_win(self):
        raw = codex_raw()
        raw["data"].append(cx("gpt-7-sol"))  # new model: candidate only, no class approval
        catalog = cat(raw)
        policy = copy.deepcopy(POLICY)
        policy["classes"]["coding"]["preferences"]["codex"].append({"model": "gpt-7-sol", "effort": "low"})
        state = reconcile(None, catalog, [r for r in quality_receipts(catalog, POLICY)], policy)
        obs = [ob("gpt-6.1-sol", "low", 9.0), ob("gpt-6.2-sol", "low", 8.0), ob("gpt-7-sol", "low", 0.01)]
        r = tp.select_task("coding", "codex", catalog, policy, now=NOW, reconciliation=state,
                           comparable_observations=obs, ranking_context=ctx())
        self.assertEqual((r["model"], r["ranking"]["claim"]), ("gpt-6.2-sol", "lowest_measured_cost"))
        self.assertIn("not_eligible_policy_pair", {x["reason"] for x in r["ranking"]["ignored_observations"]})
        self.assertNotIn("gpt-7-sol", [c["model"] for c in r["ranking"]["candidates"]])
        # unknown effort / retired model
        r = self.rank(self.complete(9, 8) + [ob("gpt-6.2-sol", "turbo", 0.01, n="t")])
        self.assertEqual(r["model"], "gpt-6.2-sol")
        self.assertIn("not_eligible_policy_pair", {x["reason"] for x in r["ranking"]["ignored_observations"]})
        raw = codex_raw()
        raw["data"][1] = cx("gpt-6.1-sol", upgradeInfo={"retirementAt": 1})
        r = sel("coding", cat(raw), comparable_observations=self.complete(0.01, 9.0), ranking_context=ctx())
        self.assertEqual((r["model"], r["ranking"]["candidates"][0]["model"]), ("gpt-6.2-sol", "gpt-6.2-sol"))
        self.assertEqual(len(r["ranking"]["candidates"]), 1)

    def test_price_cannot_bypass_owner_pick_stale_catalog_class_approval_or_effort_caps(self):
        cheap = self.complete(9.0, 0.01)
        r = self.rank(cheap, owner_pick=owner("gpt-6.1-sol", "low"))
        self.assertEqual((r["model"], r["source"], r["ranking"]), ("gpt-6.1-sol", "owner_pick", None))
        r = sel("coding", cat(at="2026-11-27T12:00:00Z"), comparable_observations=cheap, ranking_context=ctx())
        self.assertEqual((r["status"], r["model"]), ("stale", None))
        r = tp.select_task("coding", "codex", cat(), POLICY, now=NOW, comparable_observations=cheap, ranking_context=ctx())
        self.assertEqual(r["gap"]["reason"], "catalog_not_reconciled")
        state = reconcile(None, cat(), [], POLICY)  # nothing validated
        r = tp.select_task("coding", "codex", cat(), POLICY, now=NOW, reconciliation=state,
                           comparable_observations=cheap, ranking_context=ctx())
        self.assertEqual((r["status"], r["model"]), ("gap", None))
        p = copy.deepcopy(POLICY)
        p["classes"]["coding"]["preferences"]["codex"] = [{"model": "gpt-6.1-sol", "effort": "low"}, {"model": "gpt-6.2-sol", "effort": "max"}]
        r = tp.select_task("coding", "codex", cat(), p, now=NOW, reconciliation=seeded(cat(), p),
                           comparable_observations=[ob("gpt-6.1-sol", "low", 9.0), ob("gpt-6.2-sol", "max", 0.01)], ranking_context=ctx())
        self.assertEqual(r["model"], "gpt-6.1-sol")
        self.assertEqual(r["ranking"]["status"], "ranked")
        self.assertEqual(len(r["ranking"]["candidates"]), 1)
        self.assertEqual(self.rank(cheap, verification_failures=2, task="coding")["effective_class"], "complex_coding")

    def test_usage_observations_are_not_prices(self):
        usage = [ob("gpt-6.2-sol", "low", None, retries=3, elapsed_seconds=40, tokens=1200, credits_used=7),
                 ob("gpt-6.1-sol", "low", None, tokens=5)]
        r = self.rank(usage)
        self.assertEqual((r["model"], r["ranking"]["claim"], r["pricing"]), ("gpt-6.1-sol", None, "unknown"))


def failure(n, kind="implementation_attempt", **kw):
    o = {"task_id": "task-1", "kind": kind, "outcome": "failed", "failure_class": "quality", "attempt_id": "att-1",
         "observation_id": "o%s" % n, "source": "test run log", "check": "check %s" % n}
    o.update(kw)
    return o


class QualityFailureCount(unittest.TestCase):
    def test_malformed_attempt_identity_cannot_crash_or_buy_escalation(self):
        for key in ('attempt_id', 'run_id', 'observation_id'):
            for value in (True, ['not-an-id'], {'not': 'an-id'}, '   '):
                result = tp.count_quality_failures([failure(1, **{key:value})], 'task-1')
                self.assertEqual(result['count'], 0, (key, value))
                self.assertEqual(result['not_counted'][0]['reason'], 'attempt_or_run_identity_invalid')

    def test_one_attempt_with_many_failed_checks_counts_once_and_keeps_evidence(self):
        obs = [failure(i) for i in range(5)] + [failure(0)]  # five checks + a replay of the first
        r = tp.count_quality_failures(obs, "task-1")
        self.assertEqual(r["count"], 1)
        self.assertEqual(len(r["failures"][0]["checks"]), 5)
        self.assertEqual(r["failures"][0]["id"], "att-1")
        self.assertEqual(tp.count_quality_failures(obs + obs, "task-1")["count"], 1)

    def test_two_distinct_attempts_or_runs_count_twice_and_meet_escalation(self):
        two = tp.count_quality_failures([failure(1), failure(2, attempt_id="att-2")], "task-1")
        self.assertEqual(two["count"], 2)
        runs = [failure(1, "independent_verification", attempt_id=None, run_id="run-1"),
                failure(2, "independent_verification", attempt_id=None, run_id="run-1"),
                failure(3, "independent_verification", attempt_id=None, run_id="run-2")]
        self.assertEqual(tp.count_quality_failures(runs, "task-1")["count"], 2)
        r = sel("coding", verification_failures=two["count"])
        self.assertEqual((r["effective_class"], r["escalated"]), ("complex_coding", True))
        one = tp.count_quality_failures([failure(i) for i in range(4)], "task-1")["count"]
        self.assertFalse(sel("coding", verification_failures=one)["escalated"])

    def test_verification_of_the_same_attempt_is_not_a_second_failure(self):
        obs = [failure(1), failure(2, "independent_verification", run_id="run-9")]
        self.assertEqual(tp.count_quality_failures(obs, "task-1")["count"], 1)

    def test_auth_transport_infrastructure_capability_and_unknown_never_count(self):
        for kw in ({"failure_class": "auth"}, {"failure_class": "transport"}, {"failure_class": "infrastructure"},
                   {"failure_class": "capability"}, {"outcome": "unknown"}, {"outcome": None}, {"failure_class": None},
                   {"failure_class": "mystery"}, {"kind": "pre_delivery_test_fixture"}, {"kind": "internal_tdd"}):
            r = tp.count_quality_failures([failure(1, **kw)], "task-1")
            self.assertEqual(r["count"], 0, kw)
            self.assertEqual(len(r["not_counted"]), 1, kw)

    def test_no_source_or_id_means_no_quality_proof_and_other_tasks_are_ignored(self):
        for kw in ({"source": None}, {"source": " "}, {"attempt_id": None}):
            self.assertEqual(tp.count_quality_failures([failure(1, **kw)], "task-1")["count"], 0, kw)
        self.assertEqual(tp.count_quality_failures([failure(1, task_id="task-2")], "task-1")["count"], 0)
        self.assertEqual(tp.count_quality_failures([failure(1, outcome="passed")], "task-1")["not_counted"], [])
        self.assertEqual(tp.count_quality_failures(None, "task-1")["count"], 0)
        self.assertEqual(tp.count_quality_failures(["junk", None], "task-1")["count"], 0)

    def test_numeric_verification_failures_api_unchanged(self):
        self.assertFalse(sel("coding", verification_failures=1)["escalated"])
        self.assertTrue(sel("coding", verification_failures=2)["escalated"])


if __name__ == "__main__":
    unittest.main()
