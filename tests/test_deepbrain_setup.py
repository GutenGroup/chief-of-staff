import os
from pathlib import Path
from unittest import mock

from deepbrain_base import DeepBrainTestCase

import dblib


class TestSetup(DeepBrainTestCase):
    def test_plan_changes_nothing(self):
        rc = self.run_plan()
        self.assertEqual(rc, 0)

        root = Path(dblib.default_brain_root())
        self.assertFalse(root.exists())
        self.assertFalse(dblib.config_dir().exists())
        self.assertFalse((self.home / ".claude").exists())

    def test_plan_includes_cos_config_link_when_present(self):
        cos_dir = self.home / ".claude"
        cos_dir.mkdir(parents=True, exist_ok=True)
        (cos_dir / "cos-config.yaml").write_text("data_root: /old\n", encoding="utf-8")

        rc, out = self.capture_stdout(self.run_plan)
        self.assertEqual(rc, 0)
        self.assertIn("cos-config.yaml", out)

    def test_plan_shows_flags_and_diff(self):
        rc, out = self.capture_stdout(self.run_plan, company=["Acme Co"], claude_md=True)
        self.assertEqual(rc, 0)
        self.assertIn("Hooks:", out)
        self.assertIn("LaunchAgents:", out)
        self.assertIn("CLAUDE.md block:", out)
        self.assertIn("--- CLAUDE.md", out)
        self.assertIn("Nothing is written", out)

    def test_setup_builds_tree_for_personal_and_two_companies(self):
        rc = self.run_setup(company=["Acme Co", "Beta LLC"], claude_md=True)
        self.assertEqual(rc, 0)

        root = Path(dblib.default_brain_root())
        self.assertTrue((root / "Personal").is_dir())
        self.assertTrue((root / "Acme Co").is_dir())
        self.assertTrue((root / "Beta LLC").is_dir())

        self.assertTrue((root / "Personal" / "RULES.md").exists())
        self.assertFalse((root / "Personal" / "NORTH_STAR.md").exists())
        self.assertTrue((root / "Personal" / "DECISIONS.md").exists())

        for company in ("Acme Co", "Beta LLC"):
            area = root / company
            self.assertTrue((area / "RULES.md").exists())
            self.assertTrue((area / "DECISIONS.md").exists())
            self.assertFalse((area / "Templates").exists())
            self.assertFalse((area / "Clients").exists())
            self.assertFalse((area / "People").exists())
            self.assertFalse((area / "Context").exists())

        cfg = dblib.load_config()
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg["owner"], "Alex")
        self.assertEqual([c["name"] for c in cfg["companies"]], ["Acme Co", "Beta LLC"])
        self.assertEqual(Path(cfg["companies"][0]["dir"]), root / "Acme Co")

        self.assertTrue(dblib.plugin_symlink().is_symlink())
        self.assertEqual(dblib.plugin_symlink().resolve(), dblib.plugin_root())

        claude_md = self.home / ".claude" / "CLAUDE.md"
        self.assertTrue(claude_md.exists())
        self.assertIn("<!-- deep-brain:begin -->", claude_md.read_text(encoding="utf-8"))

    def test_personal_top_level_exact(self):
        self.run_setup(company=["Acme Co"])
        root = Path(dblib.default_brain_root())
        personal = root / "Personal"
        expected = {
            "START_HERE.md",
            "MANIFEST.md",
            "RULES.md",
            "DECISIONS.md",
            "TREE.md",
            "Inbox",
        }
        actual = {p.name for p in personal.iterdir()}
        self.assertFalse((personal / "Archive").exists())
        self.assertTrue((personal / "Inbox" / "processed" / "welcome-note.md").exists())
        self.assertEqual(actual, expected)
        self.assertFalse((personal / "Clients").exists())
        self.assertFalse((personal / "Projects").exists())
        self.assertFalse((personal / "Templates").exists())
        self.assertFalse((personal / "People").exists())
        self.assertFalse((personal / "Context").exists())

    def test_company_top_level_exact(self):
        self.run_setup(company=["Acme Co"])
        root = Path(dblib.default_brain_root())
        company = root / "Acme Co"
        expected = {
            "START_HERE.md",
            "MANIFEST.md",
            "RULES.md",
            "DECISIONS.md",
            "TREE.md",
            "Inbox",
        }
        actual = {p.name for p in company.iterdir()}
        self.assertFalse((company / "Archive").exists())
        self.assertEqual(actual, expected)

    def test_setup_seeds_no_categories_and_is_idempotent(self):
        self.run_setup(company=["Acme Co", "Beta LLC"])
        root = Path(dblib.default_brain_root())
        generated = {"START_HERE.md", "MANIFEST.md", "TREE.md"}
        before = self.snapshot_tree(root, ignore_names=generated)
        rc = self.run_setup(company=["Acme Co", "Beta LLC"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.snapshot_tree(root, ignore_names=generated), before)
        for area in (root / "Personal", root / "Acme Co", root / "Beta LLC"):
            self.assertFalse((area / "_CATEGORIES.md").exists())
            self.assertFalse((area / "People").exists())
            self.assertFalse((area / "Context").exists())
    def test_setup_idempotent(self):
        self.run_setup(company=["Acme Co", "Beta LLC"])
        root = Path(dblib.default_brain_root())
        before = self.snapshot_tree(root, ignore_names={"MANIFEST.md", "START_HERE.md"})

        self.run_setup(company=["Acme Co", "Beta LLC"])
        after = self.snapshot_tree(root, ignore_names={"MANIFEST.md", "START_HERE.md"})

        self.assertEqual(before, after)

    def test_deleted_seed_file_is_repaired(self):
        self.run_setup(company=["Acme Co"])
        root = Path(dblib.default_brain_root())
        target = root / "Personal" / "RULES.md"
        before = self.snapshot_tree(root, ignore_names={"MANIFEST.md", "START_HERE.md"})
        target.unlink()

        rc = self.run_setup(company=["Acme Co"])
        self.assertEqual(rc, 0)

        self.assertTrue(target.exists())
        after = self.snapshot_tree(root, ignore_names={"MANIFEST.md", "START_HERE.md"})
        self.assertEqual(before, after)

    def test_existing_user_file_never_overwritten(self):
        root = Path(dblib.default_brain_root())
        root.mkdir(parents=True, exist_ok=True)
        personal = root / "Personal"
        personal.mkdir(parents=True, exist_ok=True)
        notes = personal / "Notes"
        notes.mkdir(parents=True, exist_ok=True)
        mine = notes / "mine.md"
        mine.write_text("KEEP ME\n", encoding="utf-8")

        rc = self.run_setup(company=["Acme Co"])
        self.assertEqual(rc, 0)
        self.assertEqual(mine.read_text(encoding="utf-8"), "KEEP ME\n")

    def test_claude_md_block_inserted_once_and_replaced_between_markers(self):
        self.run_setup(company=["Acme Co"], claude_md=True)
        claude_md = self.home / ".claude" / "CLAUDE.md"

        text = claude_md.read_text(encoding="utf-8")
        self.assertEqual(text.count("<!-- deep-brain:begin -->"), 1)
        self.assertEqual(text.count("<!-- deep-brain:end -->"), 1)

        claude_md.write_text(
            "User header\n\n" + text + "\n\nUser footer\n", encoding="utf-8"
        )
        self.run_setup(company=["Acme Co"], claude_md=True)

        text2 = claude_md.read_text(encoding="utf-8")
        self.assertEqual(text2.count("<!-- deep-brain:begin -->"), 1)
        self.assertEqual(text2.count("<!-- deep-brain:end -->"), 1)
        self.assertIn("User header", text2)
        self.assertIn("User footer", text2)

    def test_setup_without_claude_md_does_not_write_block(self):
        rc, out = self.capture_stdout(self.run_setup, company=["Acme Co"], claude_md=False)
        self.assertEqual(rc, 0)
        self.assertFalse((self.home / ".claude" / "CLAUDE.md").exists())
        self.assertIn("Add this line to your ~/.claude/CLAUDE.md", out)

    def test_setup_with_claude_md_writes_block(self):
        rc = self.run_setup(company=["Acme Co"], claude_md=True)
        self.assertEqual(rc, 0)
        claude_md = self.home / ".claude" / "CLAUDE.md"
        self.assertIn("<!-- deep-brain:begin -->", claude_md.read_text(encoding="utf-8"))

    def test_setup_with_hooks_sets_config(self):
        rc = self.run_setup(company=["Acme Co"], hooks=True)
        self.assertEqual(rc, 0)
        cfg = dblib.load_config()
        self.assertTrue(cfg.get("hooks"))

    def test_setup_without_hooks_sets_config_false(self):
        rc = self.run_setup(company=["Acme Co"], hooks=False)
        self.assertEqual(rc, 0)
        cfg = dblib.load_config()
        self.assertFalse(cfg.get("hooks"))

    def test_setup_with_jobs_writes_plists(self):
        with mock.patch.dict(os.environ, {"DEEP_BRAIN_NO_LAUNCHD": "0"}):
            rc = self.run_setup(company=["Acme Co"], jobs=True)
        self.assertEqual(rc, 0)
        launch_dir = self.home / "Library" / "LaunchAgents"
        self.assertTrue((launch_dir / "com.deepbrain.filing.plist").exists())
        self.assertTrue((launch_dir / "com.deepbrain.builder.plist").exists())

    def test_setup_without_jobs_does_not_write_plists(self):
        rc = self.run_setup(company=["Acme Co"], jobs=False)
        self.assertEqual(rc, 0)
        launch_dir = self.home / "Library" / "LaunchAgents"
        self.assertFalse((launch_dir / "com.deepbrain.filing.plist").exists())
        self.assertFalse((launch_dir / "com.deepbrain.builder.plist").exists())

    def test_setup_fails_outside_dropbox(self):
        outside_root = self.home / "Deep Brain"
        outside_root.mkdir(parents=True, exist_ok=True)
        with mock.patch("dbsetup.default_brain_root", return_value=outside_root):
            rc, out = self.capture_stdout(self.run_setup, company=["Acme Co"])
        self.assertEqual(rc, 1)
        self.assertIn("Move the Deep Brain folder inside your Dropbox folder.", out)

    def test_setup_fails_dataless_files(self):
        with mock.patch("dblib.dataless_files", return_value=[Path("x.md")]), \
                mock.patch("dblib.hydrate_files", return_value=0), \
                mock.patch("time.sleep"), mock.patch("time.time", side_effect=lambda: next(self._clock)):
            self._clock = iter(range(0, 10000, 20))
            rc, out = self.capture_stdout(self.run_setup, company=["Acme Co"])
        self.assertEqual(rc, 1)
        self.assertIn("Finder -> right-click the Deep Brain folder -> Make Available Offline", out)

    def test_setup_hydrates_online_only_files_and_passes(self):
        calls = {"n": 0}

        def fake(root, limit=200):
            calls["n"] += 1
            return [Path("x.md")] if calls["n"] <= 2 else []

        with mock.patch("dblib.dataless_files", side_effect=fake), \
                mock.patch("dblib.hydrate_files", return_value=1) as hyd, \
                mock.patch("time.sleep"):
            rc, out = self.capture_stdout(self.run_setup, company=["Acme Co"])
        self.assertEqual(rc, 0)
        self.assertTrue(hyd.called)
        self.assertIn("Downloading 1 online-only file(s)", out)
        self.assertNotIn("Make Available Offline", out)

    def test_hydrate_files_reads_every_file(self):
        f = self.tmpdir / "h.md"
        f.write_text("x" * 5000, encoding="utf-8")
        self.assertEqual(dblib.hydrate_files([f]), 1)

    def test_cos_config_link_only_when_file_exists(self):
        claude_dir = self.home / ".claude"
        claude_dir.mkdir(parents=True, exist_ok=True)
        cos_path = claude_dir / "cos-config.yaml"
        cos_path.write_text(
            "data_root: /old/path\nother_key: keep\nknowledge_sources:\n  - /old/one\n  - /old/two\n",
            encoding="utf-8",
        )

        rc = self.run_setup(company=["Acme Co"])
        self.assertEqual(rc, 0)

        updated = cos_path.read_text(encoding="utf-8")
        self.assertIn("data_root:", updated)
        self.assertNotIn("/old/path", updated)
        self.assertIn("other_key: keep", updated)
        self.assertIn("knowledge_sources:", updated)
        self.assertIn(str(Path(dblib.default_brain_root()) / "Personal"), updated)
        self.assertIn(str(Path(dblib.default_brain_root()) / "Acme Co"), updated)

    def test_cos_config_not_created_when_missing(self):
        self.run_setup(company=["Acme Co"])
        self.assertFalse((self.home / ".claude" / "cos-config.yaml").exists())
