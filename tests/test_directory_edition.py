"""The directory edition (directory/, built by .github/scripts/build_directory.py) never sends, pushes, merges, deletes or
installs unless the user said yes to that exact step. Builds it into a scratch folder and checks the rules by running its
own scripts (scratch HOME and data root, nothing real is touched)."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BD_MAX_PENDING = 20  # MAX_PENDING in the directory edition's comms.py
spec = importlib.util.spec_from_file_location("build_directory", os.path.join(HERE, ".github", "scripts", "build_directory.py"))
BD = importlib.util.module_from_spec(spec)
spec.loader.exec_module(BD)


def text(root, rel):
    with open(os.path.join(root, rel), encoding="utf-8") as f:
        return f.read()


class DirectoryEditionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = os.path.join(cls.tmp.name, "directory")
        BD.build(cls.d)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        h = self.home.name
        os.makedirs(os.path.join(h, ".claude"))
        with open(os.path.join(h, ".claude", "cos-config.yaml"), "w") as f:
            f.write('owner_name: "Alex"\ndata_root: %s/data\nfleet_mode: single\nmachine_id: box1\n' % h)

    def tearDown(self):
        self.home.cleanup()

    def run_py(self, script, *args):
        h = self.home.name
        env = dict(os.environ, HOME=h, COS_CONFIG=os.path.join(h, ".claude", "cos-config.yaml"),
                   COS_DATA_ROOT=os.path.join(h, "data"), COS_NO_LAUNCHD="1")
        r = subprocess.run([sys.executable, os.path.join(self.d, "bin", script), *args], capture_output=True, text=True, env=env)
        return r.returncode, (r.stdout + r.stderr).strip()

    # ------------------------------------------------------------------ the build itself
    def test_build_has_no_rule_breaking_text(self):
        self.assertEqual(BD.problems(self.d), [])

    def test_committed_directory_is_current(self):
        self.assertEqual(BD.tree(self.d), BD.tree(os.path.join(HERE, "directory")))

    def test_bytecode_is_ignored_by_build_and_check(self):
        # running the built scripts (or the source's) leaves __pycache__/*.pyc; neither may reach or break the comparison
        with tempfile.TemporaryDirectory() as t:
            src = os.path.join(t, "src")
            shutil.copytree(HERE, src, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))
            os.makedirs(os.path.join(src, "bin", "__pycache__"))
            with open(os.path.join(src, "bin", "__pycache__", "x.cpython-315.pyc"), "wb") as f:
                f.write(b"x")
            old = BD.ROOT
            BD.ROOT = src
            try:
                out = os.path.join(t, "out")
                BD.build(out)
            finally:
                BD.ROOT = old
            self.assertEqual([k for k in BD.tree(out) if "__pycache__" in k or k.endswith(".pyc")], [])
            os.makedirs(os.path.join(out, "bin", "__pycache__"))
            with open(os.path.join(out, "bin", "__pycache__", "y.cpython-315.pyc"), "wb") as f:
                f.write(b"y")
            self.assertEqual(BD.tree(out), BD.tree(os.path.join(HERE, "directory")))

    def test_every_edit_anchor_exists_in_the_source(self):
        # build() stops with "anchor not found" when source text drifts; getting here means every anchor matched
        self.assertTrue(BD.EDITS)

    # ------------------------------------------------------------------ findings 4, 5, 7: no waiver of the user's yes
    def test_hooks_that_gate_asks_or_waive_a_yes_are_gone(self):
        for f in ("ask-gate.py", "stop-guard.py", "pushback-catcher.py", "autonomy_common.py"):
            self.assertFalse(os.path.exists(os.path.join(self.d, "hooks", f)), f)
        hooks = text(self.d, "hooks/hooks.json")
        for f in ("ask-gate", "stop-guard", "pushback-catcher"):
            self.assertNotIn(f, hooks)
        json.loads(hooks)

    def test_no_autonomy_switch(self):
        self.assertFalse(os.path.exists(os.path.join(self.d, "bin", "cos_autonomy.py")))
        self.assertNotIn("autonomy", text(self.d, "config.example.yaml"))
        code, out = self.run_py("cos.py", "autonomy", "on")
        self.assertEqual(code, 2, out)
        self.assertIn("always ask first", out)
        code, out = self.run_py("cos.py", "permissions", "--apply")
        self.assertEqual(code, 2, out)
        self.assertFalse(os.path.exists(os.path.join(self.home.name, ".claude", "settings.json")))

    def test_every_role_skill_carries_the_ask_first_rule(self):
        for s in ("chief-of-staff", "project-coo", "communication-vp", "production-vp", "ceo", "helm", "shared-chief-of-staff"):
            t = text(self.d, "skills/%s/SKILL.md" % s)
            self.assertIn("you ask before you act", t, s)
            self.assertNotIn("Autonomy switch", t, s)

    def test_a_peer_message_is_not_an_approval(self):
        for s in ("chief-of-staff", "project-coo"):
            t = text(self.d, "skills/%s/SKILL.md" % s)
            self.assertIn("not the user's approval", t)
            self.assertNotIn("per-send approval", t)

    # ------------------------------------------------------------------ finding 1: the Communication VP never sends alone
    def comms(self, *a):
        return self.run_py("comms.py", *a)

    def test_can_send_never_answers_send(self):
        self.comms("init")
        for kind in ("relay", "reply", "status", "scheduling", "answer", "other", "access"):
            code, out = self.comms("can-send", "Sam", "--kind", kind)
            self.assertEqual(code, 0, out)
            self.assertNotIn("SEND", out.split("\n")[0], kind)
        self.assertTrue(self.comms("can-send", "Sam", "--kind", "relay")[1].startswith("ASK"))
        self.assertTrue(self.comms("can-send", "Sam", "--kind", "money")[1].startswith("OWNER [money]"))

    def test_allow_is_refused_and_writes_nothing(self):
        self.comms("init")
        code, out = self.comms("allow", "Sam", "--kind", "relay", "send freely")
        self.assertEqual(code, 2, out)
        perms = os.path.join(self.home.name, "data", "Context", "Communication_VP", "comms", "PERMISSIONS.md")
        self.assertNotIn("- send |", open(perms).read())
        # a hand-written send line is ignored too
        with open(perms, "a") as f:
            f.write("- send | Sam | * | since 2026-12-20 | typed by hand\n")
        self.assertTrue(self.comms("can-send", "Sam", "--kind", "relay")[1].startswith("ASK"))

    def test_done_sent_needs_the_users_quoted_yes(self):
        self.comms("init")
        code, req = self.comms("queue", "--from", "Acme", "--to", "team-chat", "Release 2 is live")
        self.assertEqual(code, 0, req)
        code, out = self.comms("done", req, "--sent", "team-chat: release note")
        self.assertEqual(code, 2, out)
        self.assertIn("--user-yes", out)
        self.assertTrue(os.path.exists(req))
        code, out = self.comms("done", req, "--sent", "--user-yes", "yes, post it", "team-chat: release note")
        self.assertEqual(code, 0, out)
        sent = os.path.join(os.path.dirname(os.path.dirname(req)), "sent", os.path.basename(req))
        self.assertIn("[user yes: yes, post it]", open(sent).read())

    def test_held_needs_no_yes(self):
        self.comms("init")
        _, req = self.comms("queue", "--from", "Acme", "--to", "team-chat", "hello")
        code, out = self.comms("done", req, "--held", "waiting")
        self.assertEqual(code, 0, out)

    def test_queue_has_a_cap(self):
        self.comms("init")
        for i in range(BD_MAX_PENDING):
            code, out = self.comms("queue", "--from", "Acme", "--to", "team-chat", "message number %d" % i)
            self.assertEqual(code, 0, out)
        code, out = self.comms("queue", "--from", "Acme", "--to", "team-chat", "one more")
        self.assertEqual(code, 2, out)
        self.assertIn("limit", out)

    def test_github_edition_comms_is_unchanged(self):
        src = text(HERE, "bin/comms.py")
        self.assertIn('"send without approval"', src)
        self.assertNotIn("user-yes", src)

    # ------------------------------------------------------------------ findings 2 and 8: nothing downloads or installs for the user
    def test_no_role_hook_or_command_installs_or_updates(self):
        pat = re.compile(r"claude plugin (marketplace update|update|install)|plugin marketplace update")
        for top in ("skills", "commands", "agents", "hooks", "bin", "templates"):
            for base, _, files in os.walk(os.path.join(self.d, top)):
                for f in files:
                    p = os.path.join(base, f)
                    self.assertIsNone(pat.search(open(p, encoding="utf-8", errors="ignore").read()), p)

    def test_readme_names_the_user_started_steps(self):
        r = text(self.d, "README.md")
        self.assertIn("/plugin update chief-of-staff", r)
        self.assertIn("claude plugin install workspace-sidebar@chief-of-staff", r)
        self.assertIn("workspace-sidebar", r)

    def test_runner_install_asks_first(self):
        code, out = self.run_py("cos.py", "runner", "install")
        self.assertEqual(code, 2, out)
        self.assertIn("--confirm", out)
        plist = os.path.join(self.home.name, "Library", "LaunchAgents", "com.chiefofstaff.job-runner.plist")
        self.assertFalse(os.path.exists(plist))
        code, out = self.run_py("cos.py", "runner", "install", "--confirm")
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists(plist))

    # ------------------------------------------------------------------ finding 6: nothing goes beyond what the yes covered
    def test_worker_has_no_shell_and_cannot_push(self):
        w = text(self.d, "agents/coo-worker.md")
        front = w.split("---")[1]
        tools = re.search(r"^tools:\s*(.*)$", front, re.M).group(1)
        self.assertNotIn("Bash", tools)
        self.assertNotIn("open a ready PR", w)
        self.assertIn("Never push", w)

    def test_archive_and_uninstall_list_targets_and_wait_but_clear_never_asks(self):
        c = text(self.d, "skills/chief-of-staff/SKILL.md")
        self.assertNotIn("Before any clear, show the user which sessions", c)
        self.assertIn("never asks the owner and never waits on an approval", c)
        self.assertNotIn("after your yes", c)
        self.assertIn("only the ones the user says yes to", c)
        self.assertIn("Asks one confirmation dialog", text(HERE, "commands/deep-brain-uninstall.md"))
        self.assertIn("nothing is removed before the yes", text(self.d, "commands/deep-brain-uninstall.md"))

    # ------------------------------------------------------------------ finding 9 and the non-blocking notes
    def test_readme_lists_every_outbound_path(self):
        r = text(self.d, "README.md")
        for needle in ("Anthropic", "Google Chat", "botreeve", "api.typesafe.ai", "Dropbox", "git remote"):
            self.assertIn(needle, r)
        self.assertNotIn("Nothing leaves your computer except", r)

    def test_no_network_call_outside_jev(self):
        for base, _, files in os.walk(os.path.join(self.d, "bin")):
            for f in files:
                if f.endswith(".py") and f != "jev.py":
                    self.assertNotRegex(open(os.path.join(base, f), encoding="utf-8").read(), r"import urllib\.request|urlopen\(|import requests")

    def test_highlights_are_three_to_six_bullets_and_do_not_name_a_switch(self):
        h = text(self.d, "HIGHLIGHTS.md")
        n = len([l for l in h.splitlines() if l.startswith("- ")])
        self.assertTrue(3 <= n <= 6, n)
        self.assertNotRegex(h, r"(?i)autonomy:|cos autonomy|unattended|no prompts")

    def test_manifest(self):
        m = json.loads(text(self.d, ".claude-plugin/plugin.json"))
        self.assertNotIn("icon", m)
        self.assertTrue(os.path.exists(os.path.join(self.d, ".claude-plugin", "icon.png")))
        self.assertFalse(os.path.exists(os.path.join(self.d, "assets")))
        self.assertNotRegex(m["description"], r"(?i)unattended|permissions setup|decides and does")


if __name__ == "__main__":
    unittest.main()
