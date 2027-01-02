"""Tests for the accountability chart (bin/cos_seat.py), `cos seat`, `cos gate seat` and the lesson check (scratch HOME).
The fixture company is invented. Run: python3 -m unittest discover -s tests"""
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COS = os.path.join(HERE, "bin", "cos.py")
CHART = "ACCOUNTABILITY_CHART.md"

# A hand-written chart for an invented company: a custom COO seat and deals put on the COO by the owner.
FIXTURE = """# Accountability chart

### Owner
- Direction for Northwind Goods.
- The legal and money clicks only the owner can make.

### Harbor COO
- The harbor warehouse, end to end.
- Deals: which deals are pursued and what happens next on each.
"""


class SeatTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        os.makedirs(os.path.join(self.home, ".claude", "needs-input"))
        self.data = os.path.join(self.home, "data")
        self.cfg = os.path.join(self.home, ".claude", "cos-config.yaml")
        self.write_cfg('owner_name: "Sam"\ndata_root: %s\n' % self.data)

    def tearDown(self):
        self.tmp.cleanup()

    def write_cfg(self, text):
        with open(self.cfg, "w") as f:
            f.write(text)

    def cos(self, *args, ok=True, script=COS):
        e = dict(os.environ, HOME=self.home, COS_NO_LAUNCHD="1", COS_NO_OPEN="1")
        for k in ("COS_CONFIG", "COS_DATA_ROOT", "COS_STATE_DIR", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
            e.pop(k, None)
        r = subprocess.run([sys.executable, script] + list(args), capture_output=True, text=True, env=e, timeout=60)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def chart(self):
        return open(os.path.join(self.data, CHART), encoding="utf-8").read()

    def test_visionary_owner_gets_integrator_ceo(self):
        self.cos("seat", "owner-type", "visionary")
        ceo = self.cos("seat", "show", "CEO").stdout
        self.assertIn("The plan: a few goals, each with one owner.", ceo)
        self.assertIn("The weekly check of the goals and the numbers.", ceo)
        self.assertIn("fix it when the goal is behind", ceo)
        owner = self.cos("seat", "show", "Owner").stdout
        self.assertIn("Where the company is heading", owner)
        self.assertIn("New ideas and new opportunities", owner)
        self.assertIn("important outside relationships", owner)
        self.assertNotIn("weekly check", owner)
        self.assertIn("owner type: visionary (CEO seat: integrator)", self.cos("status").stdout)

    def test_integrator_owner_gets_visionary_ceo(self):
        self.cos("seat", "owner-type", "integrator")
        ceo = self.cos("seat", "show", "CEO").stdout
        self.assertIn("Where the company is heading", ceo)
        self.assertIn("New ideas and new opportunities", ceo)
        self.assertIn("important outside relationships", ceo)
        self.assertNotIn("weekly check", ceo)
        owner = self.cos("seat", "show", "Owner").stdout
        self.assertIn("The plan: a few goals, each with one owner.", owner)
        self.assertIn("The weekly check of the goals and the numbers.", owner)
        self.assertIn("owner type: integrator (CEO seat: visionary)", self.cos("status").stdout)

    def test_writes_keep_the_file_mode(self):
        self.cos("seat", "owner-type", "visionary")
        chart = os.path.join(self.data, CHART)
        os.chmod(chart, 0o600)
        os.chmod(self.cfg, 0o600)
        self.cos("seat", "add", "Owner", "Hiring")
        self.cos("seat", "owner-type", "integrator")
        self.assertEqual(os.stat(chart).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.cfg).st_mode & 0o777, 0o600)

    def test_non_utf8_chart_is_reported_and_left_alone(self):
        self.cos("seat", "owner-type", "visionary")
        chart = os.path.join(self.data, CHART)
        raw = b"### Owner\n- Direction \xff\xfe\n"
        with open(chart, "wb") as f:
            f.write(raw)
        show = self.cos("seat", "show", ok=False)
        self.assertEqual(show.returncode, 1)
        self.assertIn("chart unreadable", show.stdout)
        gate = self.cos("gate", "seat", "Harbor COO", "ask the CEO to approve the release", ok=False)
        self.assertEqual(gate.returncode, 1)
        self.assertIn("refused", gate.stdout)
        for r in (show, gate, self.cos("seat", "owner-type", "integrator", ok=False),
                  self.cos("seat", "add", "Owner", "Hiring", ok=False)):
            self.assertNotIn("Traceback", r.stdout + r.stderr)
        with open(chart, "rb") as f:
            self.assertEqual(f.read(), raw)

    def test_skipping_means_no_ceo_seat_and_nothing_changes(self):
        before = open(self.cfg).read()
        self.assertIn("owner type: unset (question pending", self.cos("status").stdout)
        r = self.cos("seat", "show", "CEO", ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("### CEO", self.chart())
        self.assertNotIn("### Owner", self.chart())
        for seat in ("Chief of Staff", "Production VP", "Communication VP", "COO"):
            self.assertIn("### " + seat, self.chart())
        self.cos("seat", "owner-type", "none")
        self.assertNotIn("### CEO", self.chart())
        self.cos("seat", "asked")
        self.assertIn("unset (asked ", self.cos("status").stdout)
        self.assertEqual(open(self.cfg).read().replace("owner_type: unset\n", ""), before)

    def test_existing_install_is_pending_until_answered(self):
        self.write_cfg('owner_name: "Sam"\ndata_root: %s\nprojects:\n  - Harbor\nautonomy: on\n' % self.data)
        self.cos("init")
        self.assertNotIn("### CEO", self.chart())
        out = self.cos("status").stdout
        self.assertIn("question pending", out)
        self.assertIn("projects: Harbor", out)
        self.cos("seat", "owner-type", "integrator")
        self.assertIn("### CEO", self.chart())
        cfg = open(self.cfg).read()
        self.assertIn("projects:\n  - Harbor", cfg)
        self.assertIn("autonomy: on", cfg)

    def test_every_default_seat_has_three_to_five_bullets(self):
        self.cos("seat", "owner-type", "visionary")
        for seat in ("Owner", "CEO", "Chief of Staff", "Production VP", "Communication VP", "COO"):
            n = len(re.findall(r"^\d+\. ", self.cos("seat", "show", seat).stdout, re.M))
            self.assertTrue(3 <= n <= 5, (seat, n))
        cos = self.cos("seat", "show", "Chief of Staff").stdout
        for w in ("Problems between seats", "owner's desk", "owner's orders"):
            self.assertIn(w, cos)

    def test_edits_survive_reinstall_and_update(self):
        self.cos("seat", "owner-type", "visionary")
        self.cos("seat", "add", "CEO", "Weekly note to the owner.")
        self.cos("seat", "remove", "Chief of Staff", "stalls")
        edited = self.chart()
        self.assertIn("Weekly note to the owner.", edited)
        # what an update does: init and seed again, and install.sh again
        self.cos("init")
        self.cos("seat", "seed")
        self.cos("seat", "show", "CEO")
        self.assertEqual(self.chart(), edited)
        e = dict(os.environ, HOME=self.home, COS_NO_LAUNCHD="1", COS_NO_KNOWLEDGE_TEST="1")
        for k in ("COS_CONFIG", "COS_DATA_ROOT", "COS_STATE_DIR"):
            e.pop(k, None)
        r = subprocess.run(["bash", os.path.join(HERE, "install.sh"), "--yes", "--no-settings"], capture_output=True, text=True, env=e, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.chart(), edited)

    def test_a_missing_seat_is_added_but_a_hand_written_one_is_kept(self):
        os.makedirs(self.data)
        with open(os.path.join(self.data, CHART), "w") as f:
            f.write(FIXTURE)
        self.cos("seat", "seed")
        text = self.chart()
        self.assertIn("- The harbor warehouse, end to end.", text)
        self.assertIn("- Direction for Northwind Goods.", text)
        self.assertIn("### Chief of Staff", text)
        self.assertNotIn("### CEO", text)
        self.assertIn("The harbor warehouse", self.cos("seat", "show", "Harbor COO").stdout)
        self.assertNotIn("harbor", self.cos("seat", "show", "Other COO").stdout)
        self.assertIn("Deals:", self.cos("seat", "show", "Harbor COO").stdout)

    def test_changing_the_answer_keeps_an_edited_ceo_section(self):
        self.cos("seat", "owner-type", "visionary")
        self.cos("seat", "add", "CEO", "A line the owner wrote.")
        r = self.cos("seat", "owner-type", "integrator")
        self.assertIn("CEO section was edited: left as it is", r.stdout)
        self.assertIn("A line the owner wrote.", self.cos("seat", "show", "CEO").stdout)
        self.assertIn("weekly check", self.cos("seat", "show", "CEO").stdout)   # still the first answer's list
        self.assertIn("The weekly check", self.cos("seat", "show", "Owner").stdout)   # the unedited owner section follows the answer

    def test_cofounders_are_stored_by_name_in_config(self):
        self.cos("seat", "cofounder", "add", "Robin", "integrator")
        self.cos("seat", "cofounder", "add", "Kai", "visionary")
        self.assertIn("co-founders: Robin (integrator); Kai (visionary)", self.cos("status").stdout)
        self.cos("seat", "cofounder", "remove", "Robin")
        self.assertNotIn("Robin", open(self.cfg).read())
        self.assertIn("Kai (visionary)", open(self.cfg).read())
        self.assertIn('owner_name: "Sam"', open(self.cfg).read())

    def test_deals_is_open_and_a_move_is_logged(self):
        self.cos("seat", "owner-type", "visionary")
        self.assertNotIn("Deals", self.cos("seat", "show", "CEO").stdout)
        self.cos("seat", "add", "COO", "deals")
        self.assertIn("Deals: which deals", self.cos("seat", "show", "COO").stdout)
        self.cos("seat", "move", "COO", "Chief of Staff", "deals")
        self.assertNotIn("Deals", self.cos("seat", "show", "COO").stdout)
        self.assertIn("Deals", self.cos("seat", "show", "Chief of Staff").stdout)
        log = open(os.path.join(self.data, "DECISIONS.md")).read()
        self.assertRegex(log, r"accountability moved from COO to Chief of Staff: Deals")

    def test_gate_refuses_an_approval_ask_to_the_ceo_and_names_the_seat(self):
        self.cos("seat", "owner-type", "integrator")
        r = self.cos("gate", "seat", "Harbor COO", "ask the CEO to approve the release", ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("refused", r.stdout)
        self.assertIn("product COO", r.stdout)
        self.assertIn("Communication VP", self.cos("gate", "seat", "Harbor COO", "ask the CEO to approve the text to the supplier", ok=False).stdout)
        self.assertIn("[money]", self.cos("gate", "seat", "Harbor COO", "get the CEO to sign off the purchase", ok=False).stdout)
        self.assertEqual(self.cos("gate", "seat", "Harbor COO", "send the CEO the weekly numbers").returncode, 0)
        self.assertEqual(self.cos("gate", "seat", "Harbor COO", "approve the release myself").returncode, 0)

    def test_gate_allows_what_the_owner_put_on_the_ceo_list(self):
        self.cos("seat", "owner-type", "integrator")
        self.cos("seat", "add", "CEO", "Approves each release.")
        self.assertEqual(self.cos("gate", "seat", "Harbor COO", "ask the CEO to approve the release").returncode, 0)

    def test_lesson_check_catches_an_approval_ask_to_the_ceo(self):
        sys.path.insert(0, os.path.join(HERE, "bin"))
        src = open(os.path.join(HERE, "bin", "coo_onboard.py"), encoding="utf-8").read()
        m = re.search(r"CHECK ask-ceo-approval[^\n]*?forbid /(.+?)/ \|", src)
        self.assertIsNotNone(m)
        rx = re.compile(m.group(1).replace("\\\\", "\\").replace("{{", "{").replace("}}", "}"))
        self.assertTrue(rx.search("Asked the CEO to approve the release of the fix."))
        self.assertTrue(rx.search("waiting for the CEO to sign off"))
        self.assertFalse(rx.search("Sent the CEO the weekly numbers."))

    def test_editions_carry_the_chart(self):
        for p in ("directory/bin/cos_seat.py", "cloud/scripts/cos_seat.py", "commands/seat.md", "directory/commands/seat.md"):
            self.assertTrue(os.path.exists(os.path.join(HERE, p)), p)
        for s in ("ceo", "chief-of-staff", "production-vp", "communication-vp", "project-coo"):
            self.assertIn("seat show", open(os.path.join(HERE, "skills", s, "SKILL.md"), encoding="utf-8").read(), s)


if __name__ == "__main__":
    unittest.main()
