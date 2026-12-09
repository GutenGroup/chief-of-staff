"""Learned categories, the filing prompt and the information tree."""

from pathlib import Path

from deepbrain_base import DeepBrainTestCase, PLUGIN_ROOT

import dbbuild
import dbfile
import dblib
import dbtree


class TestCategoryRegistry(DeepBrainTestCase):
    def setUp(self):
        super().setUp()
        self.area = self.tmpdir / "Area"
        self.area.mkdir(parents=True)

    def test_normalize_ignores_case_punctuation_and_plural(self):
        self.assertEqual(dbtree.normalize_category("Acme Co"), dbtree.normalize_category("acme-co"))
        self.assertEqual(dbtree.normalize_category("Clients"), dbtree.normalize_category("client"))
        self.assertNotEqual(dbtree.normalize_category("Work"), dbtree.normalize_category("Worker"))

    def test_record_category_is_idempotent_and_reuses_normalized_name(self):
        self.assertTrue(dbtree.record_category(self.area, "Family", "person", "household", since="2026-01-02"))
        self.assertFalse(dbtree.record_category(self.area, "families", "person", "", since="2026-01-03"))
        cats = dbtree.read_categories(self.area)
        self.assertEqual([c["name"] for c in cats], ["Family"])
        self.assertEqual(cats[0]["since"], "2026-01-02")
        self.assertEqual(cats[0]["holds"], "household")
        self.assertEqual(dbtree.find_category(self.area, "FAMILY", "person"), "Family")
        self.assertIsNone(dbtree.find_category(self.area, "Family", "context"))

    def test_record_from_receipt_learns_person_and_context_only(self):
        self.assertEqual(dbtree.record_from_receipt(self.area, "People/Family/mom.md", "2026-01-02"), "Family")
        self.assertEqual(dbtree.record_from_receipt(self.area, "Context/Work/plan.md", "2026-01-02"), "Work")
        self.assertIsNone(dbtree.record_from_receipt(self.area, "Inbox/x.md", "2026-01-02"))
        self.assertIsNone(dbtree.record_from_receipt(self.area, "DECISIONS.md", "2026-01-02"))
        kinds = {(c["name"], c["kind"]) for c in dbtree.read_categories(self.area)}
        self.assertEqual(kinds, {("Family", "person"), ("Work", "context")})

    def test_tree_lists_learned_categories_and_fixed_questions(self):
        empty = dbtree.build_tree_md(self.area, "Area")
        self.assertIn("| What we decided | DECISIONS.md |", empty)
        self.assertIn("People/ (no category yet)", empty)
        dbtree.record_category(self.area, "Family", "person", "household", since="2026-01-02")
        dbtree.record_category(self.area, "Work", "context", "job", since="2026-01-02")
        tree = dbtree.build_tree_md(self.area, "Area")
        self.assertIn("| A person (Family) | People/Family/ |", tree)
        self.assertIn("| A context note (Work) | Context/Work/ |", tree)
        self.assertIn("type: tree", tree)

    def test_folder_listing_uses_category_holds_as_purpose(self):
        dbtree.record_category(self.area, "Family", "person", "household", since="2026-01-02")
        folder = self.area / "People" / "Family"
        folder.mkdir(parents=True)
        (folder / "mom.md").write_text("# Mom\n", encoding="utf-8")
        rows = {rel: (count, purpose) for rel, count, _newest, purpose in dbtree.build_manifest_folders(self.area)}
        self.assertEqual(rows["People/Family"], (1, "household"))
        self.assertIn("People", rows)


class TestBuildWritesTree(DeepBrainTestCase):
    def setUp(self):
        super().setUp()
        self.run_setup(company=["Acme Co"])

    def test_build_writes_tree_manifest_folders_and_links(self):
        root = Path(dblib.default_brain_root())
        area = root / "Personal"
        dbtree.record_category(area, "Family", "person", "household")
        (area / "People" / "Family").mkdir(parents=True)
        (area / "People" / "Family" / "mom.md").write_text("# Mom\n", encoding="utf-8")
        self.assertEqual(dbbuild.run(), 0)

        self.assertTrue((area / "TREE.md").exists())
        manifest = (area / "MANIFEST.md").read_text(encoding="utf-8")
        self.assertIn("## Folders", manifest)
        self.assertIn("| People/Family/ | household | 1 |", manifest)
        self.assertIn("## Files", manifest)
        start = (area / "START_HERE.md").read_text(encoding="utf-8")
        self.assertIn("TREE.md", start)
        self.assertIn("MANIFEST.md", start)

    def test_build_leaves_tree_unchanged_when_nothing_changed(self):
        root = Path(dblib.default_brain_root())
        dbbuild.run()
        before = (root / "Personal" / "TREE.md").read_text(encoding="utf-8")
        dbbuild.run()
        self.assertEqual((root / "Personal" / "TREE.md").read_text(encoding="utf-8"), before)


class TestFilingPrompt(DeepBrainTestCase):
    def test_filing_prompt_teaches_people_context_and_reuse(self):
        text = (PLUGIN_ROOT / "templates" / "deepbrain" / "filing-prompt.md").read_text(encoding="utf-8")
        self.assertIn("_CATEGORIES.md", text)
        self.assertIn("People/<Category>/<Name>.md", text)
        self.assertIn("Context/<Category>/<slug>.md", text)
        self.assertIn("Reuse before create", text)
        self.assertIn("Inbox/", text)

    def test_prompt_lists_learned_categories_for_the_filer(self):
        self.run_setup(company=["Acme Co"])
        area = Path(dblib.default_brain_root()) / "Personal"
        dbtree.record_category(area, "Family", "person", "household")
        item = area / "Inbox" / "x.md"
        item.write_text("Topic: t\n", encoding="utf-8")
        prompt = dbfile._build_prompt("Personal", area, Path(dblib.default_brain_root()), item, "Topic: t\n")
        self.assertIn("LEARNED CATEGORIES", prompt)
        self.assertIn("Family (person)", prompt)

    def test_prompt_with_no_categories_says_none_yet(self):
        self.run_setup(company=["Acme Co"])
        area = Path(dblib.default_brain_root()) / "Personal"
        item = area / "Inbox" / "x.md"
        item.write_text("Topic: t\n", encoding="utf-8")
        prompt = dbfile._build_prompt("Personal", area, Path(dblib.default_brain_root()), item, "Topic: t\n")
        self.assertIn("none yet", prompt)
