"""Tests for `cos.py lease`. Scratch HOME per test; two devices = two config files over one shared fleet folder.
Run: python3 -m unittest discover -s tests"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COS = os.path.join(HERE, "bin", "cos.py")
JOB = "coo-acme"


class LeaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.fleet = os.path.join(self.home, "shared")
        os.makedirs(os.path.join(self.home, ".claude", "needs-input"))
        self.cfgs = {}
        for dev, mode in (("alpha", "lead"), ("beta", "member"), ("gamma", "member")):
            self.cfgs[dev] = self.cfg(dev, mode)
        self.cfgs["solo"] = self.cfg("solo", "single")

    def tearDown(self):
        self.tmp.cleanup()

    def cfg(self, dev, mode):
        path = os.path.join(self.home, dev + ".yaml")
        with open(path, "w") as f:
            f.write('data_root: %s/data-%s\nfleet_mode: %s\nfleet_dir: %s\nmachine_id: %s\nlead_machine: alpha\n'
                    % (self.home, dev, mode, self.fleet, dev))
        return path

    def env(self, dev):
        env = dict(os.environ, HOME=self.home, COS_NO_OPEN="1", COS_CONFIG=self.cfgs[dev], COS_LEASE_SETTLE="0")
        for k in list(env):
            if k.startswith(("CLAUDE_", "CODEX_")):
                del env[k]
        return env

    def run_lease(self, dev, *args):
        return subprocess.run([sys.executable, COS, "lease"] + list(args), capture_output=True, text=True,
                              env=self.env(dev))

    def popen(self, dev, *args):
        return subprocess.Popen([sys.executable, COS, "lease"] + list(args), stdout=subprocess.PIPE, text=True,
                                env=self.env(dev))

    def folder(self):
        return os.path.join(self.fleet, "state", "leases", JOB)

    def claim_file(self, dev):
        return os.path.join(self.folder(), dev + ".json")

    def age(self, dev, minutes):
        d = json.load(open(self.claim_file(dev)))
        d["heartbeat"] = time.time() - minutes * 60
        json.dump(d, open(self.claim_file(dev), "w"))
        self.watched(dev, minutes)

    def watched(self, dev, minutes):
        """As if every other device had itself watched dev's claim unchanged for this long (its own clock)."""
        sys.path.insert(0, os.path.join(HERE, "bin"))
        import cos_lease
        clock = cos_lease.Clock()
        d = json.load(open(self.claim_file(dev)))
        state = os.path.join(self.home, ".claude", "needs-input")
        for other in ("alpha", "beta", "gamma"):
            if other == dev:
                continue
            path = os.path.join(state, "lease-watch-%s.json" % other)
            try:
                notes = json.load(open(path))
            except OSError:
                notes = {}
            notes["%s/%s" % (JOB, dev)] = {"mark": [float(d["claimed"]), float(d["heartbeat"])], "boot": clock.boot(),
                                           "mono": clock.mono() - minutes * 60, "wall": clock.wall() - minutes * 60}
            json.dump(notes, open(path, "w"))

    def test_take_then_renew(self):
        r = self.run_lease("alpha", "take", JOB)
        self.assertEqual(r.returncode, 0, r.stdout)
        d = json.load(open(self.claim_file("alpha")))
        self.assertEqual(d["device"], "alpha")
        self.age("alpha", 10)
        old = json.load(open(self.claim_file("alpha")))["heartbeat"]
        r = self.run_lease("alpha", "take", JOB)
        self.assertEqual(r.returncode, 0)
        self.assertIn("renewed", r.stdout)
        new = json.load(open(self.claim_file("alpha")))
        self.assertGreater(new["heartbeat"], old + 500)
        self.assertEqual(new["claimed"], d["claimed"])

    def test_skip_on_live_holder_and_no_write(self):
        self.run_lease("alpha", "take", JOB)
        r = self.run_lease("beta", "take", JOB)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertFalse(os.path.exists(self.claim_file("beta")))

    def test_failover_after_stale_heartbeat_in_one_tick_and_logged(self):
        self.run_lease("alpha", "take", JOB)
        self.age("alpha", 61)
        r = self.run_lease("beta", "take", JOB)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("taken over", r.stdout)
        ledger = open(os.path.join(self.home, ".claude", "needs-input", "ask-ledger.jsonl")).read()
        self.assertIn("took the %s lease" % JOB, ledger)
        self.age("alpha", 59)  # not stale: no takeover
        self.run_lease("alpha", "release", JOB)
        self.run_lease("beta", "release", JOB)
        self.run_lease("alpha", "take", JOB)
        self.age("alpha", 59)
        self.assertEqual(self.run_lease("beta", "take", JOB).returncode, 1)

    def test_returning_main_does_not_take_back(self):
        self.run_lease("alpha", "take", JOB)
        self.age("alpha", 120)
        self.assertEqual(self.run_lease("beta", "take", JOB).returncode, 0)
        r = self.run_lease("alpha", "take", JOB)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertEqual(self.run_lease("beta", "take", JOB).returncode, 0)
        self.run_lease("beta", "release", JOB)
        self.assertEqual(self.run_lease("alpha", "take", JOB).returncode, 0)

    def test_two_claimants_at_once_give_one_winner(self):
        for _ in range(3):
            self.run_lease("beta", "release", JOB)
            self.run_lease("gamma", "release", JOB)
            self.run_lease("alpha", "release", JOB)
            env = {"COS_LEASE_SETTLE": "1.5"}
            procs = []
            for dev in ("beta", "gamma"):
                e = self.env(dev)
                e.update(env)
                procs.append(subprocess.Popen([sys.executable, COS, "lease", "take", JOB], stdout=subprocess.PIPE,
                                              text=True, env=e))
            codes = sorted(p.wait() for p in procs)
            self.assertEqual(codes, [0, 1])
            self.assertEqual(len(os.listdir(self.folder())), 1)

    def test_lead_wins_a_same_moment_race(self):
        # "Same moment" = neither saw the other before claiming. Starting two processes cannot guarantee that, so the
        # lead's claim arrives (as a synced file would) while the member is still settling.
        env = self.env("beta")
        env["COS_LEASE_SETTLE"] = "8"
        member = subprocess.Popen([sys.executable, COS, "lease", "take", JOB], stdout=subprocess.PIPE, text=True,
                                  env=env)
        deadline = time.time() + 30
        while not os.path.exists(self.claim_file("beta")):
            self.assertLess(time.time(), deadline, "the member never claimed")
            time.sleep(0.05)
        now = time.time()
        with open(self.claim_file("alpha"), "w") as f:
            json.dump({"job": JOB, "device": "alpha", "holder": "", "claimed": now, "heartbeat": now}, f)
        out = member.communicate(timeout=60)[0]
        self.assertEqual(member.returncode, 1, out)
        self.assertEqual(os.listdir(self.folder()), ["alpha.json"])
        self.assertEqual(self.run_lease("alpha", "take", JOB).returncode, 0)
        self.assertEqual(self.run_lease("beta", "take", JOB).returncode, 1)

    def test_conflicted_copy_and_malformed_skip(self):
        self.run_lease("alpha", "take", JOB)
        copy = os.path.join(self.folder(), "alpha (conflicted copy 2026-11-30).json")
        with open(copy, "w") as f:
            f.write(open(self.claim_file("alpha")).read())
        for dev in ("alpha", "beta"):
            self.assertEqual(self.run_lease(dev, "take", JOB).returncode, 3)
        os.remove(copy)
        self.assertEqual(self.run_lease("alpha", "take", JOB).returncode, 0)
        with open(self.claim_file("gamma"), "w") as f:
            f.write("{not json")
        self.assertEqual(self.run_lease("alpha", "take", JOB).returncode, 3)
        self.assertEqual(self.run_lease("beta", "take", JOB).returncode, 3)

    def test_interactive_always_runs_and_never_claims(self):
        self.run_lease("alpha", "take", JOB)
        r = self.run_lease("beta", "take", JOB, "--interactive")
        self.assertEqual(r.returncode, 0)
        self.assertIn("delegate", r.stdout)
        self.assertFalse(os.path.exists(self.claim_file("beta")))
        os.remove(self.claim_file("alpha"))
        self.assertEqual(self.run_lease("beta", "take", JOB, "--interactive").returncode, 0)
        self.assertEqual(len(os.listdir(self.folder())), 0)

    def test_single_mode_unaffected(self):
        r = self.run_lease("solo", "take", JOB)
        self.assertEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.fleet, "state")))
        self.assertEqual(self.run_lease("solo", "take", JOB).returncode, 0)

    def test_interval_claim_stale_after_twice_interval(self):
        self.run_lease("alpha", "take", JOB, "--every", "180")
        self.assertEqual(json.load(open(self.claim_file("alpha")))["interval"], 180)
        for m in (90, 300):
            self.age("alpha", m)
            self.assertEqual(self.run_lease("beta", "take", JOB).returncode, 1, m)
        self.age("alpha", 361)
        r = self.run_lease("beta", "take", JOB, "--every", "180")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("taken over", r.stdout)

    def test_short_interval_and_missing_interval_use_the_60_minute_floor(self):
        self.run_lease("alpha", "take", JOB, "--every", "30")
        self.age("alpha", 59)
        self.assertEqual(self.run_lease("beta", "take", JOB).returncode, 1)
        self.age("alpha", 61)
        self.assertEqual(self.run_lease("beta", "take", JOB).returncode, 0)
        d = json.load(open(self.claim_file("beta")))
        d.pop("interval", None)
        d["heartbeat"] = time.time() - 61 * 60
        json.dump(d, open(self.claim_file("beta"), "w"))
        self.watched("beta", 61)
        self.assertEqual(self.run_lease("gamma", "take", JOB).returncode, 0)

    def test_malformed_interval_is_contested_and_status_shows_rule(self):
        self.run_lease("alpha", "take", JOB, "--every", "180")
        d = json.load(open(self.claim_file("alpha")))
        self.assertAlmostEqual(d["expires"] - d["heartbeat"], 360 * 60, delta=1)
        self.assertIn("stale after 360 min", self.run_lease("beta", "status").stdout)
        d["interval"] = "soon"
        json.dump(d, open(self.claim_file("alpha"), "w"))
        self.assertEqual(self.run_lease("beta", "take", JOB).returncode, 3)
        self.assertEqual(self.run_lease("alpha", "take", "--every", "abc", JOB).returncode, 2)

    def test_default_settle_is_30_seconds(self):
        sys.path.insert(0, os.path.join(HERE, "bin"))
        import cos_fleet_lease
        os.environ.pop("COS_LEASE_SETTLE", None)
        self.assertEqual(cos_fleet_lease.settle_s(), 30.0)

    def skewed(self, offset):
        """A member holds the lease and writes times from a clock `offset` seconds off."""
        self.assertEqual(self.run_lease("beta", "take", JOB).returncode, 0)
        d = json.load(open(self.claim_file("beta")))
        d["heartbeat"] = d["claimed"] = time.time() + offset
        json.dump(d, open(self.claim_file("beta"), "w"))

    def test_another_devices_clock_is_never_believed(self):
        for offset in (30 * 86400, -2 * 3600):
            self.run_lease("alpha", "release", JOB)
            self.run_lease("beta", "release", JOB)
            self.skewed(offset)
            r = self.run_lease("alpha", "take", JOB)
            self.assertEqual(r.returncode, 1, (offset, r.stdout))  # just renewed, whatever its clock says
            self.watched("beta", 59)
            self.assertEqual(self.run_lease("alpha", "take", JOB).returncode, 1, offset)
            self.watched("beta", 61)  # watched silent here: only now
            r = self.run_lease("alpha", "take", JOB)
            self.assertEqual(r.returncode, 0, (offset, r.stdout))
            self.assertIn("taken over", r.stdout)

    def test_a_taken_over_claim_stays_out_after_a_reboot(self):
        self.run_lease("beta", "take", JOB)
        self.age("beta", 61)
        self.assertEqual(self.run_lease("alpha", "take", JOB).returncode, 0)
        os.remove(os.path.join(self.home, ".claude", "needs-input", "lease-watch-alpha.json"))
        r = self.run_lease("alpha", "take", JOB)
        self.assertEqual((r.returncode, "renewed" in r.stdout), (0, True), r.stdout)

    def crash_after_writing(self, dev):
        """Run `take` for dev with the decided log failing, which happens after the new claim is written."""
        code = ("import sys; sys.path.insert(0, %r); import cos_fleet_lease as F\n"
                "def boom(text): raise RuntimeError('boom')\n"
                "F.log_decided = boom\n"
                "sys.exit(F.main(['take', %r]))" % (os.path.join(HERE, "bin"), JOB))
        return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=self.env(dev))

    def test_a_crash_after_writing_puts_the_old_claim_back_or_drops_the_new_one(self):
        self.run_lease("beta", "take", JOB)
        self.age("beta", 61)
        r = self.crash_after_writing("alpha")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.claim_file("alpha")))
        old = {"job": JOB, "device": "alpha", "holder": "", "claimed": 1.0, "heartbeat": 1.0}
        with open(self.claim_file("alpha"), "w") as f:
            json.dump(old, f)
        r = self.crash_after_writing("alpha")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(json.load(open(self.claim_file("alpha"))), old)

    def test_a_watch_from_another_boot_counts_for_nothing(self):
        self.run_lease("beta", "take", JOB)
        self.watched("beta", 600)
        path = os.path.join(self.home, ".claude", "needs-input", "lease-watch-alpha.json")
        notes = json.load(open(path))
        for note in notes.values():
            note["boot"] = "an-earlier-boot"
        json.dump(notes, open(path, "w"))
        r = self.run_lease("alpha", "take", JOB)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.watched("beta", 61)
        self.assertEqual(self.run_lease("alpha", "take", JOB).returncode, 0)

    def test_a_time_that_is_not_a_number_is_contested_never_a_crash(self):
        for value in ("Infinity", "NaN", "-Infinity"):
            self.run_lease("alpha", "release", JOB)
            self.run_lease("beta", "release", JOB)
            self.run_lease("beta", "take", JOB)
            with open(self.claim_file("beta")) as f:
                d = json.load(f)
            with open(self.claim_file("beta"), "w") as f:
                f.write(json.dumps(dict(d, heartbeat=0)).replace('"heartbeat": 0', '"heartbeat": %s' % value))
            r = self.run_lease("alpha", "take", JOB)
            self.assertEqual(r.returncode, 3, (value, r.stdout, r.stderr))
            self.assertFalse(os.path.exists(self.claim_file("alpha")))
            r = self.run_lease("alpha", "status")
            self.assertEqual((r.returncode, "CONTESTED" in r.stdout), (0, True), r.stdout + r.stderr)

    def test_usage_and_status(self):
        self.assertEqual(self.run_lease("alpha", "take").returncode, 2)
        self.assertEqual(self.run_lease("alpha", "take", "../x").returncode, 2)
        self.run_lease("alpha", "take", JOB)
        self.assertIn("live", self.run_lease("beta", "status").stdout)


if __name__ == "__main__":
    unittest.main()
