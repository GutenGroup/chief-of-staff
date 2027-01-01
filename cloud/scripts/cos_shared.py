"""cos_shared.py - the store of a shared Chief of Staff (docs/SHARED-INSTANCE.md, build steps 1 and 2). Standard library only.

The remote branch of a private git repository is the only truth. This keeps a bare cache of it: there is no work tree,
nothing is read from or written to files in the repository, and every change exists only once the remote accepted it.

  refresh()          fetch, refuse a rewritten branch, verify every new commit
  read(path)         the current content of a document, with its version
  records(prefix)    never-edited records, each with who really signed it (or why it is only a finding)
  add_record(...)    a new record under a unique name; replayed when another writer pushed first
  write_doc(...)     a document, written against the version the writer read; refused when it changed

Trust (design section 4): everyone who can write the store is trusted not to destroy it. Signatures stop a record
being accepted under another name. A commit is judged by the keys that were valid before it, starting from a first
commit each computer pins. Authority files are never taken from the branch after that commit: they change only
through a proposal that every other active principal confirms with their presence key.
"""
import hashlib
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
PROPOSALS = "approvals/authority/"      # proposals to change authority files
CONFIRMS = "approvals/confirm/"         # presence-signed confirmations of one proposal
LEASE_RX = re.compile(r"^leases/([a-z0-9][a-z0-9_-]{0,63})\.json$")
PRINCIPAL_RX = re.compile(r"^principals/([a-z0-9][a-z0-9_-]{0,63})\.yaml$")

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


def digest(changes, base):
    """What a confirmation confirms: exactly these new contents on exactly these old ones."""
    body = json.dumps({"changes": changes, "base": base}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def needs_person(key):
    """True when this computer can only sign with `key` with a person present: a security key, or a private key
    file that does not open without a passphrase. A public key (agent-held) or an open private key is not. This
    checks the signing computer only; others cannot tell how a signature was made."""
    path = os.path.expanduser(str(key))
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            body = f.read(20000)
    except OSError:
        return False
    if "PRIVATE KEY" not in body:
        return False
    try:
        with open(path + ".pub", encoding="utf-8") as f:
            if f.read(40).startswith("sk-"):
                return True
    except OSError:
        pass
    r = subprocess.run(["ssh-keygen", "-y", "-P", "", "-f", path], capture_output=True,
                       env=dict(os.environ, SSH_AUTH_SOCK="", SSH_ASKPASS_REQUIRE="never"),
                       stdin=subprocess.DEVNULL, timeout=30)
    return r.returncode != 0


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
    def __init__(self, cache, remote, pinned, key=None, signer=None, presence_key=None):
        """cache: folder for the bare cache. pinned: the first commit, checked by a person when joining.
        key + signer: the private (or agent-held public) key file this computer signs with, and its name in the
        store, e.g. "principals/ann/ordinary" or "computers/office/key". presence_key: this principal's key that
        needs the person, used only by with_presence()."""
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", str(pinned)):
            raise StoreError("the pinned first commit must be a full commit id")
        if not remote or str(remote).startswith("-"):
            raise StoreError("not a store location: %r" % remote)
        self.cache = os.path.abspath(cache)
        self.remote = remote
        self.pinned = pinned
        self.key = key
        self.signer = signer
        self.presence_key = presence_key

    def with_presence(self):
        """This store signing as the same principal with the presence key. Refused when that key needs no person."""
        m = re.match(r"^principals/([^/]+)/", self.signer or "")
        if not (m and self.presence_key):
            raise StoreError("this computer has no presence key")
        if not needs_person(self.presence_key):
            raise StoreError("this key signs without a person, so it cannot be a presence key: %s" % self.presence_key)
        return Store(self.cache, self.remote, self.pinned, key=self.presence_key,
                     signer="principals/%s/presence" % m.group(1))

    # ---------------------------------------------------------------- git
    def git(self, *args, data=None, env=None, check=True):
        cmd = ["git", "--git-dir", self.cache, "-c", "core.hooksPath=/dev/null", "-c", "gpg.format=ssh",
               "-c", "gc.auto=0", "-c", "gc.autoDetach=false", "-c", "maintenance.auto=false",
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
    @staticmethod
    def shared_keys(keys):
        """True when one public key is listed under two names: signatures could not tell them apart."""
        return len(set(keys.values())) != len(keys)

    def keys_in(self, files):
        """{signer name: public key line} from verified authority contents {path: text}."""
        keys = {}
        for path, body in sorted(files.items()):
            m = re.match(r"^(principals|computers)/([a-z0-9][a-z0-9_-]{0,63})\.yaml$", path)
            if not m:
                continue
            fields = ("ordinary_key", "presence_key") if m.group(1) == "principals" else ("key",)
            for line in body.splitlines():
                k = re.match(r"^(%s)\s*:\s*[\"']?((?:sk-)?(?:ssh|ecdsa)-[\w@.-]+ [A-Za-z0-9+/=]+)" % "|".join(fields), line)
                if k:
                    keys["%s/%s/%s" % (m.group(1), m.group(2), k.group(1).replace("_key", ""))] = k.group(2)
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
            files = {p: self.blob(s) for p, s in self.tree(self.pinned).items() if is_authority(p)}
            state = {"pinned": self.pinned, "head": self.pinned, "keys": self.keys_in(files), "authority": files,
                     "added": {}, "touched": [], "seq": {}, "count": 0, "proposals": {}, "first": {},
                     "leases": {}}
            if self.shared_keys(state["keys"]):
                raise StoreError("the first commit lists one key under two names")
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
            fresh = []
            for status, path in self._changes(commit):
                lease = LEASE_RX.match(path)
                if lease and status != "D":
                    self._lease_change(state, commit, path, lease.group(1), signer)
                if not path.startswith(RECORD_DIRS):
                    continue
                if status == "A" and path not in state["added"] and path not in state["touched"]:
                    state["added"][path] = signer
                    state["count"] += 1
                    state["seq"][path] = state["count"]
                    fresh.append(path)
                    blob = self.tree(commit, path).get(path)
                    if signer and blob:  # what was validly written, kept for a later edit or deletion
                        state["first"][path] = {"blob": blob, "signer": signer}
                else:  # a record is written once; anything later makes it a finding for good
                    state["added"].pop(path, None)
                    state["proposals"].pop(path, None)
                    if path not in state["touched"]:
                        state["touched"].append(path)
            # Authority moves only after the commit was judged by the keys that were valid before it.
            for path in fresh:
                if path.startswith((PROPOSALS, CONFIRMS)) and state["added"][path]:
                    self._authority_record(state, commit, path, state["added"][path])
            last = commit
        state["head"] = head
        self._save_state(state)
        return state

    # ---------------------------------------------------------------- authority
    @staticmethod
    def principals(state):
        """Ids of the active principals in the verified authority."""
        listed = {m.group(1) for m in map(PRINCIPAL_RX.match, state["authority"]) if m}
        return {i for i in listed if any(k.startswith("principals/%s/" % i) for k in state["keys"])}

    def _authority_record(self, state, commit, path, signer):
        blob = self.tree(commit, path).get(path)
        try:
            data = json.loads(self.blob(blob)) if blob else None
        except ValueError:
            return
        if not (isinstance(data, dict) and data.get("by") == signer and signer.startswith("principals/")):
            return
        if path.startswith(PROPOSALS):
            changes, base = data.get("changes"), data.get("base")
            if self._well_formed(changes, base):
                state["proposals"][path] = {"changes": changes, "base": base, "confirmed": [], "applied": False}
            return
        target = data.get("proposal")
        proposal = state["proposals"].get(target) if isinstance(target, str) else None
        who = re.match(r"^principals/([^/]+)/presence$", signer)
        if not (proposal and who and not proposal["applied"]
                and data.get("digest") == digest(proposal["changes"], proposal["base"])):
            return
        if who.group(1) not in proposal["confirmed"]:
            proposal["confirmed"].append(who.group(1))
        self._apply(state, proposal)

    @staticmethod
    def _well_formed(changes, base):
        if not (isinstance(changes, dict) and changes and isinstance(base, dict) and set(base) == set(changes)):
            return False
        for path, body in changes.items():
            try:
                check_path(path)
            except StoreError:
                return False
            if not is_authority(path) or not (body is None or isinstance(body, str)) \
                    or not (base[path] is None or isinstance(base[path], str)):
                return False
        # Removing a principal is a proposal of its own: one person, nothing else. Otherwise one principal could
        # leave out everyone whose confirmation it would need.
        if any(body is None and PRINCIPAL_RX.match(path) for path, body in changes.items()) and len(changes) != 1:
            return False
        return True

    def required(self, state, changes):
        """Who must confirm: every active principal other than one being removed."""
        removed = {m.group(1) for p, m in ((p, PRINCIPAL_RX.match(p)) for p, body in changes.items() if body is None)
                   if m}
        return self.principals(state) - removed

    def _apply(self, state, proposal):
        changes = proposal["changes"]
        need = self.required(state, changes)
        if not need or not need <= set(proposal["confirmed"]):
            return
        if any(state["authority"].get(p) != proposal["base"][p] for p in changes):
            return  # made for older contents: never applied
        after = dict(state["authority"])
        for path, body in changes.items():
            if body is None:
                after.pop(path, None)
            else:
                after[path] = body
        keys = self.keys_in(after)
        if self.shared_keys(keys):
            return  # one key under two names
        if not any(k.endswith("/presence") for k in keys):
            return  # would leave nobody able to confirm anything again
        state["authority"], state["keys"], proposal["applied"] = after, keys, True
        for other in state["proposals"].values():
            if not other["applied"]:
                other["confirmed"] = []  # given under the old authority: confirm again

    def _lease_change(self, state, commit, path, name, signer):
        """Move a verified lease only by a listed computer's own, well-ordered change; anything else is ignored."""
        if not signer.startswith("computers/"):
            return
        blob = self.tree(commit, path).get(path)
        try:
            d = json.loads(self.blob(blob)) if blob else None
        except ValueError:
            return
        if not (isinstance(d, dict) and d.get("by") == signer and type(d.get("number")) is int
                and type(d.get("renewal")) is int and isinstance(d.get("holder"), str)):
            return
        old = state["leases"].get(name)
        new = {"holder": d["holder"], "number": d["number"], "renewal": d["renewal"]}
        if new["holder"] == "":  # a release, by the holder only
            ok = bool(old) and old["holder"] == signer and new["number"] == old["number"]
        elif new["holder"] != signer:
            ok = False
        elif old and old["holder"] == signer:
            ok = new["number"] == old["number"] and new["renewal"] == old["renewal"] + 1
        else:  # first holder, or a takeover: a higher number every time
            ok = new["number"] == (old["number"] + 1 if old else 1) and new["renewal"] == 0
        if ok:
            state["leases"][name] = new

    def read(self, path):
        """(content, version) of a document or authority file; (None, None) when absent. Refreshes first.
        Records are read only through records(), which says who signed each one."""
        check_path(path)
        if not (path.startswith(DOC_DIRS) or is_authority(path)):
            raise StoreError("not a document; records are read with records(): %r" % path)
        state = self.refresh()
        if is_authority(path):
            body = state["authority"].get(path)
            if body is None:
                return None, None
            return body, self.text("hash-object", "--stdin", data=body.encode("utf-8"))
        sha = self.tree(state["head"], path).get(path)
        return (self.blob(sha), sha) if sha else (None, None)

    def records(self, prefix):
        """[{path, data, signer, finding, seq, first}] for every record under prefix. Refreshes first.
        first: for a record edited or deleted after a listed key wrote it, the original {data, signer}."""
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
            out.append({"path": path, "data": data, "signer": "" if finding else signer, "finding": finding,
                        "seq": state["seq"].get(path, 0), "first": self._original(state, path)})
        present = {r["path"] for r in out}
        out += [{"path": p, "data": None, "signer": "", "finding": "deleted after it was written",
                 "seq": state["seq"].get(p, 0), "first": self._original(state, p)} for p in sorted(state["touched"])
                if p.startswith(prefix) and p not in present]
        return out

    def _original(self, state, path):
        first = state["first"].get(path)
        if not (first and path in state["touched"]):
            return None
        try:
            data = json.loads(self.blob(first["blob"]))
        except ValueError:
            return None
        if not (isinstance(data, dict) and data.get("by") == first["signer"]):
            return None
        return {"data": data, "signer": first["signer"]}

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
        if self.signer.endswith("/presence"):
            who["SSH_AUTH_SOCK"] = ""  # an agent holding the key must not sign in the person's place
        return self.text("-c", "user.signingkey=" + self.key, "commit-tree", tree, "-p", parent, "-S",
                         "-m", message, env=who), blobs

    def _publish(self, files, message, guard):
        """Commit on the current head and push without force; `guard(state)` runs against every head tried.
        Returns {path: blob} of exactly what this call wrote."""
        for path, body in files.items():
            check_path(path)
            if is_authority(path):
                raise StoreError("authority files change only through a confirmed proposal: %s" % path)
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

    def propose(self, changes):
        """Propose new authority contents {path: text, or None to remove}. Returns the proposal's path."""
        state = self.refresh()
        base = {p: state["authority"].get(p) for p in changes}
        if not self._well_formed(changes, base):
            raise StoreError("a proposal changes authority files only")
        return self.add_record(PROPOSALS.rstrip("/"), {"changes": changes, "base": base})

    def confirm(self, proposal):
        """Confirm one proposal with the presence key. Returns True when that put it into effect."""
        signed = self.with_presence()
        found = signed.refresh()["proposals"].get(proposal)
        if not found:
            raise StoreError("no valid proposal at %r" % proposal)
        signed.add_record(CONFIRMS.rstrip("/"),
                          {"proposal": proposal, "digest": digest(found["changes"], found["base"])})
        return signed.refresh()["proposals"][proposal]["applied"]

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
