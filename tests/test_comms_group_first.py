"""Group first: a person target goes to the group channel; a DM needs --private (bin/comms.py)."""
import glob
import os
import unittest

from tests.test_comms_ramp import RampTest


class GroupFirstTest(RampTest.__bases__[0]):
    setUp, tearDown, run_comms = RampTest.setUp, RampTest.tearDown, RampTest.run_comms

    def setUp(self):
        RampTest.setUp(self)
        d = os.path.join(self.home, "data", "Context", "Communication_VP", "comms")
        with open(os.path.join(d, "CONTACTS.md"), "a") as f:
            f.write("- Dee | dee-dm | numbers | group=team-chat\n- Solo | solo-dm | one-off\n")

    def newest(self):
        return open(sorted(glob.glob(os.path.join(self.home, "data", "**", "outbox", "*.md"), recursive=True))[-1]).read()

    def test_person_lands_in_group_channel(self):
        code, out = self.run_comms("queue", "--from", "A", "--to", "Dee", "hello")
        self.assertEqual(code, 0, out)
        top = self.newest().split("\n\n")[0]
        self.assertIn("to: team-chat", top)
        self.assertIn("about: Dee", top)
        self.assertIn("channel: team-chat", top)

    def test_dm_needs_private_and_logs_reason(self):
        code, out = self.run_comms("queue", "--from", "A", "--to", "Dee", "--private", "salary talk", "hello")
        self.assertEqual(code, 0, out)
        top = self.newest().split("\n\n")[0]
        self.assertIn("to: Dee", top)
        self.assertIn("private: salary talk", top)
        log = open(glob.glob(os.path.join(self.home, "data", "**", "LOG.md"), recursive=True)[0]).read()
        self.assertIn("salary talk", log)

    def test_empty_private_reason_is_refused(self):
        code, _ = self.run_comms("queue", "--from", "A", "--to", "Dee", "--private", "", "hello")
        self.assertEqual(code, 2)

    def test_person_without_group_is_held_not_dm(self):
        code, out = self.run_comms("queue", "--from", "A", "--to", "Solo", "hello")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith("HELD"), out)
        self.assertIn("\nheld: ", self.newest())

    def test_channel_target_is_unchanged(self):
        self.run_comms("queue", "--from", "A", "--to", "team-chat", "hello")
        self.assertNotIn("about:", self.newest())


if __name__ == "__main__":
    unittest.main()
