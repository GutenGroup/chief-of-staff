"""Recalibrate: plan by default, apply moves with a log, never delete or overwrite."""

from pathlib import Path

from deepbrain_base import DeepBrainTestCase

import db
import dblib
import dbrecal
import dbtree


class TestRecalibrate(DeepBrainTestCase):
    def setUp(self):
        super().setUp()
        self.run_setup(company=["Acme Co"])
        self.root = Path(dblib.default_brain_root())
        self.area = self.root / "Personal"
        dbtree.record_category(self.area, "Family", "person", "household", since="2026-01-02")
        dbtree.record_category(self.area, "Work", "context", "job", since="2026-01-02")
        dbtree.record_category(self.area, "Workshop", "context", "courses", since="2026-01-02")
        (self.area / "mom.md").write_text(
            "---\ntype: person\nentity: Mom\ntimestamp: 2026-02-01\n---\n# Mom\nCalled about the Family dinner.\n",
            encoding="utf-8",
        )
        (self.area / "roadmap.md").write_text(
            "---\nentity: Work\ntimestamp: 2026-02-01\n---\n# Roadmap\nWork plan for Q3.\n",
            encoding="utf-8",
        )
        (self.area / "unclear.md").write_text("# Loose thought\nnothing to match here\n", encoding="utf-8")

    def _content_map(self, root):
        out = {}
        for p in Path(root).rglob("*"):
            if p.is_file() and "_TREE" not in p.name:
                out[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8")
        return out

    def test_plan_lists_moves_and_decisions_without_writing(self):
        before = self._content_map(self.root)
        p = dbrecal.plan(self.area, "Personal")
        moves = {(m["src"], m["dst"]) for m in p["moves"]}
        self.assertIn(("mom.md", "People/Family/mom.md"), moves)
        self.assertIn(("roadmap.md", "Context/Work/roadmap.md"), moves)
        self.assertIn("unclear.md", [n["src"] for n in p["needs_decision"]])

        rc, out = self.capture_stdout(dbrecal.run_recalibrate, dblib.load_config(), False)
        self.assertEqual(rc, 0)
        self.assertIn("mom.md -> People/Family/mom.md", out)
        self.assertEqual(self._content_map(self.root), before)
        self.assertFalse((self.area / "RECALIBRATE_LOG.md").exists())

    def test_apply_moves_logs_every_move_and_rebuilds_tree(self):
        before = self._content_map(self.root)
        rc, out = self.capture_stdout(dbrecal.run_recalibrate, dblib.load_config(), True)
        self.assertEqual(rc, 0)

        self.assertFalse((self.area / "mom.md").exists())
        self.assertEqual((self.area / "People" / "Family" / "mom.md").read_text(encoding="utf-8"),
                         before["Personal/mom.md"])
        self.assertTrue((self.area / "Context" / "Work" / "roadmap.md").exists())
        self.assertTrue((self.area / "unclear.md").exists())

        log = (self.area / "RECALIBRATE_LOG.md").read_text(encoding="utf-8")
        self.assertIn("- mom.md -> People/Family/mom.md", log)
        self.assertIn("- roadmap.md -> Context/Work/roadmap.md", log)
        self.assertIn("recalibrate", log)

        tree = (self.area / "TREE.md").read_text(encoding="utf-8")
        self.assertIn("| A person (Family) | People/Family/ |", tree)

    def test_apply_never_deletes_or_overwrites_content(self):
        before = self._content_map(self.root)
        dbrecal.run_recalibrate(dblib.load_config(), True, out=lambda *_: None)
        after = self._content_map(self.root)
        for rel, text in before.items():
            if rel.startswith("Personal/") and rel.endswith(("MANIFEST.md", "START_HERE.md", "TREE.md")):
                continue
            matches = [v for k, v in after.items() if v == text and "RECALIBRATE_LOG" not in k]
            self.assertTrue(matches, f"content of {rel} is gone")

    def test_collision_gets_numbered_suffix_and_original_is_kept(self):
        target = self.area / "People" / "Family"
        target.mkdir(parents=True)
        (target / "mom.md").write_text("# existing mom\n", encoding="utf-8")
        dbrecal.run_recalibrate(dblib.load_config(), True, out=lambda *_: None)
        self.assertEqual((target / "mom.md").read_text(encoding="utf-8"), "# existing mom\n")
        self.assertTrue((target / "mom-2.md").exists())
        self.assertIn("People/Family/mom-2.md", (self.area / "RECALIBRATE_LOG.md").read_text(encoding="utf-8"))

    def test_merge_candidates_are_proposed_not_applied(self):
        p = dbrecal.plan(self.area, "Personal")
        pairs = {(m["from"], m["into"]) for m in p["merges"]}
        self.assertIn(("Work", "Workshop"), pairs)
        rc, out = self.capture_stdout(dbrecal.run_recalibrate, dblib.load_config(), True)
        self.assertIn("Merge proposals (not applied automatically)", out)
        names = [c["name"] for c in dbtree.read_categories(self.area)]
        self.assertIn("Work", names)
        self.assertIn("Workshop", names)

    def test_unclear_note_stays_put(self):
        dbrecal.run_recalibrate(dblib.load_config(), True, out=lambda *_: None)
        self.assertTrue((self.area / "unclear.md").exists())

    def test_recalibrate_cli_plans_by_default_and_applies_with_flag(self):
        out, code = None, None
        rc, out = self.capture_stdout(db.main, ["recalibrate"])
        self.assertEqual(rc, 0)
        self.assertTrue((self.area / "mom.md").exists())
        self.assertIn("=== Personal ===", out)
        rc, _ = self.capture_stdout(db.main, ["recalibrate", "--apply"])
        self.assertEqual(rc, 0)
        self.assertTrue((self.area / "People" / "Family" / "mom.md").exists())

    def test_recalibrate_needs_config(self):
        import shutil
        shutil.rmtree(dblib.config_dir(), ignore_errors=True)
        rc, _ = self.capture_stdout(db.main, ["recalibrate"])
        self.assertEqual(rc, 1)
