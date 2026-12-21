"""Tests for `cos actions <seat>`. Each runs cos.py in a scratch HOME. Run: python3 -m unittest discover -s tests"""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COS = os.path.join(ROOT, "bin", "cos.py")
PAST = (datetime.date.today() - datetime.timedelta(days=2)).isoformat()
TODAY = datetime.date.today().isoformat()
FUTURE = (datetime.date.today() + datetime.timedelta(days=5)).isoformat()


class Actions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.data = os.path.join(self.home, "data")
        os.makedirs(os.path.join(self.home, ".claude"))
        for seat in ("Acme", "Beta"):
            os.makedirs(os.path.join(self.data, "Context", seat))
        with open(os.path.join(self.home, ".claude", "cos-config.yaml"), "w") as f:
            f.write('owner_name: "Alex"\ndata_root: %s\nfleet_mode: single\nmachine_id: box1\n' % self.data)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("COS_", "CLAUDE_", "CODEX_"))}
        self.env["HOME"] = self.home

    def tearDown(self):
        self.tmp.cleanup()

    def cos(self, *args, code=0):
        r = subprocess.run([sys.executable, COS] + list(args), env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def add(self, what="Send the quote", due=FUTURE, seat="Acme"):
        return self.cos("actions", seat, "add", what, "--owner", "Sam", "--due", due, "--src", "msg 1")

    def path(self, name="actions.json", seat="Acme"):
        return os.path.join(self.data, "Context", seat, "coo", name)

    def items(self):
        with open(self.path()) as f:
            return json.load(f)["items"]

    def md(self):
        with open(self.path("ACTIONS.md")) as f:
            return f.read()

    def test_add_renders_and_numbers(self):
        self.assertIn("added #1", self.add())
        self.assertIn("added #2", self.add("Call | Alex"))
        self.assertEqual([i["id"] for i in self.items()], [1, 2])
        self.assertIn("Call \\| Alex", self.md())

    def test_add_needs_owner_due_src_and_a_real_date(self):
        self.cos("actions", "Acme", "add", "x", "--owner", "Sam", "--due", FUTURE, code=2)
        for due in ("2026-13-01", "20260101", "soon"):
            self.cos("actions", "Acme", "add", "x", "--owner", "Sam", "--due", due, "--src", "m", code=1)
        self.cos("actions", "Acme", "add", " ", "--owner", "Sam", "--due", FUTURE, "--src", "m", code=1)
        self.assertFalse(os.path.exists(self.path()))

    def test_done_needs_evidence_and_keeps_the_first(self):
        self.add()
        self.assertIn("may not be empty", self.cos("actions", "Acme", "done", "1", "  ", code=1))
        self.assertEqual(self.items()[0]["status"], "open")
        self.cos("actions", "Acme", "done", "1", "sha abc123")
        self.cos("actions", "Acme", "done", "1", "other", code=1)
        self.assertEqual(self.items()[0]["evidence"], "sha abc123")
        self.assertIn("sha abc123", self.md())
        self.assertIn("added #2", self.add())

    def test_move_needs_a_reason(self):
        self.add(due=PAST)
        self.cos("actions", "Acme", "move", "1", FUTURE, "", code=1)
        self.assertEqual(self.items()[0]["due"], PAST)
        self.cos("actions", "Acme", "move", "1", FUTURE, "Sam is away")
        self.assertEqual(self.items()[0]["due"], FUTURE)
        self.assertIn("moved %s -> %s: Sam is away" % (PAST, FUTURE), self.md())

    def test_note_and_unknown_id(self):
        self.add()
        self.cos("actions", "Acme", "note", "1", "chased Sam")
        self.assertIn("chased Sam", self.md())
        self.assertIn("no item 9", self.cos("actions", "Acme", "note", "9", "x", code=1))

    def test_list_due_marks_late_and_hides_future(self):
        self.add("old one", PAST)
        self.add("today one", TODAY)
        self.add("later one", FUTURE)
        due = self.cos("actions", "Acme", "list", "--due")
        self.assertRegex(due, r"LATE +#1 ")
        self.assertRegex(due, r"TODAY +#2 ")
        self.assertNotIn("later one", due)
        self.assertIn("later one", self.cos("actions", "Acme", "list"))

    def test_seat_cannot_escape_context(self):
        outside = os.path.join(self.home, "outside")
        os.makedirs(outside)
        os.symlink(outside, os.path.join(self.data, "Context", "Link"))
        for seat in ("..", "../..", "Acme/../..", "/tmp", "Link", "Nobody"):
            self.cos("actions", seat, "add", "x", "--owner", "Sam", "--due", FUTURE, "--src", "m", code=1)
        self.assertEqual(os.listdir(outside), [])
        self.assertFalse(os.path.exists(os.path.join(self.data, "coo")))

    def test_status_shows_late_counts_only_for_late_seats(self):
        self.assertNotIn("late actions", self.cos("status"))
        self.add("a", PAST)
        self.add("b", PAST)
        self.add("c", FUTURE, seat="Beta")
        out = self.cos("status")
        self.assertIn("late actions: Acme 2\n", out)

    def test_a_broken_file_is_reported_and_left_alone(self):
        self.add()
        with open(self.path(), "w") as f:
            f.write("{half")
        self.cos("actions", "Acme", "add", "x", "--owner", "Sam", "--due", FUTURE, "--src", "m", code=1)
        with open(self.path()) as f:
            self.assertEqual(f.read(), "{half")
        self.assertIn("action files unreadable: Acme", self.cos("status"))

    def test_concurrent_adds_lose_nothing(self):
        args = [sys.executable, COS, "actions", "Acme", "add", "x", "--owner", "Sam", "--due", FUTURE, "--src", "m"]
        procs = [subprocess.Popen(args, env=self.env, stdout=subprocess.DEVNULL) for _ in range(12)]
        self.assertEqual([p.wait() for p in procs], [0] * 12)
        self.assertEqual(sorted(i["id"] for i in self.items()), list(range(1, 13)))

    def test_action_queue_commands_still_work(self):
        self.assertIn("recorded 1", self.cos("actions", "done", "list"))
        self.assertIn("usage: cos actions <findings.json>", self.cos("actions", code=2))


if __name__ == "__main__":
    unittest.main()
