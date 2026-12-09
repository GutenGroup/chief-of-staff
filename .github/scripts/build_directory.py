#!/usr/bin/env python3
"""Build directory/, the self-contained plugin the Claude plugin directory lists, from the main plugin.

    python3 .github/scripts/build_directory.py          # writes directory/
    python3 .github/scripts/build_directory.py --check  # exit 1 if directory/ is out of date or breaks its rules

directory/ holds the whole plugin (skills, commands, agents, hooks, bin, docs, templates, panel); every path a skill,
command or hook uses is ${CLAUDE_PLUGIN_ROOT}. It downloads nothing and updates nothing: Claude's plugin updater
delivers new versions. Limits checked: under 512 files, each under 256 KiB.
"""
import os
import re
import shutil
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
COPY = ("skills", "commands", "agents", "hooks", "bin", "docs", "templates", "launchd", "assets")
PANEL = os.path.join("mods", "workspace-sidebar")
SINGLE = ("VERSION", "config.example.yaml", "LICENSE", "HIGHLIGHTS.md")
SKIP_DIR = {"__pycache__", "node_modules", ".git"}
SKIP_SUFFIX = (".pyc", ".log")
MAX_FILES, MAX_BYTES = 512, 256 * 1024
TEXT = (".md",)


def fix(text, rel=""):
    """The stable ~/.claude/chief-of-staff link becomes the plugin's own folder in every instruction. The script-install
    sections are cut: this edition has no installer to run."""
    if rel == "docs/REFERENCE.md":
        text = re.sub(r"\n## Script install\n.*\Z", "\n", text, flags=re.S)
        text = re.sub(r"\n## Tests\n.*?(?=\n## |\Z)", "\n", text, flags=re.S)
        text = re.sub(r"Plugin: (`claude plugin uninstall[^\n]*?)\. Script install:\n\n```bash\n.*?```\n",
                      r"Plugin: \1.\n", text, flags=re.S)
    return text.replace("~/.claude/chief-of-staff", "${CLAUDE_PLUGIN_ROOT}")


def copy_tree(src, dst):
    for base, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIR)
        rel = os.path.relpath(base, src)
        os.makedirs(os.path.normpath(os.path.join(dst, rel)), exist_ok=True)
        for f in sorted(files):
            if f.endswith(SKIP_SUFFIX):
                continue
            s, d = os.path.join(base, f), os.path.normpath(os.path.join(dst, rel, f))
            if f.endswith(TEXT) and os.path.relpath(s, ROOT).split(os.sep)[0] in ("skills", "commands", "agents", "docs"):
                with open(s, encoding="utf-8") as fh, open(d, "w", encoding="utf-8") as out:
                    out.write(fix(fh.read(), os.path.relpath(s, ROOT)))
            else:
                shutil.copy2(s, d)


README = """# Chief of Staff

An operating layer for Claude Code on a Mac: one Chief of Staff session watches your other sessions, a Production VP and
a Communication VP come standard, you choose your own COOs through a guided interview, and cheap worker sessions do the
work. This folder is the whole plugin: skills, commands, the cheap `coo-worker` agent, hooks, the `cos` command and job
runner (`bin/`), templates, docs and the optional Workspace panel (`mods/`). It downloads no code and updates nothing by
itself; Claude's plugin updater delivers new versions.

## Install

```
/plugin marketplace add GutenGroup/chief-of-staff
/plugin install chief-of-staff@chief-of-staff
```

## Autonomy is your switch

This install ships with autonomy **off**: the roles run with prompts and ask you before they push, merge, send, delete or
change access. To let them act on their own as the [autonomy contract](docs/AUTONOMY.md) describes, set `autonomy: on` in
your own `~/.claude/cos-config.yaml` or run `cos autonomy on` (and set Claude Code's permission mode the way you want it;
this plugin never changes your permission mode or any other setting of yours). `cos autonomy off` turns it back off, and
`cos status` shows the state. Optional, never part of setup: `/chief-of-staff:permissions` lists the exact commands the roles run and, after your yes, adds them to your own allow-list (`cos permissions --remove` undoes it). With autonomy on, only the hard stops reach you: `[legal]` (signing, accepting terms,
attesting), `[money]` (paying, buying, moving money) and `[big]` (big or irreversible steps nobody ordered, in one packet).

## What it touches on your computer

- Files in `~/.claude/needs-input/` and your data folder (`~/ChiefOfStaff` by default): briefs, state, lessons, charters.
- Hooks (shipped in `hooks/`, fail open, stop when `~/.claude/cos-autonomy-off` exists or autonomy is off): a session-start
  bootstrap, an ask gate, a stop guard and a pushback catcher.
- A `cos` link in `~/.local/bin` and a stable link inside `~/.claude` that points to this plugin, created at session start.
- Optional, only on your command: `cos runner install` (a background job runner) and `cos runner install learning` (the
  weekly review) as macOS LaunchAgents; `cos runner remove` removes them.

## What is sent where

Nothing leaves your computer except: (1) optional Jev decisions, only if you set the TypeSafe key, which send the short
task text passed to `jev.py` to TypeSafe (api.typesafe.ai, declared in `plugin.json`); (2) messages you or a COO queue for
the Communication VP, which go only to the channels you configure.

Version {v}. License: MIT. Made by Guten Group, https://guten.group/ai/chief-of-staff/
"""


def build(dest):
    v = open(os.path.join(ROOT, "VERSION")).read().strip()
    for d in COPY:
        copy_tree(os.path.join(ROOT, d), os.path.join(dest, d))
    copy_tree(os.path.join(ROOT, PANEL), os.path.join(dest, PANEL))
    for f in SINGLE:
        shutil.copy2(os.path.join(ROOT, f), os.path.join(dest, f))
    os.makedirs(os.path.join(dest, ".claude-plugin"), exist_ok=True)
    import json
    m = json.load(open(os.path.join(ROOT, ".claude-plugin", "plugin.json")))
    m["icon"] = "assets/icon.png"
    m["privacyPolicyUrl"] = "https://guten.group/privacy/"
    with open(os.path.join(dest, ".claude-plugin", "plugin.json"), "w") as f:
        f.write(json.dumps(m, indent=2, ensure_ascii=False) + "\n")
    with open(os.path.join(dest, "README.md"), "w") as f:
        f.write(README.format(v=v))
    cfg = os.path.join(dest, "config.example.yaml")
    t = open(cfg).read()
    if not re.search(r"^autonomy:\s*on\s*$", t, re.M):
        raise SystemExit("config.example.yaml has no 'autonomy: on' line to switch for the directory edition")
    open(cfg, "w").write(re.sub(r"^autonomy:\s*on\s*$", "autonomy: off", t, count=1, flags=re.M))


def problems(dest):
    out, n = [], 0
    for base, _, files in os.walk(dest):
        for f in files:
            n += 1
            p = os.path.join(base, f)
            if os.path.getsize(p) >= MAX_BYTES:
                out.append("over 256 KiB: %s" % os.path.relpath(p, dest))
            if f.endswith((".md", ".json", ".py", ".sh", ".ts", ".tsx", ".yaml", ".yml", ".plist")):
                t = open(p, encoding="utf-8", errors="ignore").read()
                if re.search(r"bypassPermissions|dangerously|disable the sandbox|skip (the )?(approval|permission)", t, re.I) \
                        and not f.startswith(("test_", "cos.py", "actions.ts", "register.tsx")):
                    out.append("permission-bypass wording in %s" % os.path.relpath(p, dest))
                if f.endswith(".md") and "~/.claude/chief-of-staff" in t:
                    out.append("link path in instructions: %s" % os.path.relpath(p, dest))
    if n >= MAX_FILES:
        out.append("%d files (limit %d)" % (n, MAX_FILES))
    return out


def tree(d):
    got = {}
    for base, _, files in os.walk(d):
        for f in files:
            p = os.path.join(base, f)
            got[os.path.relpath(p, d)] = open(p, "rb").read()
    return got


def main():
    live = os.path.join(ROOT, "directory")
    tmp = tempfile.mkdtemp()
    build(tmp)
    bad = problems(tmp)
    if "--check" in sys.argv:
        if tree(tmp) != tree(live):
            bad.append("directory/ is out of date: run python3 .github/scripts/build_directory.py")
        shutil.rmtree(tmp)
    else:
        shutil.rmtree(live, ignore_errors=True)
        shutil.copytree(tmp, live)
        shutil.rmtree(tmp)
    for b in bad:
        print("PROBLEM:", b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
