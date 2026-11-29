"""Tests for bin/cos_staffing.py: pure staffing discovery and assignment proposals. Run: python3 -m unittest tests.test_staffing
All fixtures are generic (Acme / Beta). The actual frozen cos_task_policy classifier and templates/task-policy.json are used."""
import copy
import hashlib
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "bin"))
import cos_staffing as st  # noqa: E402
import cos_task_policy as tp  # noqa: E402

NOW = "2026-11-29T12:00:00Z"
SCOPE = "scope-acme"
POLICY = tp.load_policy()
with open(os.path.join(HERE, "bin", "cos_task_policy.py"), "rb") as _f:
    CLASSIFIER_SHA = hashlib.sha256(_f.read()).hexdigest()


def snap(items, complete=True, scope=SCOPE, observed="2026-11-29T11:59:00Z", sid="src"):
    return {"source": {"id": sid, "revision": "r1", "observed_at": observed, "scope": scope}, "complete": complete,
            "items": items}


def contract(intent="implement", **kw):
    c = {"schema": "assignment-contract/1", "intent": intent, "source": {"source": "tracker", "record_id": "rec-1"}}
    c.update({"implement": {"complexity": "bounded"}, "lookup": {"evidence_breadth": "known"},
              "design": {"complexity": "architecture"}, "verify": {"independent_verification": True},
              "replay": {"replay": {"kind": "script", "ref": "scripts/replay.sh", "model_judgment": False}}}[intent])
    c.update(kw)
    return c


def grant(t, gid="g-repo", **kw):
    """Host-supplied resolver proof bound to the task's exact owner, root and CWD."""
    g = {"grant_id": gid, "source": "grant-rec", "status": "active",
         "validation": {"receipt_id": "gv-1", "source": "grant-rec", "owner_role": t["owner_role"], "task_id": t["task_id"],
                        "project_root": t["project_root"], "cwd": t["cwd"], "observed_at": "2026-11-29T11:59:30Z",
                        "allowed": True}}
    g.update(kw)
    return g


def task(tid="t1", owner="acme_exec", due="2026-11-29T10:00:00Z", **kw):
    t = {"task_id": tid, "owner_role": owner, "due_at": due, "contract": contract(),
         "project_root": "/work/acme", "cwd": "/work/acme/app",
         "required_grants": ["g-repo"], "pauses": [], "blockers": [],
         "host_consent": {"state": "granted", "source": "consent-rec"}, "source_guard": {"ok": True, "ref": "guard-1"},
         "expected_proof": "tests pass at pushed sha", "source": {"source": "tracker", "record_id": "rec-1"}}
    t.update(kw)
    if "grants" not in kw:
        t["grants"] = [grant(t)]
    return t


def service(sid="svc-exec", health="healthy", users=("acme_exec", "beta_exec"), qualified=("coding", "deterministic"),
            approved=True, **kw):
    s = {"service_id": sid, "kind": "executor", "health": health, "used_by_roles": list(users),
         "qualified_for": list(qualified), "new_task_session": {"approved": approved, "ref": "svc-approval"}}
    s.update(kw)
    return s


def ready(iid, **over):
    row = dict(id=iid, initial_ready_only=True, pinned=False, substantive=False, ambiguous=False,
               changed=False, registered_role=False, claim_protected=False)
    row.update(over)
    return row


def inputs(**over):
    base = {"roster": snap([{"role_id": "acme_exec", "state": "active"}, {"role_id": "beta_exec", "state": "active"}]),
            "relationships": snap([]), "executor_services": snap([service()]), "task_contracts": snap([]),
            "claims": snap([]), "inventory": snap([]), "prior_receipts": snap([]),
            "config": {"identity_scope": SCOPE, "configured_workers": {"acme_exec": 0, "beta_exec": 2},
                       "approved_project_roots": [{"root": "/work/acme", "source": "root-approval"}],
                       "task_policy": POLICY,
                       "dependency_provenance": {"revision": "b70562d", "sha256": CLASSIFIER_SHA}},
            "now": NOW}
    base.update(over)
    return base


def plan(**over):
    return st.plan_staffing(**inputs(**over))


def grade(plan_, obs, now=NOW):
    return st.grade_staffing(plan_, obs, now=now)


def role(p, rid):
    return next(r for r in p["roles"] if r["role_id"] == rid)


def dec(p, tid="t1"):
    return next(d for d in p["tasks"] if d["task_id"] == tid)


def rel(iid, kind="task_worker", owner="acme_exec", state="active", ptype="startedBy", **kw):
    r = {"id": iid, "kind": kind, "owner_role": owner, "state": state,
         "provenance": {"type": ptype, "ref": "prov-" + iid, "owner_role": owner}}
    r.update(kw)
    return r


class ZeroStaffWithServices(unittest.TestCase):
    def test_explicit_zero_with_three_services(self):
        svcs = [service("svc-queue", users=("acme_exec",), qualified=()), service("svc-drafter", users=("acme_exec",), qualified=()),
                service("svc-channel", users=("acme_exec",), qualified=())]
        p = plan(executor_services=snap(svcs))
        r = role(p, "acme_exec")
        self.assertEqual((r["configured_capacity"], r["assigned_count"], r["busy_count"]), (0, 0, 0))
        self.assertEqual(r["services"], ["svc-channel", "svc-drafter", "svc-queue"])
        self.assertEqual(p["staff"]["persistent_subordinate_workers_assigned"], 0)
        self.assertEqual((p["staff"]["executor_services_total"], p["staff"]["executor_services_healthy"]), (3, 3))
        self.assertFalse(p["staff"]["services_counted_as_staff"])

    def test_missing_configuration_is_unknown_not_zero(self):
        cfg = inputs()["config"]
        cfg["configured_workers"] = {"acme_exec": 0}
        p = plan(config=cfg)
        self.assertEqual(role(p, "acme_exec")["configured_capacity"], 0)
        self.assertIsNone(role(p, "beta_exec")["configured_capacity"])
        self.assertIsNone(p["staff"]["configured_capacity_total"])
        del cfg["configured_workers"]
        p = plan(config=cfg)
        self.assertIsNone(role(p, "acme_exec")["configured_capacity"])
        self.assertIn("configured_workers_missing", [g["reason"] for g in p["gaps"]])

    def test_no_template_headcount_and_no_inferred_seats(self):
        p = plan()
        self.assertEqual([r["role_id"] for r in p["roles"]], ["acme_exec", "beta_exec"])
        self.assertEqual(p["staff"]["persistent_subordinate_workers_assigned"], 0)
        self.assertEqual(p["proposals"], [])


class IdentityDistinctions(unittest.TestCase):
    def setUp(self):
        self.rels = [
            rel("w-active", state="active"),
            rel("w-idle", state="idle"),
            rel("mirror-1", kind="executive_mirror", state="active"),
            rel("w-archived", state="archived", do_not_restore=True),
            rel("sub-1", kind="on_demand_subagent", state="active"),
            {"id": "titled", "kind": "task_worker", "owner_role": "acme_exec", "state": "active",
             "title": "acme_exec worker", "pinned": True, "model": "acme_exec"},
        ]
        self.inv = snap([ready(i["id"]) for i in self.rels])
        self.p = plan(relationships=snap(self.rels), inventory=self.inv)

    def test_only_established_active_workers_count(self):
        r = role(self.p, "acme_exec")
        self.assertEqual(r["assigned_identities"], ["sub-1", "w-active"])
        self.assertEqual(r["assigned_count"], 2)
        self.assertEqual(r["archive_candidates"], ["w-idle"])
        self.assertEqual(r["mirrors"], ["mirror-1"])
        self.assertEqual(r["archived"], [{"id": "w-archived", "do_not_restore": True}])

    def test_title_pin_model_never_establish_ownership(self):
        self.assertIn({"id": "titled", "ownership": "unestablished", "state": "active"}, self.p["unowned_identities"])
        self.assertNotIn("titled", role(self.p, "acme_exec")["assigned_identities"])
        self.assertIn("ownership_unestablished", [g["reason"] for g in self.p["gaps"]])

    def test_conflicting_ownership_is_excluded(self):
        rels = [rel("dup", owner="acme_exec"), rel("dup", owner="beta_exec")]
        p = plan(relationships=snap(rels), inventory=snap([{"id": "dup"}]))
        self.assertEqual(role(p, "acme_exec")["assigned_count"], 0)
        self.assertEqual(role(p, "beta_exec")["assigned_count"], 0)
        self.assertIn("conflicting_ownership", [g["reason"] for g in p["gaps"]])

    def test_provenance_owner_must_agree_and_claim_must_exist(self):
        bad = rel("x1")
        bad["provenance"]["owner_role"] = "beta_exec"
        ghost = rel("x2", ptype="accepted_claim")
        good = rel("x3", ptype="accepted_claim")
        claims = snap([{"claim_id": "prov-x3", "task_id": "t9", "kind": "task", "state": "accepted", "accepted": True,
                        "owner_role": "acme_exec"}])
        p = plan(relationships=snap([bad, ghost, good]), claims=claims, inventory=snap([{"id": "x1"}, {"id": "x2"}, {"id": "x3"}]))
        self.assertEqual(role(p, "acme_exec")["assigned_identities"], ["x3"])

    def test_unrecognised_metadata_preserved(self):
        rels = [rel("w1", metadata={"label": "keep-me"}, vendor_flag=7)]
        p = plan(relationships=snap(rels), inventory=snap([{"id": "w1"}]),
                 roster=snap([{"role_id": "acme_exec", "state": "active", "note": {"x": 1}}, {"role_id": "beta_exec"}]))
        self.assertEqual(role(p, "acme_exec")["extra"], {"note": {"x": 1}})
        t = plan(task_contracts=snap([task(metadata={"a": 1}, color="blue")]))
        self.assertEqual(dec(t)["extra"], {"metadata": {"a": 1}, "color": "blue"})


class SharedServiceAndClaims(unittest.TestCase):
    def test_shared_service_counts_once_and_claim_preserved(self):
        claims = snap([{"claim_id": "c-1", "task_id": "t1", "kind": "task", "state": "executing", "accepted": True,
                        "owner_role": "acme_exec", "owner_identity": "w-active"}])
        p = plan(task_contracts=snap([task()]), claims=claims)
        self.assertEqual(p["staff"]["executor_services_total"], 1)
        self.assertEqual(role(p, "acme_exec")["services"], ["svc-exec"])
        self.assertEqual(role(p, "beta_exec")["services"], ["svc-exec"])
        self.assertEqual(role(p, "acme_exec")["busy_claims"], ["t1"])
        self.assertEqual(role(p, "beta_exec")["busy_count"], 0)
        self.assertEqual(dec(p)["status"], "preserved_claim")
        self.assertEqual(p["proposals"], [])
        self.assertEqual(dec(p)["existing_claims"][0]["owner_identity"], "w-active")

    def test_accepted_but_not_executing_is_not_busy(self):
        claims = snap([{"claim_id": "c-1", "task_id": "t1", "kind": "task", "state": "accepted", "accepted": True,
                        "owner_role": "acme_exec"}])
        p = plan(task_contracts=snap([task()]), claims=claims)
        self.assertEqual(role(p, "acme_exec")["busy_count"], 0)
        self.assertEqual(dec(p)["status"], "preserved_claim")

    def test_unknown_claim_state_or_conflicting_owners_hold(self):
        c = {"claim_id": "c-1", "task_id": "t1", "kind": "task", "state": "mystery", "owner_role": "acme_exec"}
        p = plan(task_contracts=snap([task()]), claims=snap([c]))
        self.assertEqual(dec(p)["status"], "hold")
        self.assertIn("claim_outcome_unknown", dec(p)["reasons"])
        c2 = [dict(c, state="accepted", claim_id="a"), dict(c, state="accepted", claim_id="b", owner_role="beta_exec")]
        p = plan(task_contracts=snap([task()]), claims=snap(c2))
        self.assertIn("conflicting_claim_ownership", dec(p)["reasons"])
        self.assertEqual(p["proposals"], [])

    def test_released_claim_is_not_reopened(self):
        c = {"claim_id": "c-1", "task_id": "t1", "kind": "task", "state": "released", "owner_role": "acme_exec"}
        p = plan(task_contracts=snap([task()]), claims=snap([c]))
        self.assertIn("prior_claim_released_not_reopened", dec(p)["reasons"])
        self.assertEqual(p["proposals"], [])


class FreshTaskProposal(unittest.TestCase):
    def setUp(self):
        self.p = plan(task_contracts=snap([task()]))

    def test_proposal_carries_identity_cwd_grants_consent_and_no_rebinding(self):
        self.assertEqual(len(self.p["proposals"]), 1)
        pr = self.p["proposals"][0]
        self.assertEqual((pr["task_id"], pr["owner_role"], pr["service_id"]), ("t1", "acme_exec", "svc-exec"))
        self.assertEqual((pr["project_root"], pr["cwd"]), ("/work/acme", "/work/acme/app"))
        self.assertEqual(pr["grants"], [grant(task())])
        self.assertEqual(pr["host_consent"], {"state": "granted", "source": "consent-rec"})
        self.assertEqual(pr["expected_proof"], "tests pass at pushed sha")
        self.assertIs(pr["rebind_existing_session"], False)
        self.assertIs(pr["executes"], False)
        self.assertIs(pr["authorizes"], False)
        self.assertIsNone(pr["model_selection"])
        self.assertEqual(pr["classification"]["task_class"], "coding")
        self.assertEqual(self.p["effects_performed"], [])

    def test_provenance_records_dependency_and_policy_digest(self):
        c = self.p["provenance"]["classifier"]
        self.assertEqual(c["dependency"], {"revision": "b70562d", "sha256": CLASSIFIER_SHA})
        self.assertEqual(c["policy_digest"], st._digest(POLICY))
        self.assertEqual(c["contract_schema"], tp.CONTRACT_SCHEMA)

    def test_deterministic_and_inputs_not_mutated(self):
        i = inputs(task_contracts=snap([task()]))
        before = copy.deepcopy(i)
        a, b = st.plan_staffing(**i), st.plan_staffing(**i)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        self.assertEqual(i, before)

    def test_not_due_gets_no_proposal(self):
        p = plan(task_contracts=snap([task(due="2026-12-01T00:00:00Z")]))
        self.assertEqual(dec(p)["status"], "not_due")
        self.assertEqual((p["proposals"], p["holds"]), ([], []))

    def test_owner_reserved_effects_carried_never_approved(self):
        c = contract("implement")
        c["reserved_effects"] = ["money"]
        p = plan(task_contracts=snap([task(contract=c)]))
        pr = p["proposals"][0]
        self.assertEqual(pr["owner_reserved_effects"], ["money"])
        self.assertIs(pr["authorizes"], False)

    def test_holds(self):
        cases = {
            "cwd_invalid": task(cwd="/work/acme/../etc"),
            "project_root_not_approved": task(project_root="/work/beta", cwd="/work/beta/x"),
            "cwd_outside_root": task(cwd="/work/other"),
            "missing_grant": task(grants=[]),
            "no_source_evidence": task(source=None),
            "host_consent_missing_or_unknown": task(host_consent={"state": "unknown", "source": "x"}),
            "source_guard_missing_or_failed": task(source_guard={"ok": False, "ref": "g"}),
            "expected_proof_missing": task(expected_proof=None),
            "paused": task(pauses=[{"ref": "p1"}]),
            "blocked": task(blockers=[{"ref": "b1"}]),
            "owner_role_unknown": task(owner="gamma_exec"),
        }
        for reason, t in cases.items():
            with self.subTest(reason=reason):
                p = plan(task_contracts=snap([t]))
                d = dec(p)
                self.assertEqual(d["status"], "hold")
                self.assertEqual(p["proposals"], [])
                self.assertTrue(d["reasons"])
                if reason != "cwd_outside_root":
                    self.assertIn(reason, d["reasons"])
                else:
                    self.assertIn("cwd_invalid", d["reasons"])

    def test_unqualified_or_unapproved_service_holds(self):
        for svc in (service(qualified=("complex_coding",)), service(approved=False), service(users=("beta_exec",))):
            p = plan(task_contracts=snap([task()]), executor_services=snap([svc]))
            self.assertIn("no_qualified_healthy_service", dec(p)["reasons"])
            self.assertEqual(p["proposals"], [])

    def test_two_eligible_services_are_ambiguous_not_guessed(self):
        p = plan(task_contracts=snap([task()]), executor_services=snap([service("svc-a"), service("svc-b")]))
        self.assertIn("ambiguous_service", dec(p)["reasons"])
        self.assertEqual(dec(p)["service_candidates"], ["svc-a", "svc-b"])
        self.assertEqual(p["proposals"], [])

    def test_queue_outcome_unknown_and_receipts(self):
        t = task()
        digest = dec(plan(task_contracts=snap([t])))["task_digest"]
        for outcome in ("unknown", "dispatch_unknown", "weird"):
            p = plan(task_contracts=snap([t]), prior_receipts=snap([{"task_id": "t1", "outcome": outcome, "task_digest": digest}]))
            self.assertEqual(dec(p)["status"], "hold", outcome)
        p = plan(task_contracts=snap([t]), prior_receipts=snap([{"task_id": "t1", "outcome": "proposed",
                                                               "task_digest": digest, "receipt_id": "rc1"}]))
        self.assertEqual(dec(p)["receipt"], "unchanged")  # carried economically; the due obligation is not erased
        self.assertEqual(len(p["proposals"]), 1)
        p = plan(task_contracts=snap([t]), prior_receipts=snap([{"task_id": "t1", "outcome": "proposed", "task_digest": "old"}]))
        self.assertEqual(dec(p)["receipt"], "changed")
        p = plan(task_contracts=snap([t]), prior_receipts=snap([{"task_id": "t1", "outcome": "completed"}]))
        self.assertEqual((dec(p)["status"], p["proposals"]), ("preserved_claim", []))

    def test_conflicting_duplicate_task_contracts_hold(self):
        p = plan(task_contracts=snap([task(), task(cwd="/work/acme/other")]))
        self.assertEqual(p["proposals"], [])
        self.assertTrue(all("conflicting_task_contract" in d["reasons"] for d in p["tasks"]))


class ClassifierControls(unittest.TestCase):
    def cls(self, c, tid="t1"):
        p = plan(task_contracts=snap([task(tid, contract=c)]), executor_services=snap([service(qualified=(
            "simple_search", "coding", "complex_coding", "pure_design", "verification", "deterministic"))]))
        return p, dec(p, tid)

    def test_financial_data_lookup_stays_simple_search(self):
        c = contract("lookup")
        c["source"] = {"source": "ledger", "record_id": "financial-data-lookup"}
        p, d = self.cls(c)
        self.assertEqual(d["classification"]["task_class"], "simple_search")

    def test_coding_versus_architecture_distinct(self):
        self.assertEqual(self.cls(contract("implement"))[1]["classification"]["task_class"], "coding")
        self.assertEqual(self.cls(contract("implement", complexity="multi_component"))[1]["classification"]["task_class"],
                         "complex_coding")
        self.assertEqual(self.cls(contract("design"))[1]["classification"]["task_class"], "pure_design")

    def test_deterministic_replay_is_a_plan_not_proof(self):
        p, d = self.cls(contract("replay"))
        self.assertEqual(d["classification"]["executor"], "deterministic")
        self.assertTrue(d["classification"]["plan_only"])
        self.assertEqual(p["proposals"][0]["executes"], False)

    def test_independent_verification_is_its_own_class(self):
        self.assertEqual(self.cls(contract("verify"))[1]["classification"]["task_class"], "verification")

    def test_title_in_contract_is_a_classifier_gap_not_a_route(self):
        p, d = self.cls(contract("implement", title="Chief architect"))
        self.assertEqual(d["status"], "hold")
        self.assertIn("classification_gap", d["reasons"])
        self.assertEqual(d["classification"]["gaps"][0]["reason"], "forbidden_identity_field")
        self.assertEqual(p["proposals"], [])

    def test_metadata_labels_do_not_change_classification(self):
        a = self.cls(contract("implement"))[1]["classification"]
        b = self.cls(contract("implement", metadata={"title": "VP", "role": "chief"}))[1]["classification"]
        self.assertEqual((a["task_class"], a["contract_digest"]), (b["task_class"], b["contract_digest"]))

    def test_missing_features_and_missing_policy_hold(self):
        c = contract("implement")
        del c["complexity"]
        p, d = self.cls(c)
        self.assertEqual(d["classification"]["gaps"][0]["reason"], "missing_feature")
        self.assertEqual(p["proposals"], [])
        cfg = inputs()["config"]
        del cfg["task_policy"]
        p = plan(task_contracts=snap([task()]), config=cfg)
        self.assertIn("policy_missing", dec(p)["reasons"])
        self.assertEqual(p["proposals"], [])

    def test_classification_is_not_service_approval(self):
        p = plan(task_contracts=snap([task(contract=contract("design"))]))  # service only qualified for coding
        self.assertIn("no_qualified_healthy_service", dec(p)["reasons"])


class UnknownAndIncomplete(unittest.TestCase):
    def test_paused_or_offline_roles_and_services_stay_held(self):
        p = plan(task_contracts=snap([task()]), roster=snap([{"role_id": "acme_exec", "state": "paused"}, {"role_id": "beta_exec", "state": "active"}]))
        self.assertIn("owner_role_paused", dec(p)["reasons"])
        p = plan(task_contracts=snap([task()]), roster=snap([{"role_id": "acme_exec", "state": "offline"}, {"role_id": "beta_exec", "state": "active"}]))
        self.assertIn("owner_role_offline", dec(p)["reasons"])
        for health in ("offline", "paused", "unknown", "degraded"):
            p = plan(task_contracts=snap([task()]), executor_services=snap([service(health=health)]))
            self.assertEqual(p["proposals"], [], health)
            self.assertEqual(p["staff"]["executor_services_healthy"], 0)

    def test_incomplete_inventory_is_unknown_not_zero(self):
        p = plan(relationships=snap([rel("w1")]), inventory=snap([{"id": "w1"}], complete=False))
        r = role(p, "acme_exec")
        self.assertIsNone(r["assigned_count"])
        self.assertIsNone(p["staff"]["persistent_subordinate_workers_assigned"])
        self.assertEqual(p["status"], "incomplete")
        p = plan(inventory=None)
        self.assertIsNone(role(p, "acme_exec")["assigned_count"])
        self.assertIn("snapshot_missing", [g["reason"] for g in p["gaps"]])

    def test_incomplete_claims_or_receipts_block_proposals(self):
        p = plan(task_contracts=snap([task()]), claims=snap([], complete=False))
        self.assertIn("claims_incomplete", dec(p)["reasons"])
        self.assertIsNone(role(p, "acme_exec")["busy_count"])
        p = plan(task_contracts=snap([task()]), prior_receipts=snap([], complete=False))
        self.assertIn("receipts_incomplete", dec(p)["reasons"])
        self.assertEqual(p["proposals"], [])

    def test_stale_wrong_scope_oversized_and_bad_now(self):
        p = plan(inventory=snap([], observed="2026-11-29T09:00:00Z"))
        self.assertIn("snapshot_stale_or_future", [g["reason"] for g in p["gaps"]])
        p = plan(inventory=snap([], scope="scope-beta"))
        self.assertIn("identity_scope_mismatch", [g["reason"] for g in p["gaps"]])
        p = plan(inventory=snap([{"id": "i%d" % n} for n in range(st.MAX_ITEMS + 1)]))
        self.assertIn("bounded_overflow", [g["reason"] for g in p["gaps"]])
        p = plan(task_contracts=snap([task()]), now="not-a-time")
        self.assertEqual(p["proposals"], [])
        self.assertIn("now_invalid", dec(p)["reasons"])

    def test_non_json_snapshot_rejected(self):
        p = plan(inventory={"source": {}, "items": [object()]})
        self.assertIn("snapshot_not_a_json_object", [g["reason"] for g in p["gaps"]])

    def test_no_source_evidence_anywhere_is_incomplete(self):
        p = st.plan_staffing(roster=None, relationships=None, executor_services=None, task_contracts=None, claims=None,
                             inventory=None, prior_receipts=None, config={}, now=NOW)
        self.assertEqual(p["status"], "incomplete")
        self.assertEqual((p["roles"], p["proposals"]), ([], []))
        self.assertIsNone(p["staff"]["persistent_subordinate_workers_assigned"])


class IndependentQA(unittest.TestCase):
    def qa_task(self, n=2):
        return task(qa={"required_checks": n, "basis": "risk-record"})

    def claim(self, cid, check, reviewer, qualified=True, independent=True, **kw):
        c = {"claim_id": cid, "task_id": "t1", "kind": "qa", "check_id": check, "state": "accepted", "accepted": True,
             "receipt_id": "rcpt-" + cid, "source": {"source": "fleet", "record_id": "rec-" + cid},
             "liveness": {"live": True, "observed_at": "2026-11-29T11:59:40Z"},
             "reviewer_identity": reviewer, "qualified": qualified,
             "independence": {"source": "ind-rec", "independent_of": ["w-author"]} if independent else None}
        c.update(kw)
        return c

    def test_due_checks_bound_to_contract_and_existing_reviewer_reused(self):
        author = {"claim_id": "c-task", "task_id": "t1", "kind": "task", "state": "accepted", "accepted": True,
                  "owner_role": "acme_exec", "owner_identity": "w-author"}
        p = plan(task_contracts=snap([self.qa_task()]), claims=snap([author, self.claim("q1", "c1", "rev-1")]))
        checks = dec(p)["qa"]["checks"]
        self.assertEqual([c["status"] for c in checks], ["satisfied_by_existing_claim", "due_unassigned"])
        self.assertEqual(checks[0]["reviewer"], "rev-1")
        self.assertIsNone(checks[1]["reviewer"])  # never an invented reviewer
        self.assertEqual(p["staff"]["persistent_subordinate_workers_assigned"], 0)  # no idle QA seats

    def test_author_is_not_independent_and_unknowns_are_gaps(self):
        author = {"claim_id": "c-task", "task_id": "t1", "kind": "task", "state": "accepted", "accepted": True,
                  "owner_role": "acme_exec", "owner_identity": "w-author"}
        cl = [author, self.claim("q1", "c1", "w-author"), self.claim("q2", "c2", "rev-2", qualified=None, independent=False)]
        p = plan(task_contracts=snap([self.qa_task()]), claims=snap(cl))
        c1, c2 = dec(p)["qa"]["checks"]
        self.assertIn("author_is_not_independent", c1["gaps"])
        self.assertEqual(c2["status"], "gap")
        self.assertEqual(sorted(c2["gaps"]), ["independence_unknown", "qualification_unknown"])

    def test_same_reviewer_cannot_satisfy_two_checks(self):
        author = {"claim_id": "c-task", "task_id": "t1", "kind": "task", "state": "accepted", "accepted": True,
                  "owner_role": "acme_exec", "owner_identity": "w-author"}
        p = plan(task_contracts=snap([self.qa_task()]), claims=snap([author, self.claim("q1", "c1", "rev-1"), self.claim("q2", "c2", "rev-1")]))
        self.assertIn("reviewer_not_distinct", dec(p)["qa"]["checks"][1]["gaps"])

    def test_bounds_one_to_three_and_not_due_has_no_checks(self):
        for n in (0, 4, True, "2"):
            p = plan(task_contracts=snap([self.qa_task(n)]))
            self.assertIn("qa_config_invalid", [g["reason"] for g in p["gaps"]], n)
        p = plan(task_contracts=snap([task(due="2026-12-31T00:00:00Z", qa={"required_checks": 2, "basis": "r"})]))
        self.assertEqual(dec(p)["qa"]["checks"], [])
        p = plan(task_contracts=snap([task()]))
        self.assertEqual(dec(p)["qa"], {"required_checks": 0, "checks": []})


class Grading(unittest.TestCase):
    def setUp(self):
        self.p = plan(task_contracts=snap([task()]), relationships=snap([rel("w1")]), inventory=snap([{"id": "w1"}]))
        self.pr = self.p["proposals"][0]

    def obs(self, items, digest=None):
        return {"plan_digest": digest or self.p["plan_digest"], "complete": True,
                "source": {"id": "o", "revision": "r", "observed_at": NOW, "scope": SCOPE}, "items": items}

    def good(self, **kw):
        o = {"observation_id": "o1", "kind": "session_started", "source": {"source": "host", "record_id": "ev-1"},
             "proposal_id": self.pr["proposal_id"], "task_id": "t1", "owner_role": "acme_exec", "service_id": "svc-exec",
             "cwd": "/work/acme/app", "grants": ["g-repo"], "host_consent_state": "granted", "session_id": "s-new"}
        o.update(kw)
        return o

    def test_verified_readback(self):
        g = st.grade_staffing(self.p, self.obs([self.good()]), now=NOW)
        self.assertTrue(g["passed"])
        self.assertEqual(g["results"][0]["status"], "verified")
        self.assertEqual(g["unobserved_proposals"], [])

    def test_nothing_observed_is_not_success(self):
        g = grade(self.p, self.obs([]))
        self.assertEqual(g["unobserved_proposals"], [self.pr["proposal_id"]])

    def test_each_immutable_id_and_boundary_is_checked(self):
        bad = {"task_id": "t2", "owner_role": "beta_exec", "service_id": "svc-other", "cwd": "/work/acme",
               "grants": ["g-repo", "g-extra"], "host_consent_state": "absent", "rebound_from": "old-chat"}
        for key, value in bad.items():
            with self.subTest(key=key):
                g = grade(self.p, self.obs([self.good(**{key: value})]))
                self.assertFalse(g["passed"])
                self.assertEqual(g["results"][0]["status"], "failed")

    def test_unsourced_flag_unknown_kind_and_effect_without_proposal(self):
        o = self.good()
        del o["source"]
        self.assertEqual(grade(self.p, self.obs([o]))["results"][0]["reasons"], ["unsourced_observation"])
        self.assertEqual(grade(self.p, self.obs([self.good(kind="archived")]))["results"][0]["status"], "unsupported")
        g = grade(self.p, self.obs([self.good(proposal_id="prop-nope")]))
        self.assertFalse(g["passed"])

    def test_duplicate_session_fails(self):
        g = grade(self.p, self.obs([self.good(), self.good(observation_id="o2", session_id="s-other")]))
        self.assertIn("duplicate_session", g["results"][1]["reasons"])

    def test_headcount_claims_checked_against_observed_counts_only(self):
        ok = {"observation_id": "h1", "kind": "headcount_claim", "source": {"source": "host", "record_id": "h"},
              "role_id": "acme_exec", "count": 1}
        self.assertEqual(grade(self.p, self.obs([ok]))["results"][0]["status"], "verified")
        self.assertEqual(grade(self.p, self.obs([dict(ok, count=5)]))["results"][0]["status"], "failed")
        unknown = plan(inventory=None)
        o = dict(ok)
        g = grade(unknown, {"plan_digest": unknown["plan_digest"], "source": {"id": "o", "revision": "r",
                                        "observed_at": NOW, "scope": SCOPE}, "items": [o]})
        self.assertEqual(g["results"][0]["status"], "unsupported")
        self.assertFalse(g["passed"])

    def test_tampered_plan_or_wrong_plan_observations_rejected(self):
        forged = copy.deepcopy(self.p)
        forged["proposals"][0]["cwd"] = "/etc"
        self.assertEqual(st.grade_staffing(forged, self.obs([]))["error"], "plan_digest_mismatch")
        self.assertEqual(st.grade_staffing(self.p, self.obs([], digest="0" * 64))["error"], "observations_for_a_different_plan")
        self.assertEqual(st.grade_staffing({"schema": "x"}, {})["error"], "plan_invalid")
        self.assertEqual(st.grade_staffing(self.p, {"items": []})["error"], "observations_invalid")


def gaps_of(p):
    return [g["reason"] for g in p["gaps"]]


def live_claim(cid="c-1", tid="t1", ident="worker-a", owner="acme_exec", receipt="r-1", **kw):
    c = {"claim_id": cid, "task_id": tid, "kind": "task", "state": "executing", "accepted": True, "owner_role": owner,
         "owner_identity": ident, "receipt_id": receipt}
    c.update(kw)
    return c


class FirstReviewGrading(unittest.TestCase):
    def setUp(self):
        self.p = plan(task_contracts=snap([task()]), relationships=snap([rel("w1")]), inventory=snap([{"id": "w1"}]))
        self.pr = self.p["proposals"][0]

    def obs(self, items, complete=True, scope=SCOPE, observed=NOW, p=None):
        p = p or self.p
        return {"plan_digest": p["plan_digest"], "complete": complete,
                "source": {"id": "o", "revision": "r", "observed_at": observed, "scope": scope}, "items": items}

    def good(self, **kw):
        o = {"observation_id": "o1", "kind": "session_started", "source": {"source": "host", "record_id": "ev-1"},
             "proposal_id": self.pr["proposal_id"], "task_id": "t1", "owner_role": "acme_exec", "service_id": "svc-exec",
             "cwd": "/work/acme/app", "grants": ["g-repo"], "host_consent_state": "granted", "session_id": "s-new"}
        o.update(kw)
        return o

    def test_empty_observation_does_not_pass_outstanding_proposal(self):
        g = grade(self.p, self.obs([]))
        self.assertFalse(g["passed"])
        self.assertEqual(g["status"], "pending")
        self.assertEqual(g["unobserved_proposals"], [self.pr["proposal_id"]])

    def test_positive_complete_fresh_readback_passes(self):
        g = grade(self.p, self.obs([self.good()]))
        self.assertEqual((g["status"], g["passed"]), ("passed", True))

    def test_no_now_is_pending_never_pass(self):
        g = st.grade_staffing(self.p, self.obs([self.good()]))
        self.assertEqual((g["status"], g["passed"]), ("pending", False))
        self.assertFalse(st.grade_staffing(self.p, self.obs([self.good()]), now="garbage")["passed"])

    def test_old_future_wrong_scope_invalid_timestamps_rejected(self):
        for kw, err in ((dict(observed="2000-01-01T00:00:00Z"), "observations_stale_or_future"),
                        (dict(observed="2026-11-29T12:05:00Z"), "observations_stale_or_future"),
                        (dict(observed="not-a-time"), "observations_timestamp_invalid"),
                        (dict(scope="scope-beta"), "observations_scope_mismatch"),
                        (dict(observed="2026-11-29T11:59:30Z"), "observations_predate_plan")):
            with self.subTest(err=err, kw=kw):
                g = grade(self.p, self.obs([self.good()], **kw))
                self.assertEqual((g["error"], g["passed"]), (err, False))

    def test_plan_validity_window(self):
        self.assertEqual(grade(self.p, self.obs([self.good()], observed="2026-11-29T12:30:00Z"),
                               now="2026-11-29T12:30:00Z")["error"], "plan_expired")
        self.assertEqual(grade(self.p, self.obs([self.good()]), now="2026-11-29T11:00:00Z")["error"],
                         "plan_not_yet_valid_or_invalid")

    def test_incomplete_observation_never_certifies(self):
        g = grade(self.p, self.obs([self.good()], complete=False))
        self.assertEqual((g["status"], g["passed"]), ("pending", False))
        self.assertEqual(g["results"][0]["status"], "verified")  # partial evidence is kept, not certified as complete
        self.assertIn("observations_incomplete", g["pending_reasons"])

    def test_empty_plan_validated_by_complete_fresh_empty_observation(self):
        p = plan()
        self.assertEqual(p["status"], "ok")
        g = grade(p, self.obs([], p=p))
        self.assertEqual((g["status"], g["passed"]), ("passed", True))
        self.assertFalse(grade(p, self.obs([], complete=False, p=p))["passed"])

    def test_unknown_source_coverage_plan_is_never_passed(self):
        p = plan(inventory=None)
        g = grade(p, self.obs([], p=p))
        self.assertFalse(g["passed"])
        self.assertIn("plan_source_coverage_incomplete", g["pending_reasons"])


class NewSessionProof(unittest.TestCase):
    def build(self, rels, inv, **kw):
        p = plan(task_contracts=snap([task()]), relationships=snap(rels), inventory=snap(inv), **kw)
        return p, p["proposals"][0]

    def go(self, p, pr, sid, **kw):
        o = {"observation_id": "o1", "kind": "session_started", "source": {"source": "host", "record_id": "e"},
             "proposal_id": pr["proposal_id"], "task_id": "t1", "owner_role": "acme_exec", "service_id": "svc-exec",
             "cwd": "/work/acme/app", "grants": ["g-repo"], "host_consent_state": "granted", "session_id": sid}
        o.update(kw)
        return grade(p, {"plan_digest": p["plan_digest"], "complete": True, "items": [o],
                         "source": {"id": "o", "revision": "r", "observed_at": NOW, "scope": SCOPE}})

    def test_known_ids_are_never_new_even_without_rebound_from(self):
        rels = [rel("w1"), rel("w-arch", state="archived", do_not_restore=True), rel("m1", kind="executive_mirror")]
        inv = [{"id": "w1"}, {"id": "w-arch"}, {"id": "m1"}, {"id": "hist", "session_id": "s-hist"}]
        p, pr = self.build(rels, inv, claims=snap([live_claim(tid="other", ident="worker-z")]))
        for sid in ("w1", "w-arch", "m1", "hist", "s-hist", "worker-z"):
            with self.subTest(sid=sid):
                g = self.go(p, pr, sid)
                self.assertEqual(g["results"][0]["status"], "failed")
                self.assertIn("session_id_not_new", g["results"][0]["reasons"])

    def test_genuine_new_id_passes_and_incomplete_guard_is_unverified(self):
        p, pr = self.build([rel("w1")], [{"id": "w1"}])
        self.assertTrue(self.go(p, pr, "s-brand-new")["passed"])
        self.assertIn("w1", p["guard"]["known_session_ids"])
        p2 = plan(task_contracts=snap([task()]), inventory=snap([{"id": "w1"}], complete=False))
        g = self.go(p2, p2["proposals"][0], "s-brand-new") if p2["proposals"] else None
        if g:
            self.assertFalse(g["passed"])

    def test_archived_inventory_overrides_stale_active_relationship(self):
        p = plan(relationships=snap([rel("w1", state="active")]), inventory=snap([{"id": "w1", "state": "archived", "doNotRestore": True, "note": 1}]))
        r = role(p, "acme_exec")
        self.assertEqual((r["assigned_count"], r["state_conflicts"]), (0, ["w1"]))
        self.assertEqual(r["archived"], [{"id": "w1", "do_not_restore": True}])
        self.assertIn("inventory_archived_overrides_relationship_state", gaps_of(p))
        self.assertEqual(p["inventory_archived"][0]["extra"], {"note": 1})
        self.assertEqual(p["proposals"], [])  # nothing restored or rebound


class GrantAuthority(unittest.TestCase):
    def test_revoked_or_unvalidated_grants_hold(self):
        t = task()
        cases = {
            "revoked": grant(t, status="revoked"),
            "no_validation": {"grant_id": "g-repo", "source": "grant-rec", "status": "active"},
            "source_mismatch": grant(t, validation=dict(grant(t)["validation"], source="other")),
            "wrong_task": grant(t, validation=dict(grant(t)["validation"], task_id="t9")),
            "wrong_owner": grant(t, validation=dict(grant(t)["validation"], owner_role="beta_exec")),
            "wrong_root": grant(t, validation=dict(grant(t)["validation"], project_root="/work/other")),
            "wrong_cwd": grant(t, validation=dict(grant(t)["validation"], cwd="/work/acme")),
            "stale": grant(t, validation=dict(grant(t)["validation"], observed_at="2026-11-29T09:00:00Z")),
            "future": grant(t, validation=dict(grant(t)["validation"], observed_at="2026-11-29T13:00:00Z")),
            "not_allowed": grant(t, validation=dict(grant(t)["validation"], allowed=False)),
        }
        for name, g in cases.items():
            with self.subTest(name=name):
                p = plan(task_contracts=snap([task(grants=[g])]))
                self.assertEqual((dec(p)["status"], p["proposals"]), ("hold", []))
                self.assertIn("grant_not_active_or_unverified", dec(p)["reasons"])

    def test_active_validated_grant_retained_and_unrequired_invalid_one_dropped(self):
        t = task()
        bad = grant(t, "g-extra", status="revoked")
        p = plan(task_contracts=snap([task(grants=[grant(t), bad])]))
        pr = p["proposals"][0]
        self.assertEqual([g["grant_id"] for g in pr["grants"]], ["g-repo"])
        self.assertEqual(pr["required_grants"], ["g-repo"])
        self.assertEqual(dec(p)["grants_rejected"][0]["grant_id"], "g-extra")

    def test_readback_must_keep_required_grants_and_no_extras(self):
        p = plan(task_contracts=snap([task()]), relationships=snap([rel("w1")]), inventory=snap([{"id": "w1"}]))
        pr = p["proposals"][0]
        for grants, ok in (([], False), (["g-repo"], True), (["g-repo", "g-extra"], False)):
            o = {"observation_id": "o1", "kind": "session_started", "source": {"source": "host", "record_id": "e"},
                 "proposal_id": pr["proposal_id"], "task_id": "t1", "owner_role": "acme_exec", "service_id": "svc-exec",
                 "cwd": "/work/acme/app", "grants": grants, "host_consent_state": "granted", "session_id": "s-new"}
            g = grade(p, {"plan_digest": p["plan_digest"], "complete": True, "items": [o],
                          "source": {"id": "o", "revision": "r", "observed_at": NOW, "scope": SCOPE}})
            self.assertEqual(g["passed"], ok, grants)

    def test_grant_proof_bounds_plan_validity(self):
        p = plan(task_contracts=snap([task()]))
        self.assertEqual(p["validity"]["not_after"], "2026-11-29T12:14:00Z")


class LiveClaimsAndQA(unittest.TestCase):
    def qa_plan(self, qc, extra=()):
        author = live_claim("c-task", ident="w-author")
        return plan(task_contracts=snap([task(qa={"required_checks": 1, "basis": "risk"})]), claims=snap([author, qc, *extra]))

    def qclaim(self, **kw):
        c = {"claim_id": "q1", "task_id": "t1", "kind": "qa", "check_id": "c1", "state": "accepted", "accepted": True,
             "receipt_id": "rq", "source": {"source": "fleet", "record_id": "rq1"}, "reviewer_identity": "rev-1",
             "qualified": True, "liveness": {"live": True, "observed_at": "2026-11-29T11:59:40Z"},
             "independence": {"source": "i", "independent_of": ["w-author"]}}
        c.update(kw)
        return c

    def test_legitimate_accepted_qa_with_receipt_is_satisfied(self):
        c = dec(self.qa_plan(self.qclaim()))["qa"]["checks"][0]
        self.assertEqual((c["status"], c["gaps"]), ("satisfied_by_existing_claim", []))
        c = dec(self.qa_plan(self.qclaim(expires_at="2026-11-29T13:00:00Z")))["qa"]["checks"][0]
        self.assertEqual(c["status"], "satisfied_by_existing_claim")

    def test_unproven_qa_claims_cannot_staff_a_check(self):
        cases = {"claim_not_accepted": dict(accepted=False), "claim_not_live": dict(state="released"),
                 "claim_receipt_or_source_missing": dict(receipt_id=None),
                 "claim_liveness_unproven": dict(liveness=None),
                 "claim_expired": dict(expires_at="2026-11-29T11:00:00Z"),
                 "claim_expiry_invalid": dict(expires_at="soon")}
        for gap, kw in cases.items():
            with self.subTest(gap=gap):
                c = dec(self.qa_plan(self.qclaim(**kw)))["qa"]["checks"][0]
                self.assertEqual(c["status"], "gap")
                self.assertIn(gap, c["gaps"])
        stale = self.qclaim(liveness={"live": True, "observed_at": "2026-11-29T08:00:00Z"})
        self.assertIn("claim_liveness_unproven", dec(self.qa_plan(stale))["qa"]["checks"][0]["gaps"])

    def test_competing_executing_identities_hold_and_keep_all_claim_ids(self):
        cl = [live_claim("c-a", ident="worker-a", receipt="r-a"), live_claim("c-b", ident="worker-b", receipt="r-b")]
        p = plan(task_contracts=snap([task()]), claims=snap(cl))
        d = dec(p)
        self.assertEqual((d["status"], p["proposals"]), ("hold", []))
        self.assertIn("competing_execution_claims", d["reasons"])
        self.assertEqual(sorted(c["claim_id"] for c in d["existing_claims"]), ["c-a", "c-b"])
        self.assertIn("competing_execution_claims", gaps_of(p))

    def test_same_actor_duplicate_records_dedup_logically_without_erasing(self):
        cl = [live_claim("c-a"), live_claim("c-b", state="accepted")]
        d = dec(plan(task_contracts=snap([task()]), claims=snap(cl)))
        self.assertEqual(d["status"], "preserved_claim")
        self.assertEqual(d["execution_claims"], [{"owner_identity": "worker-a", "receipt_id": "r-1", "claim_ids": ["c-a", "c-b"]}])
        self.assertEqual(len(d["existing_claims"]), 2)

    def test_distinct_tasks_across_surfaces_preserved(self):
        cl = [live_claim("c-1", tid="t1", ident="worker-a", receipt="r1"), live_claim("c-2", tid="t2", ident="worker-b", receipt="r2")]
        p = plan(task_contracts=snap([task("t1"), task("t2")]), claims=snap(cl))
        self.assertEqual([dec(p, t)["status"] for t in ("t1", "t2")], ["preserved_claim"] * 2)


class IdleAndPersistence(unittest.TestCase):
    def test_idle_with_open_work_is_assigned_not_archivable(self):
        rels = [rel("w-open", state="idle"), rel("w-hist", state="idle")]
        cl = [live_claim("c-1", tid="t7", ident="w-open", state="accepted")]
        p = plan(relationships=snap(rels), inventory=snap([ready("w-open"), ready("w-hist")]), claims=snap(cl))
        r = role(p, "acme_exec")
        self.assertEqual((r["assigned_identities"], r["open_work_identities"]), (["w-open"], ["w-open"]))
        self.assertEqual(r["archive_candidates"], ["w-hist"])
        self.assertEqual(r["busy_count"], 0)  # not executing: busy stays distinct from assigned

    def test_unknown_claims_never_become_zero_or_archive_candidate(self):
        p = plan(relationships=snap([rel("w-idle", state="idle")]), inventory=snap([{"id": "w-idle"}]),
                 claims=snap([], complete=False))
        r = role(p, "acme_exec")
        self.assertEqual((r["assigned_count"], r["archive_candidates"], r["archive_unknown"]), (None, [], ["w-idle"]))
        self.assertIsNone(p["staff"]["assigned_help_total"])

    def test_transient_help_visible_but_not_persistent(self):
        rels = [rel("sub-1", kind="on_demand_subagent"),
                rel("tw-1", persistent=False, persistence_source={"source": "roster", "record_id": "x"})]
        p = plan(relationships=snap(rels), inventory=snap([{"id": "sub-1"}, {"id": "tw-1"}]))
        r = role(p, "acme_exec")
        self.assertEqual((r["configured_capacity"], r["assigned_count"], r["on_demand_count"], r["task_worker_count"],
                          r["persistent_count"]), (0, 2, 1, 1, 0))
        self.assertEqual((p["staff"]["persistent_subordinate_workers_assigned"], p["staff"]["on_demand_subagents_assigned"],
                          p["staff"]["assigned_help_total"]), (0, 1, 2))

    def test_task_worker_without_persistence_proof_is_unknown_but_counted_as_help(self):
        p = plan(relationships=snap([rel("w1")]), inventory=snap([{"id": "w1"}]), claims=snap([live_claim(ident="w1")]))
        r = role(p, "acme_exec")
        self.assertEqual((r["assigned_count"], r["task_worker_count"], r["persistent_count"]), (1, 1, None))
        self.assertIsNone(p["staff"]["persistent_subordinate_workers_assigned"])

    def test_explicit_persistent_needs_source_and_subagent_persistent_is_held(self):
        src = {"source": "roster", "record_id": "x"}
        p = plan(relationships=snap([rel("w1", persistent=True, persistence_source=src)]), inventory=snap([{"id": "w1"}]))
        self.assertEqual(role(p, "acme_exec")["persistent_count"], 1)
        p = plan(relationships=snap([rel("w1", persistent=True)]), inventory=snap([{"id": "w1"}]))
        self.assertIsNone(role(p, "acme_exec")["persistent_count"])
        self.assertIn("persistence_unsourced_or_invalid", gaps_of(p))
        p = plan(relationships=snap([rel("s1", kind="on_demand_subagent", persistent=True, persistence_source=src)]),
                 inventory=snap([{"id": "s1"}]))
        r = role(p, "acme_exec")
        self.assertEqual((r["held_identities"], r["assigned_count"], r["persistent_count"]), (["s1"], 0, None))
        self.assertIn("on_demand_subagent_marked_persistent", gaps_of(p))

    def test_explicit_zero_persistent_with_transient_help_and_services(self):
        svcs = [service("svc-queue", users=("acme_exec",), qualified=()), service("svc-drafter", users=("acme_exec",), qualified=())]
        p = plan(executor_services=snap(svcs), relationships=snap([rel("sub-1", kind="on_demand_subagent")]),
                 inventory=snap([{"id": "sub-1"}]))
        self.assertEqual((p["staff"]["persistent_subordinate_workers_assigned"], p["staff"]["on_demand_subagents_assigned"],
                          p["staff"]["executor_services_total"]), (0, 1, 2))
        self.assertFalse(p["staff"]["services_counted_as_staff"])
        self.assertEqual(role(p, "acme_exec")["configured_capacity"], 0)


class PurityAndDependency(unittest.TestCase):
    def test_module_has_no_io_surface(self):
        with open(os.path.join(HERE, "bin", "cos_staffing.py")) as f:
            src = f.read()
        for banned in ("subprocess", "socket", "requests", "urllib", "open(", "time.time", "datetime.now", "utcnow", "os.environ",
                       "threading", "fcntl"):
            self.assertNotIn(banned, src, banned)

    def test_uses_the_actual_classifier_unchanged(self):
        self.assertIs(st.cos_task_policy, tp)
        c = contract("implement")
        self.assertEqual(tp.classify_assignment(c, POLICY)["task_class"], "coding")


if __name__ == "__main__":
    unittest.main()


class ReadyOnlyCleanup(unittest.TestCase):
    def test_protected_missing_or_unknown_metadata_is_retained(self):
        for field in ('pinned', 'substantive', 'ambiguous', 'changed', 'registered_role', 'claim_protected'):
            for value in (True, None):
                p = plan(relationships=snap([rel('keep', state='idle')]), inventory=snap([ready('keep', **{field:value})]))
                r = role(p, 'acme_exec')
                self.assertEqual(r['archive_candidates'], [])
                self.assertEqual(r['archive_unknown'], ['keep'])
                self.assertEqual((r['assigned_count'], r['busy_count']), (0, 0))
                self.assertEqual(r['cleanup_readback'][0]['observations'][0][field], value)
        p = plan(relationships=snap([rel('keep', state='idle')]), inventory=snap([{'id':'keep'}]))
        self.assertEqual(role(p, 'acme_exec')['archive_candidates'], [])

    def test_explicit_ready_only_and_relationship_protection(self):
        for protected in (False, True):
            p = plan(relationships=snap([rel('ready', state='idle', pinned=protected)]), inventory=snap([ready('ready')]))
            self.assertEqual(role(p, 'acme_exec')['archive_candidates'], [] if protected else ['ready'])


class IncumbentCleanupProtection(unittest.TestCase):
    def test_source_backed_persistent_member_is_not_cleanup_candidate(self):
        p = plan(relationships=snap([rel('incumbent', state='idle', persistent=True,
                 persistence_source={'source':'team-charter','record_id':'member-1'})]),
                 inventory=snap([ready('incumbent')]))
        r = role(p, 'acme_exec')
        self.assertEqual(r['archive_candidates'], [])
        self.assertEqual(r['archive_unknown'], ['incumbent'])
        self.assertEqual((r['assigned_count'], r['busy_count']), (0, 0))
