"""One running instance: leases, the holder, and outward actions. Local bare repository, throwaway keys, fake clocks,
no network, nothing is sent. Run: python3 -m unittest discover -s tests"""
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "bin"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import cos_lease as L  # noqa: E402
import cos_orders as O  # noqa: E402
import cos_outbox as B  # noqa: E402
import cos_shared as S  # noqa: E402
import test_shared_orders as base  # noqa: E402  (the module, so its tests are not collected twice)


class Fake(L.Clock):
    def __init__(self, wall=1000000.0, mono=500.0):
        self.w, self.m, self.b = wall, mono, "boot-1"

    def boot(self):
        return self.b

    def mono(self):
        return self.m

    def wall(self):
        return self.w

    def tick(self, seconds):
        self.w += seconds
        self.m += seconds


class SharedLease(unittest.TestCase):
    path = base.SharedOrders.path
    run_git = base.SharedOrders.run_git
    plain_commit = base.SharedOrders.plain_commit
    clone = base.SharedOrders.clone
    keygen = base.SharedOrders.keygen
    pub = base.SharedOrders.pub
    head = base.SharedOrders.head
    entry = base.SharedOrders.entry
    store = base.SharedOrders.store
    tamper = base.SharedOrders.tamper

    def setUp(self):
        base.SharedOrders.setUp(self)
        raw = self.path("with-computers")
        self.run_git(None, "init", "--quiet", "--initial-branch=main", raw)
        files = {"instance.yaml": "name: Acme\n", "principals/ann.yaml": self.entry("ann"),
                 "principals/bob.yaml": self.entry("bob")}
        for name in ("one", "two"):
            self.keys[name] = self.keygen(name)
            files["computers/%s.yaml" % name] = "key: %s\n" % self.pub(name)
        self.pinned = self.plain_commit(raw, files, push=False)
        self.run_git(raw, "push", "--quiet", "--force", self.remote, "main")

    def computer(self, name, clock=None, cache=None):
        s = S.Store(self.path(cache or "pc-" + name), self.remote, self.pinned, key=self.keys[name],
                    signer="computers/%s/key" % name)
        return L.Lease(s, clock=clock or Fake())

    # ---- leases
    def test_one_computer_holds_and_the_other_does_not(self):
        a, b = self.computer("one"), self.computer("two")
        self.assertEqual(a.take(), 1)
        self.assertEqual(b.take(), 0)
        self.assertEqual((a.held(), b.held()), (1, 0))

    def test_two_takes_at_once_have_one_winner(self):
        a, b = self.computer("one"), self.computer("two")
        stale = b.current()
        self.assertEqual(a.take(), 1)
        with self.assertRaises(S.Conflict):
            b.publish(stale, b._next(stale, b.store.signer))
        self.assertEqual(a.current()["holder"], "computers/one/key")

    def test_takeover_needs_its_own_long_watch_whatever_the_clocks_say(self):
        a = self.computer("one", Fake(wall=1000000.0))
        later = Fake(wall=9000000.0)  # hours ahead
        b = self.computer("two", later)
        a.take()
        self.assertEqual(b.take(), 0)
        later.w += 100000  # a wall clock jump alone
        self.assertEqual(b.take(), 0)
        later.tick(L.TAKEOVER - 1)
        self.assertEqual(b.take(), 0)
        later.tick(2)
        self.assertEqual(b.take(), 2)
        self.assertEqual(a.held(), 0)

    def test_a_renewal_restarts_the_watch_and_a_silent_holder_stops_counting_itself(self):
        mine, theirs = Fake(), Fake()
        a, b = self.computer("one", mine), self.computer("two", theirs)
        a.take()
        b.take()
        theirs.tick(L.TAKEOVER - 10)
        mine.tick(L.RENEW + 1)
        self.assertEqual(a.keep(), 1)
        theirs.tick(20)
        self.assertEqual(b.take(), 0)
        mine.tick(L.TTL + 1)
        self.assertEqual(a.held(), 0)
        self.assertEqual(a.keep(), 1, "still the recorded holder: renews and holds again")

    def test_a_replaced_holder_cannot_write_under_the_lease(self):
        a, clock = self.computer("one"), Fake()
        b = self.computer("two", clock)
        a.take()
        old = a.current()
        b.take()
        clock.tick(L.TAKEOVER + 1)
        self.assertEqual(b.take(), 2)
        before = self.head()
        with self.assertRaises(S.Conflict):
            a.publish(old, a._next(old, a.store.signer), {"context/x.md": "late"})
        self.assertEqual(self.head(), before)

    def test_release_lets_another_take_at_once(self):
        a, b = self.computer("one"), self.computer("two")
        a.take()
        self.assertTrue(a.release())
        self.assertEqual(b.take(), 2)

    def test_only_a_listed_computers_own_ordered_change_moves_a_lease(self):
        a, b = self.computer("one"), self.computer("two")
        a.take()
        good = a.current()
        raw = self.clone("vandal2")
        body = json.dumps({"by": "computers/two/key", "holder": "computers/two/key", "number": 9, "renewal": 0})
        self.plain_commit(raw, {"leases/loop.json": body})                      # unsigned
        self.plain_commit(raw, {"leases/loop.json": body + " "}, key="ann")     # not a computer
        self.plain_commit(raw, {"leases/loop.json": body + "  "}, key="two")    # skips numbers
        self.assertEqual(b.current(), good)
        self.assertEqual(a.keep(), 1)
        self.assertEqual(b.take(), 0)

    def test_the_lease_survives_into_another_process_on_the_real_clock(self):
        a = self.computer("one", L.Clock())
        self.assertEqual(a.take(), 1)
        b = self.computer("two", L.Clock())
        self.assertEqual(b.take(), 0)
        code = ("import sys, json; sys.path.insert(0, %r); import cos_shared as S, cos_lease as L; "
                "s = S.Store(sys.argv[1], %r, %r, key=sys.argv[2], signer=sys.argv[3]); x = L.Lease(s); "
                "c = x.current(); print(json.dumps([x.held(), x._watched(c)]))"
                % (os.path.join(ROOT, "bin"), self.remote, self.pinned))

        def ask(lease, key):
            r = subprocess.run([sys.executable, "-c", code, lease.store.cache, self.keys[key], lease.store.signer],
                               capture_output=True, text=True, check=True, timeout=120)
            return json.loads(r.stdout)

        held, _ = ask(a, "one")
        self.assertEqual(held, 1)
        first = ask(b, "two")[1]
        second = ask(b, "two")[1]
        self.assertEqual(ask(b, "two")[0], 0)
        self.assertTrue(0 < first < second < L.TTL, (first, second))

    def test_another_boot_or_a_clock_gone_back_is_never_fresh(self):
        clock = Fake()
        a = self.computer("one", clock)
        a.take()
        clock.b = "boot-2"
        self.assertEqual(a.held(), 0)
        clock.b, clock.w = "boot-1", clock.w - 5
        self.assertEqual(a.held(), 0)

    def test_offline_holds_nothing(self):
        a = self.computer("one")
        a.take()
        a.store.remote = self.path("gone.git")
        self.assertEqual((a.held(), a.keep()), (0, 0))

    def test_a_principal_key_cannot_hold_a_lease(self):
        with self.assertRaises(S.StoreError):
            L.Lease(self.store("ann"))

    # ---- outward actions
    def ready(self):
        lease = self.computer("one")
        lease.take()
        ann = self.store("ann")
        order = O.give(ann, "send the weekly note", "notes")
        return lease, ann, order

    def test_a_step_is_claimed_once_and_only_by_the_holder_with_authority(self):
        lease, ann, order = self.ready()
        other = self.computer("two")
        with self.assertRaisesRegex(S.StoreError, "does not hold"):
            B.claim(other, "ordinary", "send the weekly note", order=order)
        with self.assertRaisesRegex(S.StoreError, "exact scope"):
            B.claim(lease, "ordinary", "send something else", order=order)
        with self.assertRaisesRegex(S.StoreError, "no order"):
            B.claim(lease, "ordinary", "send the weekly note")
        path = B.claim(lease, "ordinary", "send the weekly note", order=order)
        with self.assertRaisesRegex(S.Conflict, "already claimed"):
            B.claim(lease, "ordinary", "send the weekly note", order=order)
        B.result(lease.store, path, "sent")
        self.assertEqual(B.claims(ann)[path]["state"], "sent")
        with self.assertRaises(S.Conflict):
            B.claim(lease, "ordinary", "send the weekly note", order=order)

    def test_an_unknown_action_is_never_repeated_until_a_principal_says(self):
        lease, ann, order = self.ready()
        path = B.claim(lease, "ordinary", "send the weekly note", order=order)
        c = B.claims(ann, now=B.claims(ann)[path]["data"]["claimed"] + B.UNKNOWN_AFTER + 1)[path]
        self.assertEqual(c["state"], "unknown")
        lease.store.add_record("outbox/resolutions", {"claim": path, "outcome": "again"})  # a computer cannot say
        with self.assertRaises(S.Conflict):
            B.claim(lease, "ordinary", "send the weekly note", order=order)
        B.resolve(self.store("bob"), path, "again")
        self.assertNotEqual(B.claim(lease, "ordinary", "send the weekly note", order=order), path)

    def test_deleting_a_claim_or_faking_a_result_never_frees_the_step(self):
        lease, ann, order = self.ready()
        path = B.claim(lease, "ordinary", "send the weekly note", order=order)
        B.result(self.computer("two").store, path, "failed")  # not the claiming computer
        with self.assertRaises(S.Conflict):
            B.claim(lease, "ordinary", "send the weekly note", order=order)
        self.tamper(path, "delete")
        with self.assertRaises(S.Conflict):
            B.claim(lease, "ordinary", "send the weekly note", order=order)

    def test_a_stop_that_lands_just_before_the_claim_wins(self):
        lease, ann, order = self.ready()
        real = lease.publish

        def publish(*args, **kw):
            lease.publish = real
            O.stop(self.store("bob"), "notes")
            return real(*args, **kw)

        lease.publish = publish
        with self.assertRaisesRegex(S.StoreError, "stopped"):
            B.claim(lease, "ordinary", "send the weekly note", order=order)
        self.assertEqual(B.claims(ann), {})

    def test_money_needs_an_approved_item_and_a_presence_resolution(self):
        lease, ann, _ = self.ready()
        item = O.item(ann, "money", "pay invoice 7")
        with self.assertRaisesRegex(S.StoreError, "approved item"):
            B.claim(lease, "money", "pay invoice 7", item=item)
        O.approve(self.store("bob"), item)
        with self.assertRaisesRegex(S.StoreError, "exactly this packet"):
            B.claim(lease, "money", "pay invoice 8", item=item)
        path = B.claim(lease, "money", "pay invoice 7", item=item)
        ann.add_record("outbox/resolutions", {"claim": path, "outcome": "again"})  # ordinary key
        self.assertEqual(B.claims(ann)[path]["state"], "running")
        B.resolve(ann, path, "sent")
        self.assertEqual(B.claims(ann)[path]["state"], "sent")

    # ---- the loop and the job runner ask the lease
    def cos(self, computer, *args):
        home = self.path("home-" + computer)
        state = os.path.join(home, "acme", "needs-input")
        config = os.path.join(home, "acme", "cos-config.yaml")
        os.makedirs(state, exist_ok=True)
        with open(config, "w") as f:
            f.write("data_root: %s\nstate_dir: %s\nstore_remote: %s\nstore_pinned: %s\ncomputer: %s\n"
                    "computer_key: %s\n" % (os.path.join(home, "acme", "data"), state, self.remote, self.pinned,
                                           computer, self.keys[computer]))
        env = dict(os.environ, HOME=home, COS_CONFIG=config, COS_NO_OPEN="1")
        env.pop("COS_STATE_DIR", None)
        return subprocess.run([sys.executable, os.path.join(ROOT, "bin", "cos.py")] + list(args), env=env,
                              capture_output=True, text=True, timeout=120).stdout

    def test_only_the_holder_runs_the_loop_and_jobs(self):
        self.assertIn("RUN:", self.cos("one", "tick-check"))
        self.assertIn("another computer holds", self.cos("two", "tick-check"))
        self.assertIn("another computer holds", self.cos("two", "run-jobs"))
        self.assertIn("nothing queued", self.cos("one", "run-jobs"))
        os.rename(self.remote, self.remote + ".away")
        for command in ("run-jobs", "tick-check"):
            out = self.cos("one", command)
            self.assertTrue("another computer holds" in out or "cannot be used" in out, out)


if __name__ == "__main__":
    unittest.main()
