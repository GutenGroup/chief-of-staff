"""A second queued request for the same recipient and thread within 10 minutes is skipped (bin/comms.py)."""
import glob
import os
import unittest

from tests.test_comms_ramp import RampTest

LINE = "send someone@example.com one line in thread 0123456789abcdef"


class DedupeTest(RampTest.__bases__[0]):
    setUp, tearDown, run_comms = RampTest.setUp, RampTest.tearDown, RampTest.run_comms

    def queue(self, frm, text, *extra):
        code, out = self.run_comms("queue", "--from", frm, "--to", "Avair", *extra, text)
        self.assertEqual(code, 0, out)
        return out

    def pending(self):
        return glob.glob(os.path.join(self.home, "data", "**", "outbox", "*.md"), recursive=True)

    def test_second_same_recipient_and_thread_is_skipped_and_logged(self):
        self.queue("AI_Advisory", LINE)
        self.assertTrue(self.queue("Consulting", "Ask " + LINE).startswith("DUPLICATE"))
        self.assertEqual(len(self.pending()), 1)
        log = glob.glob(os.path.join(self.home, "data", "**", "LOG.md"), recursive=True)[0]
        self.assertIn("| duplicate |", open(log).read())

    def test_thread_option(self):
        self.queue("A", "hello", "--thread", "t-1")
        self.assertTrue(self.queue("B", "hi", "--thread", "t-1").startswith("DUPLICATE"))

    def test_other_thread_other_person_or_no_thread_still_queue(self):
        self.queue("A", LINE)
        self.queue("B", LINE.replace("0123456789abcdef", "0123456789abcd99"))
        self.queue("C", LINE.replace("someone@", "other@"))
        self.queue("D", "status is green")
        self.queue("E", "status is green")
        self.assertEqual(len(self.pending()), 5)


if __name__ == "__main__":
    unittest.main()
