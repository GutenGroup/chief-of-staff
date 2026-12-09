import os
from pathlib import Path

from deepbrain_base import DeepBrainTestCase

import dbfile
import dblib


class TestFile(DeepBrainTestCase):
    def setUp(self):
        super().setUp()
        self.run_setup(company=["Acme Co", "Beta LLC"])
        self.install_stub_filer()

    def test_filing_files_to_clients_meetings_and_appends_decision(self):
        root = Path(dblib.default_brain_root())
        inbox = root / "Personal" / "Inbox" / "roadmap.md"
        inbox.write_text(
            "Client: Acme Co\nTopic: Roadmap\nType: meetings\nDecision: Chose roadmap\n",
            encoding="utf-8",
        )
        self.age_item(inbox)

        rc = dbfile.run(headless=True)
        self.assertEqual(rc, 0)

        self.assertFalse(inbox.exists())
        self.assertTrue((root / "Personal" / "Archive" / "roadmap.md").exists())
        self.assertTrue(
            (root / "Personal" / "Inbox" / "processed" / "roadmap.md.receipt.md").exists()
        )

        filed = list((root / "Personal" / "Clients" / "Acme Co" / "meetings").glob("*.md"))
        self.assertEqual(len(filed), 1)

        decisions = (root / "Personal" / "DECISIONS.md").read_text(encoding="utf-8")
        self.assertIn("Chose roadmap", decisions)

    def test_company_item_never_lands_in_personal_and_vice_versa(self):
        root = Path(dblib.default_brain_root())

        company_inbox = root / "Acme Co" / "Inbox" / "comp.md"
        company_inbox.write_text(
            "Client: Acme Co\nTopic: comp sync\nType: meetings\nDecision: sync\n",
            encoding="utf-8",
        )
        self.age_item(company_inbox)

        personal_inbox = root / "Personal" / "Inbox" / "pers.md"
        personal_inbox.write_text(
            "Client: Self\nTopic: personal notes\nType: notes\nDecision: note\n",
            encoding="utf-8",
        )
        self.age_item(personal_inbox)

        rc = dbfile.run(headless=True)
        self.assertEqual(rc, 0)

        self.assertTrue(
            list((root / "Acme Co" / "Clients" / "Acme Co" / "meetings").glob("*.md"))
        )
        self.assertFalse(
            list((root / "Personal" / "Clients" / "Acme Co" / "meetings").glob("*.md"))
        )

        self.assertTrue(list((root / "Personal" / "Clients" / "Self" / "notes").glob("*.md")))
        self.assertFalse(
            list((root / "Acme Co" / "Clients" / "Self" / "notes").glob("*.md"))
        )

    def test_filing_retries_max_three_then_failed_note(self):
        root = Path(dblib.default_brain_root())
        bad = root / "Personal" / "Inbox" / "bad.md"
        bad.write_text("FAIL\n", encoding="utf-8")
        self.age_item(bad)

        for i in range(1, 5):
            rc = dbfile.run(headless=True)
            self.assertEqual(rc, 1 if i <= 3 else 0)
            status = dblib.load_status()
            attempts = status.get("file_attempts", {}).get(str(bad), 0)
            failed = (bad.parent / (bad.name + ".failed")).exists()

            if i < 3:
                self.assertEqual(attempts, i)
                self.assertFalse(failed)
            elif i == 3:
                self.assertEqual(attempts, 3)
                self.assertFalse(failed)
            else:
                self.assertEqual(attempts, 3)
                self.assertTrue(failed)

        self.assertTrue(bad.exists())

    def test_failed_claude_run_is_reported_not_called_success(self):
        import io
        from unittest import mock
        stub = self.tmpdir / "login_stub.py"
        stub.write_text("import sys\nprint('Not logged in · Please run /login')\nsys.exit(1)\n", encoding="utf-8")
        root = Path(dblib.default_brain_root())
        inbox = root / "Personal" / "Inbox" / "x.md"
        inbox.write_text("Client: Acme Co\nTopic: t\nType: notes\nDecision: d\n", encoding="utf-8")
        self.age_item(inbox)
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"DEEP_BRAIN_CLAUDE": "python3 " + str(stub)}), mock.patch("sys.stderr", err):
            rc = dbfile.run(headless=True)
        self.assertEqual(rc, 1)
        self.assertIn("Not logged in", err.getvalue())
        self.assertTrue(inbox.exists())
