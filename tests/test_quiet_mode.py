"""Tests for quiet mode (docs/QUIET-MODE.md): the owner-active guard (`cos owner-active`), the stall rule (`cos gate stall`),
their config keys, and that the skill names them. Each CLI test runs cos.py in a scratch HOME, so nothing on the real machine
is touched. Run: python3 -m unittest discover -s tests -p 'test_quiet_mode.py'"""
import datetime
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "bin"))
import cos_gate as G  # noqa: E402

COS = os.path.join(HERE, "bin", "cos.py")
NOW = datetime.datetime(2026, 12, 28, 12, 0, tzinfo=datetime.timezone.utc)


def iso(minutes_before=0, hours_before=0):
    return (NOW - datetime.timedelta(minutes=minutes_before, hours=hours_before)).strftime("%Y-%m-%dT%H:%M:%SZ")


class OwnerActiveFunctionTest(unittest.TestCase):
    def test_typed_inside_the_window_is_active(self):
        self.assertTrue(G.owner_active(iso(minutes_before=10), NOW.isoformat()))

    def test_the_window_edge_is_still_active_and_one_second_past_is_not(self):
        self.assertTrue(G.owner_active(iso(minutes_before=60), NOW.isoformat()))
        self.assertFalse(G.owner_active(iso(minutes_before=61), NOW.isoformat()))

    def test_window_is_a_parameter(self):
        self.assertFalse(G.owner_active(iso(minutes_before=30), NOW.isoformat(), window_min=20))
        self.assertTrue(G.owner_active(iso(minutes_before=30), NOW.isoformat(), window_min=45))

    def test_a_typed_time_in_the_future_is_not_active(self):
        self.assertFalse(G.owner_active("2026-12-28T13:00:00Z", NOW.isoformat()))

    def test_unknown_or_unreadable_time_is_not_active(self):
        self.assertFalse(G.owner_active(None, NOW.isoformat()))
        self.assertFalse(G.owner_active("", NOW.isoformat()))
        self.assertFalse(G.owner_active("yesterday-ish", NOW.isoformat()))

    def test_a_naive_iso_time_is_read_as_utc(self):
        self.assertTrue(G.owner_active("2026-12-28T11:30:00", NOW.isoformat()))
        self.assertFalse(G.owner_active("2026-12-28T10:30:00", NOW.isoformat()))

    def test_a_zulu_suffix_and_an_offset_both_parse(self):
        self.assertTrue(G.owner_active("2026-12-28T11:55:00+00:00", NOW.isoformat()))
        self.assertTrue(G.owner_active("2026-12-28T06:55:00-05:00", NOW.isoformat()))


class AskStalledFunctionTest(unittest.TestCase):
    def test_an_ask_older_than_the_timeout_has_stalled(self):
        self.assertTrue(G.ask_stalled(iso(hours_before=4, minutes_before=1), NOW.isoformat()))

    def test_exactly_the_timeout_has_not_stalled_yet(self):
        self.assertFalse(G.ask_stalled(iso(hours_before=4), NOW.isoformat()))

    def test_a_recent_ask_has_not_stalled(self):
        self.assertFalse(G.ask_stalled(iso(minutes_before=30), NOW.isoformat()))

    def test_timeout_is_a_parameter(self):
        self.assertTrue(G.ask_stalled(iso(hours_before=2), NOW.isoformat(), timeout_h=1))
        self.assertFalse(G.ask_stalled(iso(hours_before=2), NOW.isoformat(), timeout_h=3))

    def test_an_unreadable_ask_time_is_never_escalated(self):
        self.assertFalse(G.ask_stalled(None, NOW.isoformat()))
        self.assertFalse(G.ask_stalled("not a time", NOW.isoformat()))


class QuietModeCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        os.makedirs(os.path.join(self.home, ".claude"))
        self.cfg = os.path.join(self.home, ".claude", "cos-config.yaml")
        self.write_config("")

    def tearDown(self):
        self.tmp.cleanup()

    def write_config(self, extra):
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write('owner_name: "Alex"\ndata_root: %s/data\nfleet_mode: single\nmachine_id: box1\n%s'
                    % (self.home, extra))

    def run_cos(self, *args):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("CLAUDE_", "CODEX_", "COS_SESSION_")) and k not in ("COS_CONFIG", "COS_DATA_ROOT")}
        env.update(HOME=self.home, COS_NO_OPEN="1")
        return subprocess.run([sys.executable, COS] + list(args), capture_output=True, text=True, env=env)

    def test_owner_active_exits_zero_when_the_owner_typed_recently(self):
        r = self.run_cos("owner-active", "local_coo1", "--owner-at", iso(minutes_before=5), "--now", NOW.isoformat())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("yes, skip this COO", r.stdout)

    def test_owner_active_exits_one_when_the_owner_has_not_typed_in_the_window(self):
        r = self.run_cos("owner-active", "local_coo1", "--owner-at", iso(minutes_before=90), "--now", NOW.isoformat())
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("no", r.stdout)

    def test_owner_active_without_an_owner_time_does_not_skip_the_coo(self):
        r = self.run_cos("owner-active", "local_coo1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("no owner-typed time", r.stdout)

    def test_owner_active_window_comes_from_config(self):
        self.write_config("owner_active_window: 15\n")
        r = self.run_cos("owner-active", "local_coo1", "--owner-at", iso(minutes_before=30), "--now", NOW.isoformat())
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("window 15 min", r.stdout)

    def test_owner_active_window_flag_overrides_config(self):
        self.write_config("owner_active_window: 15\n")
        r = self.run_cos("owner-active", "local_coo1", "--owner-at", iso(minutes_before=30), "--now", NOW.isoformat(),
                         "--window-min", "45")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_owner_active_needs_a_session(self):
        r = self.run_cos("owner-active")
        self.assertEqual(r.returncode, 2)
        self.assertIn("usage: cos owner-active", r.stdout)

    def test_gate_stall_exits_zero_after_the_default_four_hours(self):
        r = self.run_cos("gate", "stall", "--asked-at", iso(hours_before=5), "--now", NOW.isoformat())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("escalate", r.stdout)

    def test_gate_stall_is_not_yet_before_the_default_timeout(self):
        r = self.run_cos("gate", "stall", "--asked-at", iso(hours_before=2), "--now", NOW.isoformat())
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not stalled", r.stdout)

    def test_gate_stall_timeout_comes_from_config(self):
        self.write_config("owner_ask_timeout: 1\n")
        r = self.run_cos("gate", "stall", "--asked-at", iso(hours_before=2), "--now", NOW.isoformat())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("1 h", r.stdout)

    def test_gate_stall_refuses_a_missing_or_unreadable_ask_time(self):
        r = self.run_cos("gate", "stall")
        self.assertEqual(r.returncode, 2)
        r = self.run_cos("gate", "stall", "--asked-at", "soon")
        self.assertEqual(r.returncode, 2)


class QuietModeConfigAndSkillTest(unittest.TestCase):
    def test_both_keys_have_defaults_and_are_documented_in_the_example(self):
        import cosconfig
        self.assertEqual(cosconfig.DEFAULTS["owner_active_window"], 60)
        self.assertEqual(cosconfig.DEFAULTS["owner_ask_timeout"], 4)
        text = open(os.path.join(HERE, "config.example.yaml"), encoding="utf-8").read()
        self.assertIn("owner_active_window: 60", text)
        self.assertIn("owner_ask_timeout: 4", text)

    def test_the_skill_names_the_quiet_mode_commands_and_the_clear_key(self):
        skill = open(os.path.join(HERE, "skills", "chief-of-staff", "SKILL.md"), encoding="utf-8").read()
        for needle in ("cos.py owner-active", "cos.py gate stall", "owner_active_window", "owner_ask_timeout",
                       "clear_at_cos", "Ticks write files only"):
            self.assertIn(needle, skill)

    def test_the_quiet_mode_doc_exists_and_is_linked_from_the_index(self):
        self.assertTrue(os.path.isfile(os.path.join(HERE, "docs", "QUIET-MODE.md")))
        index = open(os.path.join(HERE, "docs", "index.md"), encoding="utf-8").read()
        self.assertIn("QUIET-MODE.md", index)


if __name__ == "__main__":
    unittest.main()
