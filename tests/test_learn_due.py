"""learn-due must not claim a weekly review it did not write, and one bad CHECK line must not stop the review.
Run: python3 -m unittest discover -s tests"""
import datetime
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(HERE, "bin")
GOOD = "- CHECK no-ask | since 2020-01-01 | forbid /needs-owner/ | decide it\n"
BAD = "- CHECK broken | since 2020-01-01 | forbid /(unclosed/ | bad regex\n"
BADFMT = "- CHECK nopipes forbid x\n"
SCORECARD = "# Scorecard\n\n## 2. Weekly\n\n| week | a | b | c | d | e |\n|---|---|---|---|---|---|\n\n## 3. Notes\n"


class LearnDueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        os.makedirs(os.path.join(self.home, ".claude"))
        with open(os.path.join(self.home, ".claude", "cos-config.yaml"), "w") as f:
            f.write('owner_name: "Alex"\ndata_root: %s/data\nprojects:\n  - Acme\nfleet_mode: single\nmachine_id: box1\n' % self.home)
        self.data = os.path.join(self.home, "data")
        os.makedirs(os.path.join(self.data, "fleet", "coo-reports"))
        self.env = dict(os.environ, HOME=self.home, COS_NO_OPEN="1", COS_NO_KNOWLEDGE_TEST="1")
        for k in ("COS_CONFIG", "COS_DATA_ROOT"):
            self.env.pop(k, None)

    def tearDown(self):
        self.tmp.cleanup()

    def coo(self, name, lessons):
        d = os.path.join(self.data, "Context", name, "coo")
        os.makedirs(d)
        files = {"PERSONA": "# Persona\n\n## 3. Decided\n- none\n", "PLAYBOOK": "# Playbook\n",
                 "KNOWLEDGE": "# Knowledge\n\n## 2. Facts\n\n## 3. Stale\n- none\n", "LESSONS": "# Lessons\n" + lessons,
                 "SCORECARD": SCORECARD}
        for n, t in files.items():
            with open(os.path.join(d, n + ".md"), "w") as f:
                f.write(t)

    def week_file(self, week):
        return os.path.join(self.data, "fleet", "coo-reports", "_coo-training-%s.md" % week)

    def run_script(self, script, *args):
        return subprocess.run([sys.executable, os.path.join(BIN, script)] + list(args), capture_output=True, text=True, env=self.env)

    def test_one_bad_check_line_does_not_stop_the_review(self):
        self.coo("Alpha", GOOD)
        self.coo("Bravo", GOOD + BAD)
        self.coo("Charlie", GOOD)
        r = self.run_script("coo_weekly_review.py", "--week", "2026-W48")
        self.assertIn(r.returncode, (0, 1), r.stdout + r.stderr)
        out = open(self.week_file("2026-W48")).read()
        self.assertRegex(out, r"- Alpha: \d{4}-")
        self.assertRegex(out, r"- Charlie: \d{4}-")
        self.assertRegex(out, r"- Bravo: BAD CHECK LINE.*LESSONS.md:\d+")
        self.assertNotIn("Bravo: 20", out)

    def test_bad_format_line_also_caught(self):
        self.coo("Alpha", GOOD + BADFMT)
        self.coo("Bravo", GOOD)
        self.run_script("coo_weekly_review.py", "--week", "2026-W48")
        out = open(self.week_file("2026-W48")).read()
        self.assertIn("Alpha: BAD CHECK LINE", out)
        self.assertRegex(out, r"- Bravo: \d{4}-")

    def report(self, name, text):
        with open(os.path.join(self.data, "fleet", "coo-reports", name + ".md"), "w") as f:
            f.write(text)

    def test_done_line_with_open_pr_and_no_action_is_flagged(self):
        self.coo("Alpha", GOOD)
        self.report("Alpha", "- 2026-12-30T10:00Z | status: ok | done: PR 12 opened, PASS | next: none\n")
        r = self.run_script("coo_lesson_check.py", "Alpha")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("[done-open-pr]", r.stdout)

    def test_done_line_with_open_pr_is_clean_with_action_or_live_evidence(self):
        self.coo("Alpha", GOOD)
        self.report("Alpha", "- 2026-12-30T10:00Z | done: PR 12 opened, action a3 open until live\n"
                             "- 2026-12-30T11:00Z | done: PR 12 merged, live at sha abc1234\n"
                             "- 2026-12-30T12:00Z | status: PR 13 open, waiting on review\n")
        r = self.run_script("coo_lesson_check.py", "Alpha")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("done-open-pr", r.stdout)

    def test_onboard_seeds_the_nobody_owns_check(self):
        sys.path.insert(0, BIN)
        try:
            import coo_onboard
        finally:
            sys.path.remove(BIN)
        src = open(os.path.join(BIN, "coo_onboard.py")).read()
        self.assertIn("CHECK nobody-owns", src)
        self.assertTrue(hasattr(coo_onboard, "BUILD"))

    def test_single_project_check_still_exits_2(self):
        self.coo("Bravo", GOOD + BAD)
        r = self.run_script("coo_lesson_check.py", "Bravo")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("BAD REGEX", r.stderr)

    def test_learn_due_writes_and_says_written_even_with_a_bad_line(self):
        self.coo("Alpha", GOOD)
        self.coo("Bravo", GOOD + BAD)
        r = subprocess.run([sys.executable, os.path.join(BIN, "cos.py"), "learn-due", "--now"], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("written to", r.stdout)
        y, w, _ = datetime.date.today().isocalendar()
        self.assertTrue(os.path.exists(self.week_file("%d-W%02d" % (y, w))))

    def test_script_failure_is_not_claimed_as_written(self):
        # A broken weekly-review script (the copy of bin/ in a scratch dir) exits 2 with no file.
        scratch = os.path.join(self.home, "bin")
        os.makedirs(scratch)
        for n in os.listdir(BIN):
            if n.endswith(".py") or n.endswith(".sh"):
                with open(os.path.join(BIN, n)) as src, open(os.path.join(scratch, n), "w") as dst:
                    dst.write(src.read())
        with open(os.path.join(scratch, "coo_weekly_review.py"), "w") as f:
            f.write("import sys\nprint('boom: cannot score', file=sys.stderr)\nsys.exit(2)\n")
        r = subprocess.run([sys.executable, os.path.join(scratch, "cos.py"), "learn-due", "--now"], capture_output=True, text=True, env=self.env)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("written", r.stdout)
        self.assertIn("FAILED (rc 2): boom: cannot score", r.stdout)
        # the next run retries: nothing was recorded as done
        r2 = subprocess.run([sys.executable, os.path.join(scratch, "cos.py"), "learn-due", "--now"], capture_output=True, text=True, env=self.env)
        self.assertIn("FAILED", r2.stdout)


if __name__ == "__main__":
    unittest.main()
