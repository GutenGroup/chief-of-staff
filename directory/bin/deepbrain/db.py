#!/usr/bin/env python3
"""Deep Brain CLI entry point."""

import argparse
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dblib
import dbsetup
import dbbuild
import dbsearch
import dbshare
import dbrecal


def run_status() -> int:
    cfg = dblib.load_config()
    status = dblib.load_status()
    print(f"Deep Brain {dblib.PLUGIN_VERSION}")
    if not cfg:
        print("Config: not set up")
        return 0
    print(f"Brain root: {cfg['brain_root']}")
    print(f"Owner: {cfg['owner']}")
    print("Areas:")
    print(f"  Personal: {cfg['personal_dir']}")
    for c in cfg.get("companies", []):
        print(f"  {c['name']}: {c['dir']}")
    print(f"Last build: {status.get('last_build', 'never')}")
    print(f"Last filing: {status.get('last_filing', 'never')}")
    for name, path in dblib.areas_from_config(cfg):
        inbox = path / "Inbox"
        n = 0
        if inbox.exists():
            n = len([p for p in inbox.iterdir() if p.is_file() and not p.name.startswith(".")])
        print(f"{name} inbox: {n}")
    launch_dir = Path.home() / "Library" / "LaunchAgents"
    for name in ("com.deepbrain.filing.plist", "com.deepbrain.builder.plist"):
        p = launch_dir / name
        print(f"{name}: {'installed' if p.exists() else 'not installed'}")
    return 0


def run_uninstall(args: argparse.Namespace) -> int:
    if not args.yes:
        ans = input("Uninstall Deep Brain integration? [y/N] ")
        if ans.lower() not in ("y", "yes"):
            print("Cancelled.")
            return 0
    dbsetup.remove_launchd()
    claude_md = Path.home() / ".claude" / "CLAUDE.md"
    if claude_md.exists():
        text = claude_md.read_text(encoding="utf-8")
        begin = "<!-- deep-brain:begin -->"
        end = "<!-- deep-brain:end -->"
        if begin in text and end in text:
            pre = text.split(begin)[0]
            post = text.split(end)[1]
            dblib.atomic_write(claude_md, pre + post)
    sl = dblib.plugin_symlink()
    if sl.is_symlink():
        sl.unlink()
    st = dblib.status_path()
    if st.exists():
        st.unlink()
    cfg = dblib.load_config()
    if cfg:
        cfg["hooks"] = False
        dblib.save_config(cfg)
    print("Uninstalled Deep Brain integration. Brain files are untouched.")
    return 0


def run_doctor() -> int:
    print("Running checks...")
    rc = dbsetup.run_check()
    cfg = dblib.load_config()
    if not cfg:
        print("No config. Run setup.")
        return 1
    print(f"Config OK at {dblib.config_path()}")
    sl = dblib.plugin_symlink()
    if not sl.exists():
        print("Plugin symlink missing.")
        rc = 1
    else:
        print(f"Plugin symlink -> {sl.resolve()}")
    return rc


def run_jobs_install() -> int:
    cfg = dblib.load_config()
    if not cfg:
        print("No Deep Brain config found. Run setup first.", file=sys.stderr)
        return 1
    dbsetup.install_launchd()
    return 0


def run_jobs_remove() -> int:
    dbsetup.remove_launchd()
    return 0


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(prog="db.py", description="Deep Brain CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="Check prerequisites")

    p_plan = sub.add_parser("plan", help="Show setup plan")
    dbsetup.add_arguments(p_plan)

    p_setup = sub.add_parser("setup", help="Set up Deep Brain")
    dbsetup.add_arguments(p_setup)

    sub.add_parser("build", help="Rebuild manifests")

    p_search = sub.add_parser("search", help="Search the brain")
    p_search.add_argument("query", help="Search text")
    p_search.add_argument("--limit", type=int, default=5)

    p_file = sub.add_parser("file", help="File inbox items")
    p_file.add_argument("--headless", action="store_true")
    p_file.add_argument("--json", action="store_true", help="print one JSON summary line on stdout")

    p_share = sub.add_parser("share", help="Share a Personal file")
    dbshare.add_arguments(p_share)

    sub.add_parser("status", help="Show status")

    p_recal = sub.add_parser("recalibrate", help="Plan (or --apply) re-sorting notes and rebuilding the information tree")
    p_recal.add_argument("--apply", action="store_true", help="Move the planned notes (plan only by default)")

    p_uninstall = sub.add_parser("uninstall", help="Uninstall plugin integration")
    p_uninstall.add_argument("--yes", action="store_true")

    sub.add_parser("doctor", help="Diagnose issues")

    p_jobs = sub.add_parser("jobs", help="Install or remove LaunchAgents")
    jobs_sub = p_jobs.add_subparsers(dest="jobs_command", required=True)
    jobs_sub.add_parser("install", help="Install LaunchAgents")
    jobs_sub.add_parser("remove", help="Remove LaunchAgents")

    args = parser.parse_args(argv)

    if args.command == "check":
        return dbsetup.run_check()
    if args.command == "plan":
        return dbsetup.run_plan(args)
    if args.command == "setup":
        return dbsetup.run_setup(args)
    if args.command == "build":
        return dbbuild.run()
    if args.command == "search":
        return dbsearch.run(args.query, args.limit)
    if args.command == "file":
        try:
            import dbfile
            return dbfile.run(args.headless, args.json)
        except ImportError:
            print("Filing module not yet available (stage B).", file=sys.stderr)
            return 1
    if args.command == "share":
        return dbshare.run(args)
    if args.command == "status":
        return run_status()
    if args.command == "recalibrate":
        cfg = dblib.load_config()
        if not cfg:
            print("No Deep Brain config found. Run setup first.", file=sys.stderr)
            return 1
        return dbrecal.run_recalibrate(cfg, args.apply)
    if args.command == "uninstall":
        return run_uninstall(args)
    if args.command == "doctor":
        return run_doctor()
    if args.command == "jobs":
        if args.jobs_command == "install":
            return run_jobs_install()
        if args.jobs_command == "remove":
            return run_jobs_remove()

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
