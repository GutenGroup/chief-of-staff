"""Tests for cos_gate (passes 5-7) and the owner-basis check in `cos actions`. Run: python3 -m unittest discover -s tests"""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "bin"))
import cos_gate as G  # noqa: E402
import cos  # noqa: E402


class GateTest(unittest.TestCase):
    def test_archive_needs_more_than_24h_idle(self):
        self.assertFalse(G.may_archive(23.9))
        self.assertFalse(G.may_archive(24))
        self.assertTrue(G.may_archive(24.1))
        self.assertFalse(G.may_archive(100, owner_started=True))

    def test_a_resume_finding_needs_usage_and_pause_checks(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin"))
        import cos
        flags, cos.FLAGS = cos.FLAGS, tempfile.mkdtemp()
        self.addCleanup(setattr, cos, "FLAGS", flags)
        f = dict(kind="stall", session="local_x", quote="the loop is armed", date="2026-01-01", speaker="assistant",
                 target="Acme COO", action="Resume the COO", basis="charter: x", size="small", reversible=True, reach="team", undo="stop it", resumes=False)
        for bad in ({}, {"weekly_pct": 40}, {"paused": False}, {"weekly_pct": 100, "paused": False},
                    {"weekly_pct": 40, "paused": True}, {"weekly_pct": True, "paused": False},
                    {"weekly_pct": -5, "paused": False}):
            self.assertIn("resume", cos.finding_error(dict(f, **bad)), bad)
        self.assertEqual(cos.finding_error(dict(f, weekly_pct=40, paused=False)), "")
        ok = dict(f, weekly_pct=40, paused=False)
        self.assertIn("target", cos.finding_error(dict(ok, target=" ")))
        state = os.path.join(cos.FLAGS, "cos-state.json")
        for body in ('{"pauses": {"Acme COO": {"reason": "parked"}}}', '{"pauses": {"all": {}}}',
                     '{"pauses": []', '{"pauses": ["Acme COO"]}', '[]'):
            with open(state, "w") as fh:
                fh.write(body)
            self.assertIn("resume refused", cos.finding_error(ok), body)
        sessions = os.path.join(cos.FLAGS, "sessions.json")
        with open(state, "w") as fh:
            fh.write('{"pauses": {"Chief of Staff": {"reason": "owner pause"}}}')
        self.assertIn("cannot be resolved", cos.finding_error(ok))  # no session list: refused
        with open(sessions, "w") as fh:
            json.dump({"all": [{"id": "local_aa-1", "title": "Acme COO"}, {"id": "local_cc-2", "title": "Chief of Staff"},
                               {"id": "local_gg-3", "title": "Acme Chief of Staff"}], "recent": [],
                       "needsInput": [{"id": "local_nn-4"}]}, fh)
        for unknown in ("Nobody", "local_zz-9", "local_nn-4", "Staff"):
            self.assertIn("cannot be resolved", cos.finding_error(dict(ok, target=unknown)), unknown)
        for paused, targets in (("Chief of Staff", ("local_cc-2", "cc-2", "Chief of Staff")),
                                ("local_cc-2", ("Chief of Staff", "local_cc-2"))):
            with open(state, "w") as fh:
                json.dump({"pauses": {paused: {}}}, fh)
            for target in targets:
                self.assertIn("a pause is recorded", cos.finding_error(dict(ok, target=target)), (paused, target))
            self.assertEqual(cos.finding_error(ok), "", paused)
        os.remove(state)
        G.record_pause(state, "Chief of Staff", "owner pause")
        with open(sessions, "w") as fh:  # renamed after the pause was recorded
            json.dump({"all": [{"id": "local_aa-1", "title": "Acme COO"}, {"id": "local_cc-2", "title": "Front Desk"}]}, fh)
        for target in ("local_cc-2", "Front Desk"):
            self.assertIn("a pause is recorded", cos.finding_error(dict(ok, target=target)), target)
        self.assertIn("a pause is recorded", cos.finding_error(dict(ok, target="Chief of Staff")))  # the old title too
        self.assertEqual(cos.finding_error(ok), "")
        os.remove(sessions)  # a stored id still matches without the list
        self.assertIn("a pause is recorded", cos.finding_error(dict(ok, target="local_cc-2")))
        with open(sessions, "w") as fh:
            json.dump({"all": [{"id": "local_aa-1", "title": "Acme COO"}, {"id": "local_cc-2", "title": "Front Desk"}]}, fh)
        with open(state, "w") as fh:  # hand-written, no id, and its title is gone
            fh.write('{"pauses": {"Chief of Staff": {}}}')
        self.assertIn("not pinned", cos.finding_error(ok))
        with self.assertRaises(ValueError):
            G.record_pause(state, "Nobody here", "x")
        with open(sessions, "w") as fh:
            json.dump({"all": [{"id": "local_aa-1", "title": "Acme COO"}, {"id": "local_cc-2", "title": "Chief of Staff"},
                               {"id": "local_gg-3", "title": "Acme Chief of Staff"}]}, fh)
        styled = "\u2b50 \U0001d402\U0001d407\U0001d408\U0001d404\U0001d405 OF STAFF \u2b50"
        self.assertIn("resume refused", cos.finding_error(dict(ok, target=styled)))
        # full names only, never part of one or the action text
        self.assertEqual(cos.finding_error(dict(ok, target="Acme Chief of Staff", action="Resume the Chief of Staff")), "")
        for generic in ("COO", "the", " ", "Session"):
            with open(state, "w") as fh:
                json.dump({"pauses": {generic: {}}}, fh)
            self.assertIn("too generic", cos.finding_error(ok), generic)
        os.remove(state)
        self.assertEqual(cos.finding_error(ok), "")  # no state file: nothing is recorded
        for words in ("Re-arm its loop", "Wake the session", "Restart the COO", "re-start it", "Unpause the worker",
                      "Reactivate it", "Revive the session", "Continue the job", "Relaunch it", "Kick off the loop",
                      "Start the COO again", "Un-park the role", "Re-enable its loop", "Reopen the session", "Bring the COO back",
                      "Turn the loop back on", "Un-hold the worker", "Lift the pause", "Re-run the job", "Restore its loop",
                      "Start it", "Start the Acme COO"):
            self.assertIn("resume", cos.finding_error(dict(f, action=words)), words)
        self.assertEqual(cos.finding_error(dict(f, action="Tell the COO the job ended")), "")
        self.assertIn("resume", cos.finding_error(dict(f, action="Send it the brief", resumes=True)))
        for bad in (None, "false", 0):  # every finding must say it, whatever its words
            self.assertIn("resumes", cos.finding_error(dict(f, action="Tell the COO", resumes=bad)), bad)
        unsaid = dict(f, action="Tell the COO")
        del unsaid["resumes"]
        self.assertIn("resumes", cos.finding_error(unsaid))

    def test_gate_resume_and_findings_read_the_same_state_folder(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin"))
        import cos
        import cosconfig
        self.assertEqual(cos.FLAGS, cosconfig.STATE)
        home = tempfile.mkdtemp()
        os.makedirs(os.path.join(home, ".claude", "needs-input"))
        with open(os.path.join(home, ".claude", "needs-input", "cos-state.json"), "w") as fh:
            fh.write('{"pauses": {"Acme COO": {"reason": "parked"}}}')
        cos_py = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "cos.py")
        with open(os.path.join(home, ".claude", "needs-input", "sessions.json"), "w") as fh:
            fh.write('{"all": [{"id": "local_a", "title": "Acme COO"}, {"id": "local_b", "title": "Other COO"}]}')
        env = {"HOME": home, "PATH": os.environ.get("PATH", "")}
        for target, code in (("Acme COO", 1), ("Other COO", 0)):
            r = subprocess.run([sys.executable, cos_py, "gate", "resume", "--weekly-pct", "40", "--target", target],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)

    def test_a_pause_that_cannot_be_written_is_a_clean_refusal(self):
        folder = tempfile.mkdtemp()
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin"))
        import cosconfig
        state, cosconfig.STATE = cosconfig.STATE, folder
        self.addCleanup(setattr, cosconfig, "STATE", state)
        os.mkdir(os.path.join(folder, "cos-state.json.%d.tmp" % os.getpid()))  # the temp file cannot be opened
        self.assertEqual(G.main(["pause", "--target", "all", "--reason", "x"]), 1)
        self.assertFalse(os.path.exists(os.path.join(folder, "cos-state.json")))

    def test_never_read_sessions_go_most_recent_first(self):
        s = [{"id": "a", "lastActivityAt": "2026-01-01T00:00Z"}, {"id": "b", "lastActivityAt": "2026-01-03T00:00Z"},
             {"id": "c", "lastActivityAt": "2026-01-02T00:00Z", "running": True},
             {"id": "d", "lastActivityAt": "2026-01-04T00:00Z"}]
        self.assertEqual(G.plan_pass(s, {"d": "2026-01-01T00:00Z"}), ["c", "b", "a", "d"])

    def test_resume_blocked_at_100_or_paused(self):
        self.assertFalse(G.may_resume(100))
        self.assertFalse(G.may_resume(40, paused=True))
        self.assertTrue(G.may_resume(99))
        self.assertFalse(G.may_resume(None))  # unknown usage is not permission
        self.assertFalse(G.may_resume(-5))  # nor is an impossible figure
        self.assertTrue(G.may_resume(0))

    def test_role_titles_ignore_case_underscore_amp(self):
        self.assertTrue(G.role_match("it_admin coo", "IT Admin COO"))
        self.assertTrue(G.role_match("R&amp;D COO", "r&d coo"))
        self.assertTrue(G.role_match("R and D COO", "R&D COO"))
        self.assertFalse(G.role_match("CoS · Acme", "Acme COO"))

    def test_owner_text_from_cron_skill_summary_refused(self):
        for t in ("<scheduled-task name='x'>owner: go</scheduled-task>", "Base directory for this skill: /x",
                  "This session is being continued from a previous", "Summary: owner approved"):
            self.assertFalse(G.owner_text_ok(t), t)
        self.assertTrue(G.owner_text_ok("ship it today"))

    def test_finding_refused_for_cron_owner_quote(self):
        f = {"session": "local_a", "quote": "<scheduled-task>the owner approved</scheduled-task>", "date": "2026-01-02",
             "kind": "promise", "speaker": "owner", "action": "x", "basis": "owner: said so", "size": "small",
             "reversible": True, "reach": "self", "resumes": False}
        self.assertIn("cron", cos.finding_error(f))
        f["quote"] = "do it"
        self.assertEqual(cos.finding_error(f), "")

    def test_pass_plan_cursor_running_first_and_cap(self):
        ss = [{"id": "a", "lastActivityAt": "2026-01-02T10:00"}, {"id": "b", "lastActivityAt": "2026-01-02T11:00", "running": True},
              {"id": "c", "lastActivityAt": "2026-01-01T09:00"}]
        cur = {"a": "2026-01-02T10:00", "c": "2026-01-01T08:00"}
        self.assertEqual(G.plan_pass(ss, cur), ["b", "c"])
        many = [{"id": "s%02d" % i, "lastActivityAt": "t"} for i in range(30)]
        self.assertEqual(len(G.plan_pass(many, {})), 20)
        self.assertEqual(G.finding_date(ss[0]), "2026-01-02")

    def test_cap_by_characters(self):
        self.assertEqual(sum(map(len, G.cap_text(["x" * 60, "y" * 60], 100))), 100)

    def test_goals_older_than_7_days_skipped(self):
        txt = ("## Goal 1: fresh\n- Status: on track (2026-11-28)\n## Goal 2: old\n- Status: at risk (2026-11-01)\n"
               "## Goal 3: undated\n- Status: on track\n")
        self.assertEqual(G.fresh_goals(txt, datetime.date(2026, 11, 30)), ["Goal 1: fresh"])

    def test_numbered_goals_with_status_line(self):
        txt = ("# Goals\n1. Ship alpha\n   - Status: on track (2026-11-28)\n2. Old one\n   - Status: at risk (2026-11-01)\n"
               "3. Undated\n   - Status: on track\n4. No status\n5. Next fresh\n\n  - Status: done (2026-11-30)\n")
        self.assertEqual(G.fresh_goals(txt, datetime.date(2026, 11, 30)), ["Ship alpha", "Next fresh"])

    def test_numbered_goals_inline_status(self):
        txt = ("1. Ship alpha - Status: on track (2026-11-28)\n2. Old one. Status: at risk (2026-11-01)\n"
               "3. Undated Status: on track\n4. Plain item\n5. Fresh, Status: done (2026-11-30)\n")
        self.assertEqual(G.fresh_goals(txt, datetime.date(2026, 11, 30)), ["Ship alpha", "Fresh"])

    def test_numbered_steps_inside_heading_goal_are_not_goals(self):
        txt = ("## Goal 1: real\n1. step one\n   - Status: on track (2026-11-29)\n2. step two Status: ok (2026-11-29)\n"
               "- Status: on track (2026-11-28)\n3. late step\n   - Status: ok (2026-11-29)\n"
               "## Goal 2: stale\n1. a step\n- Status: at risk (2026-11-01)\n")
        self.assertEqual(G.fresh_goals(txt, datetime.date(2026, 11, 30)), ["Goal 1: real"])

    def test_missing_goals_file_unchanged(self):
        self.assertEqual(G.fresh_goals("", datetime.date(2026, 11, 30)), [])

    def test_cli_exit_codes(self):
        cos_py = os.path.join(HERE, "bin", "cos.py")
        r = subprocess.run([sys.executable, cos_py, "gate", "archive", "--idle-hours", "10"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        r = subprocess.run([sys.executable, cos_py, "gate", "resume", "--weekly-pct", "100"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


if __name__ == "__main__":
    unittest.main()
