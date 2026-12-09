import io
import os
from pathlib import Path
from unittest import mock

from deepbrain_base import DeepBrainTestCase

import db
import dbsetup
import dblib


class TestMisc(DeepBrainTestCase):
    def setUp(self):
        super().setUp()
        self.run_setup(company=["Acme Co"])

    def test_status_output(self):
        rc, out = self.capture_stdout(db.run_status)
        self.assertEqual(rc, 0)
        self.assertIn(dblib.PLUGIN_VERSION, out)
        self.assertIn("Personal", out)
        self.assertIn("Acme Co", out)
        self.assertIn("not installed", out)

    def test_uninstall_removes_integration_leaves_brain(self):
        # Ensure CLAUDE.md exists so uninstall can remove the block.
        self.run_setup(company=["Acme Co"], claude_md=True)

        status = dblib.load_status()
        status["last_build"] = "2024-01-01T00:00:00Z"
        dblib.save_status(status)

        root = Path(dblib.default_brain_root())
        brain_file = root / "Personal" / "Archive" / "keep.md"
        brain_file.write_text("stay\n", encoding="utf-8")

        rc = db.run_uninstall(self.make_args(yes=True))
        self.assertEqual(rc, 0)

        claude_md = self.home / ".claude" / "CLAUDE.md"
        text = claude_md.read_text(encoding="utf-8")
        self.assertNotIn("<!-- deep-brain:begin -->", text)

        self.assertFalse(dblib.plugin_symlink().exists())
        self.assertFalse(dblib.status_path().exists())
        self.assertTrue(dblib.config_path().exists())
        self.assertTrue(brain_file.exists())

    def test_uninstall_sets_hooks_false(self):
        self.run_setup(company=["Acme Co"], hooks=True)
        cfg = dblib.load_config()
        self.assertTrue(cfg.get("hooks"))
        db.run_uninstall(self.make_args(yes=True))
        cfg = dblib.load_config()
        self.assertFalse(cfg.get("hooks"))

    def test_uninstall_removes_launchd(self):
        with mock.patch.dict(os.environ, {"DEEP_BRAIN_NO_LAUNCHD": "0"}):
            self.run_setup(company=["Acme Co"], jobs=True)
        launch_dir = self.home / "Library" / "LaunchAgents"
        self.assertTrue((launch_dir / "com.deepbrain.filing.plist").exists())
        self.assertTrue((launch_dir / "com.deepbrain.builder.plist").exists())

        db.run_uninstall(self.make_args(yes=True))

        self.assertFalse((launch_dir / "com.deepbrain.filing.plist").exists())
        self.assertFalse((launch_dir / "com.deepbrain.builder.plist").exists())

    def test_check_failure_messages(self):
        real_exists = Path.exists

        def fake_exists(self):
            if str(self) == "/Applications/Claude.app":
                return False
            return real_exists(self)

        with mock.patch("platform.system", return_value="Linux"):
            with mock.patch("shutil.which", return_value=None):
                with mock.patch("dbsetup.find_dropbox", return_value=None):
                    with mock.patch("pathlib.Path.exists", fake_exists):
                        rc, out = self.capture_stdout(dbsetup.run_check)
                        rc2, err = self.capture_stderr(dbsetup.run_check)

        self.assertEqual(rc, 1)
        self.assertIn("Deep Brain is macOS only", out)
        self.assertIn("python3 not found", out)
        self.assertIn("Claude CLI or Claude desktop app not found", out)
        self.assertIn("Dropbox folder not found", out)

    def test_check_success_message(self):
        rc, out = self.capture_stdout(dbsetup.run_check)
        self.assertEqual(rc, 0)
        self.assertIn("OK: macOS found", out)
        self.assertIn("OK: python3 found", out)
        self.assertIn("OK: Dropbox found at", out)
        self.assertIn("OK: Deep Brain folder is inside Dropbox and available offline.", out)

    def test_doctor_after_setup(self):
        rc = db.run_doctor()
        self.assertEqual(rc, 0)

        dblib.plugin_symlink().unlink()
        rc = db.run_doctor()
        self.assertEqual(rc, 1)

    def test_jobs_install_requires_config(self):
        dblib.config_path().unlink()
        rc = db.run_jobs_install()
        self.assertEqual(rc, 1)

    def test_jobs_install_writes_plists(self):
        with mock.patch.dict(os.environ, {"DEEP_BRAIN_NO_LAUNCHD": "0"}):
            rc = db.run_jobs_install()
        self.assertEqual(rc, 0)
        launch_dir = self.home / "Library" / "LaunchAgents"
        self.assertTrue((launch_dir / "com.deepbrain.filing.plist").exists())
        self.assertTrue((launch_dir / "com.deepbrain.builder.plist").exists())

    def test_jobs_remove_removes_plists(self):
        with mock.patch.dict(os.environ, {"DEEP_BRAIN_NO_LAUNCHD": "0"}):
            self.run_setup(company=["Acme Co"], jobs=True)
        launch_dir = self.home / "Library" / "LaunchAgents"
        self.assertTrue((launch_dir / "com.deepbrain.filing.plist").exists())
        with mock.patch.dict(os.environ, {"DEEP_BRAIN_NO_LAUNCHD": "0"}):
            rc = db.run_jobs_remove()
        self.assertEqual(rc, 0)
        self.assertFalse((launch_dir / "com.deepbrain.filing.plist").exists())
        self.assertFalse((launch_dir / "com.deepbrain.builder.plist").exists())
