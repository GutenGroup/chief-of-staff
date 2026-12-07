#!/usr/bin/env python3
"""cos_instance.py - `cos shared`: set up, join, run and leave a shared Chief of Staff (docs/SHARED-INSTANCE.md).

  cos shared init   --name N --kind company|department --scope S --remote R --me ID --ordinary-key K
                    --presence-key K --computer C --computer-key K --history-protected yes
                    [--account A] [--custodian ID]
  cos shared join   --name N --remote R --pinned COMMIT --me ID --ordinary-key K --presence-key K
                    --computer C --computer-key K
  cos shared status | orders | items | proposals | unknown | reports [--instance N]
  cos shared report "<line>"                                        (the holder's report to the principals)
  cos shared order "<words>" --scope S [--access|--account-step|--permission|--key-step "<exact step>"]... [--replaces P]
  cos shared stop <scope> | withdraw <order> | done <order> | conflict <order> <other> "<why>"
  cos shared item legal|money|big "<packet>" | approve <item>        (approve: run by the person, in a terminal)
  cos shared propose <store path> <file|--remove> | confirm <proposal> (confirm: run by the person, in a terminal)
  cos shared claim <kind> "<exact step>" (--order P | --item P) | result <claim> sent|failed
  cos shared resolve <claim> sent|not-sent|again
  cos shared read <path> | write <path> <file> --version V|new
  cos shared lease keep|status|release | runner
  cos shared session add <session id> | import <file>... --as <folder> | leave | dissolve --export <folder>

Setup creates no repository, account or access: the store repository must exist, be private and be empty.
This command never asks for, reads or stores a password. A presence key's passphrase is typed by its owner.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import cos_lease as L  # noqa: E402
import cos_orders as O  # noqa: E402
import cos_outbox as B  # noqa: E402
import cos_shared as S  # noqa: E402
import cosconfig as C  # noqa: E402
import costate  # noqa: E402

SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
STEP_FLAGS = {"--access": "access", "--account-step": "account", "--permission": "permission", "--key-step": "key"}


class Usage(Exception):
    pass


def home(*parts):
    return os.path.join(os.path.expanduser("~"), ".claude", *parts)


def parse(rest, flags, repeat=()):
    words, got = [], {}
    i = 0
    while i < len(rest):
        a = rest[i]
        if a.startswith("--"):
            if a not in flags and a not in repeat:
                raise Usage("unknown option %s; nothing changed" % a)
            if i + 1 >= len(rest):
                raise Usage("%s needs a value" % a)
            if a in repeat:
                got.setdefault("steps", []).append({"kind": STEP_FLAGS[a], "what": rest[i + 1]})
            else:
                got[a[2:]] = rest[i + 1]
            i += 2
        else:
            words.append(a)
            i += 1
    return words, got


def need(got, *names):
    missing = ["--" + n for n in names if not got.get(n)]
    if missing:
        raise Usage("missing: %s" % " ".join(missing))
    return [got[n] for n in names]


def slug(value, what):
    if not SLUG.fullmatch(value or ""):
        raise Usage("%s must be lower-case letters, digits, - or _: %r" % (what, value))
    return value


def public_key(key):
    """The public line for a key file, without opening the private key."""
    path = os.path.expanduser(key)
    for candidate in (path + ".pub", path if path.endswith(".pub") else None):
        if candidate and os.path.isfile(candidate):
            with open(candidate, encoding="utf-8") as f:
                parts = f.read().split()
            if len(parts) >= 2:
                return " ".join(parts[:2])
    raise Usage("no public key file next to %s" % key)


def check_keys(got):
    ordinary, presence, computer = need(got, "ordinary-key", "presence-key", "computer-key")
    if not S.needs_person(presence):
        raise Usage("the presence key must need you for every use (a passphrase or a security key): %s" % presence)
    pubs = [public_key(k) for k in (ordinary, presence, computer)]
    if len(set(pubs)) != 3:
        raise Usage("the ordinary key, the presence key and the computer key must be three different keys")
    return pubs


def principal_entry(me, pubs):
    return "id: %s\nordinary_key: %s\npresence_key: %s\n" % (me, pubs[0], pubs[1])


# ---------------------------------------------------------------- local install of an instance
def paths(name):
    root = home("cos-instances", name)
    return {"root": root, "config": os.path.join(root, "cos-config.yaml"),
            "state": os.path.join(root, "needs-input"), "data": os.path.join(root, "data")}


def registry():
    try:
        with open(home("cos-instances.json"), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    except ValueError:
        raise Usage("~/.claude/cos-instances.json is damaged; fix it first")
    return data.get("instances") or []


def write_private(path, text):
    """Replace a file atomically, readable by this user only."""
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def save_registry(rows):
    os.makedirs(home(), exist_ok=True)
    write_private(home("cos-instances.json"), json.dumps({"instances": rows}, indent=1))


def install(name, got, pinned):
    p = paths(name)
    for d in (home("cos-instances"), p["root"], p["state"], p["data"]):
        os.makedirs(d, mode=0o700, exist_ok=True)
        os.chmod(d, 0o700)
    values = {"instance": name, "data_root": p["data"], "state_dir": p["state"], "store_remote": got["remote"],
              "store_pinned": pinned, "principal": got["me"], "ordinary_key": got["ordinary-key"],
              "presence_key": got["presence-key"], "computer": got["computer"], "computer_key": got["computer-key"]}
    for k, v in values.items():
        if "\n" in v or '"' in v:
            raise Usage("a value may not hold quotes or new lines: %s" % k)
    write_private(p["config"], "# A shared Chief of Staff instance on this computer. Holds no password, key or token.\n"
                  + "".join('%s: "%s"\n' % kv for kv in values.items()))
    roles = os.path.join(p["state"], "roles.json")
    if not os.path.exists(roles):
        write_private(roles, '{"sessions": {}}')
    save_registry([r for r in registry() if r.get("name") != name]
                  + [{"name": name, "config": p["config"], "state_dir": p["state"]}])
    return p


def accepted_orders(state_dir, add=None):
    """The order paths a person accepted on this computer. An unreadable list is an empty one."""
    path = os.path.join(state_dir, "accepted-orders.json")
    try:
        with open(path, encoding="utf-8") as f:
            have = [str(x) for x in json.load(f)]
    except (OSError, ValueError, TypeError):
        have = []
    if add and add not in have:
        have.append(add)
        write_private(path, json.dumps(have))
    return have


def current(got):
    """(name, config, state folder) of the instance named, or of the one this session belongs to."""
    name = got.get("instance") or C.CONFIG.get("instance")
    if not name:
        rows = registry()
        name = rows[0]["name"] if len(rows) == 1 else ""
    if not name:
        raise Usage("say which instance: --instance <name>")
    p = paths(slug(name, "the instance name"))
    if not os.path.isfile(p["config"]):
        raise Usage("no instance %r on this computer" % name)
    return name, C.load(p["config"]), p["state"]


def principal_store(config, state):
    return S.Store(os.path.join(state, "store"), str(config["store_remote"]), str(config["store_pinned"]),
                   key=os.path.expanduser(str(config["ordinary_key"])),
                   signer="principals/%s/ordinary" % config["principal"],
                   presence_key=os.path.expanduser(str(config["presence_key"])))


# ---------------------------------------------------------------- setup
def first_commit(remote, files, key, signer, cache):
    """The store's first commit, signed by the first principal. Only into an empty repository."""
    probe = subprocess.run(["git", "ls-remote", "--heads", "--tags", remote], capture_output=True, text=True,
                           timeout=120, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    if probe.returncode != 0:
        raise Usage("cannot reach the store repository: %s" % probe.stderr.strip()[:300])
    if probe.stdout.strip():
        raise Usage("the store repository is not empty; use `cos shared join`")
    store = S.Store(cache, remote, "0" * 40, key=key, signer=signer)
    store._ensure()
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        env = {"GIT_INDEX_FILE": os.path.join(tmp, "index")}
        store.git("read-tree", "--empty", env=env)
        for path, body in files.items():
            S.check_path(path)
            if S.find_secret(body):
                raise Usage("%s looks like it holds a secret; nothing pushed" % path)
            blob = store.text("hash-object", "-w", "--stdin", data=body.encode("utf-8"))
            store.git("update-index", "--add", "--cacheinfo", "100644,%s,%s" % (blob, path), env=env)
        tree = store.text("write-tree", env=env)
    who = {"GIT_AUTHOR_NAME": signer, "GIT_AUTHOR_EMAIL": "cos@localhost", "GIT_COMMITTER_NAME": signer,
           "GIT_COMMITTER_EMAIL": "cos@localhost"}
    commit = store.text("-c", "user.signingkey=" + key, "commit-tree", tree, "-S", "-m", "first commit", env=who)
    store.git("push", "--quiet", remote, "%s:refs/heads/%s" % (commit, S.BRANCH))
    return commit


def refuse_existing(name):
    if any(r.get("name") == name for r in registry()) or os.path.exists(paths(name)["root"]):
        raise Usage("an instance %r is already on this computer; leave it first (nothing changed)" % name)


def warn_passphrase(presence):
    if not public_key(presence).startswith("sk-"):
        print("note: the presence key is a passphrase file. Anyone or anything that learns the passphrase can sign "
              "with it; a security key is stronger. Make it yourself, in your own terminal.")


def attestation(config_store):
    body = config_store.read("instance.yaml")[0] or ""
    m = re.search(r"^history_protected\s*:\s*(.+)$", body, re.M)
    return m.group(1).strip() if m else "NOT RECORDED"


def cmd_init(rest):
    _, got = parse(rest, ("--name", "--kind", "--scope", "--remote", "--me", "--ordinary-key", "--presence-key",
                          "--computer", "--computer-key", "--account", "--custodian", "--history-protected"))
    name, kind, scope, remote, me, computer = need(got, "name", "kind", "scope", "remote", "me", "computer")
    slug(name, "the instance name"), slug(me, "your id"), slug(computer, "the computer name")
    if kind not in ("company", "department"):
        raise Usage("--kind is company or department")
    refuse_existing(name)
    if got.get("history-protected") != "yes":
        raise Usage("first turn on the host's protection against forced pushes and deletion for the store's %s branch, "
                    "then pass --history-protected yes. Without it a rewritten history can drop a stop for any "
                    "computer that joins afterwards." % S.BRANCH)
    pubs = check_keys(got)
    custodian = got.get("custodian") or me
    files = {"instance.yaml": "name: %s\nkind: %s\nscope: %s\naccount: %s\ncustodian: %s\n"
                              "history_protected: confirmed by %s on %s\n"
                              % (name, kind, json.dumps(scope), json.dumps(got.get("account") or ""), custodian, me,
                                 time.strftime("%Y-%m-%d", time.gmtime())),
             "principals/%s.yaml" % me: principal_entry(me, pubs),
             "computers/%s.yaml" % computer: "key: %s\n" % pubs[2]}
    p = paths(name)
    os.makedirs(p["state"], mode=0o700, exist_ok=True)
    pinned = first_commit(remote, files, os.path.expanduser(got["ordinary-key"]), "principals/%s/ordinary" % me,
                          os.path.join(p["state"], "store"))
    shutil.rmtree(os.path.join(p["state"], "store"))
    install(name, got, pinned)
    principal_store(C.load(p["config"]), p["state"]).refresh()
    print("instance %s set up. First commit (give it to each principal who joins, and check it together):\n%s"
          % (name, pinned))
    warn_passphrase(got["presence-key"])
    print("next: cos shared session add <this session id> --instance %s" % name)
    return 0


def cmd_join(rest):
    _, got = parse(rest, ("--name", "--remote", "--pinned", "--me", "--ordinary-key", "--presence-key",
                          "--computer", "--computer-key"))
    name, remote, pinned, me, computer = need(got, "name", "remote", "pinned", "me", "computer")
    slug(name, "the instance name"), slug(me, "your id"), slug(computer, "the computer name")
    refuse_existing(name)
    pubs = check_keys(got)
    p = paths(name)
    for d in (home("cos-instances"), p["root"], p["state"]):  # p["root"] did not exist: ours to remove on failure
        os.makedirs(d, mode=0o700, exist_ok=True)
    try:
        S.Store(os.path.join(p["state"], "store"), remote, pinned).refresh()
    except S.StoreError as e:
        shutil.rmtree(p["root"], ignore_errors=True)
        raise Usage("not joined: %s" % e)
    install(name, got, pinned)
    store = principal_store(C.load(p["config"]), p["state"])
    state = store.refresh()
    keys = state["keys"]
    print("first commit %s\ninstance: %s\nlisted principals: %s\nforced-push protection: %s\nCheck all of these with "
          "another principal before you go on, and look at the protection on the host yourself."
          % (pinned, re.sub(r"(?s).*?^name:\s*(\S+).*", r"\1", store.read("instance.yaml")[0] or "?", flags=re.M),
             ", ".join(sorted(store.principals(state))), attestation(store)))
    listed = keys.get("principals/%s/ordinary" % me) == pubs[0] and keys.get("principals/%s/presence" % me) == pubs[1]
    machine = keys.get("computers/%s/key" % computer) == pubs[2]
    print("joined %s. Listed as principal: %s. This computer listed: %s." % (name, "yes" if listed else "pending",
                                                                          "yes" if machine else "pending"))
    for need_it, path, body in ((not listed, "principals/%s.yaml" % me, principal_entry(me, pubs)),
                                (not machine, "computers/%s.yaml" % computer, "key: %s\n" % pubs[2])):
        if need_it:
            print("\nAn existing principal proposes this and the others confirm it (public keys only):\n"
                  "--- %s\n%s" % (path, body))
    warn_passphrase(got["presence-key"])
    print("The instance's rules to confirm: the docs, SHARED-INSTANCE.md section 10.\n"
          "Your own Chief of Staff can now follow it: cos shared reports --instance %s" % name)
    return 0


# ---------------------------------------------------------------- everything else
def show(rows):
    print("\n".join(rows) if rows else "(none)")


def cmd(command, rest):
    if command == "init":
        return cmd_init(rest)
    if command == "join":
        return cmd_join(rest)
    removing = command == "propose" and "--remove" in rest
    rest = [a for a in rest if not (removing and a == "--remove")]
    words, got = parse(rest, ("--instance", "--scope", "--replaces", "--order", "--item", "--version", "--as",
                              "--export"), repeat=tuple(STEP_FLAGS))
    name, config, state_dir = current(got)
    store = principal_store(config, state_dir)

    def one(n=1):
        if len(words) != n:
            raise Usage("see `cos shared` for the form of %s" % command)
        return words[0] if n == 1 else words

    if command == "status":
        state = store.refresh()
        book = O.ledger(store)
        waiting = B.claims(store)
        lease = L.from_config(config, state_dir)
        held = state.get("leases", {}).get("loop") or {}
        show(["instance: %s" % name, "you: %s" % config["principal"],
              "principals: %s" % ", ".join(sorted(store.principals(state))),
              "holder: %s%s" % (held.get("holder") or "(nobody)",
                                " (this computer)" if held.get("holder") == lease.store.signer else ""),
              "open orders: %d" % sum(e["state"] == "open" for e in book.values()),
              "held by a conflict: %d" % sum(e["state"] == "held" for e in book.values()),
              "unknown outward actions: %d" % sum(c["state"] == "unknown" for c in waiting.values()),
              "proposals waiting: %d" % sum(not q["applied"] for q in state["proposals"].values()),
              "forced-push protection: %s" % attestation(store),
              "lease number: %s (a new number is a takeover)" % held.get("number", "-")])
    elif command == "orders":
        show(["%s  %s  by %s  [%s]  %s%s" % (p, e["state"], e["principal"] or "?", e["scope"], e["words"],
                                              "  (%s)" % e["why"] if e["why"] else "")
              for p, e in O.ledger(store).items()])
    elif command == "items":
        show(["%s  [%s]  %s  approved by: %s" % (r["path"], r["data"]["class"], r["data"]["packet"],
                                                O.approved(store, r["path"]) or "nobody")
              for r in store.records("approvals/items/") if not r["finding"]])
    elif command == "proposals":
        state = store.refresh()
        show(["%s  %s  confirmed by: %s%s" % (p, ", ".join(q["changes"]), ", ".join(q["confirmed"]) or "nobody",
                                              "  APPLIED" if q["applied"] else "")
              for p, q in state["proposals"].items()])
    elif command == "reports":
        show(["%s  %s  %s" % (r["path"].rsplit("/", 1)[-1][:16], r["data"]["line"], r["signer"].split("/")[1])
              for r in sorted(store.records("decisions/reports/"), key=lambda r: r["seq"])[-20:]
              if not r["finding"] and r["signer"].startswith("computers/") and "line" in r["data"]])
    elif command == "report":
        lease = L.from_config(config, state_dir)
        if not lease.held():
            raise Usage("only the computer holding the loop lease reports for the instance")
        print(lease.store.add_record("decisions/reports", {"line": " ".join(one().split())[:500]}))
    elif command == "unknown":
        show(["%s  %s  %s" % (p, c["data"]["kind"], c["data"]["what"])
              for p, c in B.claims(store).items() if c["state"] == "unknown"])
    elif command == "order":
        text = one()
        steps = got.get("steps")
        if steps:
            steps = [{"kind": "ordinary", "what": text}] + steps
        print(O.give(store, text, need(got, "scope")[0], steps=steps, replaces=got.get("replaces")))
    elif command == "stop":
        print(O.stop(store, one()))
    elif command in ("withdraw", "done"):
        print(getattr(O, command)(store, one()))
    elif command == "conflict":
        a, b, why = one(3)
        print(O.conflict(store, a, b, why))
    elif command == "item":
        cls, packet = one(2)
        print(O.item(store, cls, packet))
    elif command == "approve":
        print(O.approve(store, one()))
    elif command == "propose":
        if len(words) == 2 and not removing:
            with open(words[1], encoding="utf-8") as f:
                change = {words[0]: f.read()}
        elif len(words) == 1 and removing:
            change = {words[0]: None}
        else:
            raise Usage("propose <store path> <file>, or propose <store path> --remove")
        print(store.propose(change))
    elif command == "confirm":
        print("in effect" if store.confirm(one()) else "confirmed; waiting for the others")
    elif command == "accept":
        order = one()
        if not sys.stdin.isatty():
            raise Usage("accept is for the person, typed in their own terminal")
        entry = O.ledger(store).get(order)
        if not entry:
            raise Usage("no such order")
        print("order %s by %s (%s):\n%s" % (order, entry["principal"], entry["state"], entry["words"]))
        if input("Allow this computer to act on it? type yes: ").strip().lower() != "yes":
            raise Usage("not accepted")
        accepted_orders(state_dir, order)
        print("accepted on this computer")
    elif command == "claim":
        kind, what = one(2)
        if got.get("order") and not C.on(config.get("unattended")) and got.get("order") not in accepted_orders(state_dir):
            raise Usage("this order is not accepted on this computer: the person runs `cos shared accept %s` in their "
                        "own terminal, or sets `unattended: on`" % got.get("order"))
        print(B.claim(L.from_config(config, state_dir), kind, what, order=got.get("order"), item=got.get("item")))
    elif command == "result":
        claim, outcome = one(2)
        print(B.result(L.from_config(config, state_dir).store, claim, outcome))
    elif command == "resolve":
        claim, outcome = one(2)
        print(B.resolve(store, claim, outcome.replace("-", " ")))
    elif command == "read":
        body, version = store.read(one())
        if body is None:
            print("(not there)")
        else:
            sys.stderr.write("version: %s\n" % version)
            sys.stdout.write(body)
    elif command == "write":
        path, source = one(2)
        version = need(got, "version")[0]
        with open(source, encoding="utf-8") as f:
            print("version: %s" % store.write_doc(path, f.read(), None if version == "new" else version))
    elif command == "lease":
        action = one()
        lease = L.from_config(config, state_dir)
        if action == "keep":
            n = lease.keep()
            print("holding, lease %d" % n if n else "not the holder")
        elif action == "release":
            print("released" if lease.release() else "not the holder")
        elif action == "status":
            n = lease.held()
            print("holding, lease %d" % n if n else "not the holder")
        else:
            raise Usage("lease keep|status|release")
    elif command == "runner":
        print("Run this every 3 minutes on the computer that should hold the instance (cron or launchd):\n"
              "COS_CONFIG=%s %s %s shared lease keep --instance %s"
              % (paths(name)["config"], sys.executable, os.path.join(os.path.dirname(os.path.realpath(__file__)),
                                                                    "cos.py"), name))
    elif command == "session":
        action, session = one(2)
        if action != "add" or not re.fullmatch(r"[\w-]{4,80}", session):
            raise Usage("session add <session id>")
        for other in registry():
            if other.get("name") != name and costate.listed(str(other.get("state_dir")), session):
                raise Usage("that session already belongs to instance %s" % other.get("name"))
        roles = os.path.join(state_dir, "roles.json")
        with open(roles, encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("sessions", {})[session] = "Chief of Staff"
        write_private(roles, json.dumps(data))
        print("session belongs to %s now" % name)
    elif command == "import":
        folder = need(got, "as")[0].strip("/")
        if not words:
            raise Usage("import <file>... --as <folder under context/>")
        for source in words:
            with open(source, encoding="utf-8") as f:
                body = f.read()
            target = "context/%s/%s" % (folder, os.path.basename(source))
            store.write_doc(target, body, None)
            print("copied %s -> %s (the original is unchanged)" % (source, target))
    elif command in ("leave", "dissolve"):
        if command == "dissolve":
            out = os.path.abspath(need(got, "export")[0])
            os.makedirs(out, mode=0o700)
            state = store.refresh()
            for path, sha in store.tree(state["head"]).items():
                dest = os.path.join(out, S.check_path(path))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "w", encoding="utf-8") as f:
                    f.write(store.blob(sha))
            print("exported to %s" % out)
        try:
            L.from_config(config, state_dir).release()
        except S.StoreError:
            pass
        save_registry([r for r in registry() if r.get("name") != name])
        shutil.rmtree(paths(name)["root"])
        print("removed %s from this computer (cache, state and config)." % name)
        print("A person still has to: confirm your removal (another principal proposes it), withdraw the repository "
              "access, this computer's key and the account sessions, and the custodian renews the account sign-in. "
              "History, and anything already copied, cannot be taken back."
              + (" Dissolving: stop every loop and withdraw all access." if command == "dissolve" else ""))
    else:
        raise Usage("unknown command %r; nothing changed" % command)
    return 0


def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0 if argv else 2
    if "--help" in argv[1:] or "-h" in argv[1:]:
        print(__doc__)
        return 0
    try:
        return cmd(argv[0], argv[1:])
    except Usage as e:
        print("cos shared: %s" % e)
        return 2
    except S.StoreError as e:
        print("cos shared: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
