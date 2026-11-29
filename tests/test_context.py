"""Tests for bin/cos_context.py. Pure: no model, API, role, session or real context operation.
Run: python3 -m unittest discover -s tests"""
import copy
import hashlib
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "bin"))
import cos_context as cx  # noqa: E402
import cos_learning  # noqa: E402

NOW = "2026-11-29T12:00:00Z"
SCOPE = {"account_id": "acct-1", "owner_scope": "owner-1", "brain_scope": "brain-1"}
BINDING = {"role_id": "role-a", "surface_id": "cli-surface", "host_id": "host-1", "thread_id": "thr-old",
           "binding_revision": 7, "session_kind": "cli", "project_id": "proj-1", "approved_cwd": "/work/proj-1",
           "evidence_id": "ev-binding"}
POLICY = {"role_id": "role-a", "revision": "p1", "threshold_tokens": 1000, "observation_max_age_s": 300,
          "control_max_age_s": 300}
CAP = {"surface_id": "cli-surface", "host_id": "host-1", "session_kind": "cli", "kind": "cli_managed_atomic_rollover",
       "observed_at": "2026-11-29T11:59:00Z", "evidence_id": "ev-cap"}
GRANT = {"grant_id": "g1", "source_id": "grants-src", "revision": 3, "role_id": "role-a", "scope_id": "repo-x",
         "surface_id": "cli-surface", "status": "active", "last_verified_at": "2026-11-29T11:58:00Z"}
INPUTS = {"management_receipt_id": "mgmt-1", "canonical_snapshot_digest": "d" * 64, "scope_refs": ["s1"],
          "goal_refs": ["goal1"], "owner_priority_refs": ["prio1"], "claim_refs": ["claim-sub-1"],
          "open_work_refs": ["work1"], "pause_refs": ["pause-ref"], "commitment_refs": ["commit1"],
          "correction_refs": ["corr1"], "training_refs": ["t1", "t2", "t3", "t4", "t5"],
          "assessment_ref": "assess-1", "lesson_digest": "l" * 64, "pending_lesson_refs": ["lesson-changed"],
          "next_proof_refs": ["proof1"], "grant_refs": [GRANT], "native_consent_state": {"state": "none"},
          "owner_reserved_pending_refs": ["owner-wire"], "unresolved_decision_refs": ["decide-1"]}


def obs(**kw):
    o = {"surface_id": "cli-surface", "host_id": "host-1", "thread_id": "thr-old", "turn_id": "turn-1",
         "request_id": "req-1", "sequence": 5, "observed_at": "2026-11-29T11:59:30Z", "source_id": "usage-src",
         "source_revision": "r1", "measurement_kind": "observed_last_request_input", "unit": "tokens",
         "last_input_tokens": 1200, "cached_input_tokens": 800, "total_usage_tokens": 99999,
         "window_tokens": 200000, "model_id": "model-x"}
    o.update(kw)
    return o


def controls(**kw):
    c = {"state": "idle", "observed_at": "2026-11-29T11:59:40Z", "inventory_complete": True,
         "queue_complete": True, "queued_work_ids": [], "claim_inventory_complete": True, "active_claim_ids": [],
         "pause": {"paused": False}, "ready_ack": None, "authority_receipt_id": "host-auth-1",
         "evidence_id": "ev-controls"}
    c.update(kw)
    return c


def base(**over):
    k = {"binding": copy.deepcopy(BINDING), "usage": [obs()], "controls": controls(),
         "checkpoint_inputs": copy.deepcopy(INPUTS), "checkpoint_state": None, "capability": copy.deepcopy(CAP),
         "policy": copy.deepcopy(POLICY), "now": NOW}
    k.update(over)
    return k


def plan(k):
    return cx.plan_context(**k)


def ready(mutate=None):
    """kwargs for a fully eligible CLI rollover; `mutate` edits inputs BEFORE ack/readback are bound."""
    k = base()
    if mutate:
        mutate(k)
    first = plan(k)
    cp = first["checkpoint"]
    k["checkpoint_state"] = {
        "open_checkpoint_id": cp["checkpoint_id"], "plan_digest": None, "last_accepted_usage_ref": None,
        "pending_intent_ids": [],
        "checkpoint_readback": {"checkpoint_id": cp["checkpoint_id"], "role_id": "role-a", "thread_id": "thr-old",
                                "binding_revision": 7,
                                "management_digest": cp["required_refs"]["canonical_snapshot_digest"],
                                "required_ref_ids": cx._ref_ids(cp["required_refs"]),
                                "observed_at": "2026-11-29T11:59:45Z"}}
    k["controls"]["ready_ack"] = {"role_id": "role-a", "thread_id": "thr-old", "binding_revision": 7,
                                  "plan_checkpoint_id": cp["checkpoint_id"], "ack_id": "ack-1",
                                  "observed_at": "2026-11-29T11:59:50Z"}
    return k


def at(sec):
    return "2026-11-29T11:59:%02dZ" % sec


def good_readbacks(pl):
    cp = pl["checkpoint"]
    refs = cp["required_refs"]
    proof = pl["intents"][0]["required_proof"]
    scope = {k: cp["binding"][k] for k in cx.SCOPE_KEYS}

    def r(kind, facts, rev, sec, new=True):
        return {"receipt_id": "rc-" + kind, "kind": kind, "role_id": "role-a", "checkpoint_id": cp["checkpoint_id"],
                "old_thread_id": "thr-old", "new_thread_id": "thr-new" if new else None, "binding_revision": rev,
                "source_digest": cp["source_digest"], "observed_at": at(sec), "evidence_id": "ev-" + kind,
                "facts": facts}
    ident = dict(scope, role_id="role-a", host_id="host-1", surface_id="cli-surface")
    return {
        "checkpoint_receipt": r("checkpoint_receipt", {"source_coverage": copy.deepcopy(refs),
                                                       "management_digest": refs["canonical_snapshot_digest"]},
                                7, 40, new=False),
        "old_quiescence_receipt": r("old_quiescence_receipt", {
            "old_instance_quiescent": True, "old_instance_fenced": True, "old_instance_active": False,
            "queued_work_ids": [], "own_claim_ids": [], "preserved_claim_ids": ["claim-sub-1"],
            "claims_stolen_or_canceled": []}, 7, 50, new=False),
        "new_rehydration_receipt": r("new_rehydration_receipt", {
            "staged_non_dispatchable": True, "workspace": {"project_id": "proj-1", "approved_cwd": "/work/proj-1"},
            "restored": copy.deepcopy(refs)}, 8, 52),
        "binding_change_receipt": r("binding_change_receipt", {
            "cas_verified": True, "previous_binding_revision": 7, "new_binding_revision": 8,
            "ready_ack_id": proof["ready_ack_id"], "authority_receipt_id": proof["authority_receipt_id"],
            "old_host_id": "host-1", "new_host_id": "host-1", "old_inactive_fenced": True,
            "new_exclusive_active": True}, 8, 54),
        "binding_readback": r("binding_readback", {
            "single_canonical_binding": True,
            "canonical_binding": dict(scope, role_id="role-a", thread_id="thr-new", host_id="host-1",
                                      surface_id="cli-surface", binding_revision=8, project_id="proj-1",
                                      approved_cwd="/work/proj-1"),
            "active_identities": [dict(ident, thread_id="thr-new", active=True),
                                  dict(ident, thread_id="thr-old", active=False),
                                  dict(ident, thread_id="other-surface-idle", surface_id="desktop", active=False),
                                  dict(ident, thread_id="other-brain", brain_scope="brain-2", active=True)],
            "archived_thread_ids": ["thr-old"], "previous_binding_revision": 7, "new_binding_revision": 8,
            "ready_ack_id": proof["ready_ack_id"], "authority_receipt_id": proof["authority_receipt_id"]}, 8, 56),
        "latest_usage_readback": r("latest_usage_readback", {"observation": obs(
            thread_id="thr-new", request_id="req-9", sequence=1, observed_at=at(58), last_input_tokens=300,
            cached_input_tokens=100, window_tokens=200000)}, 8, 58),
    }


def scoped_ready():
    def m(k):
        k["binding"].update(SCOPE)
    return ready(m)


class UsageTests(unittest.TestCase):
    def test_last_input_not_cumulative_cache_is_subset(self):
        n = cx.normalize_context_usage(obs(last_input_tokens=100, cached_input_tokens=70, total_usage_tokens=5000))
        self.assertEqual((n["status"], n["request_context_tokens"], n["cached_input_tokens"]),
                         ("observed", 100, 70))
        self.assertEqual(n["window_tokens"], 200000)
        self.assertEqual(n["gaps"], [])
        self.assertEqual(set(n["observation_ref"]), cx.REF_KEYS)

    def test_unknown_when_semantics_usage_or_origin_missing(self):
        for kw, gap in (({"measurement_kind": "cumulative_total"}, "usage_semantics_unknown"),
                        ({"measurement_kind": None}, "usage_semantics_unknown"),
                        ({"unit": "usd"}, "usage_semantics_unknown"),
                        ({"last_input_tokens": None}, "last_input_tokens_missing"),
                        ({"thread_id": None}, "observation_thread_id_missing"),
                        ({"sequence": None}, "observation_sequence_missing"),
                        ({"observed_at": None}, "observation_time_missing")):
            n = cx.normalize_context_usage(obs(**kw))
            self.assertEqual(n["status"], "unknown", kw)
            self.assertIsNone(n["request_context_tokens"])
            self.assertIn(gap, n["gaps"])
        n = cx.normalize_context_usage({})
        self.assertEqual((n["status"], n["request_context_tokens"]), ("unknown", None))

    def test_window_unknown_is_separate_and_never_inferred(self):
        n = cx.normalize_context_usage(obs(window_tokens=None))
        self.assertEqual((n["status"], n["request_context_tokens"], n["window_tokens"]), ("observed", 1200, None))
        n = cx.normalize_context_usage(obs(window_tokens=100))
        self.assertIsNone(n["window_tokens"])
        self.assertIn("window_contradicts_request", n["gaps"])
        pl = plan(base(usage=[obs(window_tokens=None)]))
        self.assertIsNone(pl["usage"]["occupancy"])
        pl = plan(base(usage=[obs(window_tokens=4000)]))
        self.assertEqual(pl["usage"]["occupancy"], 0.3)
        self.assertEqual(plan(base(usage=[obs(last_input_tokens=900, window_tokens=4000)]))["state"], "below_threshold")

    def test_bad_counts_are_invalid_never_zero(self):
        for kw in ({"last_input_tokens": -1}, {"last_input_tokens": float("nan")},
                   {"last_input_tokens": float("inf")}, {"last_input_tokens": 10.5}, {"last_input_tokens": True},
                   {"last_input_tokens": "100"}, {"total_usage_tokens": -5}, {"window_tokens": 0},
                   {"sequence": -1}):
            n = cx.normalize_context_usage(obs(**kw))
            self.assertEqual(n["status"], "invalid", kw)
            self.assertIsNone(n["request_context_tokens"])
        n = cx.normalize_context_usage(obs(last_input_tokens=50, cached_input_tokens=70))
        self.assertEqual(n["status"], "invalid")
        self.assertIn("contradictory_cache_exceeds_input", n["gaps"])

    def test_malformed_trusted_shapes_raise(self):
        for bad in (None, [], "x", obs(extra_field=1), obs(thread_id=5), obs(sequence=1.5),
                    obs(observed_at="2026-11-29T11:59:30"), obs(observed_at="yesterday")):
            with self.assertRaises(ValueError):
                cx.normalize_context_usage(bad)

    def test_selection_ignores_future_wrong_instance_stale_and_previous_model(self):
        wrong = obs(thread_id="thr-other", sequence=9)
        future = obs(sequence=8, observed_at="2026-11-29T12:00:30Z")
        pl = plan(base(usage=[wrong, future]))
        self.assertEqual(pl["state"], "unknown")
        self.assertIn("usage_missing_for_instance", pl["gaps"])
        self.assertEqual({i["reason"] for i in pl["usage"]["ignored"]}, {"wrong_instance", "future"})
        stale = plan(base(usage=[obs(observed_at="2026-11-29T11:50:00Z")]))
        self.assertEqual(stale["state"], "unknown")
        self.assertIn("usage_stale", stale["gaps"])
        pl = plan(base(usage=[obs(sequence=4, model_id="model-old", last_input_tokens=5000),
                              obs(sequence=3, last_input_tokens=7000),
                              obs(sequence=5, last_input_tokens=1100), wrong]))
        self.assertEqual(pl["usage"]["request_context_tokens"], 1100)
        reasons = {i["reason"] for i in pl["usage"]["ignored"]}
        self.assertTrue({"previous_model", "superseded", "wrong_instance"} <= reasons)

    def test_stale_latest_is_not_replaced_by_older_fresh_sample(self):
        pl = plan(base(usage=[obs(sequence=5, observed_at="2026-11-29T11:50:00Z"),
                              obs(sequence=4, observed_at="2026-11-29T11:59:50Z")]))
        self.assertEqual(pl["state"], "unknown")

    def test_repeated_conflicting_and_regressed_samples(self):
        a = obs()
        pl = plan(base(usage=[a, copy.deepcopy(a)]))
        self.assertEqual(pl["usage"]["status"], "observed")
        self.assertEqual([i["reason"] for i in pl["usage"]["ignored"]], ["repeated"])
        pl = plan(base(usage=[a, obs(last_input_tokens=1300)]))
        self.assertIn("usage_conflict", pl["gaps"])
        ref = cx.normalize_context_usage(a)["observation_ref"]
        state = {"open_checkpoint_id": None, "plan_digest": None, "checkpoint_readback": None,
                 "last_accepted_usage_ref": ref, "pending_intent_ids": []}
        self.assertTrue(plan(base(usage=[a], checkpoint_state=state))["usage"]["repeated"])
        newer = dict(state, last_accepted_usage_ref=dict(ref, sequence=9))
        pl = plan(base(usage=[a], checkpoint_state=newer))
        self.assertIn("usage_older_than_last_accepted", pl["gaps"])
        self.assertEqual(pl["state"], "unknown")
        other = dict(state, last_accepted_usage_ref=dict(ref, digest="0" * 64))
        self.assertIn("usage_conflicts_with_last_accepted", plan(base(usage=[a], checkpoint_state=other))["gaps"])

    def test_mixed_sources_are_unknown(self):
        pl = plan(base(usage=[obs(sequence=4, source_id="other-src"), obs()]))
        self.assertEqual(pl["state"], "unknown")
        self.assertIn("usage_source_mismatch", pl["gaps"])

    def test_missing_usage_is_unknown_never_zero(self):
        for usage in (None, [], [obs(last_input_tokens=None)]):
            pl = plan(base(usage=usage))
            self.assertEqual(pl["state"], "unknown")
            self.assertIsNone(pl["usage"]["request_context_tokens"])


class ThresholdAndCheckpointTests(unittest.TestCase):
    def test_threshold_is_configured_inclusive_and_changeable(self):
        self.assertEqual(plan(base(usage=[obs(last_input_tokens=999)]))["state"], "below_threshold")
        self.assertEqual(plan(base(usage=[obs(last_input_tokens=1000)]))["state"], "checkpoint_due")
        k = base(usage=[obs(last_input_tokens=1200)])
        k["policy"].update(threshold_tokens=2000, revision="p2")
        self.assertEqual(plan(k)["state"], "below_threshold")
        k["policy"].update(threshold_tokens=1100, revision="p3")
        self.assertEqual(plan(k)["state"], "checkpoint_due")

    def test_no_hardcoded_threshold_or_age(self):
        k = base()
        k["policy"]["threshold_tokens"] = None
        pl = plan(k)
        self.assertEqual(pl["state"], "unknown")
        self.assertIn("threshold_not_configured", pl["gaps"])
        self.assertIsNone(pl["threshold_tokens"])
        k = base()
        k["policy"]["observation_max_age_s"] = None
        pl = plan(k)
        self.assertEqual(pl["state"], "unknown")
        self.assertIn("observation_max_age_not_configured", pl["gaps"])
        for bad in (0, -5, 1.5, True, "1000"):
            k = base()
            k["policy"]["threshold_tokens"] = bad
            with self.assertRaises(ValueError):
                plan(k)
        k = base()
        k["policy"]["role_id"] = "role-b"
        with self.assertRaises(ValueError):
            plan(k)

    def test_plan_shape_and_required_keyword(self):
        pl = plan(base())
        self.assertEqual(pl["schema"], 1)
        for key in ("plan_id", "role_id", "binding_revision", "usage", "threshold_tokens", "state", "checkpoint",
                    "intents", "gaps"):
            self.assertIn(key, pl)
        self.assertEqual(set(pl["checkpoint"]), {"checkpoint_id", "binding", "source_digest", "requested_at",
                                                 "required_refs"})
        json.dumps(pl)
        k = base()
        del k["checkpoint_state"]
        with self.assertRaises(TypeError):
            plan(k)

    def test_below_threshold_has_no_checkpoint_or_intent(self):
        pl = plan(base(usage=[obs(last_input_tokens=10, cached_input_tokens=None)]))
        self.assertEqual((pl["state"], pl["checkpoint"], pl["intents"]), ("below_threshold", None, []))

    def test_checkpoint_id_stable_when_usage_alone_changes(self):
        a = plan(base(usage=[obs(last_input_tokens=1200)]))
        b = plan(base(usage=[obs(last_input_tokens=1900, sequence=6, request_id="req-2")]))
        self.assertEqual(a["checkpoint"]["checkpoint_id"], b["checkpoint"]["checkpoint_id"])
        self.assertNotEqual(a["plan_id"], b["plan_id"])
        self.assertEqual(a["intents"][0]["intent_id"], b["intents"][0]["intent_id"])

    def test_checkpoint_id_binds_source_identity_and_policy(self):
        a = plan(base())["checkpoint"]["checkpoint_id"]
        k = base()
        k["checkpoint_inputs"]["goal_refs"] = ["goal1", "goal2"]
        self.assertNotEqual(a, plan(k)["checkpoint"]["checkpoint_id"])
        k = base()
        k["policy"]["revision"] = "p9"
        self.assertNotEqual(a, plan(k)["checkpoint"]["checkpoint_id"])
        k = base()
        k["binding"]["binding_revision"] = 8
        self.assertNotEqual(a, plan(k)["checkpoint"]["checkpoint_id"])
        k = base()
        k["binding"]["thread_id"] = "thr-x"
        k["usage"] = [obs(thread_id="thr-x")]
        self.assertNotEqual(a, plan(k)["checkpoint"]["checkpoint_id"])
        k = base()
        k["binding"]["role_id"] = "role-b"
        k["policy"]["role_id"] = "role-b"
        self.assertNotEqual(a, plan(k)["checkpoint"]["checkpoint_id"])
        k = base()
        k["checkpoint_inputs"]["claim_refs"] = []
        self.assertNotEqual(a, plan(k)["checkpoint"]["checkpoint_id"])

    def test_source_digest_uses_shared_canonical_json_and_ignores_list_order(self):
        cp = plan(base())["checkpoint"]
        want = hashlib.sha256(cos_learning.canonical_json(cp["required_refs"]).encode()).hexdigest()
        self.assertEqual(cp["source_digest"], want)
        k = base()
        k["checkpoint_inputs"]["training_refs"] = ["t5", "t4", "t3", "t2", "t1"]
        self.assertEqual(plan(k)["checkpoint"]["source_digest"], cp["source_digest"])

    def test_checkpoint_preserves_everything_required(self):
        refs = plan(base())["checkpoint"]["required_refs"]
        for key in ("claim_refs", "open_work_refs", "goal_refs", "owner_priority_refs", "pause_refs",
                    "commitment_refs", "correction_refs", "training_refs", "pending_lesson_refs",
                    "next_proof_refs", "scope_refs"):
            self.assertEqual(refs[key], INPUTS[key])
        self.assertEqual(refs["grant_refs"], [GRANT])
        self.assertEqual(refs["assessment_ref"], "assess-1")
        self.assertEqual(refs["management_receipt_id"], "mgmt-1")

    def test_due_checkpoint_asks_readback_and_dedupes(self):
        pl = plan(base())
        self.assertEqual(pl["state"], "checkpoint_due")
        self.assertEqual([i["kind"] for i in pl["intents"]], ["checkpoint_readback"])
        self.assertFalse(pl["intents"][0]["duplicate"])
        again = base(checkpoint_state={"open_checkpoint_id": pl["checkpoint"]["checkpoint_id"],
                                       "plan_digest": pl["plan_id"], "checkpoint_readback": None,
                                       "last_accepted_usage_ref": None,
                                       "pending_intent_ids": [pl["intents"][0]["intent_id"]]})
        p2 = plan(again)
        self.assertEqual(p2["state"], "checkpoint_due")
        self.assertEqual(len(p2["intents"]), 1)
        self.assertTrue(p2["intents"][0]["duplicate"])
        self.assertEqual(p2["intents"][0]["intent_id"], pl["intents"][0]["intent_id"])

    def test_present_open_checkpoint_without_readback_gives_readback_intent_only(self):
        k = ready()
        k["checkpoint_state"]["checkpoint_readback"] = None
        pl = plan(k)
        self.assertEqual(pl["state"], "checkpoint_due")
        self.assertEqual([i["kind"] for i in pl["intents"]], ["checkpoint_readback"])
        self.assertIn("checkpoint_readback_missing", pl["gaps"])

    def test_changed_source_supersedes_open_checkpoint_and_stales_ack(self):
        k = ready()
        k["checkpoint_inputs"]["open_work_refs"] = ["work1", "work-new"]
        pl = plan(k)
        self.assertEqual(pl["state"], "checkpoint_due")
        self.assertIn("open_checkpoint_superseded", pl["gaps"])
        self.assertEqual(pl["dedupe"]["superseded_checkpoint_id"], k["checkpoint_state"]["open_checkpoint_id"])
        self.assertIn("checkpoint_readback_stale", pl["gaps"])
        self.assertEqual([i["kind"] for i in pl["intents"]], ["checkpoint_readback"])
        # re-bound checkpoint with the OLD ack: ack is for the previous checkpoint, never reused
        k2 = ready(lambda x: x["checkpoint_inputs"].update(open_work_refs=["work1", "work-new"]))
        k2["controls"]["ready_ack"]["plan_checkpoint_id"] = k["checkpoint_state"]["open_checkpoint_id"]
        pl2 = plan(k2)
        self.assertEqual(pl2["state"], "blocked")
        self.assertIn("ready_ack_wrong_checkpoint", pl2["blockers"])

    def test_open_checkpoint_survives_below_threshold(self):
        k = ready()
        k["usage"] = [obs(last_input_tokens=10, cached_input_tokens=None)]
        pl = plan(k)
        self.assertEqual(pl["state"], "below_threshold")
        self.assertEqual(pl["checkpoint"]["checkpoint_id"], k["checkpoint_state"]["open_checkpoint_id"])
        self.assertEqual(pl["intents"], [])

    def test_readback_stale_partial_or_unfresh_cannot_rollover(self):
        for edit, gap in ((lambda rb: rb.update(checkpoint_id="0" * 64), "checkpoint_readback_stale"),
                          (lambda rb: rb.update(thread_id="thr-else"), "checkpoint_readback_stale"),
                          (lambda rb: rb.update(binding_revision=6), "checkpoint_readback_stale"),
                          (lambda rb: rb.update(management_digest="e" * 64), "checkpoint_readback_partial"),
                          (lambda rb: rb["required_ref_ids"].pop(), "checkpoint_readback_partial"),
                          (lambda rb: rb.update(observed_at="2026-11-29T11:00:00Z"),
                           "checkpoint_readback_not_fresh"),
                          (lambda rb: rb.update(observed_at="2026-11-29T12:05:00Z"),
                           "checkpoint_readback_not_fresh")):
            k = ready()
            edit(k["checkpoint_state"]["checkpoint_readback"])
            pl = plan(k)
            self.assertNotEqual(pl["state"], "rollover_eligible")
            self.assertIn(gap, pl["gaps"])
            self.assertNotIn("propose_cli_rollover", [i["kind"] for i in pl["intents"]])

    def test_incomplete_manifests_block_checkpoint(self):
        cases = [("claim_refs", None, "checkpoint_claim_refs_unknown"),
                 ("pause_refs", None, "checkpoint_pause_refs_unknown"),
                 ("training_refs", ["t1", "t2", "t3"], "training_refs_partial"),
                 ("training_refs", None, "checkpoint_training_refs_unknown"),
                 ("pending_lesson_refs", None, "checkpoint_pending_lesson_refs_unknown"),
                 ("lesson_digest", None, "checkpoint_lesson_digest_missing"),
                 ("assessment_ref", None, "checkpoint_assessment_ref_missing"),
                 ("management_receipt_id", None, "checkpoint_management_receipt_id_missing"),
                 ("canonical_snapshot_digest", None, "checkpoint_canonical_snapshot_digest_missing"),
                 ("grant_refs", None, "checkpoint_grant_refs_unknown"),
                 ("native_consent_state", None, "native_consent_unknown")]
        for key, value, gap in cases:
            k = ready()
            k["checkpoint_inputs"][key] = value
            pl = plan(k)
            self.assertEqual(pl["state"], "blocked", key)
            self.assertIsNone(pl["checkpoint"])
            self.assertIn(gap, pl["gaps"])
            self.assertIn("checkpoint_inputs_incomplete", pl["blockers"])
            self.assertEqual(pl["intents"], [])

    def test_malformed_checkpoint_inputs_raise(self):
        for key, value in (("goal_refs", "g"), ("goal_refs", [1]), ("goal_refs", ["a", "a"]),
                           ("grant_refs", [{"grant_id": "g"}]), ("native_consent_state", {"state": "granted"}),
                           ("native_consent_state", {"state": "answered_by_host"})):
            k = base()
            k["checkpoint_inputs"][key] = value
            with self.assertRaises(ValueError):
                plan(k)
        k = base()
        del k["checkpoint_inputs"]["lesson_digest"]
        with self.assertRaises(ValueError):
            plan(k)
        k = base()
        k["checkpoint_inputs"]["extra"] = []
        with self.assertRaises(ValueError):
            plan(k)


class RolloverGateTests(unittest.TestCase):
    def kinds(self, pl):
        return [i["kind"] for i in pl["intents"]]

    def test_positive_cli_rollover_intent(self):
        pl = plan(ready())
        self.assertEqual(pl["state"], "rollover_eligible")
        self.assertEqual(pl["blockers"], [])
        self.assertEqual(self.kinds(pl), ["propose_cli_rollover"])
        proof = pl["intents"][0]["required_proof"]
        self.assertEqual((proof["ready_ack_id"], proof["authority_receipt_id"], proof["previous_binding_revision"],
                          proof["old_thread_id"]), ("ack-1", "host-auth-1", 7, "thr-old"))
        self.assertEqual(proof["receipts_required"], list(cx.RECEIPT_KINDS))

    def test_each_quiescence_fact_suppresses_rollover(self):
        cases = [({"state": "busy"}, "instance_busy"), ({"state": None}, "state_unknown"),
                 ({"state": "unknown"}, "state_unknown"),
                 ({"queued_work_ids": ["q1"]}, "queued_work"), ({"queued_work_ids": None}, "queue_unknown"),
                 ({"queue_complete": False}, "queue_unknown"), ({"queue_complete": None}, "queue_unknown"),
                 ({"active_claim_ids": ["own-claim"]}, "own_claim_active"),
                 ({"active_claim_ids": None}, "claims_unknown"),
                 ({"claim_inventory_complete": False}, "claims_unknown"),
                 ({"inventory_complete": False}, "inventory_incomplete"),
                 ({"pause": {"paused": True}}, "owner_paused"), ({"pause": None}, "pause_unknown"),
                 ({"observed_at": "2026-11-29T11:00:00Z"}, "controls_stale"),
                 ({"observed_at": "2026-11-29T12:10:00Z"}, "controls_future"),
                 ({"observed_at": None}, "controls_missing"), ({"host_id": "host-2"}, "controls_wrong_host"),
                 ({"ready_ack": None}, "ready_ack_missing"),
                 ({"authority_receipt_id": None}, "host_authority_missing"),
                 ({"authority_receipt_id": "ack-1"}, "host_authority_not_independent")]
        for edit, blocker in cases:
            k = ready()
            k["controls"].update(edit)
            pl = plan(k)
            self.assertEqual(pl["state"], "blocked", edit)
            self.assertIn(blocker, pl["blockers"], edit)
            self.assertNotIn("propose_cli_rollover", self.kinds(pl), edit)
        k = ready()
        k["controls"] = None
        pl = plan(k)
        self.assertIn("controls_missing", pl["blockers"])
        self.assertEqual(pl["state"], "blocked")

    def test_ready_ack_must_match_exact_role_instance(self):
        for edit, blocker in (({"thread_id": "thr-other"}, "ready_ack_mismatch"),
                              ({"role_id": "role-b"}, "ready_ack_mismatch"),
                              ({"binding_revision": 6}, "ready_ack_mismatch"),
                              ({"host_id": "host-2"}, "ready_ack_mismatch"),
                              ({"plan_checkpoint_id": "f" * 64}, "ready_ack_wrong_checkpoint"),
                              ({"observed_at": "2026-11-29T11:00:00Z"}, "ready_ack_stale")):
            k = ready()
            k["controls"]["ready_ack"].update(edit)
            pl = plan(k)
            self.assertIn(blocker, pl["blockers"], edit)
            self.assertEqual(pl["state"], "blocked")

    def test_pause_busy_and_claims_do_not_stop_checkpoint_preparation(self):
        k = base(controls=controls(state="busy", pause={"paused": True}, active_claim_ids=["x"]))
        pl = plan(k)
        self.assertEqual(pl["state"], "checkpoint_due")
        self.assertEqual(self.kinds(pl), ["checkpoint_readback"])

    def test_clock_reset_ack_or_model_reply_never_lifts_pause(self):
        k = ready()
        k["controls"]["pause"] = {"paused": True, "owner": "owner-a"}
        k["controls"]["ready_ack"]["observed_at"] = "2026-11-29T11:59:59Z"
        pl = plan(k)
        self.assertIn("owner_paused", pl["blockers"])
        self.assertEqual(pl["state"], "blocked")
        self.assertIn("pause_refs", pl["checkpoint"]["required_refs"])

    def test_subordinate_claims_are_preserved_not_blocking(self):
        pl = plan(ready())
        self.assertEqual(pl["state"], "rollover_eligible")
        self.assertEqual(pl["checkpoint"]["required_refs"]["claim_refs"], ["claim-sub-1"])

    def test_native_desktop_reset_is_unsupported_even_when_everything_else_is_ready(self):
        def desktop(k):
            k["binding"]["session_kind"] = "desktop"
            k["binding"]["surface_id"] = "desktop-surface"
            k["usage"] = [obs(surface_id="desktop-surface")]
            k["capability"] = {"surface_id": "desktop-surface", "host_id": "host-1", "session_kind": "desktop",
                               "kind": "unsupported", "observed_at": "2026-11-29T11:59:00Z",
                               "evidence_id": "ev-cap-d",
                               "advertised_operations": ["compact", "fork", "handoff", "auto_compaction_observed"]}
        k = ready(desktop)
        pl = plan(k)
        self.assertEqual(pl["state"], "blocked")
        self.assertIn(cx.UNSUPPORTED_NATIVE, pl["blockers"])
        self.assertEqual(pl["intents"], [])
        # even a CLI capability record scoped to the desktop binding does not convert it
        k["capability"].update(kind="cli_managed_atomic_rollover")
        pl = plan(k)
        self.assertIn(cx.UNSUPPORTED_NATIVE, pl["blockers"])
        self.assertNotIn("propose_cli_rollover", self.kinds(pl))
        # desktop below threshold does nothing; desktop due before readback only prepares evidence
        k = base()
        k["binding"].update(session_kind="desktop")
        pl = plan(k)
        self.assertEqual(pl["state"], "blocked")
        self.assertIn(cx.UNSUPPORTED_NATIVE, pl["blockers"])
        self.assertEqual(self.kinds(pl), ["checkpoint_readback"])

    def test_unrecognized_session_kind_is_unsupported(self):
        pl = plan(ready(lambda k: (k["binding"].update(session_kind="web"), k["capability"].update(
            session_kind="web"))))
        self.assertEqual(pl["state"], "blocked")
        self.assertIn("unsupported_session_kind", pl["blockers"])

    def test_cli_capability_must_be_observed_fresh_supported_and_scoped(self):
        for edit, blocker in (({"kind": "unsupported"}, "cli_rollover_unsupported"),
                              ({"host_id": "host-9"}, "capability_scope_mismatch"),
                              ({"surface_id": "elsewhere"}, "capability_scope_mismatch"),
                              ({"session_kind": "desktop"}, "capability_scope_mismatch"),
                              ({"observed_at": "2026-11-29T11:00:00Z"}, "capability_stale"),
                              ({"observed_at": "2026-11-29T12:30:00Z"}, "capability_future")):
            k = ready()
            k["capability"].update(edit)
            pl = plan(k)
            self.assertEqual(pl["state"], "blocked", edit)
            self.assertIn(blocker, pl["blockers"])
        k = ready()
        k["capability"] = None
        self.assertIn("capability_not_observed", plan(k)["blockers"])
        k = ready()
        k["capability"].update(kind="compaction")
        with self.assertRaises(ValueError):
            plan(k)

    def test_advertised_compaction_fork_handoff_do_not_make_cli_support(self):
        k = ready()
        k["capability"].update(kind="unsupported", advertised_operations=["compact", "fork", "handoff"])
        pl = plan(k)
        self.assertEqual(pl["state"], "blocked")
        self.assertIn("cli_rollover_unsupported", pl["blockers"])

    def test_binding_scope_identity(self):
        a = plan(ready())
        b = plan(scoped_ready())
        self.assertEqual(b["binding_scope"], SCOPE)
        self.assertEqual(a["binding_scope"], {"account_id": None, "owner_scope": None, "brain_scope": None})
        self.assertNotEqual(a["checkpoint"]["checkpoint_id"], b["checkpoint"]["checkpoint_id"])
        for key in ("account_id", "owner_scope", "brain_scope"):
            k = ready()
            k["binding"][key] = "other-" + key
            self.assertNotEqual(plan(k)["checkpoint"]["checkpoint_id"], a["checkpoint"]["checkpoint_id"])

    def test_wrong_instance_inputs_do_not_count(self):
        k = ready()
        k["usage"] = [obs(host_id="host-2", last_input_tokens=5000)]
        self.assertEqual(plan(k)["state"], "unknown")

    def test_input_validation_of_binding_and_controls(self):
        k = base()
        k["binding"].pop("approved_cwd")
        with self.assertRaises(ValueError):
            plan(k)
        k = base()
        k["controls"]["queued_work_ids"] = "q1"
        with self.assertRaises(ValueError):
            plan(k)
        k = base()
        k["now"] = "2026-11-29 12:00"
        with self.assertRaises(ValueError):
            plan(k)
        k = base()
        k["controls"]["ready_ack"] = {"ack_id": "a"}
        with self.assertRaises(ValueError):
            plan(k)

    def test_purity_determinism_and_json(self):
        k = ready()
        before = copy.deepcopy(k)
        a, b = plan(k), plan(k)
        self.assertEqual(a, b)
        self.assertEqual(k, before)
        self.assertEqual(json.loads(json.dumps(a)), a)

    def test_plan_id_tracks_demand_and_controls(self):
        base_plan = plan(ready())["plan_id"]
        k = ready()
        k["controls"]["evidence_id"] = "ev-controls-2"
        self.assertNotEqual(plan(k)["plan_id"], base_plan)
        k = ready()
        k["policy"]["threshold_tokens"] = 1100
        self.assertNotEqual(plan(k)["plan_id"], base_plan)


class ResumeAuthorizationTests(unittest.TestCase):
    def test_existing_grants_survive_exactly_and_are_usable(self):
        pl = plan(ready())
        self.assertEqual(pl["checkpoint"]["required_refs"]["grant_refs"], [GRANT])
        self.assertEqual(pl["resume"]["usable_grant_ids"], ["g1"])
        self.assertTrue(pl["resume"]["routine_work_within_existing_grants_only"])
        self.assertFalse(pl["resume"]["grants_new_authority"])

    def test_bad_grants_are_unusable_but_do_not_change_rollover_readiness(self):
        cases = [({"status": "revoked"}, "grant_revoked"), ({"status": "expired"}, "grant_not_active"),
                 ({"surface_id": "other-surface"}, "grant_wrong_surface"), ({"role_id": "role-b"}, "grant_wrong_role"),
                 ({"last_verified_at": "2026-11-29T10:00:00Z"}, "grant_stale"),
                 ({"last_verified_at": None}, "grant_stale")]
        for edit, reason in cases:
            pl = plan(ready(lambda k: k["checkpoint_inputs"].update(grant_refs=[dict(GRANT, **edit)])))
            self.assertEqual(pl["resume"]["usable_grant_ids"], [], edit)
            self.assertEqual(pl["resume"]["unusable_grants"], [{"grant_id": "g1", "reason": reason}])
            self.assertIn("resume:" + reason + ":g1", pl["gaps"])
            self.assertEqual(pl["state"], "rollover_eligible")
            self.assertEqual(pl["checkpoint"]["required_refs"]["grant_refs"][0], dict(GRANT, **edit))

    def test_decisions_route_chief_and_owner_actions_stay_pending(self):
        pl = plan(ready())
        self.assertEqual(pl["resume"]["route_to_chief"], ["decide-1"])
        self.assertEqual(pl["resume"]["owner_reserved_pending"], ["owner-wire"])
        pl = plan(ready(lambda k: k["checkpoint_inputs"].update(unresolved_decision_refs=[],
                                                                 owner_reserved_pending_refs=[])))
        self.assertEqual((pl["resume"]["route_to_chief"], pl["resume"]["owner_reserved_pending"]), ([], []))

    def test_native_consent_stays_pending_after_ack_and_followup(self):
        pl = plan(ready(lambda k: k["checkpoint_inputs"].update(
            native_consent_state={"state": "pending", "prompt_id": "dialog-1"})))
        self.assertEqual(pl["state"], "rollover_eligible")
        self.assertEqual(pl["resume"]["native_consent"], {"state": "pending", "prompt_id": "dialog-1"})
        self.assertFalse(pl["resume"]["consent_answered_by_context"])
        self.assertEqual(pl["checkpoint"]["required_refs"]["native_consent_state"]["state"], "pending")

    def test_consent_answered_only_with_host_receipt(self):
        pl = plan(ready(lambda k: k["checkpoint_inputs"].update(
            native_consent_state={"state": "answered_by_host", "host_receipt_id": "host-rcpt"})))
        self.assertEqual(pl["resume"]["native_consent"]["state"], "answered_by_host")


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.k = scoped_ready()
        self.pl = plan(self.k)
        self.assertEqual(self.pl["state"], "rollover_eligible")

    def verify(self, rb=None, pl=None):
        return cx.verify_context(pl or self.pl, readbacks=rb if rb is not None else good_readbacks(self.pl),
                                 now=NOW)

    def failed(self, res):
        return [c["name"] for c in res["checks"] if c["passed"] is False]

    def refuted(self, edit):
        rb = good_readbacks(self.pl)
        edit(rb)
        res = self.verify(rb)
        self.assertIs(res["passed"], False, res["gaps"])
        self.assertEqual((res["failure_kind"], res["quality_measured"]), ("refuted", False))
        return res

    def test_positive_exact_cli_rollover(self):
        res = self.verify()
        self.assertTrue(res["passed"], res["gaps"])
        self.assertTrue(res["quality_measured"])
        self.assertIsNone(res["failure_kind"])
        self.assertTrue(all(c["passed"] for c in res["checks"]))
        p = res["receipt_payload"]
        self.assertEqual((p["old_thread_id"], p["new_thread_id"], p["previous_binding_revision"],
                          p["new_binding_revision"]), ("thr-old", "thr-new", 7, 8))
        self.assertEqual((p["ready_ack_id"], p["authority_receipt_id"]), ("ack-1", "host-auth-1"))
        self.assertEqual(p["recovered"], self.pl["checkpoint"]["required_refs"])
        self.assertEqual(p["pending"]["pending_lesson_refs"], ["lesson-changed"])
        self.assertEqual(p["pending"]["claim_refs"], ["claim-sub-1"])
        self.assertEqual(p["usage"]["request_context_tokens"], 300)
        self.assertFalse(p["context_reduction_claimed"])
        self.assertFalse(p["grants_new_authority"])
        self.assertEqual(set(p["proof_ids"]), set(cx.RECEIPT_KINDS))
        again = self.verify()
        self.assertEqual(again["receipt_payload"]["receipt_id"], p["receipt_id"])
        other = copy.deepcopy(self.pl)
        other["plan_id"] = "different"
        self.assertNotEqual(self.verify(pl=other)["receipt_payload"]["receipt_id"], p["receipt_id"])

    def test_other_surface_idle_and_other_scope_active_are_not_duplicates(self):
        rb = good_readbacks(self.pl)
        ids = rb["binding_readback"]["facts"]["active_identities"]
        self.assertTrue(any(i["brain_scope"] == "brain-2" and i["active"] for i in ids))
        self.assertTrue(any(i["surface_id"] == "desktop" and not i["active"] for i in ids))
        self.assertTrue(self.verify(rb)["passed"])

    def test_both_old_and_new_active_in_scope_fails(self):
        def edit(rb):
            for i in rb["binding_readback"]["facts"]["active_identities"]:
                if i["thread_id"] == "thr-old":
                    i["active"] = True
        self.assertIn("one_active_instance_in_binding_scope", self.failed(self.refuted(edit)))

    def test_other_surface_active_distinct_assignment_is_not_a_duplicate(self):
        def edit(rb):
            ids = rb["binding_readback"]["facts"]["active_identities"]
            ids.append(dict(ids[0], thread_id="peer", surface_id="desktop", active=True, claim_ids=["claim-other"]))
        rb = good_readbacks(self.pl)
        edit(rb)
        res = self.verify(rb)
        self.assertTrue(res["passed"], res["gaps"])

    def test_same_surface_same_binding_second_active_fails(self):
        def edit(rb):
            ids = rb["binding_readback"]["facts"]["active_identities"]
            ids.append(dict(ids[0], thread_id="dup", active=True))
        self.assertIn("one_active_instance_in_binding_scope", self.failed(self.refuted(edit)))

    def test_other_surface_may_execute_a_preserved_subordinate_claim(self):
        rb = good_readbacks(self.pl)
        ids = rb["binding_readback"]["facts"]["active_identities"]
        ids.append(dict(ids[0], thread_id="peer", surface_id="desktop", active=True,
                        claim_ids=["claim-sub-1"]))
        result = self.verify(rb)
        self.assertTrue(result["passed"], result["gaps"])
        self.assertEqual(result["receipt_payload"]["pending"]["claim_refs"], ["claim-sub-1"])

    def test_active_identity_without_surface_is_malformed(self):
        rb = good_readbacks(self.pl)
        ids = rb["binding_readback"]["facts"]["active_identities"]
        del ids[0]["surface_id"]
        with self.assertRaises(ValueError):
            self.verify(rb)

    def test_no_active_new_identity_fails(self):
        def edit(rb):
            rb["binding_readback"]["facts"]["active_identities"] = []
        self.assertIn("one_active_instance_in_binding_scope", self.failed(self.refuted(edit)))

    def test_non_atomic_or_unverified_binding_switch_fails(self):
        for edit in (lambda f: f.update(cas_verified=False), lambda f: f.update(cas_verified=None),
                     lambda f: f.update(previous_binding_revision=6),
                     lambda f: f.update(new_binding_revision=7),
                     lambda f: f.update(old_inactive_fenced=False),
                     lambda f: f.update(new_exclusive_active=False),
                     lambda f: f.update(old_host_id="host-9")):
            res = self.refuted(lambda rb: edit(rb["binding_change_receipt"]["facts"]))
            self.assertTrue([n for n in self.failed(res) if n.startswith("binding_")], self.failed(res))

    def test_old_instance_not_quiescent_or_fenced_fails(self):
        for edit in (lambda f: f.update(old_instance_fenced=False), lambda f: f.update(old_instance_active=True),
                     lambda f: f.update(old_instance_quiescent=False),
                     lambda f: f.update(queued_work_ids=["q"]), lambda f: f.update(own_claim_ids=["c"])):
            res = self.refuted(lambda rb: edit(rb["old_quiescence_receipt"]["facts"]))
            self.assertIn("old_instance_quiescent_and_fenced", self.failed(res))

    def test_subordinate_claims_must_be_preserved_not_stolen(self):
        res = self.refuted(lambda rb: rb["old_quiescence_receipt"]["facts"].update(preserved_claim_ids=[]))
        self.assertIn("subordinate_claims_preserved", self.failed(res))
        res = self.refuted(lambda rb: rb["old_quiescence_receipt"]["facts"].update(
            claims_stolen_or_canceled=["claim-sub-1"]))
        self.assertIn("subordinate_claims_preserved", self.failed(res))

    def test_wrong_binding_root_workspace_or_archive_identity(self):
        res = self.refuted(lambda rb: rb["new_rehydration_receipt"]["facts"]["workspace"].update(
            approved_cwd="/work/elsewhere"))
        self.assertIn("rehydration_same_authorized_workspace", self.failed(res))
        res = self.refuted(lambda rb: rb["new_rehydration_receipt"]["facts"]["workspace"].update(project_id="p2"))
        self.assertIn("rehydration_same_authorized_workspace", self.failed(res))
        res = self.refuted(lambda rb: rb["binding_readback"]["facts"]["canonical_binding"].update(
            approved_cwd="/work/elsewhere"))
        self.assertIn("binding_readback_single_canonical", self.failed(res))
        for key in ("account_id", "owner_scope", "brain_scope"):
            res = self.refuted(lambda rb: rb["binding_readback"]["facts"]["canonical_binding"].update(
                {key: "wrong"}))
            self.assertIn("binding_readback_single_canonical", self.failed(res))
        res = self.refuted(lambda rb: rb["binding_readback"]["facts"]["canonical_binding"].update(
            thread_id="thr-other"))
        self.assertIn("binding_readback_single_canonical", self.failed(res))
        res = self.refuted(lambda rb: rb["binding_readback"]["facts"].update(single_canonical_binding=False))
        self.assertIn("binding_readback_single_canonical", self.failed(res))

    def test_reused_archived_identity_or_old_thread_fails(self):
        def reuse(rb):
            rb["binding_readback"]["facts"]["archived_thread_ids"] = ["thr-old", "thr-new"]
        self.assertIn("archived_identity_not_reused", self.failed(self.refuted(reuse)))

        def same(rb):
            for r in rb.values():
                if r["new_thread_id"] is not None:
                    r["new_thread_id"] = "thr-old"
        self.assertIn("new_thread_not_old", self.failed(self.refuted(same)))

    def test_new_thread_id_alone_or_inconsistent_ids_do_not_prove(self):
        def split(rb):
            rb["binding_change_receipt"]["new_thread_id"] = "thr-third"
        self.assertIn("single_new_thread_id", self.failed(self.refuted(split)))

    def test_stale_checkpoint_hash_and_wrong_checkpoint_or_role_fail(self):
        for key, value in (("source_digest", "0" * 64), ("checkpoint_id", "1" * 64), ("role_id", "role-b"),
                           ("old_thread_id", "thr-else"), ("kind", "binding_readback")):
            res = self.refuted(lambda rb: rb["checkpoint_receipt"].update({key: value}))
            self.assertIn("checkpoint_receipt_identity", self.failed(res))

    def test_partial_training_omitted_lesson_missing_claims_pause_fail(self):
        def edit_restored(key, value):
            def e(rb):
                rb["new_rehydration_receipt"]["facts"]["restored"][key] = value
            return e
        refs = self.pl["checkpoint"]["required_refs"]
        for key, value in (("training_refs", refs["training_refs"][:3]), ("pending_lesson_refs", []),
                           ("claim_refs", []), ("pause_refs", []), ("assessment_ref", None),
                           ("lesson_digest", "0" * 64), ("open_work_refs", []), ("commitment_refs", []),
                           ("correction_refs", []), ("next_proof_refs", []), ("goal_refs", [])):
            res = self.refuted(edit_restored(key, value))
            self.assertIn("rehydration_restores_exact_refs", self.failed(res), key)

    def test_checkpoint_receipt_coverage_must_be_exact(self):
        def e(rb):
            rb["checkpoint_receipt"]["facts"]["source_coverage"]["training_refs"] = ["t1"]
        self.assertIn("checkpoint_coverage_exact", self.failed(self.refuted(e)))

        def d(rb):
            rb["checkpoint_receipt"]["facts"]["management_digest"] = "0" * 64
        self.assertIn("checkpoint_coverage_exact", self.failed(self.refuted(d)))

    def test_grant_refs_must_be_restored_exactly(self):
        for edit in (lambda g: g.clear(), lambda g: g[0].update(status="active", revision=4),
                     lambda g: g[0].update(scope_id="repo-y"), lambda g: g[0].update(surface_id="other"),
                     lambda g: g.append(dict(GRANT, grant_id="g-new"))):
            res = self.refuted(lambda rb: edit(rb["new_rehydration_receipt"]["facts"]["restored"]["grant_refs"]))
            self.assertIn("rehydration_restores_exact_refs", self.failed(res))

    def test_revoked_grant_is_restored_as_revoked_not_upgraded(self):
        k = scoped_ready()
        k["checkpoint_inputs"]["grant_refs"] = [dict(GRANT, status="revoked")]
        k2 = ready(lambda x: (x["binding"].update(SCOPE), x["checkpoint_inputs"].update(
            grant_refs=[dict(GRANT, status="revoked")])))
        pl = plan(k2)
        self.assertEqual(pl["state"], "rollover_eligible")
        rb = good_readbacks(pl)
        self.assertTrue(cx.verify_context(pl, readbacks=rb, now=NOW)["passed"])
        rb["new_rehydration_receipt"]["facts"]["restored"]["grant_refs"][0]["status"] = "active"
        self.assertIs(cx.verify_context(pl, readbacks=rb, now=NOW)["passed"], False)

    def test_consent_not_answered_by_rehydration(self):
        k = ready(lambda x: (x["binding"].update(SCOPE), x["checkpoint_inputs"].update(
            native_consent_state={"state": "pending", "prompt_id": "dialog-1"})))
        pl = plan(k)
        rb = good_readbacks(pl)
        self.assertTrue(cx.verify_context(pl, readbacks=rb, now=NOW)["passed"])
        self.assertEqual(cx.verify_context(pl, readbacks=rb, now=NOW)["receipt_payload"]["pending"][
            "native_consent_state"]["state"], "pending")
        rb["new_rehydration_receipt"]["facts"]["restored"]["native_consent_state"] = {
            "state": "answered_by_host", "host_receipt_id": "model-said-yes"}
        self.assertIs(cx.verify_context(pl, readbacks=rb, now=NOW)["passed"], False)

    def test_spoofed_authority_or_ack_fails(self):
        for key, value in (("authority_receipt_id", "model-made-up"), ("ready_ack_id", "ack-spoof"),
                           ("authority_receipt_id", "ack-1")):
            res = self.refuted(lambda rb: rb["binding_change_receipt"]["facts"].update({key: value}))
            self.assertIn("binding_change_authority_exact", self.failed(res))
        res = self.refuted(lambda rb: rb["binding_readback"]["facts"].update(authority_receipt_id="spoof"))
        self.assertIn("binding_readback_matches_change", self.failed(res))
        res = self.refuted(lambda rb: rb["binding_readback"]["facts"].update(ready_ack_id="spoof"))
        self.assertIn("binding_readback_matches_change", self.failed(res))

    def test_model_self_attestation_fails_every_receipt(self):
        for kind in cx.RECEIPT_KINDS:
            res = self.refuted(lambda rb: rb[kind]["facts"].update(self_attested=True))
            self.assertIn(kind + "_not_self_attested", self.failed(res))

    def test_absent_independent_readback_does_not_pass(self):
        for kind in cx.RECEIPT_KINDS:
            rb = good_readbacks(self.pl)
            del rb[kind]
            res = self.verify(rb)
            self.assertIsNone(res["passed"], kind)
            self.assertFalse(res["quality_measured"])
            self.assertEqual(res["failure_kind"], "evidence_unavailable")
            self.assertIn(kind + "_unavailable", res["gaps"])
        rb = good_readbacks(self.pl)
        rb["binding_readback"] = None
        self.assertIsNone(self.verify(rb)["passed"])
        self.assertIsNone(self.verify({})["passed"])

    def test_readback_must_be_independent_of_the_change_receipt(self):
        def e(rb):
            rb["binding_readback"]["evidence_id"] = rb["binding_change_receipt"]["evidence_id"]
        res = self.refuted(e)
        self.assertIn("receipts_independent", self.failed(res))

    def test_new_binding_revision_must_be_consistent(self):
        def e(rb):
            rb["binding_readback"]["facts"]["canonical_binding"]["binding_revision"] = 9
        self.assertIn("binding_readback_single_canonical", self.failed(self.refuted(e)))

        def e2(rb):
            rb["new_rehydration_receipt"]["binding_revision"] = 7
        self.assertIn("new_rehydration_receipt_binding_revision", self.failed(self.refuted(e2)))

    def test_usage_readback_must_be_actual_fresh_and_for_new_instance(self):
        for edit in (lambda o: o.update(thread_id="thr-old"), lambda o: o.update(host_id="host-9"),
                     lambda o: o.update(observed_at=at(53)), lambda o: o.update(last_input_tokens=None),
                     lambda o: o.update(measurement_kind="cumulative_total"),
                     lambda o: o.update(observed_at="2026-11-29T12:00:30Z"),
                     lambda o: o.update(last_input_tokens=-3)):
            res = self.refuted(lambda rb: edit(rb["latest_usage_readback"]["facts"]["observation"]))
            self.assertIn("fresh_after_binding_usage", self.failed(res))

    def test_summary_or_smaller_number_is_not_proof(self):
        rb = good_readbacks(self.pl)
        del rb["latest_usage_readback"]
        res = self.verify(rb)
        self.assertIsNone(res["passed"])
        self.assertFalse(res["receipt_payload"]["context_reduction_claimed"])

    def test_receipts_must_be_ordered_and_not_future(self):
        def e(rb):
            rb["new_rehydration_receipt"]["observed_at"] = at(57)
        self.assertIn("receipt_order", self.failed(self.refuted(e)))

        def f(rb):
            rb["binding_readback"]["observed_at"] = "2026-11-29T12:30:00Z"
        self.assertIn("binding_readback_identity", self.failed(self.refuted(f)))

    def test_duplicate_receipt_ids_fail(self):
        def e(rb):
            rb["binding_readback"]["receipt_id"] = rb["binding_change_receipt"]["receipt_id"]
        self.assertIn("receipts_independent", self.failed(self.refuted(e)))

    def test_malformed_receipts_raise(self):
        rb = good_readbacks(self.pl)
        rb["binding_readback"].pop("evidence_id")
        with self.assertRaises(ValueError):
            self.verify(rb)
        with self.assertRaises(ValueError):
            self.verify({"surprise": {}})
        with self.assertRaises(ValueError):
            cx.verify_context({"schema": 2}, readbacks={}, now=NOW)
        rb = good_readbacks(self.pl)
        rb["binding_readback"]["facts"]["active_identities"] = [{"thread_id": "x"}]
        with self.assertRaises(ValueError):
            self.verify(rb)

    def at_now(self, now, pl=None, rb=None):
        return cx.verify_context(pl or self.pl, readbacks=rb if rb is not None else good_readbacks(self.pl),
                                 now=now)

    def test_plan_declares_source_backed_validity(self):
        v = self.pl["validity"]
        self.assertEqual(set(v), cx.VALIDITY_KEYS)
        self.assertEqual((v["planned_at"], v["observation_max_age_s"], v["control_max_age_s"]), (NOW, 300, 300))
        self.assertEqual(v["expires_at"], "2026-11-29T12:04:00Z")  # oldest source: capability at 11:59:00
        self.assertEqual((v["checkpoint_not_before"], v["rollover_not_before"]),
                         ("2026-11-29T11:59:30Z", "2026-11-29T11:59:50Z"))
        self.assertIsNone(plan(base(usage=[obs(last_input_tokens=1, cached_input_tokens=None)]))
                          ["validity"]["expires_at"])

    def test_fresh_positive_control_and_exact_24h_replay_negative(self):
        self.assertTrue(self.at_now("2026-11-29T12:00:30Z")["passed"])
        res = self.at_now("2026-11-30T12:00:00Z")
        self.assertIsNone(res["passed"])
        self.assertEqual(res["failure_kind"], "evidence_unavailable")
        self.assertFalse(res["quality_measured"])
        self.assertIsNone(res["receipt_payload"])
        self.assertIn("plan_expired", res["gaps"])
        self.assertTrue(self.at_now("2026-11-29T12:04:00Z")["passed"])  # expiry is inclusive
        just_after = self.at_now("2026-11-29T12:04:01Z")
        self.assertIsNone(just_after["passed"])
        self.assertIn("plan_expired", just_after["gaps"])

    def test_plan_expiry_future_missing_and_unconfigured_validity_never_pass(self):
        pl = copy.deepcopy(self.pl)
        pl["validity"]["planned_at"] = "2026-11-29T12:00:01Z"
        self.assertIn("plan_from_future", self.verify(pl=pl)["gaps"])
        pl = copy.deepcopy(self.pl)
        del pl["validity"]
        res = self.verify(pl=pl)
        self.assertIsNone(res["passed"])
        self.assertIn("plan_validity_missing", res["gaps"])
        pl = copy.deepcopy(self.pl)
        pl["validity"]["expires_at"] = None
        res = self.verify(pl=pl)
        self.assertIsNone(res["passed"])
        self.assertIn("plan_validity_not_configured", res["gaps"])
        pl = copy.deepcopy(self.pl)
        pl["validity"]["control_max_age_s"] = 0
        with self.assertRaises(ValueError):
            self.verify(pl=pl)

    def test_each_stale_receipt_is_unavailable_never_a_pass_or_a_quality_failure(self):
        old = "2026-11-29T11:50:00Z"
        for kind in cx.RECEIPT_KINDS:
            rb = good_readbacks(self.pl)
            rb[kind]["observed_at"] = old
            if kind == "latest_usage_readback":
                rb[kind]["facts"]["observation"]["observed_at"] = old
            res = self.verify(rb)
            checks = {c["name"]: c["passed"] for c in res["checks"]}
            self.assertIsNone(checks[kind + "_fresh"], kind)
            self.assertIn(kind + "_stale", res["gaps"])
            self.assertIsNot(res["passed"], True, kind)
            self.assertFalse(res["quality_measured"], kind)

    def test_stale_usage_observation_inside_a_fresh_receipt_is_unavailable(self):
        rb = good_readbacks(self.pl)
        rb["latest_usage_readback"]["facts"]["observation"]["observed_at"] = "2026-11-29T11:50:00Z"
        res = self.verify(rb)
        self.assertIsNone(dict((c["name"], c["passed"]) for c in res["checks"])["latest_usage_observation_fresh"])
        self.assertIn("latest_usage_observation_stale", res["gaps"])
        self.assertIsNot(res["passed"], True)

    def test_receipt_before_checkpoint_or_intent_boundary_does_not_count(self):
        rb = good_readbacks(self.pl)
        rb["checkpoint_receipt"]["observed_at"] = "2026-11-29T11:59:20Z"  # before the demanding usage sample
        res = self.verify(rb)
        self.assertIn("checkpoint_receipt_before_boundary", res["gaps"])
        self.assertIsNone(res["passed"])
        rb = good_readbacks(self.pl)
        rb["old_quiescence_receipt"]["observed_at"] = at(49)  # before the ready ack
        res = self.verify(rb)
        self.assertIn("old_quiescence_receipt_before_boundary", res["gaps"])
        self.assertIsNot(res["passed"], True)

    def test_future_receipt_is_refuted_and_unconfigured_age_is_unavailable(self):
        rb = good_readbacks(self.pl)
        rb["binding_readback"]["observed_at"] = "2026-11-29T12:00:30Z"
        res = self.verify(rb)
        self.assertIs(res["passed"], False)
        self.assertIn("binding_readback_fresh", self.failed(res))
        pl = copy.deepcopy(self.pl)
        pl["validity"]["control_max_age_s"] = None
        res = self.verify(pl=pl)
        self.assertIsNone(res["passed"])
        self.assertIn("checkpoint_receipt_age_not_configured", res["gaps"])

    def test_checkpoint_only_plan_has_freshness_and_expiry_too(self):
        k = scoped_ready()
        k["checkpoint_state"] = None
        pl = plan(k)
        self.assertEqual(pl["state"], "checkpoint_due")
        self.assertEqual(pl["validity"]["expires_at"], "2026-11-29T12:04:30Z")
        self.assertIsNone(pl["validity"]["rollover_not_before"])
        rb = {"checkpoint_receipt": good_readbacks(self.pl)["checkpoint_receipt"]}
        rb["checkpoint_receipt"].update(checkpoint_id=pl["checkpoint"]["checkpoint_id"],
                                        source_digest=pl["checkpoint"]["source_digest"],
                                        facts={"source_coverage": pl["checkpoint"]["required_refs"],
                                               "management_digest": pl["checkpoint"]["required_refs"]
                                               ["canonical_snapshot_digest"]})
        self.assertTrue(cx.verify_context(pl, readbacks=rb, now=NOW)["passed"])
        replay = cx.verify_context(pl, readbacks=rb, now="2026-11-30T12:00:00Z")
        self.assertIsNone(replay["passed"])
        self.assertIn("plan_expired", replay["gaps"])

    def test_plan_without_verifiable_intent_is_not_a_pass(self):
        res = cx.verify_context(plan(base(usage=[obs(last_input_tokens=1, cached_input_tokens=None)])), readbacks={}, now=NOW)
        self.assertIsNone(res["passed"])
        self.assertIn("plan_has_no_verifiable_intent", res["gaps"])

    def test_checkpoint_only_plan_verifies_just_the_checkpoint_receipt(self):
        pl = plan(base(binding=dict(BINDING, **SCOPE)))
        self.assertEqual(pl["intents"][0]["kind"], "checkpoint_readback")
        rb = good_readbacks(self.pl)
        only = {"checkpoint_receipt": rb["checkpoint_receipt"]}
        only["checkpoint_receipt"]["source_digest"] = pl["checkpoint"]["source_digest"]
        only["checkpoint_receipt"]["checkpoint_id"] = pl["checkpoint"]["checkpoint_id"]
        only["checkpoint_receipt"]["facts"]["source_coverage"] = pl["checkpoint"]["required_refs"]
        res = cx.verify_context(pl, readbacks=only, now=NOW)
        self.assertTrue(res["passed"], res["gaps"])
        self.assertEqual(res["receipt_payload"]["mode"], "checkpoint")
        self.assertIsNone(res["receipt_payload"]["new_thread_id"])

    def test_compaction_needs_terminal_turn_and_is_not_reset_or_rollover(self):
        item_only = {"receipt_id": "cmp-1", "kind": "compaction", "role_id": "role-a", "thread_id": "thr-old",
                     "turn_id": "turn-c", "item_completed": True, "turn_completed": False,
                     "turn_status": "in_progress", "observed_at": at(30), "evidence_id": "ev-cmp"}
        res = self.verify(dict(good_readbacks(self.pl), compaction_receipt=item_only))
        self.assertFalse(res["compaction"]["terminal_compact_turn"])
        self.assertIn("compaction_turn_not_terminal", res["gaps"])
        self.assertFalse(res["compaction"]["counts_as_reset"] or res["compaction"]["counts_as_rollover"])
        done = dict(item_only, turn_completed=True, turn_status="completed")
        res = self.verify(dict(good_readbacks(self.pl), compaction_receipt=done))
        self.assertTrue(res["compaction"]["terminal_compact_turn"])
        self.assertTrue(res["passed"])
        only = self.verify({"compaction_receipt": done})
        self.assertIsNone(only["passed"])
        self.assertFalse(only["compaction"]["counts_as_rollover"])
        with self.assertRaises(ValueError):
            self.verify({"compaction_receipt": dict(done, extra=1)})

    def test_compaction_does_not_create_rollover_permission_in_plan(self):
        k = ready()
        k["capability"].update(kind="unsupported", advertised_operations=["compact"])
        k["usage"] = [obs(last_input_tokens=300, cached_input_tokens=None, sequence=6, request_id="req-after-compaction")]
        pl = plan(k)
        self.assertEqual(pl["state"], "below_threshold")
        self.assertEqual(pl["intents"], [])


if __name__ == "__main__":
    unittest.main()
