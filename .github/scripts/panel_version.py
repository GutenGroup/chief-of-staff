#!/usr/bin/env python3
"""Fail when a mod's code changed since the last release and its own version did not: installs keep the old code.

    python3 .github/scripts/panel_version.py <released ref> [<ref to release>] [--repo <git repo>]

Every folder under mods/ is a plugin of its own. Its tests/ folder is not shipped code. Exit 1 on a miss, and on
anything that cannot be read."""
import json
import subprocess
import sys


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("panel_version: git %s failed: %s" % (" ".join(args), r.stderr.strip()[:300]))
    return r.stdout


def version(repo, ref, mod):
    path = "mods/%s/.claude-plugin/plugin.json" % mod
    if not git(repo, "ls-tree", "--name-only", ref, "--", path).strip():
        return None
    try:
        return str(json.loads(git(repo, "show", "%s:%s" % (ref, path)))["version"])
    except (ValueError, KeyError, TypeError):
        raise SystemExit("panel_version: no readable version in %s at %s" % (path, ref))


def number(v):
    try:
        return tuple(int(x) for x in v.split("."))
    except ValueError:
        raise SystemExit("panel_version: %r is not a version number" % v)


def main(argv):
    args, repo = list(argv), "."
    if "--repo" in args:
        i = args.index("--repo")
        repo, args = args[i + 1], args[:i] + args[i + 2:]
    if len(args) not in (1, 2):
        print(__doc__)
        return 2
    base, head = args[0], args[1] if len(args) == 2 else "HEAD"
    for ref in (base, head):
        git(repo, "rev-parse", "--verify", "%s^{commit}" % ref)
    changed = {}
    for path in git(repo, "diff", "--no-renames", "--name-only", "-z", base, head, "--", "mods/").split("\0"):
        parts = path.split("/")
        if len(parts) > 2 and parts[2] != "tests":
            changed.setdefault(parts[1], []).append(path)
    bad = 0
    for mod, files in sorted(changed.items()):
        old, new = version(repo, base, mod), version(repo, head, mod)
        if new is None:
            if git(repo, "ls-tree", "--name-only", head, "--", "mods/%s" % mod).strip():
                print("panel_version: mods/%s has no .claude-plugin/plugin.json" % mod)
                bad = 1
        elif old is not None and number(new) <= number(old):
            print("panel_version: mods/%s changed (%s) but its version did not go up (%s -> %s): installs would keep "
                  "the old code" % (mod, ", ".join(files[:4]), old, new))
            bad = 1
    if not bad:
        print("panel_version: ok")
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
