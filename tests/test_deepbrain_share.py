from pathlib import Path

from deepbrain_base import DeepBrainTestCase

import dbshare
import dblib


class TestShare(DeepBrainTestCase):
    def setUp(self):
        super().setUp()
        self.run_setup(company=["Acme Co"])

    def test_share_refuses_without_approved(self):
        root = Path(dblib.default_brain_root())
        src = root / "Personal" / "Notes" / "idea.md"
        dblib.write_frontmatter(
            src,
            {"type": "note", "entity": "Alex", "timestamp": "2024-01-01"},
            "# Idea\n",
        )

        rc = dbshare.run(
            self.make_args(file=str(src), company="Acme Co", approved=False)
        )
        self.assertEqual(rc, 1)

    def test_share_refuses_non_personal_source(self):
        root = Path(dblib.default_brain_root())
        src = root / "Acme Co" / "Notes" / "secret.md"
        src.parent.mkdir(parents=True, exist_ok=True)
        dblib.write_frontmatter(
            src,
            {"type": "note", "entity": "Acme Co", "timestamp": "2024-01-01"},
            "# Secret\n",
        )

        rc = dbshare.run(
            self.make_args(file=str(src), company="Acme Co", approved=True)
        )
        self.assertEqual(rc, 1)

    def test_share_copies_to_company_inbox_and_records_decision(self):
        root = Path(dblib.default_brain_root())
        src = root / "Personal" / "Notes" / "idea.md"
        dblib.write_frontmatter(
            src,
            {"type": "note", "entity": "Alex", "timestamp": "2024-01-01"},
            "# Idea\n",
        )

        rc = dbshare.run(
            self.make_args(file=str(src), company="Acme Co", approved=True)
        )
        self.assertEqual(rc, 0)

        dest = root / "Acme Co" / "Inbox" / "idea.md"
        self.assertTrue(dest.exists())
        dest_text = dest.read_text(encoding="utf-8")
        self.assertIn("shared_from:", dest_text)
        self.assertIn("shared_on:", dest_text)

        decisions = (root / "Personal" / "DECISIONS.md").read_text(encoding="utf-8")
        self.assertIn("Shared 'idea.md' with Acme Co", decisions)
