"""Two installs on one home folder never touch each other's state. Run: python3 -m unittest discover -s tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SESSION_VARS = ("COS_CONFIG", "COS_STATE_DIR", "COS_DATA_ROOT", "CLAUDE_CODE_HOST_SESSION_ID",
                "CLAUDE_CODE_SESSION_ID")


class StateRoot(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home)
        self.claude = os.path.join(self.home, ".claude")
        self.personal = os.path.join(self.claude, "needs-input")
        self.state = os.path.join(self.home, "acme", "needs-input")
        self.config = os.path.join(self.home, "acme", "cos-config.yaml")
        os.makedirs(self.personal)
        os.makedirs(self.state)
        self.write(os.path.join(self.claude, "cos-config.yaml"),
                   "data_root: %s\nautonomy_scope: all\n" % os.path.join(self.home, "mine"))
        self.write(self.config, "data_root: %s\nstate_dir: %s\nautonomy_scope: all\n"
                   % (os.path.join(self.home, "acme", "data"), self.state))
        self.write(os.path.join(self.claude, "cos-instances.json"), json.dumps(
            {"instances": [{"name": "acme", "config": self.config, "state_dir": self.state}]}))
        self.write(os.path.join(self.state, "roles.json"), json.dumps({"sessions": {"local_shared": "Chief of Staff"}}))

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if k not in SESSION_VARS}
        env.update(HOME=self.home, COS_NO_OPEN="1", **extra)
        return env

    def cos(self, *args, **extra):
        return subprocess.run([sys.executable, os.path.join(ROOT, "bin", "cos.py")] + list(args),
                              env=self.env(**extra), capture_output=True, text=True, timeout=60)

    def where(self, session="", **extra):
        code = ("import sys, json; sys.path.insert(0, %r); import costate; "
                "print(json.dumps(costate.resolve(%r)))" % (os.path.join(ROOT, "bin"), session))
        out = subprocess.run([sys.executable, "-c", code], env=self.env(**extra), capture_output=True, text=True,
                             check=True, timeout=60)
        return json.loads(out.stdout)

    def tree(self, root):
        found = {}
        for dp, _, files in os.walk(root):
            for name in files:
                p = os.path.join(dp, name)
                with open(p, "rb") as f:
                    found[os.path.relpath(p, root)] = f.read()
        return found

    def test_unlisted_session_is_personal(self):
        w = self.where("local_other")
        self.assertEqual((w["instance"], w["state_dir"]), (False, self.personal))

    def test_listed_session_is_the_instance(self):
        for session in ("local_shared", "shared"):
            w = self.where(session)
            self.assertEqual((w["instance"], w["state_dir"], w["config"]), (True, self.state, self.config))

    def test_environment_wins(self):
        w = self.where("local_other", COS_CONFIG=self.config)
        self.assertEqual((w["instance"], w["state_dir"]), (True, self.state))

    def test_entry_pointing_at_personal_state_is_ignored(self):
        self.write(os.path.join(self.claude, "cos-instances.json"), json.dumps(
            {"instances": [{"name": "bad", "config": self.config, "state_dir": self.personal}]}))
        self.write(os.path.join(self.personal, "roles.json"), json.dumps(["local_shared"]))
        self.assertFalse(self.where("local_shared")["instance"])

    def test_each_install_writes_only_its_own_state(self):
        mine = self.tree(self.personal)
        r = self.cos("decided", "instance step", CLAUDE_CODE_HOST_SESSION_ID="local_shared")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.state, "ask-ledger.jsonl")))
        self.assertEqual(self.tree(self.personal), mine)
        theirs = self.tree(self.state)
        r = self.cos("decided", "personal step", CLAUDE_CODE_HOST_SESSION_ID="local_other")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.tree(self.state), theirs)
        with open(os.path.join(self.personal, "ask-ledger.jsonl"), encoding="utf-8") as f:
            self.assertNotIn("instance step", f.read())

    def test_session_in_two_instances_is_refused(self):
        other = os.path.join(self.home, "beta", "needs-input")
        os.makedirs(other)
        self.write(os.path.join(other, "roles.json"), json.dumps(["local_shared"]))
        self.write(os.path.join(self.claude, "cos-instances.json"), json.dumps({"instances": [
            {"name": "acme", "config": self.config, "state_dir": self.state},
            {"name": "beta", "config": self.config, "state_dir": other}]}))
        r = self.cos("decided", "x", CLAUDE_CODE_HOST_SESSION_ID="local_shared")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("more than one instance", r.stderr)

    def refused(self, needle, **extra):
        mine = self.tree(self.personal)
        r = self.cos("decided", "x", **extra)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(needle, r.stderr)
        self.assertEqual(self.tree(self.personal), mine)

    def test_dot_dot_is_refused_everywhere(self):
        sneaky = os.path.join(self.home, "acme", "..", ".claude", "needs-input")
        self.refused('may not contain ".."', COS_STATE_DIR=sneaky)
        self.refused('may not contain ".."', COS_CONFIG=os.path.join(self.home, "acme", "..", "acme", "cos-config.yaml"))
        self.register({"name": "acme", "config": self.config, "state_dir": self.state + "/../needs-input"})
        self.refused('may not contain ".."', CLAUDE_CODE_HOST_SESSION_ID="local_shared")

    def test_symlinks_are_refused_everywhere(self):
        link = os.path.join(self.home, "link")
        os.symlink(self.personal, link)
        self.refused("symlink", COS_STATE_DIR=link)
        self.refused("symlink", COS_STATE_DIR=os.path.join(link, "inside"))
        cfg = os.path.join(self.home, "cfg.yaml")
        os.symlink(self.config, cfg)
        self.refused("symlink", COS_CONFIG=cfg)
        alias = os.path.join(self.home, "alias")
        os.symlink(self.state, alias)
        self.register({"name": "acme", "config": self.config, "state_dir": alias})
        self.refused("symlink", CLAUDE_CODE_HOST_SESSION_ID="local_shared")

    def test_nested_state_folders_are_refused(self):
        self.refused("overlaps", COS_STATE_DIR=os.path.join(self.personal, "inside"))
        inner = os.path.join(self.state, "inner")
        os.makedirs(inner)
        self.register({"name": "acme", "config": self.config, "state_dir": self.state},
                      {"name": "beta", "config": self.config, "state_dir": inner})
        self.refused("overlaps", CLAUDE_CODE_HOST_SESSION_ID="local_shared")

    def test_instance_state_folder_is_private(self):
        fresh = os.path.join(self.home, "gamma", "needs-input")
        r = self.cos("decided", "x", COS_STATE_DIR=fresh)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.stat(fresh).st_mode & 0o777, 0o700)
        os.chmod(self.state, 0o755)
        self.hook_run("local_shared")
        self.assertEqual(os.stat(self.state).st_mode & 0o777, 0o700)

    def test_job_switch_is_per_install(self):
        shared = {"CLAUDE_CODE_HOST_SESSION_ID": "local_shared"}
        other = {"CLAUDE_CODE_HOST_SESSION_ID": "local_other"}
        self.write(os.path.join(self.claude, "cos-jobs-off"), "")
        self.assertIn("kill switch", self.cos("run-jobs", **other).stdout)
        self.assertNotIn("kill switch", self.cos("run-jobs", **shared).stdout)
        os.remove(os.path.join(self.claude, "cos-jobs-off"))
        self.write(os.path.join(self.state, "cos-jobs-off"), "")
        self.assertIn("kill switch", self.cos("run-jobs", **shared).stdout)
        self.assertNotIn("kill switch", self.cos("run-jobs", **other).stdout)

    def register(self, *rows):
        self.write(os.path.join(self.claude, "cos-instances.json"), json.dumps({"instances": list(rows)}))

    def hook_run(self, session):
        subprocess.run([sys.executable, os.path.join(ROOT, "hooks", "pushback-catcher.py")],
                       input=json.dumps({"session_id": session, "prompt": "hello"}), env=self.env(),
                       capture_output=True, text=True, check=True, timeout=60)

    def hook_probe(self, session, expr):
        code = ("import sys, json; sys.path.insert(0, %r); import autonomy_common as A; "
                "A.WHERE = A.costate.resolve(%r); print(json.dumps(%s))" % (os.path.join(ROOT, "hooks"), session, expr))
        out = subprocess.run([sys.executable, "-c", code], env=self.env(), capture_output=True, text=True,
                             check=True, timeout=60)
        return json.loads(out.stdout)

    def test_hooks_keep_scope_and_off_switch_apart(self):
        self.assertEqual(self.hook_probe("local_shared", "A.config_scope()"), "roles")
        self.assertEqual(self.hook_probe("local_other", "A.config_scope()"), "all")
        self.write(os.path.join(self.claude, "cos-autonomy-off"), "")
        self.assertTrue(self.hook_probe("local_other", "A.kill_switch()"))
        self.assertFalse(self.hook_probe("local_shared", "A.kill_switch()"))
        os.remove(os.path.join(self.claude, "cos-autonomy-off"))
        self.write(os.path.join(self.state, "cos-autonomy-off"), "")
        self.assertTrue(self.hook_probe("local_shared", "A.kill_switch()"))
        self.assertFalse(self.hook_probe("local_other", "A.kill_switch()"))


if __name__ == "__main__":
    unittest.main()
