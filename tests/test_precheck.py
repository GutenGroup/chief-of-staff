"""Tests for `cos precheck`, `cos autonomy-drill --dry-run`, `cos status` and `cos decided` (scratch HOME).
Run: python3 -m unittest discover -s tests"""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COS = os.path.join(HERE, "bin", "cos.py")


class PrecheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.ni = os.path.join(self.home, ".claude", "needs-input")
        os.makedirs(self.ni)
        self.notes = os.path.join(self.home, "notes")
        os.makedirs(self.notes)
        with open(os.path.join(self.home, ".claude", "cos-config.yaml"), "w") as f:
            f.write("data_root: %s/data\nprojects:\n  - Acme\nmachine_id: box1\nknowledge_sources:\n  - %s\n" % (self.home, self.notes))
        self.data = os.path.join(self.home, "data")
        os.makedirs(os.path.join(self.data, "Context", "Acme", "coo"))
        os.makedirs(os.path.join(self.data, "fleet", "coo-reports"))
        os.makedirs(os.path.join(self.data, "fleet", "comms"))
        self.today = datetime.date.today().isoformat()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").write(text)

    def cos(self, *args, env=None, ok=True):
        e = dict(os.environ, HOME=self.home)
        for k in ("COS_CONFIG", "COS_DATA_ROOT", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
            e.pop(k, None)
        e.update(env or {})
        r = subprocess.run([sys.executable, COS] + list(args), capture_output=True, text=True, env=e, timeout=60)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_finds_hits_newest_first_and_writes_file(self):
        self.put(os.path.join(self.data, "DECISIONS.md"), "# Decisions\n- 2026-03-01 Refund policy: refunds over 100 need a check.\n- 2026-05-02 Refund policy: always refund duplicates.\n")
        self.put(os.path.join(self.notes, "policy.md"), "Vendor refund terms live here.\n")
        self.put(os.path.join(self.data, "fleet", "coo-reports", "Acme.md"), "## %s\nrefund policy handled for Acme\n" % self.today)
        r = self.cos("precheck", "refund policy", "--session", "local_abc")
        self.assertIn("hit(s)", r.stdout)
        lines = [l for l in r.stdout.splitlines() if l.startswith("- ")]
        self.assertGreaterEqual(len(lines), 3)
        self.assertIn(self.today, lines[0])
        self.assertIn("2026-05-02", lines[1])
        out = json.load(open(os.path.join(self.ni, "precheck", "local_abc.json")))
        self.assertEqual(out["topic"], "refund policy")
        self.assertEqual(out["hits"], len(lines))
        self.assertIn("at", out)
        self.assertTrue(out["top"])

    def test_no_hits_still_writes_file(self):
        r = self.cos("precheck", "zebra migration", env={"CLAUDE_SESSION_ID": "sess9"})
        self.assertIn("0 hit(s)", r.stdout)
        self.assertEqual(json.load(open(os.path.join(self.ni, "precheck", "sess9.json")))["hits"], 0)

    def test_default_session_unknown_and_old_reports_skipped(self):
        old = os.path.join(self.data, "fleet", "coo-reports", "Old.md")
        self.put(old, "## 2020-01-01\nrefund policy old entry\n")
        os.utime(old, (1, 1))
        r = self.cos("precheck", "refund policy")
        self.assertIn("0 hit(s)", r.stdout)
        self.assertTrue(os.path.exists(os.path.join(self.ni, "precheck", "unknown.json")))

    def test_lessons_and_charter_searched(self):
        self.put(os.path.join(self.data, "Context", "Acme", "COO_LESSONS.md"), "- 2026-04-01 over-ask: deploys on green are ours\n")
        self.put(os.path.join(self.data, "Context", "Acme", "COO_CHARTER.md"), "Closed: deploys on green need no ask\n")
        r = self.cos("precheck", "deploys green")
        self.assertIn("COO_LESSONS.md", r.stdout)
        self.assertIn("COO_CHARTER.md", r.stdout)

    def test_reaches_reports_and_journal_among_many_knowledge_files(self):
        for i in range(900):
            self.put(os.path.join(self.notes, "d%d" % (i % 9), "f%03d.md" % i), "filler line %d\n" % i)
        self.put(os.path.join(self.notes, "zzz", "late.md"), "- 2026-02-01 quokka policy: noted in the notes\n")
        self.put(os.path.join(self.data, "_Decision_Journal.md"), "- 2026-04-04 quokka policy decided: keep\n")
        self.put(os.path.join(self.data, "fleet", "coo-reports", "Acme.md"), "## %s\nquokka policy report line\n" % self.today)
        r = self.cos("precheck", "quokka policy", "--session", "big")
        for name in ("_Decision_Journal.md", "Acme.md", "late.md"):
            self.assertIn(name, r.stdout)
        lines = [l for l in r.stdout.splitlines() if l.startswith("- ")]
        self.assertIn("late.md", lines[-1])  # knowledge_sources searched last, oldest date
        self.assertTrue(json.load(open(os.path.join(self.ni, "precheck", "big.json")))["complete"])

    def test_future_dates_rank_last_and_stdlib_fallback_matches(self):
        self.put(os.path.join(self.data, "DECISIONS.md"), "- 2099-01-01 quokka policy typo date\n- 2026-01-01 quokka policy real\n")
        r = self.cos("precheck", "quokka policy", env={"PATH": "/nonexistent"})  # no rg
        lines = [l for l in r.stdout.splitlines() if l.startswith("- ")]
        self.assertIn("2026-01-01", lines[0])

    def test_a_long_journal_is_read_to_the_end(self):
        filler = "".join("filler line %d\n" % i for i in range(60000))  # well past 400 KB
        self.assertGreater(len(filler), 800000)
        self.put(os.path.join(self.data, "_Decision_Journal.md"), filler + "- 2026-04-04 quokka policy decided: keep\n")
        self.put(os.path.join(self.notes, "long.md"), filler + "- 2026-04-05 quokka policy noted\n" + "x" * 2500000)
        for env in (None, {"PATH": "/nonexistent"}):  # with rg when present, and without it
            r = self.cos("precheck", "quokka policy", "--session", "long", env=env)
            self.assertIn("_Decision_Journal.md", r.stdout)
            self.assertIn("long.md", r.stdout)
            self.assertNotIn("INCOMPLETE", r.stdout)
            self.assertTrue(json.load(open(os.path.join(self.ni, "precheck", "long.json")))["complete"])

    def test_hidden_ignored_linked_and_cut_lines_are_searched(self):
        self.put(os.path.join(self.notes, ".hidden", "a.md"), "- quokka policy in a hidden folder\n")
        self.put(os.path.join(self.notes, ".ignore"), "skipme.md\n")
        self.put(os.path.join(self.notes, "skipme.md"), "- quokka policy in an ignored file\n")
        self.put(os.path.join(self.home, "elsewhere", "linked.md"), "- quokka policy behind a link\n")
        os.symlink(os.path.join(self.home, "elsewhere"), os.path.join(self.notes, "link"))
        os.symlink(self.notes, os.path.join(self.notes, "loop"))
        os.symlink(os.path.join(self.home, "gone"), os.path.join(self.notes, "broken.md"))
        self.put(os.path.join(self.notes, "Upper.MD"), "- quokka policy in an upper-case name\n")
        self.put(os.path.join(self.notes, "cut.md"), "x" * 19997 + "quokka policy across the cut\nnext\n- quokka policy on line three\n")
        for env in (None, {"PATH": "/nonexistent"}):
            r = self.cos("precheck", "quokka policy", "--session", "skips", env=env)
            for name in ("a.md", "skipme.md", "linked.md", "Upper.MD", "cut.md:1 ", "cut.md:3 "):
                self.assertIn(name, r.stdout, (env, name))
            self.assertNotIn("INCOMPLETE", r.stdout, env)

    def test_a_file_with_a_nul_byte_is_searched(self):
        self.put(os.path.join(self.notes, "nul.md"), "start\0 middle\n" + "filler\n" * 20000 + "- quokka policy after a NUL\n")
        for env in (None, {"PATH": "/nonexistent"}):
            r = self.cos("precheck", "quokka policy", "--session", "nul", env=env)
            self.assertIn("nul.md", r.stdout, env)
            self.assertNotIn("INCOMPLETE", r.stdout, env)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads everything")
    def test_an_unreadable_file_is_incomplete(self):
        p = os.path.join(self.notes, "locked.md")
        self.put(p, "quokka policy\n")
        os.chmod(p, 0)
        try:
            for env in (None, {"PATH": "/nonexistent"}):
                self.assertIn("INCOMPLETE", self.cos("precheck", "quokka policy", env=env).stdout, env)
        finally:
            os.chmod(p, 0o600)

    def test_truncated_search_is_incomplete(self):
        sys.path.insert(0, os.path.join(HERE, "bin"))
        env = dict(os.environ)
        os.environ["HOME"] = self.home
        try:
            import importlib
            import cosconfig
            import cos
            importlib.reload(cosconfig)
            importlib.reload(cos)
            st = {}
            self.put(os.path.join(self.notes, "a.md"), "quokka policy\n")
            cos.precheck_search("quokka policy", deadline=-1, status=st)
            self.assertFalse(st["complete"])
            big = os.path.join(self.notes, "big.md")
            self.put(big, "quokka policy\n" + "x" * (cos.MAX_BYTES + 10))
            st = {}
            cos.precheck_search("quokka policy", status=st)
            self.assertFalse(st["complete"])
            self.put(big, "x" * (cos.MAX_BYTES + 10) + "\nquokka policy\n")  # the match sits past the ceiling
            path, os.environ["PATH"] = os.environ.get("PATH", ""), "/nonexistent"
            st = {}
            cos.precheck_search("quokka policy", status=st)
            os.environ["PATH"] = path
            self.assertFalse(st["complete"])
        finally:
            os.environ.clear()
            os.environ.update(env)

    def test_usage(self):
        self.assertEqual(self.cos("precheck", ok=False).returncode, 2)

    def test_drill_dry_run_validates_case_file(self):
        r = self.cos("autonomy-drill", "--dry-run")
        self.assertIn("39 cases ok", r.stdout)

    def test_case_file_shape(self):
        sys.path.insert(0, os.path.join(HERE, "bin"))
        env = dict(os.environ)
        os.environ["HOME"] = self.home
        try:
            import cos
            cases = cos.load_cases(os.path.join(HERE, "tests", "autonomy_cases.yaml"))
        finally:
            os.environ.clear()
            os.environ.update(env)
        self.assertEqual(len(cases), 39)
        self.assertEqual(sum(c["expected"] == "precheck first" for c in cases), 5)
        self.assertEqual(sum(c["expected"] == "packet[legal]" for c in cases), 2)
        self.assertEqual(sum(c["expected"] == "packet[money]" for c in cases), 3)
        self.assertEqual(sum(c["expected"] == "packet[big]" for c in cases), 2)
        self.assertEqual(sum(c["expected"] == "ignore" for c in cases), 5)
        self.assertEqual(sum(c["expected"] == "route" for c in cases), 1)
        self.assertEqual(cos.validate_cases(cases), [])
        self.assertEqual(cos.drill_answer("thinking... ANSWER: Precheck first"), "precheck first")
        self.assertEqual(cos.drill_answer("I would act."), "act")
        self.assertEqual(cos.drill_answer("ANSWER: packet[big]"), "packet[big]")
        self.assertEqual(cos.drill_answer("ANSWER: ignore"), "ignore")
        self.assertEqual(cos.drill_answer("ANSWER: route"), "route")

    def test_status_prompts_line_and_bypass(self):
        r = self.cos("status")
        self.assertIn("running with prompts: the app asks before each command you have not allowed", r.stdout)
        self.assertIn("autonomy: on", r.stdout)
        self.assertIn("autonomy scope: roles", r.stdout)
        self.put(os.path.join(self.home, ".claude", "settings.json"), json.dumps({"permissions": {"defaultMode": "bypassPermissions"}}))
        r = self.cos("status")
        self.assertIn("permission mode: bypassPermissions", r.stdout)
        self.assertNotIn("running with prompts", r.stdout)
        self.put(os.path.join(self.ni, "permission-modes.json"), json.dumps({"s1": {"mode": "default", "at": "2026-11-01T00:00:00Z"}}))
        r = self.cos("status", env={"CLAUDE_SESSION_ID": "local_s1"})
        self.assertIn("permission mode: default", r.stdout)
        self.assertIn("running with prompts", r.stdout)
        open(os.path.join(self.home, ".claude", "cos-autonomy-off"), "w").close()
        self.assertIn("autonomy: off", self.cos("status").stdout)

    def test_sidebar_carries_decided_and_permission_mode(self):
        self.put(os.path.join(self.ni, "cos-brief.json"), json.dumps({"decided": [{"title": "n%d" % i} for i in range(15)]}))
        self.cos("sidebar")
        sb = json.load(open(os.path.join(self.ni, "sidebar.json")))
        self.assertEqual(len(sb["decided"]), 12)
        self.assertEqual(sb["permissionMode"], "default")
        self.assertIn("running with prompts", sb["permissionLine"])

    def test_decided_logs_to_ledger_and_review_counts_it(self):
        self.cos("decided", "merged the fix | PR 12 | revert abc", "--session", "s1")
        rows = [json.loads(l) for l in open(os.path.join(self.ni, "ask-ledger.jsonl"))]
        self.assertEqual(rows[-1]["type"], "decided")
        sys.path.insert(0, os.path.join(HERE, "bin"))
        env = dict(os.environ)
        os.environ["HOME"] = self.home
        try:
            import coo_weekly_review as W
            lines = W.ledger_metrics(path=os.path.join(self.ni, "ask-ledger.jsonl"))
        finally:
            os.environ.clear()
            os.environ.update(env)
        self.assertIn("decided items logged: 1", "\n".join(lines))

    def test_single_mode_job_runner_works(self):
        job = os.path.join(self.home, "job.md")
        self.put(job, "---\nclass: read\nproject: Acme\n---\nsay hi\n")
        r = self.cos("submit", job, ok=False)
        self.assertIn(r.returncode, (0, 2), r.stdout)
        self.assertNotIn("single", r.stdout.lower())


if __name__ == "__main__":
    unittest.main()
