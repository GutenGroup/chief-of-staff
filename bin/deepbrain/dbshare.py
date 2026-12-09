#!/usr/bin/env python3
"""Share a Personal file into a Company area."""

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

from dblib import load_config, read_frontmatter, today_iso, write_frontmatter


def run(args: argparse.Namespace) -> int:
    cfg = load_config()
    if not cfg:
        print("No Deep Brain config found. Run setup first.", file=sys.stderr)
        return 1
    personal = Path(cfg["personal_dir"])
    company_dir = None
    for c in cfg.get("companies", []):
        if c["name"] == args.company:
            company_dir = Path(c["dir"])
            break
    if company_dir is None:
        print(f"Company not found: {args.company}", file=sys.stderr)
        return 1
    src = Path(args.file).expanduser()
    if not src.exists():
        print(f"File not found: {src}", file=sys.stderr)
        return 1
    try:
        src.relative_to(personal)
    except ValueError:
        print("Share refused: source file must be inside the Personal area.", file=sys.stderr)
        return 1
    if not args.approved:
        print("Share refused: requires --approved after explicit user approval.", file=sys.stderr)
        return 1
    fm, body = read_frontmatter(src)
    fm["shared_from"] = str(src.relative_to(personal).as_posix())
    fm["shared_on"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    dest = company_dir / "Inbox" / src.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    write_frontmatter(dest, fm, body)
    dec_path = personal / "DECISIONS.md"
    if dec_path.exists():
        fm2, body2 = read_frontmatter(dec_path)
        line = f"- {today_iso()}: Shared '{src.name}' with {args.company}. Why: explicit user approval."
        new_body = line + "\n" + body2
        write_frontmatter(dec_path, fm2, new_body)
    print(f"Shared {src} to {dest}")
    return 0


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("file", help="Personal file to share")
    parser.add_argument("--company", required=True, help="Target company name")
    parser.add_argument("--approved", action="store_true", help="Confirm approval")
