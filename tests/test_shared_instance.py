"""`cos shared` end to end with two people on two temporary home folders, a local bare repository, throwaway keys and
a test askpass program for the presence keys. No network, nothing sent. Run: python3 -m unittest discover -s tests"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SharedInstance(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.remote = self.path("remote.git")
        subprocess.run(["git", "init", "--bare", "--quiet", "--initial-branch=main", self.remote], check=True)
        askpass = self.path("askpass")
        with open(askpass, "w") as f:
            f.write("#!/bin/sh\necho only-a-test-phrase\n")
        os.chmod(askpass, 0o700)
        self.askpass = askpass
        self.keys = {}
        for who in ("ann", "bob"):
            self.keys[who] = {"ordinary": self.keygen(who), "presence": self.keygen(who + "-p", "only-a-test-phrase"),
                              "computer": self.keygen(who + "-pc")}

    def path(self, *parts):
        return os.path.join(self.tmp, *parts)

    def keygen(self, name, phrase=""):
        key = self.path("key-" + name)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", phrase, "-C", name, "-f", key], check=True)
        return key

    def cos(self, who, *args, rc=0, person=True, session=""):
        home = self.path("home-" + who)
        os.makedirs(home, exist_ok=True)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("COS_", "CLAUDE_", "SSH_"))}
        env.update(HOME=home, COS_NO_OPEN="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        if person:  # someone is there to type the presence key's phrase
            env.update(SSH_ASKPASS=self.askpass, SSH_ASKPASS_REQUIRE="force", DISPLAY="test:0")
        else:
            env.update(SSH_ASKPASS_REQUIRE="never")
        if session:
            env["CLAUDE_CODE_HOST_SESSION_ID"] = session
        r = subprocess.run([sys.executable, os.path.join(ROOT, "bin", "cos.py")] + list(args), env=env,
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                           start_new_session=True)
        self.assertEqual(r.returncode, rc, "%s\n%s\n%s" % (args, r.stdout, r.stderr))
        return r.stdout

    def keyargs(self, who, computer):
        k = self.keys[who]
        return ["--me", who, "--ordinary-key", k["ordinary"], "--presence-key", k["presence"],
                "--computer", computer, "--computer-key", k["computer"]]

    def init(self):
        out = self.cos("ann", "shared", "init", "--history-protected", "yes", "--name", "acme", "--kind", "company",
                       "--scope", "everything",
                       "--remote", self.remote, *self.keyargs("ann", "pc-ann"))
        return re.search(r"^[0-9a-f]{40,64}$", out, re.M).group(0)

    def entry(self, out, path):
        body = out.split("--- %s\n" % path)[1].split("\n\n")[0].strip() + "\n"
        target = self.path(os.path.basename(path))
        with open(target, "w") as f:
            f.write(body)
        return target

    def test_setup_join_confirm_order_and_leave(self):
        pinned = self.init()
        self.assertIn("principals: ann", self.cos("ann", "shared", "status"))
        out = self.cos("bob", "shared", "join", "--name", "acme", "--remote", self.remote, "--pinned", pinned,
                       *self.keyargs("bob", "pc-bob"))
        self.assertIn("Listed as principal: pending", out)
        self.assertIn("listed principals: ann", out)
        self.assertIn("forced-push protection: confirmed by ann", out)
        self.cos("bob", "shared", "order", "too early", "--scope", "x", rc=1)
        for path, others in (("principals/bob.yaml", ()), ("computers/pc-bob.yaml", ("bob",))):
            proposal = self.cos("ann", "shared", "propose", path, self.entry(out, path)).strip()
            self.cos("ann", "shared", "confirm", proposal, rc=1, person=False)
            done = self.cos("ann", "shared", "confirm", proposal)
            for other in others:  # once listed, every principal confirms
                self.assertIn("waiting", done)
                done = self.cos(other, "shared", "confirm", proposal)
            self.assertIn("in effect", done)
        order = self.cos("bob", "shared", "order", "draft the plan", "--scope", "plans").strip()
        self.assertIn("by bob", self.cos("ann", "shared", "orders"))
        self.cos("bob", "shared", "order", "add Sam", "--scope", "team", "--access", "add Sam", rc=1, person=False)
        item = self.cos("ann", "shared", "item", "money", "pay invoice 1").strip()
        self.cos("bob", "shared", "approve", item, rc=1, person=False)
        self.assertIn("approved by: nobody", self.cos("ann", "shared", "items"))
        self.cos("bob", "shared", "approve", item)
        self.assertIn("approved by: bob", self.cos("ann", "shared", "items"))
        self.assertIn("holding, lease 1", self.cos("ann", "shared", "lease", "keep"))
        self.assertIn("not the holder", self.cos("bob", "shared", "lease", "keep"))
        # nothing is acted on until the person accepts the order here, or opts in to unattended work
        self.cos("ann", "shared", "claim", "ordinary", "draft the plan", "--order", order, rc=2)
        self.cos("ann", "shared", "accept", order, rc=2)  # no terminal: never accepted by a script or a model
        with open(self.path("home-ann", ".claude", "cos-instances", "acme", "cos-config.yaml"), "a") as f:
            f.write("unattended: on\n")
        claim = self.cos("ann", "shared", "claim", "ordinary", "draft the plan", "--order", order).strip()
        self.cos("ann", "shared", "claim", "ordinary", "draft the plan", "--order", order, rc=1)
        self.cos("ann", "shared", "result", claim, "sent")
        self.cos("bob", "shared", "session", "add", "local_bobsession")
        self.assertIn("another computer holds", self.cos("bob", "tick-check", session="local_bobsession"))
        self.cos("bob", "shared", "report", "not mine to say", rc=2)
        self.cos("ann", "shared", "report", "plan drafted")
        self.assertIn("plan drafted", self.cos("bob", "shared", "reports", "--instance", "acme",
                                               session="local_bobs_own_cos", person=False))
        out = self.path("export")
        self.assertIn("exported", self.cos("bob", "shared", "dissolve", "--export", out))
        self.assertTrue(os.path.isfile(os.path.join(out, "instance.yaml")))
        self.assertFalse(os.path.exists(self.path("home-bob", ".claude", "cos-instances", "acme")))

    def test_setup_refuses_what_it_should_and_leaves_the_personal_install_alone(self):
        personal = self.path("home-ann", ".claude", "needs-input")
        os.makedirs(personal)
        weak = dict(self.keys["ann"])
        self.keys["ann"]["presence"] = self.keygen("open")
        out = self.cos("ann", "shared", "init", "--name", "acme", "--kind", "company", "--scope", "x", "--remote",
                       self.remote, *self.keyargs("ann", "pc"), rc=2)
        self.assertIn("forced pushes", out)
        out = self.cos("ann", "shared", "init", "--history-protected", "yes", "--name", "acme", "--kind", "company",
                       "--scope", "x", "--remote", self.remote, *self.keyargs("ann", "pc"), rc=2)
        self.assertIn("must need you", out)
        self.keys["ann"] = weak
        self.init()
        self.assertEqual(os.listdir(personal), [])
        out = self.cos("bob", "shared", "init", "--history-protected", "yes", "--name", "acme", "--kind", "company", "--scope", "x", "--remote",
                       self.remote, *self.keyargs("bob", "pc"), rc=2)
        self.assertIn("not empty", out)
        self.cos("bob", "shared", "join", "--name", "acme", "--remote", self.remote, "--pinned", "0" * 40,
                 *self.keyargs("bob", "pc"), rc=2)
        self.assertFalse(os.path.exists(self.path("home-bob", ".claude", "cos-instances.json")))
        root = self.path("home-ann", ".claude", "cos-instances", "acme")
        self.assertEqual(os.stat(os.path.join(root, "needs-input")).st_mode & 0o777, 0o700)
        for folder in (os.path.dirname(root), root):
            self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700, folder)
        for name in (os.path.join(os.path.dirname(os.path.dirname(root)), "cos-instances.json"),
                     os.path.join(root, "cos-config.yaml"), os.path.join(root, "needs-input", "roles.json")):
            self.assertEqual(os.stat(name).st_mode & 0o777, 0o600, name)
        self.assertRegex(self.cos("ann", "shared", "status"), r"forced-push protection: confirmed by ann on \d{4}-")
        before = sorted(os.listdir(root))
        for pin in ("0" * 40, "1" * 40):
            out = self.cos("ann", "shared", "join", "--name", "acme", "--remote", self.remote, "--pinned", pin,
                           *self.keyargs("ann", "pc"), rc=2)
            self.assertIn("leave it first", out)
        self.assertEqual(sorted(os.listdir(root)), before)
        with open(os.path.join(root, "cos-config.yaml")) as f:
            text = f.read()
        self.assertNotIn("PRIVATE KEY", text)
        self.cos("ann", "shared", "nonsense", rc=2)


if __name__ == "__main__":
    unittest.main()
