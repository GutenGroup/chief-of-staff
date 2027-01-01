#!/usr/bin/env python3
"""Build cloud/, the edition for Claude Code on the web (claude.ai/code), from the main plugin.

    python3 .github/scripts/build_cloud.py          # writes cloud/
    python3 .github/scripts/build_cloud.py --check  # exit 1 if cloud/ is out of date or breaks its rules

claude.ai skips a plugin that ships a top-level bin/ folder, so the scripts live in scripts/ here and every skill calls
them by path. Left out, because a cloud session is a fresh Linux container: hooks, background jobs, the desktop panel and
the local Deep Brain commands. The rest is the main plugin unchanged: this file holds the whole difference.
"""
import json
import os
import re
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_directory import MAX_BYTES, MAX_FILES, ROOT, SKIP_DIR, SKIP_SUFFIX, tree  # noqa: E402

COPY = {"skills": "skills", "commands": "commands", "agents": "agents", "docs": "docs", "templates": "templates", "bin": "scripts"}
SINGLE = ("VERSION", "config.example.yaml", "LICENSE")
SKIP = {"skills/deep-brain", "templates/deepbrain", "bin/deepbrain", "bin/plugin_bootstrap.py"}
SKIP_CMD = "commands/deep-brain-"
NAME = "chief-of-staff-cloud"
DESCRIPTION = ("Chief of Staff for Claude Code on the web (claude.ai/code): the same Chief of Staff, Production VP, "
               "Communication VP and COO roles as the Mac plugin, for cloud sessions. On a Mac, install chief-of-staff instead.")
NOTE = """**Cloud session.** You run in Claude Code on the web, in a Linux container that starts empty every session.
- Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/cos.py" init` once at the start, then `status`.
- Files in the container are gone when the session ends. Read state from, and save results to, the store this account is
  connected to (a brain connector or a repository). With no store connected, put the result in your answer and say so.
- You see this session, its files and its connectors. The desktop app's session list, sidebar, panel, background jobs and
  hooks are not here: skip those steps. For parts that can run on their own, use subagents.
"""


def fix(text):
    text = re.sub(r"(~/\.claude/chief-of-staff|\$COS|\$\{CLAUDE_PLUGIN_ROOT\})/bin/", r"\1/scripts/", text)
    return text.replace("~/.claude/chief-of-staff", "${CLAUDE_PLUGIN_ROOT}")


def build(dest):
    for src, dst in COPY.items():
        for base, dirs, files in os.walk(os.path.join(ROOT, src)):
            rel = os.path.relpath(base, ROOT).replace(os.sep, "/")
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIR and "%s/%s" % (rel, d) not in SKIP)
            for f in sorted(files):
                path = "%s/%s" % (rel, f)
                if f.endswith(SKIP_SUFFIX) or path in SKIP or path.startswith(SKIP_CMD):
                    continue
                out = os.path.join(dest, dst + path[len(src):])
                os.makedirs(os.path.dirname(out), exist_ok=True)
                if not f.endswith((".md", ".py")):
                    shutil.copy2(os.path.join(ROOT, path), out)
                    continue
                text = open(os.path.join(ROOT, path), encoding="utf-8").read()
                text = fix(text) if f.endswith(".md") else text.replace("~/.claude/chief-of-staff/bin/", "scripts/")
                if f == "SKILL.md":
                    text, n = re.subn(r"(\*\*Version:\*\* [^\n]+\n)", lambda m: m.group(1) + "\n" + NOTE, text, count=1)
                    if n != 1:
                        raise SystemExit("cloud edition: no version line in %s" % path)
                with open(out, "w", encoding="utf-8") as fh:
                    fh.write(text)
                shutil.copymode(os.path.join(ROOT, path), out)
    for f in SINGLE:
        shutil.copy2(os.path.join(ROOT, f), os.path.join(dest, f))
    m = json.load(open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"))
    m.update(name=NAME, description=DESCRIPTION)
    m.pop("userConfig", None)
    os.makedirs(os.path.join(dest, ".claude-plugin"))
    with open(os.path.join(dest, ".claude-plugin", "plugin.json"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps(m, indent=2, ensure_ascii=False) + "\n")
    with open(os.path.join(dest, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("# Chief of Staff, cloud edition\n\n%s\n\nBuilt from the main plugin by `.github/scripts/build_cloud.py`. "
                 "Change the main plugin, then run that script.\n\nInstall: on claude.ai open Plugins, Add, Add marketplace, enter "
                 "`GutenGroup/chief-of-staff`, turn on Sync automatically, then add `%s`.\n\nIn Claude Code: `/plugin install %s --marketplace GutenGroup/chief-of-staff`\n" % (DESCRIPTION, NAME, NAME))


def problems(dest):
    got = tree(dest)
    out = ["over 256 KiB: " + p for p, b in got.items() if len(b) >= MAX_BYTES]
    out += ["not allowed on claude.ai: " + p for p in got if p.split(os.sep)[0] in ("bin", "hooks", "launchd", "mods")]
    out += ["old path in " + p for p, b in got.items()
            if p.endswith(".md") and (b"~/.claude/chief-of-staff" in b or re.search(rb"(\$COS|PLUGIN_ROOT\})/bin/", b))]
    if len(got) >= MAX_FILES:
        out.append("%d files (limit %d)" % (len(got), MAX_FILES))
    entries = json.load(open(os.path.join(ROOT, ".claude-plugin", "marketplace.json"), encoding="utf-8"))["plugins"]
    if not any(e["name"] == NAME and e["source"] == "./cloud" for e in entries):
        out.append("marketplace.json does not list %s" % NAME)
    return out


def main():
    live, tmp = os.path.join(ROOT, "cloud"), tempfile.mkdtemp()
    build(tmp)
    bad = problems(tmp)
    if "--check" in sys.argv:
        if tree(tmp) != tree(live):
            bad.append("cloud/ is out of date: run python3 .github/scripts/build_cloud.py")
    else:
        shutil.rmtree(live, ignore_errors=True)
        shutil.copytree(tmp, live)
    shutil.rmtree(tmp)
    for b in bad:
        print("PROBLEM:", b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
