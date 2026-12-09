#!/usr/bin/env python3
"""Setup and plan for Deep Brain."""

import argparse
import difflib
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import dblib
from dblib import (
    atomic_write,
    config_dir,
    default_brain_root,
    find_dropbox,
    load_config,
    plugin_root,
    plugin_symlink,
    read_frontmatter,
    safe_backup,
    save_config,
    slugify,
    today_iso,
    write_frontmatter,
    PLUGIN_VERSION,
)


def personal_area_tree() -> List[Tuple[str, str]]:
    return [
        ("Inbox", "dir"),
        ("Inbox/processed", "dir"),
        ("Archive", "dir"),
        ("Notes", "dir"),
        ("People", "dir"),
    ]


def company_area_tree() -> List[Tuple[str, str]]:
    return [
        ("Inbox", "dir"),
        ("Inbox/processed", "dir"),
        ("Archive", "dir"),
        ("Clients", "dir"),
        ("Projects", "dir"),
        ("People", "dir"),
        ("Templates", "dir"),
    ]


def plan_text(owner: str, companies: List[str], north_star: str, first_client: Optional[str], hooks: bool, jobs: bool, claude_md: bool) -> str:
    root = default_brain_root()
    lines = [
        "Deep Brain Setup Plan",
        "=====================",
        "",
        f"Owner: {owner}",
        f"Companies: {', '.join(companies) if companies else '(none)'}",
        f"North star: {north_star}",
        f"Hooks: {'on' if hooks else 'off'}",
        f"LaunchAgents: {'on' if jobs else 'off'}",
        f"CLAUDE.md block: {'on' if claude_md else 'off'}",
    ]
    if first_client and companies:
        lines.append(f"First client: {first_client}")
    lines.extend([
        "",
        f"Brain root: {root}",
        "",
        "Folders:",
        f"  {root}/Personal",
    ])
    for c in companies:
        lines.append(f"  {root}/{c}")
    lines.append("")
    lines.append("Files created (only if missing):")
    lines.append("  Personal/RULES.md")
    lines.append("  Personal/NORTH_STAR.md")
    lines.append("  Personal/DECISIONS.md")
    for c in companies:
        lines.append(f"  {c}/RULES.md")
        lines.append(f"  {c}/DECISIONS.md")
    lines.append("")
    lines.append("Templates copied into each Company/Templates:")
    lines.append("  proposal.md, estimate.md, agreement.md, meeting-notes.md, client.md, person.md")
    if first_client and companies:
        lines.append("")
        lines.append(f"First client folder: {companies[0]}/Clients/{first_client}/ with _CLIENT.md and _STATE.md")
    lines.append("")
    lines.append("LaunchAgents installed:")
    lines.append("  com.deepbrain.filing.plist (every 1800 s)")
    lines.append("  com.deepbrain.builder.plist (every 3600 s)")
    lines.append("")
    lines.append("CLAUDE.md block inserted between <!-- deep-brain:begin --> and <!-- deep-brain:end -->")
    lines.append("")
    cos_path = Path.home() / ".claude" / "cos-config.yaml"
    if cos_path.exists():
        lines.append(f"cos-config.yaml found at {cos_path}; will link data_root to first company.")
    return "\n".join(lines) + "\n"


def ensure_tree(base: Path, tree: List[Tuple[str, str]]) -> None:
    for rel, kind in tree:
        p = base / rel
        p.mkdir(parents=True, exist_ok=True)


def copy_template(src: Path, dest: Path, subs: Dict[str, str]) -> None:
    if dest.exists():
        return
    text = src.read_text(encoding="utf-8")
    for k, v in subs.items():
        text = text.replace(k, v)
    text = text.replace("{{TODAY}}", today_iso())
    atomic_write(dest, text)


def seed_file(path: Path, template_path: Path, subs: Dict[str, str]) -> None:
    if path.exists():
        return
    text = template_path.read_text(encoding="utf-8")
    for k, v in subs.items():
        text = text.replace(k, v)
    text = text.replace("{{TODAY}}", today_iso())
    atomic_write(path, text)


def install_launchd() -> None:
    if os.environ.get("DEEP_BRAIN_NO_LAUNCHD") == "1":
        return
    if platform.system() != "Darwin":
        return
    launch_dir = Path.home() / "Library" / "LaunchAgents"
    launch_dir.mkdir(parents=True, exist_ok=True)
    home = str(Path.home())
    root = plugin_root()
    for name, interval in (("com.deepbrain.filing", 1800), ("com.deepbrain.builder", 3600)):
        src = root / "launchd" / f"{name}.plist"
        if not src.exists():
            continue
        text = src.read_text(encoding="utf-8").replace("__HOME__", home)
        dest = launch_dir / f"{name}.plist"
        atomic_write(dest, text)
        try:
            subprocess.run(["launchctl", "unload", str(dest)], capture_output=True)
            subprocess.run(["launchctl", "load", str(dest)], capture_output=True)
        except Exception:
            pass


def remove_launchd() -> None:
    if platform.system() != "Darwin":
        return
    launch_dir = Path.home() / "Library" / "LaunchAgents"
    for name in ("com.deepbrain.filing.plist", "com.deepbrain.builder.plist"):
        p = launch_dir / name
        if p.exists():
            try:
                subprocess.run(["launchctl", "unload", str(p)], capture_output=True)
            except Exception:
                pass
            try:
                p.unlink()
            except Exception:
                pass


def claude_block() -> str:
    return """<!-- deep-brain:begin -->
# Deep Brain context block

Whenever you work with Deep Brain:

- Read `START_HERE.md` in the relevant area first.
- Write rule: if the topic is clearly Company, write into that Company's folder; otherwise write into Personal. Unsure means Personal.
- Never copy Personal content into a Company folder.
- Share Personal content with a Company only via `/deep-brain-share`, after explicit user approval.
- Use ISO dates (YYYY-MM-DD). Add new entries newest-first.
- Every new Markdown file must have frontmatter with `type`, `entity`, and `timestamp`.

<!-- deep-brain:end -->
"""


def claude_md_pointer_line() -> str:
    return (
        "Add this line to your ~/.claude/CLAUDE.md: Start from each area's "
        "START_HERE.md and RULES.md; write Company-only if clearly about a company, "
        "otherwise Personal (unsure means Personal); share Personal to a Company only "
        "via /deep-brain-share with explicit approval."
    )


def update_claude_md_content(existing_text: str) -> str:
    block = claude_block()
    begin = "<!-- deep-brain:begin -->"
    end = "<!-- deep-brain:end -->"
    if begin in existing_text and end in existing_text:
        pre = existing_text.split(begin)[0]
        post = existing_text.split(end)[1]
        return pre + block + post
    return existing_text + "\n" + block


def update_claude_md() -> None:
    claude_dir = Path.home() / ".claude"
    claude_dir.mkdir(parents=True, exist_ok=True)
    claude_md = claude_dir / "CLAUDE.md"
    text = ""
    if claude_md.exists():
        text = claude_md.read_text(encoding="utf-8")
        safe_backup(claude_md)
    atomic_write(claude_md, update_claude_md_content(text))


def claude_md_diff() -> str:
    claude_md = Path.home() / ".claude" / "CLAUDE.md"
    before = claude_md.read_text(encoding="utf-8") if claude_md.exists() else ""
    after = update_claude_md_content(before)
    return "".join(difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile="CLAUDE.md",
        tofile="CLAUDE.md",
    ))


def update_cos_config(companies: List[str], root: Path) -> None:
    cos_path = Path.home() / ".claude" / "cos-config.yaml"
    if not cos_path.exists():
        return
    safe_backup(cos_path)
    text = cos_path.read_text(encoding="utf-8")
    first_company = root / companies[0]
    personal = root / "Personal"
    company_dirs = [root / c for c in companies]
    knowledge = [str(personal)] + [str(d) for d in company_dirs]
    new_lines = []
    in_know = False
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("data_root:"):
            new_lines.append(f"data_root: {first_company}")
            continue
        if stripped.startswith("knowledge_sources:"):
            new_lines.append("knowledge_sources:")
            in_know = True
            continue
        if in_know:
            if not stripped or stripped.startswith("#") or not stripped.startswith("-"):
                in_know = False
            else:
                continue
        new_lines.append(line)
    if not any(l.strip().startswith("data_root:") for l in new_lines):
        new_lines.append(f"data_root: {first_company}")
    if not any(l.strip().startswith("knowledge_sources:") for l in new_lines):
        new_lines.append("knowledge_sources:")
        for k in knowledge:
            new_lines.append(f"  - {k}")
    else:
        final = []
        for line in new_lines:
            final.append(line)
            if line.strip().startswith("knowledge_sources:"):
                for k in knowledge:
                    final.append(f"  - {k}")
        new_lines = final
    atomic_write(cos_path, "\n".join(new_lines) + "\n")


def ensure_plugin_symlink() -> None:
    sl = plugin_symlink()
    sl.parent.mkdir(parents=True, exist_ok=True)
    root = plugin_root()
    if sl.is_symlink() or sl.exists():
        try:
            if sl.resolve() == root.resolve():
                return
            sl.unlink()
        except Exception:
            return
    os.symlink(root, sl)


def verify_dropbox_rules(cfg: Dict[str, Any]) -> bool:
    root = Path(cfg["brain_root"])
    dropbox = find_dropbox()
    if dropbox is None:
        print("FAIL: Dropbox folder not found. Install Dropbox or set DEEP_BRAIN_DROPBOX.")
        return False
    try:
        root.relative_to(dropbox)
    except ValueError:
        print("FAIL: The Deep Brain folder must be inside your Dropbox folder. Move the Deep Brain folder inside your Dropbox folder.")
        return False
    dataless = dblib.dataless_files(root, limit=200)
    if dataless:
        print(f"Downloading {len(dataless)} online-only file(s) from Dropbox...")
        dataless = dblib.ensure_available(root, limit=200)
    if dataless:
        print(f"FAIL: {len(dataless)} file(s) are online-only placeholders. Finder -> right-click the Deep Brain folder -> Make Available Offline, then run setup again.")
        return False
    return True


def write_config(owner: str, companies: List[str], north_star: str, hooks: bool = False) -> Dict[str, Any]:
    root = default_brain_root()
    cfg = {
        "version": PLUGIN_VERSION,
        "owner": owner,
        "brain_root": str(root),
        "personal_dir": str(root / "Personal"),
        "companies": [{"name": c, "dir": str(root / c)} for c in companies],
        "north_star_path": str(root / "Personal" / "NORTH_STAR.md"),
        "hooks": bool(hooks),
    }
    save_config(cfg)
    return cfg


def seed_personal(area: Path, owner: str, north_star: str) -> None:
    ensure_tree(area, personal_area_tree())
    tmpl = plugin_root() / "templates" / "deepbrain" / "personal"
    seed_file(area / "RULES.md", tmpl / "RULES.md", {"{{OWNER}}": owner, "{{COMPANY}}": "Personal"})
    seed_file(area / "NORTH_STAR.md", tmpl / "NORTH_STAR.md", {"{{OWNER}}": owner, "{{NORTH_STAR}}": north_star})
    seed_file(area / "DECISIONS.md", tmpl / "DECISIONS.md", {"{{OWNER}}": owner})


def seed_company(area: Path, company: str, owner: str) -> None:
    ensure_tree(area, company_area_tree())
    tmpl = plugin_root() / "templates" / "deepbrain" / "company"
    seed_file(area / "RULES.md", tmpl / "RULES.md", {"{{OWNER}}": owner, "{{COMPANY}}": company})
    seed_file(area / "DECISIONS.md", tmpl / "DECISIONS.md", {"{{OWNER}}": owner, "{{COMPANY}}": company})
    tmpl_dir = plugin_root() / "templates" / "deepbrain" / "company-templates"
    dest_dir = area / "Templates"
    dest_dir.mkdir(parents=True, exist_ok=True)
    for name in ("proposal.md", "estimate.md", "agreement.md", "meeting-notes.md", "client.md", "person.md"):
        copy_template(tmpl_dir / name, dest_dir / name, {"{{OWNER}}": owner, "{{COMPANY}}": company})


def seed_first_client(area: Path, client: str, owner: str, company_name: str) -> None:
    client_dir = area / "Clients" / client
    for sub in ("meetings", "correspondence", "documents"):
        (client_dir / sub).mkdir(parents=True, exist_ok=True)
    subs = {"{{OWNER}}": owner, "{{COMPANY}}": company_name, "{{CLIENT}}": client}
    today = today_iso()
    if not (client_dir / "_CLIENT.md").exists():
        write_frontmatter(client_dir / "_CLIENT.md", {
            "type": "client",
            "entity": client,
            "timestamp": today,
        }, f"# {client}\n\nClient record for {client}.\n")
    if not (client_dir / "_STATE.md").exists():
        write_frontmatter(client_dir / "_STATE.md", {
            "type": "state",
            "entity": client,
            "timestamp": today,
        }, f"# {client} — State\n\n- [ ] Initial setup completed.\n")


def sample_note(personal: Path, owner: str) -> Path:
    notes = personal / "Notes"
    notes.mkdir(parents=True, exist_ok=True)
    path = notes / "welcome-note.md"
    write_frontmatter(path, {
        "type": "note",
        "entity": owner,
        "timestamp": today_iso(),
    }, "# Welcome to Deep Brain\n\nThis is a sample note to prove the system works.\n")
    return path


def run_check() -> int:
    ok = True
    if platform.system() != "Darwin":
        print("FAIL: Deep Brain is macOS only.")
        ok = False
    if shutil.which("python3") is None:
        print("FAIL: python3 not found. Install Python 3.")
        ok = False
    claude = shutil.which("claude")
    claude_app = Path("/Applications/Claude.app")
    if claude is None and not claude_app.exists():
        print("FAIL: Claude CLI or Claude desktop app not found. Install Claude for Desktop or add `claude` to PATH.")
        ok = False
    cfg = load_config()
    if cfg:
        if not verify_dropbox_rules(cfg):
            ok = False
    else:
        dropbox = find_dropbox()
        if dropbox is None:
            print("FAIL: Dropbox folder not found. Install Dropbox or set DEEP_BRAIN_DROPBOX.")
            ok = False
    if ok:
        print("OK: macOS found.")
        print("OK: python3 found.")
        if claude:
            print("OK: claude CLI found.")
        else:
            print("OK: Claude desktop app found.")
        dropbox = find_dropbox()
        if dropbox:
            print(f"OK: Dropbox found at {dropbox}")
        if cfg:
            print("OK: Deep Brain folder is inside Dropbox and available offline.")
    return 0 if ok else 1


def run_plan(args: argparse.Namespace) -> int:
    print(plan_text(args.owner, args.company, args.north_star, args.first_client, args.hooks, args.jobs, args.claude_md))
    if args.claude_md:
        diff = claude_md_diff()
        print("\nCLAUDE.md diff that would be applied (--claude-md yes):\n")
        print(diff)
        print("\nNothing is written until you run setup --apply.")
    else:
        print("\nCLAUDE.md block not written (--claude-md no).")
        print(claude_md_pointer_line())
    return 0


def run_setup(args: argparse.Namespace) -> int:
    if not args.apply:
        return run_plan(args)
    if run_check() != 0:
        print("Setup aborted: checks failed.")
        return 1
    cfg = write_config(args.owner, args.company, args.north_star, args.hooks)
    ensure_plugin_symlink()
    root = Path(cfg["brain_root"])
    root.mkdir(parents=True, exist_ok=True)
    if not verify_dropbox_rules(cfg):
        print("Setup aborted: Dropbox rules failed.")
        return 1
    personal = Path(cfg["personal_dir"])
    seed_personal(personal, args.owner, args.north_star)
    for i, c in enumerate(args.company):
        area = root / c
        seed_company(area, c, args.owner)
        if args.first_client and i == 0:
            seed_first_client(area, args.first_client, args.owner, c)
    if args.claude_md:
        update_claude_md()
    else:
        print(claude_md_pointer_line())
    if args.jobs:
        install_launchd()
    if args.company:
        update_cos_config(args.company, root)
    note = sample_note(personal, args.owner)
    from dbbuild import run as build_run
    if build_run() != 0:
        print("Setup proof failed: build step failed.")
        return 1
    from dbsearch import search
    hits = search("welcome system")
    if not hits:
        print("Setup proof failed: search did not find sample note.")
        return 1
    if not note.exists():
        print("Setup proof failed: sample note missing.")
        return 1
    print("ready")
    if args.company:
        print(f"Dropbox -> Share the {args.company[0]} folder with your team")
    return 0


def _yes_no(value: str) -> bool:
    if isinstance(value, bool):
        return value
    v = value.lower()
    if v == "yes":
        return True
    if v == "no":
        return False
    raise argparse.ArgumentTypeError("must be yes or no")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--owner", required=True, help="Owner full name")
    parser.add_argument("--company", action="append", default=[], help="Company name (repeatable)")
    parser.add_argument("--north-star", required=True, help="Personal north star statement")
    parser.add_argument("--first-client", default=None, help="Optional first client name")
    parser.add_argument("--hooks", type=_yes_no, default=False, help="Enable prompt/session hooks (yes|no)")
    parser.add_argument("--jobs", type=_yes_no, default=False, help="Install LaunchAgent jobs (yes|no)")
    parser.add_argument("--claude-md", type=_yes_no, default=False, help="Write the CLAUDE.md block (yes|no)")
    parser.add_argument("--apply", action="store_true", help="Apply the plan")
