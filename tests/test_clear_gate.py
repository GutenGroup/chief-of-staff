"""Tests for `cos gate clear`: the auto-clear decision never asks the owner and never waits on a dialog.
Run: python3 -m unittest discover -s tests"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "bin"))
import cos_gate  # noqa: E402


class ClearDecisionTest(unittest.TestCase):
    def test_below_the_limit_nothing_happens(self):
        self.assertEqual(cos_gate.clear_decision("coo", 99999, 100000, True, [])[0], 1)

    def test_over_the_limit_without_state_asks_for_state_not_the_owner(self):
        code, text = cos_gate.clear_decision("vp", 130000, 125000, False, [])
        self.assertEqual(code, 3)
        self.assertIn("write the state file first", text)
        self.assertIn("no question goes to the owner", text)

    def test_ready_and_nothing_blocks_clears_now(self):
        self.assertEqual(cos_gate.clear_decision("cos", 100000, 100000, True, [])[0], 0)

    def test_live_crons_and_background_tasks_are_stopped_then_cleared(self):
        code, text = cos_gate.clear_decision("coo", 150000, 100000, True, ["crons", "background"])
        self.assertEqual(code, 4)
        self.assertIn("stop its background and crons", text)
        self.assertIn("retry every tick", text)
        self.assertIn("no question goes to the owner", text)

    def test_queued_message_passes_by_itself_and_is_retried(self):
        code, text = cos_gate.clear_decision("coo", 150000, 100000, True, ["queued", "owner-active"])
        self.assertEqual(code, 4)
        self.assertIn("nothing to stop", text)

    def test_no_decision_is_ever_an_ask(self):
        for st in (True, False):
            for b in ([], ["crons"], ["busy"]):
                _, text = cos_gate.clear_decision("coo", 200000, 100000, st, b)
                self.assertNotIn("ask the owner?", text)
                self.assertNotIn("wait for", text)


class ClearCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def run_cos(self, *args):
        env = dict(os.environ, HOME=self.tmp.name, COS_NO_OPEN="1")
        return subprocess.run([sys.executable, os.path.join(HERE, "bin", "cos.py"), "gate", "clear", *args],
                              capture_output=True, text=True, env=env)

    def test_exit_codes_use_the_per_role_defaults(self):
        self.assertEqual(self.run_cos("--role", "cos", "--tokens", "99000").returncode, 1)
        self.assertEqual(self.run_cos("--role", "cos", "--tokens", "100000").returncode, 3)
        self.assertEqual(self.run_cos("--role", "vp", "--tokens", "110000", "--state-ready").returncode, 1)
        self.assertEqual(self.run_cos("--role", "vp", "--tokens", "125000", "--state-ready").returncode, 0)
        self.assertEqual(self.run_cos("--role", "worker", "--tokens", "100000", "--state-ready").returncode, 0)
        r = self.run_cos("--role", "coo", "--tokens", "300000", "--state-ready", "--blocker", "crons", "--blocker", "background")
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)

    def test_usage_errors(self):
        self.assertEqual(self.run_cos("--role", "nobody", "--tokens", "1").returncode, 2)
        self.assertEqual(self.run_cos("--role", "coo").returncode, 2)


class ShippedTextTest(unittest.TestCase):
    def read(self, *p):
        return open(os.path.join(HERE, *p), encoding="utf-8").read()

    def test_skills_never_ask_the_owner_for_a_clear(self):
        cos = self.read("skills", "chief-of-staff", "SKILL.md")
        self.assertIn("never asks the owner and never waits on an approval", cos)
        self.assertIn("cos gate clear", cos)
        self.assertIn("CronDelete", cos)
        self.assertIn("TaskStop", cos)
        self.assertIn('session_id:"self"', cos)
        self.assertNotIn("after your yes", cos)

    def test_config_defaults_and_permission_rule(self):
        cfg = self.read("config.example.yaml")
        for line in ("clear_at_cos: 100000", "clear_at_vp: 125000", "clear_at_coo: 100000", "clear_at_worker: 100000"):
            self.assertIn(line, cfg)
        import cos
        self.assertIn("mcp__ccd_session_mgmt__clear_session", [r for r, _ in cos.permission_rules()])

    def test_model_table_names_the_current_models(self):
        ref = self.read("docs", "REFERENCE.md")
        for m in ("claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"):
            self.assertIn(m, ref)
            self.assertIn(m, self.read("skills", "chief-of-staff", "SKILL.md") + self.read("docs", "MODELS-AND-COSTS.md"))


if __name__ == "__main__":
    unittest.main()
