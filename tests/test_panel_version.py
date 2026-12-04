import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".github", "scripts", "panel_version.py")


class PanelVersionTest(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.git("init", "-q")
        self.write("mods/panel/.claude-plugin/plugin.json", json.dumps({"version": "1.2.0"}))
        self.write("mods/panel/hooks/a.ts", "one")
        self.write("mods/panel/tests/a.mts", "one")
        self.commit("released")
        self.git("tag", "base")

    def git(self, *args):
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=x", "-c", "user.email=x@localhost", "-c", "commit.gpgsign=false"] + list(args),
                       check=True, capture_output=True)

    def write(self, path, text):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-qm", message)

    def check(self, base="base"):
        return subprocess.run([sys.executable, SCRIPT, base, "HEAD", "--repo", self.repo], capture_output=True).returncode

    def test_code_change_needs_a_higher_version(self):
        self.write("README.md", "x")
        self.write("mods/panel/tests/a.mts", "two")
        self.commit("tests and docs only")
        self.assertEqual(self.check(), 0)
        self.write("mods/panel/hooks/a.ts", "two")
        self.commit("code")
        self.assertEqual(self.check(), 1)
        for v, code in (("1.1.9", 1), ("1.2.1", 0), ("1.10.0", 0)):
            self.write("mods/panel/.claude-plugin/plugin.json", json.dumps({"version": v}))
            self.commit(v)
            self.assertEqual(self.check(), code, v)

    def test_deleted_file_counts_and_unreadable_refs_fail(self):
        os.remove(os.path.join(self.repo, "mods/panel/hooks/a.ts"))
        self.commit("removed")
        self.assertEqual(self.check(), 1)
        self.assertNotEqual(self.check("nowhere"), 0)


if __name__ == "__main__":
    unittest.main()
