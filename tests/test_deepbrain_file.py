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

        filed = list((root / "Personal" / "Context" / "Acme Co").glob("*.md"))
        self.assertEqual(len(filed), 1)
        self.assertFalse((root / "Personal" / "Clients").exists())
        registry = (root / "Personal" / "_CATEGORIES.md").read_text(encoding="utf-8")
        self.assertIn("- Acme Co | kind: context |", registry)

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

        self.assertTrue(list((root / "Acme Co" / "Context" / "Acme Co").glob("*.md")))
        self.assertFalse((root / "Personal" / "Context" / "Acme Co").exists())

        self.assertTrue(list((root / "Personal" / "Context" / "Self").glob("*.md")))
        self.assertFalse((root / "Acme Co" / "Context" / "Self").exists())

    def test_filing_reuses_existing_category_instead_of_creating_one(self):
        root = Path(dblib.default_brain_root())
        area = root / "Personal"
        (area / "_CATEGORIES.md").write_text(
            "---\ntype: categories\nentity: Personal\ntimestamp: 2026-01-01\n---\n"
            "- Acme Co | kind: context | since: 2026-01-01 | holds: client work\n",
            encoding="utf-8",
        )
        inbox = area / "Inbox" / "reuse.md"
        inbox.write_text("Client: Acme Co\nTopic: followup\nType: notes\nDecision: d\n", encoding="utf-8")
        self.age_item(inbox)

        self.assertEqual(dbfile.run(headless=True), 0)

        registry = (area / "_CATEGORIES.md").read_text(encoding="utf-8")
        self.assertEqual(registry.count("Acme Co"), 1)
        self.assertEqual(len(list((area / "Context" / "Acme Co").glob("*.md"))), 1)

    def test_filing_learns_new_person_category(self):
        root = Path(dblib.default_brain_root())
        area = root / "Personal"
        inbox = area / "Inbox" / "mom.md"
        inbox.write_text("Client: Family\nTopic: Mom call\nType: person\nDecision: none\n", encoding="utf-8")
        self.age_item(inbox)

        self.assertEqual(dbfile.run(headless=True), 0)

        self.assertTrue(list((area / "People" / "Family").glob("*.md")))
        registry = (area / "_CATEGORIES.md").read_text(encoding="utf-8")
        self.assertIn("- Family | kind: person |", registry)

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

    def test_multi_receipt_and_json_summary(self):
        import io
        import json
        from contextlib import redirect_stdout
        stub = self.tmpdir / "multi_stub.py"
        stub.write_text(
            "import sys\nfrom pathlib import Path\n"
            "root = Path(sys.argv[0]).parent / 'brain'\n"
            "import os\nroot = Path(os.environ['DB_TEST_ROOT'])\n"
            "(root/'Personal'/'Context'/'Topics').mkdir(parents=True, exist_ok=True)\n"
            "(root/'Personal'/'People'/'Friends').mkdir(parents=True, exist_ok=True)\n"
            "(root/'Personal'/'Context'/'Topics'/'t.md').write_text('x')\n"
            "(root/'Personal'/'People'/'Friends'/'Elena.md').write_text('x')\n"
            "print('FILED: Personal/Context/Topics/t.md')\n"
            "print('FILED: Personal/People/Friends/Elena.md')\n",
            encoding="utf-8",
        )
        root = Path(dblib.default_brain_root())
        inbox = root / "Personal" / "Inbox" / "m.md"
        inbox.write_text("Lunch with Elena about the trip.\n", encoding="utf-8")
        self.age_item(inbox)
        from unittest import mock
        out = io.StringIO()
        env = {"DEEP_BRAIN_CLAUDE": "python3 " + str(stub), "DB_TEST_ROOT": str(root)}
        with mock.patch.dict(os.environ, env), redirect_stdout(out):
            rc = dbfile.run(headless=True, as_json=True)
        self.assertEqual(rc, 0)
        last = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual(last["filed"], 1)
        self.assertEqual(sorted(last["files"]), ["Personal/Context/Topics/t.md", "Personal/People/Friends/Elena.md"])
        cats = (root / "Personal" / "_CATEGORIES.md").read_text(encoding="utf-8")
        self.assertIn("Friends", cats)
        self.assertIn("Topics", cats)
