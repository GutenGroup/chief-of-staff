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


def line(iso, needs, status="green"):
    """One COO report line, in the format cos_codex and the COO skill write."""
    return "- %s | status: %s | done: x | next: y | needs-owner: %s\n" % (iso, status, needs)


class ReportParsingTest(unittest.TestCase):
    def test_lines_with_an_iso_time_and_needs_owner_are_read_oldest_first(self):
        text = line("2026-12-28T09:00:00Z", "none") + "## a heading\n" + line("2026-12-28T08:00:00Z", "Pay the invoice?")
        got = G.report_entries(text)
        self.assertEqual([n for _, n in got], ["Pay the invoice?", "none"])

    def test_a_needs_owner_value_keeps_its_own_pipes(self):
        got = G.report_entries(line("2026-12-28T08:00:00Z", "Approve the plan? | A: yes | B: later"))
        self.assertEqual(got[0][1], "Approve the plan? | A: yes | B: later")

    def test_lines_without_a_time_or_without_needs_owner_are_skipped(self):
        text = "- done soon | status: green | needs-owner: none\n- 2026-12-28T08:00:00Z | status: green | done: x\n"
        self.assertEqual(G.report_entries(text), [])


class OpenAskTest(unittest.TestCase):
    T1, T2, T3, T4 = ("2026-12-28T0%d:00:00Z" % h for h in (6, 7, 8, 9))

    def entries(self, *rows):
        return G.report_entries("".join(line(t, n) for t, n in rows))

    def test_an_ask_with_nothing_newer_is_open(self):
        ask = G.open_ask(self.entries((self.T1, "Pay the invoice?")))
        self.assertEqual(ask[0].hour, 6)
        self.assertEqual(ask[1], "Pay the invoice?")

    def test_a_newer_none_line_answers_the_ask(self):
        self.assertIsNone(G.open_ask(self.entries((self.T1, "Pay?"), (self.T2, "none"))))

    def test_an_older_none_does_not_answer_a_newer_ask(self):
        ask = G.open_ask(self.entries((self.T1, "none"), (self.T2, "Pay?")))
        self.assertEqual(ask[0].hour, 7)

    def test_the_newest_ask_is_the_one_that_counts(self):
        ask = G.open_ask(self.entries((self.T1, "Old?"), (self.T2, "none"), (self.T3, "New?")))
        self.assertEqual(ask[1], "New?")
        self.assertIsNone(G.open_ask(self.entries((self.T1, "Old?"), (self.T3, "New?"), (self.T4, "none"))))

    def test_owner_activity_after_the_ask_answers_it(self):
        self.assertIsNone(G.open_ask(self.entries((self.T1, "Pay?")), owner_at="2026-12-28T06:30:00Z"))

    def test_owner_activity_before_the_ask_does_not_answer_it(self):
        self.assertIsNotNone(G.open_ask(self.entries((self.T2, "Pay?")), owner_at="2026-12-28T06:30:00Z"))

    def test_no_asks_means_nothing_open(self):
        self.assertIsNone(G.open_ask(self.entries((self.T1, "none"))))
        self.assertIsNone(G.open_ask([]))


class CooAsksTest(unittest.TestCase):
    NOW = datetime.datetime(2026, 12, 28, 12, 0, tzinfo=datetime.timezone.utc)

    def test_each_open_coo_is_listed_oldest_ask_first_with_its_stalled_flag(self):
        reports = {
            "Old": line("2026-12-28T05:00:00Z", "Sign the lease?"),          # 7 h: stalled at 4 h
            "New": line("2026-12-28T11:00:00Z", "Which vendor?"),           # 1 h: waiting
            "Done": line("2026-12-28T05:00:00Z", "Sign?") + line("2026-12-28T06:00:00Z", "none"),
        }
        rows = G.coo_asks(reports, now=self.NOW, timeout_h=4)
        self.assertEqual([(r[0], r[3]) for r in rows], [("Old", True), ("New", False)])

    def test_owner_activity_removes_a_coo_from_the_list(self):
        reports = {"Old": line("2026-12-28T05:00:00Z", "Sign the lease?")}
        self.assertEqual(G.coo_asks(reports, owners={"Old": "2026-12-28T05:30:00Z"}, now=self.NOW, timeout_h=4), [])

    def test_reports_folder_skips_readmes_training_files_and_path_names(self):
        self.assertEqual(G.read_report("../etc"), "")
        self.assertEqual(G.read_report("_coo-training-2026-W52"), "")


class StallReportCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        os.makedirs(os.path.join(self.home, ".claude"))
        self.reports = os.path.join(self.home, "data", "fleet", "coo-reports")
        os.makedirs(self.reports)
        with open(os.path.join(self.home, ".claude", "cos-config.yaml"), "w", encoding="utf-8") as f:
            f.write('owner_name: "Alex"\ndata_root: %s/data\nfleet_mode: single\nmachine_id: box1\n' % self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def write_report(self, project, text):
        with open(os.path.join(self.reports, project + ".md"), "w", encoding="utf-8") as f:
            f.write(text)

    def run_cos(self, *args):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("CLAUDE_", "CODEX_", "COS_SESSION_")) and k not in ("COS_CONFIG", "COS_DATA_ROOT")}
        env.update(HOME=self.home, COS_NO_OPEN="1")
        return subprocess.run([sys.executable, COS] + list(args), capture_output=True, text=True, env=env)

    NOW_ARG = ["--now", NOW.isoformat()]

    def test_gate_stall_by_coo_exits_zero_on_an_old_unanswered_ask(self):
        self.write_report("Acme", line("2026-12-28T06:00:00Z", "Sign the lease?"))
        r = self.run_cos("gate", "stall", "--coo", "Acme", *self.NOW_ARG)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("escalate", r.stdout)

    def test_gate_stall_by_coo_is_not_yet_for_a_recent_ask(self):
        self.write_report("Acme", line("2026-12-28T11:30:00Z", "Sign the lease?"))
        r = self.run_cos("gate", "stall", "--coo", "Acme", *self.NOW_ARG)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_gate_stall_by_coo_is_clear_once_a_newer_line_says_none(self):
        self.write_report("Acme", line("2026-12-28T06:00:00Z", "Sign?") + line("2026-12-28T07:00:00Z", "none"))
        r = self.run_cos("gate", "stall", "--coo", "Acme", *self.NOW_ARG)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("no unanswered", r.stdout)

    def test_gate_stall_by_coo_is_clear_when_the_owner_typed_after_the_ask(self):
        self.write_report("Acme", line("2026-12-28T06:00:00Z", "Sign the lease?"))
        r = self.run_cos("gate", "stall", "--coo", "Acme", "--owner-at", "2026-12-28T08:00:00Z", *self.NOW_ARG)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_gate_stall_by_coo_without_a_report_is_not_stalled(self):
        r = self.run_cos("gate", "stall", "--coo", "Nobody", *self.NOW_ARG)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_gate_stall_by_coo_timeout_comes_from_config(self):
        with open(os.path.join(self.home, ".claude", "cos-config.yaml"), "a", encoding="utf-8") as f:
            f.write("owner_ask_timeout: 1\n")
        self.write_report("Acme", line("2026-12-28T10:00:00Z", "Sign the lease?"))
        r = self.run_cos("gate", "stall", "--coo", "Acme", *self.NOW_ARG)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_stalls_lists_each_open_coo_and_leaves_answered_ones_out(self):
        self.write_report("Acme", line("2026-12-28T06:00:00Z", "Sign the lease?"))
        self.write_report("Beta", line("2026-12-28T11:00:00Z", "Which vendor?"))
        self.write_report("Gamma", line("2026-12-28T06:00:00Z", "Old?") + line("2026-12-28T07:00:00Z", "none"))
        self.write_report("README", line("2026-12-28T06:00:00Z", "not a COO"))
        r = self.run_cos("stalls", *self.NOW_ARG)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Acme: STALLED since 2026-12-28T06:00:00Z", r.stdout)
        self.assertIn("Beta: waiting since 2026-12-28T11:00:00Z", r.stdout)
        self.assertNotIn("Gamma", r.stdout)
        self.assertNotIn("README", r.stdout)

    def test_stalls_respects_owner_activity_passed_per_coo(self):
        self.write_report("Acme", line("2026-12-28T06:00:00Z", "Sign the lease?"))
        r = self.run_cos("stalls", "--owner-at", "Acme=2026-12-28T06:30:00Z", *self.NOW_ARG)
        self.assertIn("no COO has an unanswered ask", r.stdout)

    def test_stalls_with_no_reports_says_so(self):
        r = self.run_cos("stalls", *self.NOW_ARG)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("no COO has an unanswered ask", r.stdout)


if __name__ == "__main__":
    unittest.main()
