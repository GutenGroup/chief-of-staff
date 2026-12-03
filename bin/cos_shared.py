"""cos_shared.py - the store of a shared Chief of Staff (docs/SHARED-INSTANCE.md, build step 1). Standard library only.

The remote branch of a private git repository is the only truth. This keeps a bare cache of it: there is no work tree,
nothing is read from or written to files in the repository, and every change exists only once the remote accepted it.

  refresh()          fetch, refuse a rewritten branch, verify every new commit
  read(path)         the current content of a document, with its version
  records(prefix)    never-edited records, each with who really signed it (or why it is only a finding)
  add_record(...)    a new record under a unique name; replayed when another writer pushed first
  write_doc(...)     a document, written against the version the writer read; refused when it changed

Trust (design section 4): everyone who can write the store is trusted not to destroy it. Signatures stop a record
being accepted under another name. A commit is judged by the keys that were valid before it, starting from a first
commit each computer pins. Changing who has authority needs confirmations, which arrive in build step 2; until then
every later change to an authority file is ignored.
"""
import json
import os
import re
import secrets
import subprocess
import tempfile
import time

BRANCH = "main"
RECORD_DIRS = ("orders/", "order-events/", "approvals/", "decisions/", "outbox/")
DOC_DIRS = ("context/", "leases/")
AUTHORITY_FILES = ("instance.yaml",)
AUTHORITY_DIRS = ("principals/", "computers/", "rules/")
KEY_FIELDS = ("ordinary", "presence", "key")
RETRIES = 8

SECRET_RX = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{40,}")),
    ("AWS key id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[0-9A-Za-z-]{20,}")),
    ("API key", re.compile(r"\bsk-[A-Za-z0-9_-]{32,}")),
    ("password line", re.compile(r"(?im)^\s*[\"']?(?:password|passwd|secret|token|api[_-]?key)[\"']?\s*[:=]\s*\S{8,}")),
]


class StoreError(Exception):
    pass


class Offline(StoreError):
    pass


class Rewritten(StoreError):
    pass


class Conflict(StoreError):
    pass


class Secret(StoreError):
    pass


def check_path(path):
    parts = str(path).split("/")
    if not path or path.startswith("/") or "\\" in path or "\0" in path or "\n" in path \
            or any(p in ("", ".", "..") or p.lower() == ".git" for p in parts):
        raise StoreError("not a store path: %r" % path)
    return path


def is_authority(path):
    return path in AUTHORITY_FILES or path.startswith(AUTHORITY_DIRS)


def find_secret(text):
    for name, rx in SECRET_RX:
        if rx.search(text):
            return name
    return ""


def _name(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise StoreError("the store holds a file name that is not UTF-8: %r" % raw[:80])


class Store:
    def __init__(self, cache, remote, pinned, key=None, signer=None):
        """cache: folder for the bare cache. pinned: the first commit, checked by a person when joining.
        key + signer: the private (or agent-held public) key file this computer signs with, and its name in the
        store, e.g. "principals/ann/ordinary" or "computers/office/key"."""
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", str(pinned)):
            raise StoreError("the pinned first commit must be a full commit id")
        if not remote or str(remote).startswith("-"):
            raise StoreError("not a store location: %r" % remote)
        self.cache = os.path.abspath(cache)
        self.remote = remote
        self.pinned = pinned
        self.key = key
        self.signer = signer

    # ---------------------------------------------------------------- git
    def git(self, *args, data=None, env=None, check=True):
        cmd = ["git", "--git-dir", self.cache, "-c", "core.hooksPath=/dev/null", "-c", "gpg.format=ssh",
               "-c", "gpg.openpgp.program=false", "-c", "gpg.x509.program=false",
               "-c", "transfer.fsckObjects=true", "-c", "log.showSignature=false"] + list(args)
        full = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
        full.update(env or {})
        try:
            r = subprocess.run(cmd, input=data, capture_output=True, env=full, timeout=120)
        except subprocess.TimeoutExpired:
            raise Offline("git timed out: %s" % args[0])
        if check and r.returncode != 0:
            raise StoreError("git %s failed: %s" % (args[0], r.stderr.decode("utf-8", "replace").strip()[:400]))
        return r

    def text(self, *args, **kw):
        return self.git(*args, **kw).stdout.decode("utf-8", "replace").strip()

    def _ensure(self):
        if not os.path.isdir(self.cache):
            os.makedirs(self.cache, mode=0o700)
            self.git("init", "--bare", "--quiet")
        os.chmod(self.cache, 0o700)

    def _state_file(self):
        return os.path.join(self.cache, "cos-verified.json")

    def _load_state(self):
        try:
            with open(self._state_file(), encoding="utf-8") as f:
                state = json.load(f)
        except FileNotFoundError:
            return None
        except ValueError:
            raise StoreError("the cache record is damaged; remove %s and refresh" % self.cache)
        if state.get("pinned") != self.pinned:
            raise StoreError("the cache was verified from another first commit; remove the cache and join again")
        return state

    def _save_state(self, state):
        tmp = "%s.%d.tmp" % (self._state_file(), os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self._state_file())

    # ---------------------------------------------------------------- reading objects
    def tree(self, commit, prefix=""):
        """{path: blob} of ordinary files. Symlinks and submodules are never followed or listed."""
        args = ["ls-tree", "-r", "-z", "--full-tree", commit] + (["--", prefix] if prefix else [])
        out = {}
        for entry in self.git(*args).stdout.split(b"\0"):
            if not entry:
                continue
            meta, path = entry.split(b"\t", 1)
            mode, kind, blob = meta.split()
            if kind == b"blob" and mode in (b"100644", b"100755"):
                out[_name(path)] = blob.decode()
        return out

    def blob(self, sha):
        return self.git("cat-file", "blob", sha).stdout.decode("utf-8", "replace")

    # ---------------------------------------------------------------- keys and verification
    def keys_in(self, files):
        """{signer name: public key line} from the authority files of one verified tree."""
        keys = {}
        for path, sha in files.items():
            m = re.match(r"^(principals|computers)/([a-z0-9][a-z0-9_-]{0,63})\.yaml$", path)
            if not m:
                continue
            for line in self.blob(sha).splitlines():
                k = re.match(r"^(%s)_key\s*:\s*[\"']?((?:sk-)?(?:ssh|ecdsa)-[\w@.-]+ [A-Za-z0-9+/=]+)" % "|".join(KEY_FIELDS),
                             line)
                if not k:
                    k = re.match(r"^(key)\s*:\s*[\"']?((?:sk-)?(?:ssh|ecdsa)-[\w@.-]+ [A-Za-z0-9+/=]+)", line)
                if k:
                    keys["%s/%s/%s" % (m.group(1), m.group(2), k.group(1))] = k.group(2)
        return keys

    def signer_of(self, commit, keys):
        """The name whose key signed this commit, judged against `keys` only; "" when nobody listed did."""
        if not keys:
            return ""
        raw = self.git("cat-file", "commit", commit).stdout.split(b"\n\n", 1)[0]
        if b"\ngpgsig -----BEGIN SSH SIGNATURE-----" not in raw and \
                b"\ngpgsig-sha256 -----BEGIN SSH SIGNATURE-----" not in raw:
            return ""
        with tempfile.NamedTemporaryFile("w", suffix=".signers", dir=self.cache, delete=False) as f:
            for name, pub in sorted(keys.items()):
                f.write('%s namespaces="git" %s\n' % (name, pub))
        try:
            out = self.text("-c", "gpg.ssh.allowedSignersFile=" + f.name, "-c", "gpg.ssh.program=ssh-keygen",
                            "-c", "gpg.ssh.revocationFile=", "log", "-1", "--format=%G?%x09%GS", commit)
        finally:
            os.remove(f.name)
        status, _, name = out.partition("\t")
        return name if status == "G" and name in keys else ""

    def _changes(self, commit):
        out = self.git("diff-tree", "-r", "-z", "--no-renames", "--no-commit-id", "--name-status", commit).stdout
        parts = [_name(p) for p in out.split(b"\0") if p]
        return list(zip(parts[0::2], parts[1::2]))

    def refresh(self):
        """Fetch and verify. Returns the state. Raises Offline, or Rewritten when history was replaced."""
        self._ensure()
        r = self.git("fetch", "--quiet", "--no-tags", self.remote, "+refs/heads/%s:refs/cos/remote" % BRANCH,
                     check=False)
        if r.returncode != 0:
            raise Offline("cannot reach the store: %s" % r.stderr.decode("utf-8", "replace").strip()[:300])
        head = self.text("rev-parse", "refs/cos/remote")
        state = self._load_state()
        if state is None:
            if self.git("merge-base", "--is-ancestor", self.pinned, head, check=False).returncode != 0:
                raise Rewritten("the pinned first commit is not in the store")
            if self.text("rev-list", "--parents", "-n", "1", self.pinned).split()[1:]:
                raise StoreError("the pinned commit is not a first commit")
            files = self.tree(self.pinned)
            state = {"pinned": self.pinned, "head": self.pinned, "keys": self.keys_in(files),
                     "authority": {p: s for p, s in files.items() if is_authority(p)}, "added": {}, "touched": []}
        if self.git("merge-base", "--is-ancestor", state["head"], head, check=False).returncode != 0:
            raise Rewritten("the store no longer contains the last verified commit %s" % state["head"][:12])
        return self._walk(state, head)

    def _walk(self, state, head):
        """Verify every commit after state["head"] up to `head`, then save. No network."""
        rows = self.text("rev-list", "--reverse", "--parents", "%s..%s" % (state["head"], head)).splitlines()
        last = state["head"]
        for row in rows:
            commit, parents = row.split()[0], row.split()[1:]
            if parents != [last]:
                raise StoreError("the store history is not a single line at %s; it takes no merges" % commit[:12])
            signer = self.signer_of(commit, state["keys"])
            for status, path in self._changes(commit):
                if not path.startswith(RECORD_DIRS):
                    continue
                if status == "A" and path not in state["added"] and path not in state["touched"]:
                    state["added"][path] = signer
                else:  # a record is written once; anything later makes it a finding for good
                    state["added"].pop(path, None)
                    if path not in state["touched"]:
                        state["touched"].append(path)
            last = commit
        # Authority files and keys stay those of the pinned commit until confirmations exist (build step 2).
        state["head"] = head
        self._save_state(state)
        return state

    def read(self, path):
        """(content, version) of a document or authority file; (None, None) when absent. Refreshes first.
        Records are read only through records(), which says who signed each one."""
        check_path(path)
        if not (path.startswith(DOC_DIRS) or is_authority(path)):
            raise StoreError("not a document; records are read with records(): %r" % path)
        state = self.refresh()
        if is_authority(path):
            sha = state["authority"].get(path)
        else:
            sha = self.tree(state["head"], path).get(path)
        return (self.blob(sha), sha) if sha else (None, None)

    def records(self, prefix):
        """[{path, data, signer, finding}] for every record under prefix. Refreshes first."""
        state = self.refresh()
        if not prefix.startswith(RECORD_DIRS):
            raise StoreError("not a record folder: %r" % prefix)
        out = []
        for path, sha in sorted(self.tree(state["head"], prefix.rstrip("/")).items()):
            signer, finding = state["added"].get(path, ""), ""
            data = None
            try:
                data = json.loads(self.blob(sha))
            except ValueError:
                finding = "not readable"
            if path in state["touched"]:
                signer, finding = "", "edited after it was written"
            elif not signer:
                finding = finding or "not signed by a listed key"
            elif not isinstance(data, dict):
                finding = "not a record object"
            elif data.get("by") != signer:
                finding = "names %s but was signed by %s" % (data.get("by"), signer)
            out.append({"path": path, "data": data, "signer": "" if finding else signer, "finding": finding})
        return out

    # ---------------------------------------------------------------- writing
    def _commit(self, parent, files, message):
        """(commit, {path: blob}): a signed commit on `parent` that sets files {path: text}. No work tree."""
        if not (self.key and self.signer):
            raise StoreError("this computer has no signing key set")
        with tempfile.TemporaryDirectory(dir=self.cache) as tmp:
            env = {"GIT_INDEX_FILE": os.path.join(tmp, "index")}
            self.git("read-tree", parent, env=env)
            blobs = {}
            for path, body in files.items():
                blob = self.text("hash-object", "-w", "--stdin", data=body.encode("utf-8"))
                self.git("update-index", "--add", "--cacheinfo", "100644,%s,%s" % (blob, path), env=env)
                blobs[path] = blob
            tree = self.text("write-tree", env=env)
        who = {"GIT_AUTHOR_NAME": self.signer, "GIT_AUTHOR_EMAIL": "cos@localhost",
               "GIT_COMMITTER_NAME": self.signer, "GIT_COMMITTER_EMAIL": "cos@localhost"}
        return self.text("-c", "user.signingkey=" + self.key, "commit-tree", tree, "-p", parent, "-S",
                         "-m", message, env=who), blobs

    def _publish(self, files, message, guard):
        """Commit on the current head and push without force; `guard(state)` runs against every head tried.
        Returns {path: blob} of exactly what this call wrote."""
        for path, body in files.items():
            check_path(path)
            if is_authority(path):
                raise StoreError("authority files change only with confirmations (build step 2): %s" % path)
            if not path.startswith(RECORD_DIRS + DOC_DIRS):
                raise StoreError("not a folder this client writes: %s" % path)
            found = find_secret(body) or find_secret(path) or find_secret(message)
            if found:
                raise Secret("not pushed: %s looks like it holds a %s" % (path, found))
        for attempt in range(RETRIES):
            state = self.refresh()
            guard(state)
            commit, blobs = self._commit(state["head"], files, message)
            if self.signer_of(commit, state["keys"]) != self.signer:
                raise StoreError("this key is not listed for %s; nothing pushed" % self.signer)
            r = self.git("push", "--quiet", self.remote, "%s:refs/heads/%s" % (commit, BRANCH), check=False)
            if r.returncode == 0:
                self._walk(state, commit)  # our own accepted commit is verified history from now on
                return blobs
            time.sleep(0.05 * (attempt + 1))
        raise Conflict("the store kept changing or refused the push: %s"
                       % r.stderr.decode("utf-8", "replace").strip()[:300])

    def add_record(self, folder, data, suffix=".json"):
        """Write a new record under a unique name in `folder`. Returns its path."""
        if not folder.startswith(RECORD_DIRS) and not (folder + "/").startswith(RECORD_DIRS):
            raise StoreError("not a record folder: %r" % folder)
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        path = "%s/%s-%s%s" % (folder.rstrip("/"), stamp, secrets.token_hex(6), suffix)
        body = json.dumps(dict(data, by=self.signer), indent=1, sort_keys=True) + "\n"

        def unique(state):
            if path in self.tree(state["head"], path):
                raise Conflict("record name taken: %s" % path)

        self._publish({path: body}, "record %s" % path, unique)
        return path

    def write_doc(self, path, body, version):
        """Replace a document read at `version` (None: it must not exist yet). Conflict when it changed."""
        check_path(path)
        if not path.startswith(DOC_DIRS):
            raise StoreError("not a document folder: %r" % path)

        def unchanged(state):
            now = self.tree(state["head"], path).get(path)
            if now != version:
                raise Conflict("%s changed since it was read; read it again and re-apply" % path)

        return self._publish({path: body}, "write %s" % path, unchanged)[path]
