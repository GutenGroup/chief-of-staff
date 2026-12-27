"""Tests for `cos.py add-project` on the projects: key of cos-config.yaml, in every shape the key can take.
Each test runs cos.py in a scratch HOME, so nothing on the real machine is touched.
Run: python3 -m unittest discover -s tests -p 'test_add_project.py'"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COS = os.path.join(HERE, "bin", "cos.py")

HEAD = 'owner_name: "Alex"\ndata_root: %(home)s/data\nfleet_mode: single\nmachine_id: box1\n'


class AddProjectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        os.makedirs(os.path.join(self.home, ".claude"))
        self.cfg = os.path.join(self.home, ".claude", "cos-config.yaml")

    def tearDown(self):
        self.tmp.cleanup()

    def write_config(self, projects_block):
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(HEAD % {"home": self.home} + projects_block)

    def read_config(self):
        with open(self.cfg, encoding="utf-8") as f:
            return f.read()

    def add(self, name):
        env = dict(os.environ, HOME=self.home, COS_NO_OPEN="1")
        for k in list(env):
            if k.startswith(("CLAUDE_", "CODEX_", "COS_SESSION_")) or k in ("COS_CONFIG", "COS_DATA_ROOT"):
                del env[k]
        r = subprocess.run([sys.executable, COS, "add-project", name], capture_output=True, text=True, env=env)
        return r

    def test_inline_list_is_extended_in_place(self):
        self.write_config("projects: [Acme, Beta]  # keep this comment\n")
        r = self.add("Gamma")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.read_config(),
                         HEAD % {"home": self.home} + "projects: [Acme, Beta, Gamma]  # keep this comment\n")

    def test_block_list_gets_a_new_item_as_before(self):
        self.write_config("projects:\n  - Acme\n  - Beta\nother_key: 1\n")
        r = self.add("Gamma")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.read_config(),
                         HEAD % {"home": self.home} + "projects:\n  - Acme\n  - Beta\n  - Gamma\nother_key: 1\n")

    def test_empty_inline_list_becomes_a_block_list_as_before(self):
        self.write_config("projects: []\n")
        r = self.add("Acme")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.read_config(), HEAD % {"home": self.home} + "projects:\n  - Acme\n")

    def test_missing_key_appends_a_block_list(self):
        self.write_config("")
        r = self.add("Acme")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.read_config(), HEAD % {"home": self.home} + "projects:\n  - Acme\n")

    def test_duplicate_name_leaves_the_file_byte_identical(self):
        for block in ("projects: [Acme, Beta]\n", 'projects: ["Acme", Beta]\n', "projects:\n  - Acme\n  - Beta\n"):
            with self.subTest(block=block):
                self.write_config(block)
                before = self.read_config()
                r = self.add("Acme")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(self.read_config(), before)

    def test_name_with_list_punctuation_is_refused_inline(self):
        self.write_config("projects: [Acme]\n")
        before = self.read_config()
        r = self.add("Big, Co")
        self.assertEqual(r.returncode, 2)
        self.assertIn("may not contain", r.stdout)
        self.assertEqual(self.read_config(), before)

    def test_multi_line_flow_list_is_refused_not_mangled(self):
        self.write_config("projects: [Acme,\n  Beta]\n")
        before = self.read_config()
        r = self.add("Gamma")
        self.assertEqual(r.returncode, 2)
        self.assertIn("spans several lines", r.stdout)
        self.assertEqual(self.read_config(), before)


if __name__ == "__main__":
    unittest.main()
