from datetime import datetime, timezone
from pathlib import Path

from deepbrain_base import DeepBrainTestCase

import dbbuild
import dbsearch
import dblib


class TestBuildSearch(DeepBrainTestCase):
    def setUp(self):
        super().setUp()
        self.run_setup(company=["Acme Co", "Beta LLC"])

    def test_build_generates_manifest_and_start_here(self):
        self.assertEqual(dbbuild.run(), 0)

        root = Path(dblib.default_brain_root())
        for area in (root / "Personal", root / "Acme Co", root / "Beta LLC"):
            self.assertTrue((area / "MANIFEST.md").exists())
            self.assertTrue((area / "START_HERE.md").exists())

        manifest = (root / "Personal" / "MANIFEST.md").read_text(encoding="utf-8")
        self.assertIn("welcome-note.md", manifest)

        start = (root / "Personal" / "START_HERE.md").read_text(encoding="utf-8")
        self.assertNotIn("North star", start)
        self.assertIn("Inbox:", start)

    def test_build_idempotent(self):
        self.assertEqual(dbbuild.run(), 0)
        self.assertEqual(dbbuild.run(), 0)
        root = Path(dblib.default_brain_root())
        self.assertTrue((root / "Personal" / "MANIFEST.md").exists())
        self.assertTrue((root / "Personal" / "START_HERE.md").exists())

    def test_search_finds_a_decision(self):
        root = Path(dblib.default_brain_root())
        dec = root / "Personal" / "DECISIONS.md"
        fm, body = dblib.read_frontmatter(dec)
        new_body = "- 2024-01-15: Budget approval for Q1. Why: planning.\n" + body
        dblib.write_frontmatter(dec, fm, new_body)

        results = dbsearch.search("budget approval", limit=5)
        self.assertTrue(any("DECISIONS.md" in rel for rel, _, _ in results))
        self.assertTrue(any("Budget approval" in line for _, line, _ in results))

    def test_search_limit(self):
        root = Path(dblib.default_brain_root())
        people = root / "Personal" / "People"
        people.mkdir(parents=True, exist_ok=True)
        for i in range(5):
            p = people / f"person-{i}.md"
            dblib.write_frontmatter(
                p,
                {"type": "person", "entity": f"Person {i}", "timestamp": "2024-01-01"},
                f"# Person {i}\n\nroadmap planning detail.\n",
            )

        results = dbsearch.search("roadmap planning", limit=2)
        self.assertEqual(len(results), 2)

    def test_build_shows_stale_warning(self):
        old = (datetime.now(timezone.utc) - __import__("datetime").timedelta(minutes=120)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        status = dblib.load_status()
        status["last_filing"] = old
        dblib.save_status(status)

        self.assertEqual(dbbuild.run(), 0)

        root = Path(dblib.default_brain_root())
        start = (root / "Personal" / "START_HERE.md").read_text(encoding="utf-8")
        self.assertIn("stale", start.lower())
