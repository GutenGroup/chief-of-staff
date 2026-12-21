#!/usr/bin/env python3
"""Category registry and tree map utilities for the Deep Brain plugin."""

import os
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from dblib import (
    PLUGIN_VERSION,
    atomic_write,
    now_iso,
    read_frontmatter,
    today_iso,
    write_frontmatter,
)


def normalize_category(name: str) -> str:
    """Return a normalized category key: lowercase, alphanumeric, plural folded to singular."""
    s = re.sub(r"[^a-z0-9]", "", name.lower())
    if len(s) > 4 and s.endswith("ies"):
        return s[:-3] + "y"
    if len(s) > 3 and s.endswith("s") and not s.endswith("ss"):
        return s[:-1]
    return s


def _parse_category_line(line: str) -> Optional[Dict[str, str]]:
    """Parse one registry line: '- <Category> | kind: ... | since: ... | holds: ...'."""
    line = line.strip()
    if not line.startswith("- "):
        return None
    rest = line[2:].strip()
    parts = [p.strip() for p in rest.split("|")]
    if len(parts) < 4:
        return None
    name = parts[0]
    kind = ""
    since = ""
    holds = ""
    for part in parts[1:]:
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = k.strip().lower()
        v = v.strip()
        if k == "kind":
            kind = v
        elif k == "since":
            since = v
        elif k == "holds":
            holds = v
    if not name or not kind:
        return None
    return {"name": name, "kind": kind, "since": since, "holds": holds}


def read_categories(area_path: Path) -> List[Dict[str, str]]:
    """Read learned categories from the area root _CATEGORIES.md."""
    path = area_path / "_CATEGORIES.md"
    if not path.exists():
        return []
    try:
        _, body = read_frontmatter(path)
    except Exception:
        return []
    out = []
    for line in body.splitlines():
        cat = _parse_category_line(line)
        if cat:
            out.append(cat)
    return out


def record_category(
    area_path: Path,
    name: str,
    kind: str,
    holds: str,
    since: Optional[str] = None,
) -> bool:
    """Append a category to the registry if its normalized form is new. Return True if added."""
    cats = read_categories(area_path)
    norm = normalize_category(name)
    for c in cats:
        if c["kind"] == kind and normalize_category(c["name"]) == norm:
            return False
    path = area_path / "_CATEGORIES.md"
    fm: Dict[str, str] = {}
    lines: List[str] = []
    if path.exists():
        try:
            fm, body = read_frontmatter(path)
            lines = [l for l in body.rstrip().splitlines() if l.strip()]
        except Exception:
            pass
    fm.setdefault("type", "categories")
    fm.setdefault("entity", area_path.name)
    fm.setdefault("timestamp", now_iso())
    since = since or today_iso()
    holds = holds or ""
    lines.append(f"- {name} | kind: {kind} | since: {since} | holds: {holds}")
    write_frontmatter(path, fm, "\n".join(lines) + "\n")
    return True


def find_category(area_path: Path, name: str, kind: str) -> Optional[str]:
    """Return the existing category name matching normalized form and kind, else None."""
    norm = normalize_category(name)
    for c in read_categories(area_path):
        if c["kind"] == kind and normalize_category(c["name"]) == norm:
            return c["name"]
    return None


def record_from_receipt(
    area_path: Path,
    rel_path: str,
    now_date: Optional[str] = None,
) -> Optional[str]:
    """Learn a category from a receipt path like People/<Cat>/x.md or Context/<Cat>/x.md."""
    parts = Path(rel_path).parts
    if len(parts) < 3:
        return None
    top = parts[0]
    if top == "People":
        kind = "person"
    elif top == "Context":
        kind = "context"
    else:
        return None
    cat = parts[1]
    if record_category(area_path, cat, kind, "", since=now_date):
        return cat
    return find_category(area_path, cat, kind) or cat


def build_tree_md(area_path: Path, area_name: str) -> str:
    """Return content for TREE.md: a 'where to look' map for the area."""
    # Date-only stamps: the file only changes when the learned categories change.
    generated = today_iso()
    expires = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d")
    lines = [
        "---",
        "type: tree",
        f"entity: {area_name}",
        f"timestamp: {generated}",
        f"generated: {generated}",
        f"expires: {expires}",
        f"version: {PLUGIN_VERSION}",
        "---",
        f"# {area_name} — Where to look",
        "",
        "| Looking for... | Folder |",
        "|----------------|--------|",
        "| What we decided | DECISIONS.md |",
        "| What is waiting | Inbox/ |",
        "| Unfiled items | Inbox/ |",
        "| Raw items after filing | Archive/ (appears after the first filed item) |",
    ]
    people = [c for c in read_categories(area_path) if c["kind"] == "person"]
    context = [c for c in read_categories(area_path) if c["kind"] == "context"]
    if people:
        for c in people:
            lines.append(f'| A person ({c["name"]}) | People/{c["name"]}/ |')
    else:
        lines.append("| A person | People/ (no category yet) |")
    for c in context:
        lines.append(f'| A context note ({c["name"]}) | Context/{c["name"]}/ |')
    if not context:
        lines.append("| A context note | Context/ (no category yet) |")
    lines.append("")
    return "\n".join(lines) + "\n"


def _folder_purpose(area_path: Path, rel: Path, cats: List[Dict[str, str]]) -> str:
    """Return a short purpose string for a folder."""
    parts = rel.parts
    if parts[0] == "People":
        if len(parts) == 1:
            return "Person profiles, one folder per category"
        for c in cats:
            if c["kind"] == "person" and normalize_category(c["name"]) == normalize_category(parts[1]):
                return c["holds"] or "Person profile folder"
    if parts[0] == "Context":
        if len(parts) == 1:
            return "Context notes, one folder per category"
        for c in cats:
            if c["kind"] == "context" and normalize_category(c["name"]) == normalize_category(parts[1]):
                return c["holds"] or "Context note folder"
    if rel.parts == ("Inbox",):
        return "Drop zone: items waiting to be filed"
    if rel.parts == ("Inbox", "processed"):
        return "Receipts for filed items"
    if rel.parts == ("Archive",):
        return "Raw items after filing (append-only; created on the first filed item)"
    return "Folder"


SKIP_MANIFEST_FILES = {"MANIFEST.md", "START_HERE.md", "TREE.md"}


def build_manifest_folders(
    area_path: Path,
) -> List[Tuple[str, int, List[str], str]]:
    """Return folder listing data for manifest-like renderers.

    Each tuple is (relative_folder, markdown_file_count, newest_files, purpose).
    """
    cats = read_categories(area_path)
    out: List[Tuple[str, int, List[str], str]] = []
    for dirpath_str, dirnames, _filenames in os.walk(str(area_path)):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        dirpath = Path(dirpath_str)
        rel = dirpath.relative_to(area_path)
        if rel == Path("."):
            continue
        rel_posix = rel.as_posix()
        md_files = sorted([
            p for p in dirpath.iterdir()
            if p.is_file()
            and p.suffix.lower() == ".md"
            and p.name not in SKIP_MANIFEST_FILES
        ])
        count = len(md_files)
        newest = sorted(md_files, key=lambda p: p.stat().st_mtime, reverse=True)[:3]
        newest_rel = [(rel / f.name).as_posix() for f in newest]
        purpose = _folder_purpose(area_path, rel, cats)
        out.append((rel_posix, count, newest_rel, purpose))
    return out

