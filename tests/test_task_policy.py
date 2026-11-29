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


if __name__ == "__main__":
    unittest.main()
