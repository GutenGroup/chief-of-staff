"""Tests for bin/cos_coordination.py. Run: python3 -m unittest discover -s tests"""
import json
import multiprocessing
import os
import stat
import sys
import tempfile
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
            " 'fencing_token': 7, 'expires_at': 99, 'status': 'acquired'}))")

    def test_good_driver(self):
        c = self.cmd(self.GOOD)
        self.assertTrue(c.status()["cross_host"])
        r = c.acquire("t", "codex", "o1")
        self.assertTrue(r["accepted"] and r["execute"])
        self.assertEqual((r["receipt_id"], r["fencing_token"]), ("r1", 7))
        self.assertTrue(c.renew("t", "codex", "o1", "r1")["accepted"])
        self.assertFalse(c.renew("t", "codex", "o1", "r1")["execute"])

    def test_request_shape(self):
        body = ("open(%r, 'w').write(json.dumps(req))\n" % os.path.join(self.tmp, "req.json")) + self.GOOD
        self.cmd(body).release("t", "claude", "o1", "r9", outcome="complete")
        req = json.load(open(os.path.join(self.tmp, "req.json")))
        self.assertEqual({k: req[k] for k in ("op", "task_id", "surface", "owner_id", "receipt_id", "outcome")},
                         {"op": "release", "task_id": "t", "surface": "claude", "owner_id": "o1",
                          "receipt_id": "r9", "outcome": "complete"})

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


if __name__ == "__main__":
    unittest.main()
