"""The shared instance store: local bare repository, throwaway keys, no network.
Run: python3 -m unittest discover -s tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "bin"))
import cos_shared as S  # noqa: E402


class SharedStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        os.environ.update(HOME=self.tmp, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        os.environ.pop("SSH_AUTH_SOCK", None)
        self.remote = self.path("remote.git")
        self.run_git(None, "init", "--bare", "--quiet", "--initial-branch=main", self.remote)
        self.keys = {name: self.keygen(name) for name in ("ann", "bob", "mallory")}
        seed = self.path("seed")
        self.run_git(None, "init", "--quiet", "--initial-branch=main", seed)
        files = {"instance.yaml": "name: Acme\n"}
        for name in ("ann", "bob"):
            files["principals/%s.yaml" % name] = "id: %s\nordinary_key: %s\n" % (name, self.pub(name))
        self.pinned = self.plain_commit(seed, files, push=False)
        self.run_git(seed, "push", "--quiet", self.remote, "main")

    # ---- helpers
    def path(self, *parts):
        return os.path.join(self.tmp, *parts)

    def run_git(self, cwd, *args):
        return subprocess.run(["git"] + list(args), cwd=cwd, check=True, capture_output=True, text=True,
                              timeout=60).stdout.strip()

    def keygen(self, name):
        key = self.path("key-" + name)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", key], check=True, timeout=60)
        return key

    def pub(self, name):
        with open(self.keys[name] + ".pub") as f:
            return " ".join(f.read().split()[:2])

    def plain_commit(self, repo, files, push=True, key=None):
        """A commit made outside the client, as any writer with access could."""
        for rel, body in files.items():
            p = os.path.join(repo, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(body)
        self.run_git(repo, "add", "-A")
        sign = ["-c", "gpg.format=ssh", "-c", "user.signingkey=" + self.keys[key]] if key else []
        self.run_git(repo, "-c", "user.name=x", "-c", "user.email=x@localhost", *sign, "commit", "--quiet",
                     "-S" if key else "--no-gpg-sign", "-m", "plain")
        if push:
            self.run_git(repo, "push", "--quiet", "origin", "HEAD:main")
        return self.run_git(repo, "rev-parse", "HEAD")

    def clone(self, name):
        repo = self.path(name)
        self.run_git(None, "clone", "--quiet", self.remote, repo)
        return repo

    def store(self, who, cache=None, remote=None):
        return S.Store(self.path(cache or "cache-" + who), remote or self.remote, self.pinned, key=self.keys[who],
                       signer="principals/%s/ordinary" % who)

    def head(self):
        return self.run_git(None, "--git-dir", self.remote, "rev-parse", "main")

    # ---- tests
    def test_two_writers_both_keep_their_records(self):
        a, b = self.store("ann"), self.store("bob")
        a.refresh()
        b.refresh()
        a.add_record("orders/2026", {"words": "one"})
        b.add_record("orders/2026", {"words": "two"})
        got = {r["data"]["words"]: (r["signer"], r["finding"]) for r in a.records("orders/")}
        self.assertEqual(got, {"one": ("principals/ann/ordinary", ""), "two": ("principals/bob/ordinary", "")})

    def test_a_push_that_loses_the_race_is_replayed(self):
        a, b = self.store("ann"), self.store("bob")
        real, raced = a._commit, []

        def commit(parent, files, message):
            made = real(parent, files, message)
            if not raced:
                raced.append(True)
                b.add_record("decisions", {"words": "first"})
            return made

        a._commit = commit
        a.add_record("decisions", {"words": "second"})
        self.assertEqual(sorted(r["data"]["words"] for r in a.records("decisions/")), ["first", "second"])

    def test_second_writer_of_a_document_is_refused_and_loses_nothing(self):
        a, b = self.store("ann"), self.store("bob")
        v = a.write_doc("context/Acme/plan.md", "v1\n", None)
        _, seen = b.read("context/Acme/plan.md")
        self.assertEqual(seen, v)
        a.write_doc("context/Acme/plan.md", "ann\n", v)
        with self.assertRaises(S.Conflict):
            b.write_doc("context/Acme/plan.md", "bob\n", seen)
        with self.assertRaises(S.Conflict):
            b.write_doc("context/Acme/plan.md", "bob\n", None)
        self.assertEqual(b.read("context/Acme/plan.md")[0], "ann\n")

    def test_unsigned_foreign_and_impersonating_records_are_findings(self):
        raw = self.clone("raw")
        self.plain_commit(raw, {"orders/2026/unsigned.json": json.dumps({"by": "principals/ann/ordinary"})})
        self.plain_commit(raw, {"orders/2026/foreign.json": json.dumps({"by": "principals/mallory/ordinary"})},
                          key="mallory")
        self.plain_commit(raw, {"orders/2026/asann.json": json.dumps({"by": "principals/ann/ordinary"})}, key="bob")
        got = {os.path.basename(r["path"]): r for r in self.store("ann").records("orders/")}
        self.assertEqual([r["signer"] for r in got.values()], ["", "", ""])
        self.assertIn("not signed", got["unsigned.json"]["finding"])
        self.assertIn("not signed", got["foreign.json"]["finding"])
        self.assertIn("was signed by principals/bob", got["asann.json"]["finding"])

    def test_a_record_edited_later_is_a_finding_even_when_signed(self):
        a = self.store("ann")
        path = a.add_record("orders/2026", {"words": "original"})
        raw = self.clone("raw")
        self.plain_commit(raw, {path: json.dumps({"by": "principals/bob/ordinary", "words": "changed"})}, key="bob")
        (r,) = a.records("orders/")
        self.assertEqual((r["signer"], r["finding"]), ("", "edited after it was written"))
        (r,) = self.store("ann", cache="fresh").records("orders/")
        self.assertEqual(r["finding"], "edited after it was written")

    def test_a_writer_cannot_add_a_key_without_confirmations(self):
        a = self.store("ann")
        a.refresh()
        raw = self.clone("raw")
        self.plain_commit(raw, {"principals/mallory.yaml": "ordinary_key: %s\n" % self.pub("mallory"),
                                "instance.yaml": "name: Taken\n"}, key="bob")
        self.plain_commit(raw, {"orders/2026/m.json": json.dumps({"by": "principals/mallory/ordinary"})},
                          key="mallory")
        (r,) = a.records("orders/")
        self.assertIn("not signed", r["finding"])
        self.assertEqual(a.read("instance.yaml")[0], "name: Acme\n")
        before = self.head()
        with self.assertRaises(S.StoreError):
            self.store("mallory").add_record("orders/2026", {"words": "x"})
        self.assertEqual(self.head(), before)
        with self.assertRaises(S.StoreError):
            a.write_doc("rules/x.md", "x", None)

    def test_a_rewritten_branch_is_refused(self):
        a = self.store("ann")
        a.add_record("orders/2026", {"words": "kept"})
        self.run_git(None, "--git-dir", self.remote, "update-ref", "refs/heads/main", self.pinned)
        with self.assertRaises(S.Rewritten):
            a.records("orders/")

    def test_a_wrong_first_commit_is_refused(self):
        s = S.Store(self.path("c"), self.remote, "0" * 40)
        with self.assertRaises(S.Rewritten):
            s.refresh()

    def test_secrets_are_not_pushed(self):
        a = self.store("ann")
        a.refresh()
        before = self.head()
        for body in ("-----BEGIN OPENSSH " + "PRIVATE KEY-----", "password: hunter2hunter2", "ghp_" + "a" * 36):
            with self.assertRaises(S.Secret):
                a.write_doc("context/Acme/notes.md", body, None)
        self.assertEqual(self.head(), before)

    def test_store_unreachable_writes_nothing(self):
        a = self.store("ann")
        a.refresh()
        a.remote = self.path("gone.git")
        with self.assertRaises(S.Offline):
            a.add_record("orders/2026", {"words": "x"})
        with self.assertRaises(S.Offline):
            a.read("context/Acme/plan.md")

    def test_write_returns_its_own_version_even_when_another_writer_follows(self):
        a, b = self.store("ann"), self.store("bob")
        v = a.write_doc("context/Acme/plan.md", "v1\n", None)
        real = a.git

        def git(*args, **kw):
            r = real(*args, **kw)
            if args[0] == "push" and r.returncode == 0:
                a.git = real
                b.write_doc("context/Acme/plan.md", "bob\n", b.read("context/Acme/plan.md")[1])
            return r

        a.git = git
        mine = a.write_doc("context/Acme/plan.md", "ann\n", v)
        self.assertEqual(mine, subprocess.run(["git", "hash-object", "--stdin"], input="ann\n", capture_output=True,
                                              text=True, check=True).stdout.strip())
        with self.assertRaises(S.Conflict):
            a.write_doc("context/Acme/plan.md", "ann again\n", mine)
        self.assertEqual(a.read("context/Acme/plan.md")[0], "bob\n")

    def test_records_cannot_be_read_around_verification(self):
        raw = self.clone("raw")
        self.plain_commit(raw, {"orders/2026/forged.json": "{}"})
        a = self.store("ann")
        for path in ("orders/2026/forged.json", "approvals/x/y.json", "decisions/z.md", "outbox/a/claim.json"):
            with self.assertRaises(S.StoreError):
                a.read(path)

    def test_a_signed_record_that_is_not_an_object_is_a_finding(self):
        raw = self.clone("raw")
        self.plain_commit(raw, {"orders/2026/list.json": "[1]"}, key="bob")
        (r,) = self.store("ann").records("orders/")
        self.assertEqual((r["signer"], r["finding"]), ("", "not a record object"))

    def test_a_merge_commit_is_refused(self):
        a = self.store("ann")
        a.refresh()
        raw = self.clone("raw")
        quiet = ["-c", "user.name=x", "-c", "user.email=x@localhost", "-c", "commit.gpgsign=false"]
        self.run_git(raw, "checkout", "--quiet", "-b", "side")
        self.plain_commit(raw, {"context/side.md": "s"}, push=False)
        self.run_git(raw, "checkout", "--quiet", "main")
        self.plain_commit(raw, {"context/main.md": "m"}, push=False)
        self.run_git(raw, *quiet, "merge", "--quiet", "--no-ff", "-m", "merge", "side")
        self.run_git(raw, "push", "--quiet", "origin", "main")
        with self.assertRaisesRegex(S.StoreError, "no merges"):
            a.refresh()

    def raw_commit(self, repo, body):
        made = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--stdin"], cwd=repo, input=body,
                              capture_output=True, check=True, timeout=60).stdout.decode().strip()
        self.run_git(repo, "push", "--quiet", "--force", "origin", made + ":refs/heads/main")
        return made

    def signed_record(self):
        """A record signed by ann, and a clone holding that commit's bytes."""
        a = self.store("ann")
        a.add_record("orders/2026", {"words": "pay"})
        raw = self.clone("raw")
        body = subprocess.run(["git", "cat-file", "commit", "HEAD"], cwd=raw, capture_output=True, check=True,
                              timeout=60).stdout
        return a, raw, body

    def test_a_tampered_signed_commit_loses_its_signer(self):
        a, raw, body = self.signed_record()
        changed = body.replace(b"\n\nrecord ", b"\n\nRecord ")
        self.assertNotEqual(changed, body)
        self.raw_commit(raw, changed)
        with self.assertRaises(S.Rewritten):
            a.records("orders/")
        (r,) = self.store("ann", cache="fresh").records("orders/")
        self.assertEqual(r["signer"], "")
        self.assertIn("not signed", r["finding"])

    def test_a_signed_commit_moved_to_a_new_parent_loses_its_signer(self):
        a, raw, body = self.signed_record()
        self.run_git(raw, "reset", "--quiet", "--hard", self.pinned)
        other = self.plain_commit(raw, {"context/other.md": "o"}, push=False)
        moved = body.replace(b"parent " + self.pinned.encode(), b"parent " + other.encode())
        self.assertNotEqual(moved, body)
        self.run_git(raw, "fetch", "--quiet", "origin")
        self.run_git(raw, "checkout", "--quiet", "origin/main", "--", "orders")
        self.raw_commit(raw, moved)
        (r,) = self.store("ann", cache="fresh").records("orders/")
        self.assertEqual(r["signer"], "")

    def test_a_pinned_commit_with_a_parent_is_refused(self):
        a = self.store("ann")
        a.add_record("orders/2026", {"words": "x"})
        later = S.Store(self.path("late"), self.remote, self.head())
        with self.assertRaisesRegex(S.StoreError, "not a first commit"):
            later.refresh()

    def test_a_record_turned_into_a_symlink_is_a_finding(self):
        a = self.store("ann")
        path = a.add_record("orders/2026", {"words": "x"})
        raw = self.clone("raw")
        os.remove(os.path.join(raw, path))
        os.symlink("/etc/hosts", os.path.join(raw, path))
        self.run_git(raw, "add", "-A")
        self.run_git(raw, "-c", "user.name=x", "-c", "user.email=x@localhost", "commit", "--quiet",
                     "--no-gpg-sign", "-m", "link")
        self.run_git(raw, "push", "--quiet", "origin", "HEAD:main")
        (r,) = a.records("orders/")
        self.assertEqual((r["signer"], r["finding"]), ("", "deleted after it was written"))
        self.assertIn(path, a.refresh()["touched"])
        os.remove(os.path.join(raw, path))
        self.plain_commit(raw, {path: json.dumps({"by": "principals/bob/ordinary"})}, key="bob")
        (r,) = a.records("orders/")
        self.assertEqual(r["finding"], "edited after it was written")

    def test_bad_pins_and_locations_are_refused(self):
        for pinned in ("main", "abc123", ""):
            with self.assertRaises(S.StoreError):
                S.Store(self.path("c"), self.remote, pinned)
        with self.assertRaises(S.StoreError):
            S.Store(self.path("c"), "--upload-pack=x", self.pinned)

    def test_a_damaged_cache_record_says_so(self):
        a = self.store("ann")
        a.refresh()
        with open(os.path.join(a.cache, "cos-verified.json"), "w") as f:
            f.write("{")
        with self.assertRaisesRegex(S.StoreError, "damaged"):
            a.refresh()

    def test_bad_paths_and_symlinks(self):
        a = self.store("ann")
        for bad in ("../x", "context/../rules/x", "/context/x", "context//x", "context/.git/x", "other/x"):
            with self.assertRaises(S.StoreError):
                a.write_doc(bad, "x", None)
        raw = self.clone("raw")
        os.makedirs(os.path.join(raw, "context"))
        os.symlink("/etc/hosts", os.path.join(raw, "context", "link"))
        self.run_git(raw, "add", "-A")
        self.run_git(raw, "-c", "user.name=x", "-c", "user.email=x@localhost", "commit", "--quiet",
                     "--no-gpg-sign", "-m", "link")
        self.run_git(raw, "push", "--quiet", "origin", "HEAD:main")
        self.assertEqual(a.read("context/link"), (None, None))

    def test_cache_is_private_and_bare(self):
        a = self.store("ann")
        a.add_record("decisions", {"words": "x"})
        self.assertEqual(os.stat(a.cache).st_mode & 0o777, 0o700)
        self.assertFalse(os.path.exists(os.path.join(a.cache, "decisions")))


if __name__ == "__main__":
    unittest.main()
