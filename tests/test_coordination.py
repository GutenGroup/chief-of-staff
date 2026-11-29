"""Tests for bin/cos_coordination.py. Run: python3 -m unittest discover -s tests"""
import json
import multiprocessing
import os
import stat
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "bin"))
import cos_coordination as cc  # noqa: E402


def cfg(d, **kw):
    c = {"primary_surface": "claude", "enabled_surfaces": ["claude", "codex"], "coordination_dir": d}
    c.update(kw)
    return c


def _worker(args):
    d, surface, owner, q = args
    q.put(cc.Coordinator(cfg(d)).acquire("job-1", surface, owner)["execute"])


def driver(tmp, body):
    """A command driver script: body is Python source run with `req` (parsed stdin) in scope."""
    p = os.path.join(tmp, "driver.py")
    with open(p, "w") as f:
        f.write("import json, sys, time\nreq = json.load(sys.stdin)\n" + body)
    return [sys.executable, p]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class LocalTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.d = os.path.join(self._t.name, "coord")
        self.clock = Clock()
        self.c = cc.Coordinator(cfg(self.d), clock=self.clock)

    def tearDown(self):
        self._t.cleanup()

    def test_simultaneous_acquire_one_winner(self):
        q = multiprocessing.Queue()
        jobs = [(self.d, s, "o%d" % i, q) for i, s in enumerate(["claude", "codex"] * 4)]
        procs = [multiprocessing.Process(target=_worker, args=(j,)) for j in jobs]
        [p.start() for p in procs]
        [p.join(30) for p in procs]
        results = [q.get(timeout=5) for _ in jobs]
        self.assertEqual(results.count(True), 1)

    def test_idempotent_same_owner_other_owner_denied(self):
        a = self.c.acquire("t", "claude", "o1")
        self.assertTrue(a["execute"] and a["accepted"])
        b = self.c.acquire("t", "claude", "o1")
        self.assertTrue(b["accepted"])
        self.assertFalse(b["execute"])
        self.assertEqual(b["receipt_id"], a["receipt_id"])
        self.assertEqual(b["fencing_token"], a["fencing_token"])
        for s, o in (("claude", "o2"), ("codex", "o1")):
            r = self.c.acquire("t", s, o)
            self.assertFalse(r["accepted"] or r["execute"])
            self.assertEqual(r["owner"], "o1")

    def test_exact_identity_renew_release(self):
        a = self.c.acquire("t", "claude", "o1", lease_seconds=10)
        for args in (("t", "codex", "o1", a["receipt_id"]), ("t", "claude", "o2", a["receipt_id"]),
                     ("t", "claude", "o1", "bogus")):
            self.assertFalse(self.c.renew(*args)["accepted"])
            self.assertFalse(self.c.release(*args)["accepted"])
        self.clock.t += 5
        r = self.c.renew("t", "claude", "o1", a["receipt_id"], lease_seconds=100)
        self.assertTrue(r["accepted"])
        self.assertEqual(r["expires_at"], 1105.0)
        self.assertTrue(self.c.release("t", "claude", "o1", a["receipt_id"])["accepted"])

    def test_any_enabled_surface_claims_unassigned_regardless_of_primary(self):
        self.assertTrue(self.c.acquire("a", "codex", "o1")["execute"])  # primary is claude
        cx = cc.Coordinator(cfg(self.d, primary_surface="codex"))
        self.assertTrue(cx.acquire("b", "claude", "o1")["execute"])

    def test_explicit_assignment_respected(self):
        r = self.c.assign("t", "claude", "codex", "o9", "codex owns it")
        self.assertTrue(r["accepted"])
        self.assertFalse(self.c.acquire("t", "claude", "o9")["accepted"])
        self.assertFalse(self.c.acquire("t", "codex", "other")["accepted"])
        self.assertTrue(self.c.acquire("t", "codex", "o9")["execute"])

    def test_assign_cannot_steal_active_claim(self):
        self.c.acquire("t", "claude", "o1")
        self.assertFalse(self.c.assign("t", "claude", "codex", "o2", "x")["accepted"])

    def test_recurring_next_due_suppresses_sequential_ticks(self):
        a = self.c.acquire("job", "claude", "o1", recurring_seconds=60)
        self.assertTrue(self.c.release("job", "claude", "o1", a["receipt_id"])["accepted"])
        for s, o in (("claude", "o1"), ("codex", "o2"), ("claude", "o3")):
            r = self.c.acquire("job", s, o, recurring_seconds=60)
            self.assertFalse(r["execute"] or r["accepted"])
            self.assertEqual(r["status"], "not_due")
        self.clock.t += 61
        b = self.c.acquire("job", "codex", "o2", recurring_seconds=60)
        self.assertTrue(b["execute"])
        self.assertGreater(b["fencing_token"], a["fencing_token"])
        self.assertFalse(self.c.acquire("job", "claude", "o1")["execute"])

    def test_completed_one_shot_no_replay(self):
        a = self.c.acquire("t", "claude", "o1")
        self.c.release("t", "claude", "o1", a["receipt_id"])
        for s in ("claude", "codex"):
            r = self.c.acquire("t", s, "o1")
            self.assertFalse(r["execute"] or r["accepted"])
            self.assertEqual(r["status"], "completed")

    def test_failed_release_allows_retry(self):
        a = self.c.acquire("t", "claude", "o1")
        self.c.release("t", "claude", "o1", a["receipt_id"], outcome="failed")
        self.assertTrue(self.c.acquire("t", "codex", "o2")["execute"])

    def test_expiry_does_not_steal(self):
        a = self.c.acquire("t", "claude", "o1", lease_seconds=10)
        self.clock.t += 100
        r = self.c.acquire("t", "codex", "o2")
        self.assertFalse(r["execute"] or r["accepted"])
        self.assertEqual(r["status"], "expired_unreconciled")
        same = self.c.acquire("t", "claude", "o1")
        self.assertFalse(same["execute"])
        self.assertEqual(same["status"], "expired_unreconciled")
        self.assertFalse(self.c.renew("t", "claude", "o1", a["receipt_id"])["accepted"])
        self.assertTrue(self.c.release("t", "claude", "o1", a["receipt_id"], outcome="abandoned")["accepted"])

    def test_claim_survives_primary_change(self):
        a = self.c.acquire("t", "claude", "o1")
        c2 = cc.Coordinator(cfg(self.d, primary_surface="codex"), clock=self.clock)
        self.assertFalse(c2.acquire("t", "codex", "o2")["execute"])
        self.assertTrue(c2.release("t", "claude", "o1", a["receipt_id"])["accepted"])

    def test_hostile_task_id_is_hash_keyed(self):
        r = self.c.acquire("../../etc/x\n", "claude", "o1")
        self.assertTrue(r["execute"])
        names = os.listdir(os.path.join(self.d, "tasks"))
        self.assertTrue(all(n.split(".")[0].isalnum() for n in names))
        self.assertFalse(self.c.acquire("", "claude", "o1")["accepted"])

    def test_corrupt_state_fails_closed(self):
        self.c.acquire("t", "claude", "o1")
        tdir = os.path.join(self.d, "tasks")
        for n in os.listdir(tdir):
            if n.endswith(".json"):
                open(os.path.join(tdir, n), "w").write("{nope")
        r = self.c.acquire("t", "codex", "o2")
        self.assertFalse(r["execute"] or r["accepted"])
        self.assertEqual(r["status"], "state_error")

    def test_nonfinite_or_invalid_lease_and_recurring_denied(self):
        for bad in (float("nan"), float("inf"), -1, 0, True, "5", None):
            r = self.c.acquire("t", "claude", "o1", lease_seconds=bad)
            self.assertFalse(r["accepted"] or r["execute"], bad)
            self.assertEqual(r["status"], "invalid_argument")
        for bad in (float("nan"), float("inf"), -1, 0, False):
            r = self.c.acquire("t", "claude", "o1", recurring_seconds=bad)
            self.assertEqual(r["status"], "invalid_argument", bad)
        a = self.c.acquire("t", "claude", "o1", lease_seconds=10)
        for bad in (float("nan"), float("inf"), 0):
            self.assertEqual(self.c.renew("t", "claude", "o1", a["receipt_id"], lease_seconds=bad)["status"], "invalid_argument")
        self.assertEqual(self.c.acquire("t", "claude", "o1")["status"], "idempotent")  # claim untouched

    def test_timeout_must_be_finite_positive_bounded(self):
        for bad in (0, -1, float("nan"), float("inf"), True, "30", 10 ** 6):
            c = cc.Coordinator(cfg(self.d, coordination_backend="command", coordination_scope="cross-host",
                                   coordination_command=[sys.executable], coordination_timeout_seconds=bad))
            self.assertFalse(c.status()["ok"], bad)
            self.assertFalse(c.acquire("t", "claude", "o1")["accepted"])
        ok = cc.Coordinator(cfg(self.d, coordination_backend="command", coordination_scope="cross-host",
                                coordination_command=[sys.executable], coordination_timeout_seconds=2.5))
        self.assertTrue(ok.status()["ok"])

    def _state_path(self, task_id="t"):
        return os.path.join(self.d, "tasks", cc._task_key(task_id) + ".json")

    def test_malformed_or_foreign_state_is_state_error_and_untouched(self):
        a = self.c.acquire("t", "claude", "o1")
        path = self._state_path()
        good = json.load(open(path))
        cases = {
            "other-task": dict(good, task_id="other"), "no-task-id": {k: v for k, v in good.items() if k != "task_id"},
            "list": [1], "counter-str": dict(good, counter="1"), "counter-neg": dict(good, counter=-1),
            "counter-bool": dict(good, counter=True), "claim-list": dict(good, claim=[1]),
            "claim-no-expiry": dict(good, claim={k: v for k, v in good["claim"].items() if k != "expires_at"}),
            "claim-expiry-str": dict(good, claim=dict(good["claim"], expires_at="9")),
            "claim-fence-zero": dict(good, claim=dict(good["claim"], fencing_token=0)),
            "claim-fence-above-counter": dict(good, claim=dict(good["claim"], fencing_token=99)),
            "claim-fence-float": dict(good, claim=dict(good["claim"], fencing_token=1.5)),
            "claim-owner-int": dict(good, claim=dict(good["claim"], owner_id=5)),
            "assignment-list": dict(good, assignment=[1]), "due-str": dict(good, next_due_at="x"),
            "completed-str": dict(good, completed="no"),
        }
        for name, st in cases.items():
            with open(path, "w") as f:
                json.dump(st, f)
            before = open(path).read()
            for fn in (lambda: self.c.acquire("t", "codex", "o2"), lambda: self.c.acquire("t", "claude", "o1"),
                       lambda: self.c.renew("t", "claude", "o1", a["receipt_id"]),
                       lambda: self.c.release("t", "claude", "o1", a["receipt_id"]),
                       lambda: self.c.assign("t", "claude", "codex", "o2", "x")):
                r = fn()
                self.assertFalse(r["accepted"] or r["execute"], name)
                self.assertEqual(r["status"], "state_error", name)
            self.assertEqual(open(path).read(), before, name)  # never cleared or rewritten

    def test_nonfinite_json_numbers_in_state_rejected(self):
        self.c.acquire("t", "claude", "o1")
        path = self._state_path()
        st = json.load(open(path))
        st["claim"]["expires_at"] = float("nan")
        json.dump(st, open(path, "w"))  # writes NaN literal
        self.assertEqual(self.c.acquire("t", "codex", "o2")["status"], "state_error")

    def test_cross_host_scope_without_driver_rejected(self):
        c = cc.Coordinator(cfg(self.d, coordination_scope="cross-host"))
        self.assertFalse(c.status()["ok"])
        r = c.acquire("t", "claude", "o1")
        self.assertFalse(r["execute"] or r["accepted"])
        self.assertFalse(os.path.exists(self.d))  # no local fallback
        self.assertFalse(cc.Coordinator(cfg(self.d, coordination_backend="command")).acquire("t", "claude", "o")["accepted"])

    def test_synced_dir_rejected(self):
        c = cc.Coordinator(cfg("/Users/x/Library/CloudStorage/Dropbox-A/coord"))
        self.assertFalse(c.acquire("t", "claude", "o1")["accepted"])


class ProviderModeTests(unittest.TestCase):
    def run_mode(self, primary, enabled):
        with tempfile.TemporaryDirectory() as d:
            c = cc.Coordinator(cfg(d, primary_surface=primary, enabled_surfaces=enabled))
            self.assertTrue(c.status()["ok"], c.status())
            ok = {s: c.acquire("t-" + s, s, "o")["execute"] for s in enabled}
            self.assertTrue(all(ok.values()))
            for s in {"claude", "codex"} - set(enabled):
                self.assertFalse(c.acquire("x", s, "o")["accepted"])
            return c

    def test_claude_only(self):
        self.run_mode("claude", ["claude"])

    def test_codex_only(self):
        self.run_mode("codex", ["codex"])

    def test_claude_primary_codex_secondary(self):
        self.run_mode("claude", ["claude", "codex"])

    def test_codex_primary_claude_secondary(self):
        self.run_mode("codex", ["codex", "claude"])

    def test_unknown_inactive_or_missing_primary_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            for primary, enabled in (("botreeve", ["botreeve"]), ("claude", ["claude", "gemini"]),
                                     ("codex", ["claude"]), (None, [])):
                c = cc.Coordinator(cfg(d, primary_surface=primary, enabled_surfaces=enabled))
                self.assertFalse(c.status()["ok"])
                self.assertFalse(c.acquire("t", "claude", "o")["accepted"])


class CommandTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = self._t.name

    def tearDown(self):
        self._t.cleanup()

    def cmd(self, body, **kw):
        return cc.Coordinator(cfg(self.tmp, coordination_backend="command", coordination_scope="cross-host",
                                  coordination_command=driver(self.tmp, body), **kw))

    GOOD = ("print(json.dumps({'atomic': True, 'accepted': True, 'execute': True, 'task_id': req['task_id'],"
            " 'surface': req['surface'], 'owner_id': req['owner_id'], 'receipt_id': req.get('receipt_id') or 'r1',"
            " 'fencing_token': 7, 'expires_at': time.time() + 3600, 'status': 'acquired'}))")

    def test_good_driver(self):
        c = self.cmd(self.GOOD)
        self.assertTrue(c.status()["cross_host"])
        r = c.acquire("t", "codex", "o1")
        self.assertTrue(r["accepted"] and r["execute"])
        self.assertEqual((r["receipt_id"], r["fencing_token"]), ("r1", 7))
        self.assertTrue(c.renew("t", "codex", "o1", "r1")["accepted"])
        self.assertFalse(c.renew("t", "codex", "o1", "r1")["execute"])

    def test_command_expiry_must_be_finite_and_future(self):
        t0 = "'expires_at': time.time() + 3600"
        for repl in ("'expires_at': 99", "'expires_at': time.time() - 1", "'expires_at': float('nan')",
                     "'expires_at': float('inf')", "'expires_at': '9999999999'", "'expires_at': True",
                     "'expires_at': None", "'expires_at': [1]"):
            r = self.assert_denied(self.GOOD.replace(t0, repl))
            self.assertEqual(r["status"], "backend_invalid", repl)
        self.assert_denied(self.GOOD.replace(t0 + ",", ""))
        c = self.cmd(self.GOOD.replace(t0, "'expires_at': time.time() - 1"))
        self.assertFalse(c.renew("t", "codex", "o1", "r1")["accepted"])

    def test_command_expiry_uses_injected_clock(self):
        body = self.GOOD.replace("time.time() + 3600", "5000.0")
        base = dict(coordination_backend="command", coordination_scope="cross-host",
                    coordination_command=driver(self.tmp, body))
        self.assertTrue(cc.Coordinator(cfg(self.tmp, **base), clock=lambda: 4999.0).acquire("t", "codex", "o1")["execute"])
        r = cc.Coordinator(cfg(self.tmp, **base), clock=lambda: 5000.0).acquire("t", "codex", "o1")
        self.assertFalse(r["execute"] or r["accepted"])

    def test_release_allows_past_expiry_but_not_malformed(self):
        past = self.GOOD.replace("time.time() + 3600", "1.0")
        self.assertTrue(self.cmd(past).release("t", "codex", "o1", "r1")["accepted"])
        bad = self.GOOD.replace("time.time() + 3600", "float('nan')")
        self.assertFalse(self.cmd(bad).release("t", "codex", "o1", "r1")["accepted"])

    def test_command_fencing_token_validated(self):
        for tok in ("0", "-3", "1.5", "True", "None", "''", "'  '", "[7]", "{}", "float('nan')", "'a' * 300", "'x\\ny'"):
            self.assert_denied(self.GOOD.replace("'fencing_token': 7", "'fencing_token': %s" % tok))
        r = self.cmd(self.GOOD.replace("'fencing_token': 7", "'fencing_token': 'opaque-9'")).acquire("t", "codex", "o1")
        self.assertEqual(r["fencing_token"], "opaque-9")

    def test_denial_does_not_leak_receipt_fields(self):
        body = ("print(json.dumps({'atomic': True, 'accepted': False, 'task_id': req['task_id'],"
                " 'surface': req['surface'], 'owner_id': req['owner_id'], 'expires_at': 5, 'fencing_token': 3}))")
        r = self.cmd(body).acquire("t", "claude", "o1")
        self.assertEqual((r["expires_at"], r["fencing_token"]), (None, None))

    def test_request_shape(self):
        body = ("open(%r, 'w').write(json.dumps(req))\n" % os.path.join(self.tmp, "req.json")) + self.GOOD
        self.cmd(body).release("t", "claude", "o1", "r9", outcome="complete")
        req = json.load(open(os.path.join(self.tmp, "req.json")))
        self.assertEqual({k: req[k] for k in ("op", "task_id", "surface", "owner_id", "receipt_id", "outcome")},
                         {"op": "release", "task_id": "t", "surface": "claude", "owner_id": "o1",
                          "receipt_id": "r9", "outcome": "complete"})

    def test_command_release_preserves_backend_outcome_evidence(self):
        body=self.GOOD.replace("'atomic': True,", "'atomic': True, 'outcome': 'complete',")
        result=self.cmd(body).release("t","claude","o1","r1",outcome="complete")
        self.assertEqual(result["outcome"],"complete")

    def assert_denied(self, body):
        r = self.cmd(body).acquire("t", "claude", "o1")
        self.assertFalse(r["execute"] or r["accepted"], r)
        return r

    def test_failures_fail_closed(self):
        self.assert_denied("print('not json')")
        self.assert_denied("sys.exit(3)")
        self.assert_denied("print('[1]')")
        self.assert_denied(self.GOOD.replace("'atomic': True", "'atomic': False"))
        self.assert_denied(self.GOOD.replace("'atomic': True,", ""))
        self.assert_denied(self.GOOD.replace("req['owner_id']", "'someone-else'"))
        self.assert_denied(self.GOOD.replace("req['task_id']", "'other-task'"))
        self.assert_denied(self.GOOD.replace("req['surface']", "'codex'"))
        self.assert_denied(self.GOOD.replace("'r1'", "''"))
        self.assert_denied(self.GOOD.replace("'fencing_token': 7,", ""))

    def test_timeout_fails_closed(self):
        c = self.cmd("time.sleep(10)", coordination_timeout_seconds=0.5)
        r = c.acquire("t", "claude", "o1")
        self.assertEqual(r["status"], "backend_timeout")
        self.assertFalse(r["execute"] or r["accepted"])

    def test_missing_binary_fails_closed(self):
        c = cc.Coordinator(cfg(self.tmp, coordination_backend="command", coordination_command=["/no/such/bin"]))
        self.assertFalse(c.acquire("t", "claude", "o1")["accepted"])

    def test_backend_denial_passes_through(self):
        body = ("print(json.dumps({'atomic': True, 'accepted': False, 'task_id': req['task_id'],"
                " 'surface': req['surface'], 'owner_id': req['owner_id'], 'owner': 'other', 'status': 'claimed'}))")
        r = self.cmd(body).acquire("t", "claude", "o1")
        self.assertFalse(r["accepted"] or r["execute"])
        self.assertEqual((r["owner"], r["status"]), ("other", "claimed"))

    def test_command_scope_local_mismatch_local_backend(self):
        c = cc.Coordinator(cfg(self.tmp, coordination_backend="local", coordination_scope="cross-host"))
        self.assertFalse(c.acquire("t", "claude", "o")["accepted"])


class FixedScheduleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = Clock()
        self.c = cc.Coordinator(cfg(self.tmp.name), clock=self.clock)
    def take(self, due=1000.0, owner='one', **kw):
        values = dict(recurring_seconds=1800, scheduled_for=due)
        values.update(kw)
        return self.c.acquire('fixed', 'codex', owner, **values)
    def test_sixty_second_completion_does_not_skip_next_fixed_tick(self):
        first=self.take(); self.assertTrue(first['execute'])
        self.clock.t+=60
        done=self.c.release('fixed','codex','one',first['receipt_id'])
        self.assertEqual(done['next_due_at'],2800)
        self.clock.t=2800
        second=self.take(2800,owner='two')
        self.assertTrue(second['execute']); self.assertEqual(second['scheduled_for'],2800)
        self.assertEqual(second['fencing_token'],2)
    def test_duplicate_and_out_of_order_slots_denied_after_any_outcome(self):
        for outcome in ('complete','failed','unknown'):
            with self.subTest(outcome=outcome):
                state={}
                req=dict(op='acquire',task_id='slot-'+outcome,surface='codex',owner_id='one',recurring_seconds=1800,scheduled_for=1000)
                first,changed=self.c.transition('acquire',state,req)
                release=dict(req,op='release',receipt_id=first['receipt_id'],outcome=outcome)
                self.c.transition('release',state,release)
                repeat,changed=self.c.transition('acquire',state,dict(req,owner_id='two'))
                self.assertFalse(repeat['execute'] or changed)
                self.clock.t=4600
                newer,changed=self.c.transition('acquire',state,dict(req,owner_id='two',scheduled_for=4600))
                self.assertTrue(newer['execute'] and changed)
                self.c.transition('release',state,dict(release,owner_id='two',receipt_id=newer['receipt_id']))
                older,changed=self.c.transition('acquire',state,dict(req,scheduled_for=2800))
                self.assertFalse(older['execute'] or changed)
    def test_fixed_task_rejects_legacy_or_changed_mode_and_period(self):
        first=self.take();self.c.release('fixed','codex','one',first['receipt_id'])
        self.clock.t=2800
        self.assertEqual(self.c.acquire('fixed','claude','legacy',recurring_seconds=1800)['status'],'schedule_mode_required')
        self.assertEqual(self.take(2800,recurring_seconds=900)['status'],'schedule_mismatch')
        self.assertEqual(self.take(2799)['status'],'schedule_mismatch')
    def test_invalid_future_nonfinite_and_unrepresentable_occurrences(self):
        for due in (True,float('nan'),float('inf'),1001,0,-1):
            self.assertFalse(self.take(due)['accepted'])
        self.assertFalse(self.take(recurring_seconds=None)['accepted'])
        self.assertFalse(self.take(recurring_seconds=1e-300)['accepted'])
    def test_next_occurrence_never_steals_live_or_expired_unreconciled_lease(self):
        first=self.take(lease_seconds=3600)
        self.clock.t=2800
        self.assertFalse(self.take(2800,owner='two')['accepted'])
        self.assertFalse(self.take(2800,owner='one')['accepted'])
        self.clock.t=5000
        self.assertFalse(self.take(4600,owner='two')['accepted'])
        self.assertTrue(self.c.release('fixed','codex','one',first['receipt_id'],outcome='unknown')['accepted'])
        self.assertTrue(self.take(4600,owner='two')['execute'])
    def test_default_interval_still_starts_from_completion(self):
        first=self.c.acquire('relative','codex','one',recurring_seconds=1800)
        self.clock.t+=60
        self.assertEqual(self.c.release('relative','codex','one',first['receipt_id'])['next_due_at'],2860)
    def test_transition_rejects_corrupt_fixed_state_without_mutation(self):
        state={};req=dict(op='acquire',task_id='t',surface='codex',owner_id='one',recurring_seconds=1800,scheduled_for=1000)
        self.c.transition('acquire',state,req)
        import copy
        for broken in ({'mode':'wrong'},{'last_started_slot':True},{'last_completed_slot':99},{'anchor':float('inf')}):
            bad=copy.deepcopy(state);bad['schedule'].update(broken);before=copy.deepcopy(bad)
            result,changed=self.c.transition('acquire',bad,req)
            self.assertFalse(result['accepted'] or changed);self.assertEqual(bad,before)
    def test_migration_does_not_bypass_existing_completion_relative_due(self):
        first=self.c.acquire('fixed','codex','one',recurring_seconds=1800)
        self.clock.t+=60
        self.c.release('fixed','codex','one',first['receipt_id'])
        self.clock.t=2800
        self.assertEqual(self.take(2800)['status'],'not_due')
        self.clock.t=4600
        self.assertTrue(self.take(4600)['execute'])

    def test_command_protocol_requires_backend_to_honor_exact_occurrence(self):
        body = """json.dump(dict(atomic=True,task_id=req['task_id'],surface=req['surface'],owner_id=req['owner_id'],accepted=True,execute=True,receipt_id='r',fencing_token=1,expires_at=time.time()+900,scheduled_for=req['scheduled_for'],recurring_mode='fixed'),sys.stdout)"""
        command=driver(self.tmp.name,body)
        c=cc.Coordinator(cfg(self.tmp.name,coordination_backend='command',coordination_command=command),clock=self.clock)
        self.assertTrue(c.acquire('t','codex','one',recurring_seconds=1800,scheduled_for=1000)['execute'])
        command=driver(self.tmp.name,body.replace("recurring_mode='fixed'","recurring_mode='relative'"))
        self.assertEqual(c.acquire('t','codex','one',recurring_seconds=1800,scheduled_for=1000)['status'],'backend_invalid')


if __name__ == "__main__":
    unittest.main()
