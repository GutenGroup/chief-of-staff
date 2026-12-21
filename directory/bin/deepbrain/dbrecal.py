#!/usr/bin/env python3
"""Recalibrate area layout by moving misplaced notes deterministically."""

import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from dblib import (
    areas_from_config,
    load_status,
    now_iso,
    read_frontmatter,
    write_frontmatter,
)
import dbbuild
import dbtree


KNOWN_ROOT_FILES = {
    "RULES.md",
    "DECISIONS.md",
    "START_HERE.md",
    "MANIFEST.md",
    "TREE.md",
    "_CATEGORIES.md",
    "RECALIBRATE_LOG.md",
}


def _is_under_people_category(path: Path, area_path: Path) -> bool:
    rel = path.relative_to(area_path)
    parts = rel.parts
    return len(parts) >= 3 and parts[0] == "People"


def _category_from_text(text: str, cats: List[Dict[str, str]]) -> List[str]:
    """Return categories whose name appears as a whole phrase in text."""
    found = []
    for c in cats:
        pattern = r"(?i)(?<![a-z0-9])" + re.escape(c["name"]) + r"(?![a-z0-9])"
        if re.search(pattern, text):
            found.append(c["name"])
    return found


def _match_person_category(
    area_path: Path,
    path: Path,
    fm: Dict[str, str],
    body: str,
) -> Optional[str]:
    """Find a person category for a note, or None if unclear."""
    person_cats = [c for c in dbtree.read_categories(area_path) if c["kind"] == "person"]
    if fm.get("category"):
        cat = fm["category"]
        existing = dbtree.find_category(area_path, cat, "person")
        return existing or cat
    text = body.lower()
    for c in person_cats:
        pattern = r"(?i)(?<![a-z0-9])" + re.escape(c["name"]) + r"(?![a-z0-9])"
        if re.search(pattern, text):
            return c["name"]
    title = fm.get("title") or fm.get("entity") or path.stem
    for c in person_cats:
        if dbtree.normalize_category(c["name"]) == dbtree.normalize_category(title):
            return c["name"]
    return None


def _match_context_category(
    area_path: Path,
    fm: Dict[str, str],
    body: str,
) -> List[str]:
    """Return all context categories that match a note."""
    context_cats = [c for c in dbtree.read_categories(area_path) if c["kind"] == "context"]
    matches = []
    entity = fm.get("entity", "")
    if entity:
        for c in context_cats:
            if dbtree.normalize_category(c["name"]) == dbtree.normalize_category(entity):
                if c["name"] not in matches:
                    matches.append(c["name"])
    for m in _category_from_text(body.lower(), context_cats):
        if m not in matches:
            matches.append(m)
    return matches


def plan(area_path: Path, area_name: str) -> Dict[str, Any]:
    """Return a deterministic recalibration plan for one area."""
    moves: List[Dict[str, str]] = []
    needs_decision: List[Dict[str, str]] = []
    seen: set = set()

    def add_move(src: Path, dst: Path, reason: str) -> None:
        if src.resolve() == dst.resolve():
            return
        key = (str(src.resolve()), str(dst.resolve()))
        if key in seen:
            return
        seen.add(key)
        moves.append({
            "src": src.relative_to(area_path).as_posix(),
            "dst": dst.relative_to(area_path).as_posix(),
            "reason": reason,
        })

    def add_decision(src: Path, reason: str) -> None:
        needs_decision.append({
            "src": src.relative_to(area_path).as_posix(),
            "reason": reason,
        })

    for dirpath_str, _dirnames, filenames in os.walk(str(area_path)):
        dirpath = Path(dirpath_str)
        for name in filenames:
            if not name.endswith(".md"):
                continue
            path = dirpath / name
            rel = path.relative_to(area_path)
            if rel.parts and rel.parts[0].startswith("."):
                continue
            if rel.parent == Path(".") and name in KNOWN_ROOT_FILES:
                continue
            try:
                fm, body = read_frontmatter(path)
            except Exception:
                continue

            # Person notes: type person or sitting at People/ root.
            is_person_fm = fm.get("type", "").lower() == "person"
            is_at_people_root = rel.parent == Path("People")
            if is_person_fm or is_at_people_root:
                if _is_under_people_category(path, area_path):
                    continue
                cat = _match_person_category(area_path, path, fm, body)
                if cat:
                    dst = area_path / "People" / cat / name
                    add_move(path, dst, f"person note belongs in People/{cat}")
                else:
                    add_decision(path, "person note has no known category")
                continue

            # Context notes: root files or Notes/ files.
            is_root = rel.parent == Path(".")
            is_notes = rel.parts[0] == "Notes" if rel.parts else False
            if is_root or is_notes:
                matches = _match_context_category(area_path, fm, body)
                if len(matches) == 1:
                    cat = matches[0]
                    dst = area_path / "Context" / cat / name
                    add_move(path, dst, f"context note belongs in Context/{cat}")
                elif len(matches) > 1:
                    add_decision(path, f"matched multiple categories: {', '.join(matches)}")
                else:
                    add_decision(path, "no context category match")
                continue

    merges = _find_merges(area_path)

    return {"moves": moves, "needs_decision": needs_decision, "merges": merges}


def _find_merges(area_path: Path) -> List[Dict[str, str]]:
    """Propose near-duplicate categories from the registry."""
    cats = dbtree.read_categories(area_path)
    merges: List[Dict[str, str]] = []
    merged_keys: set = set()
    for i, a in enumerate(cats):
        for b in cats[i + 1:]:
            if a["kind"] != b["kind"]:
                continue
            na = dbtree.normalize_category(a["name"])
            nb = dbtree.normalize_category(b["name"])
            if na == nb or (len(na) >= 4 and len(nb) >= 4 and (na.startswith(nb) or nb.startswith(na))):
                key = tuple(sorted([a["name"], b["name"]]))
                if key not in merged_keys:
                    merged_keys.add(key)
                    merges.append({
                        "from": a["name"],
                        "into": b["name"],
                        "reason": f"near-duplicate {a['kind']} categories",
                    })
    return merges


def format_plan(plan: Dict[str, Any]) -> str:
    """Return a human-readable description of a recalibration plan."""
    lines = []
    moves = plan.get("moves", [])
    if not moves:
        lines.append("No moves.")
    else:
        lines.append("Moves:")
        for m in moves:
            lines.append(f'{m["src"]} -> {m["dst"]}  ({m["reason"]})')
    needs = plan.get("needs_decision", [])
    if needs:
        lines.append("")
        lines.append("Needs a decision:")
        for n in needs:
            lines.append(f'- {n["src"]}: {n["reason"]}')
    merges = plan.get("merges", [])
    if merges:
        lines.append("")
        lines.append("Merge proposals (not applied automatically):")
        for m in merges:
            lines.append(f'- {m["from"]} -> {m["into"]} ({m["reason"]})')
    return "\n".join(lines) + "\n"


def _unique_dst(dst: Path) -> Path:
    """Return a numbered destination path if dst already exists."""
    if not dst.exists():
        return dst
    stem = dst.stem
    suffix = dst.suffix
    parent = dst.parent
    n = 2
    while True:
        candidate = parent / f"{stem}-{n}{suffix}"
        if not candidate.exists():
            return candidate
        n += 1


def _log_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def apply(area_path: Path, area_name: str, plan: Dict[str, Any]) -> List[Dict[str, str]]:
    """Apply planned moves and log them. Never delete or overwrite."""
    performed: List[Dict[str, str]] = []
    for move in plan.get("moves", []):
        src = area_path / move["src"]
        dst = area_path / move["dst"]
        if not src.exists():
            continue
        dst = _unique_dst(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        performed.append({
            "src": move["src"],
            "dst": dst.relative_to(area_path).as_posix(),
            "reason": move["reason"],
            "timestamp": now_iso(),
        })
        rel = dst.relative_to(area_path)
        parts = rel.parts
        if len(parts) >= 2 and parts[0] in ("People", "Context"):
            kind = "person" if parts[0] == "People" else "context"
            dbtree.record_category(area_path, parts[1], kind, "")

    if performed:
        _append_recal_log(area_path, area_name, performed)

    return performed


def _append_recal_log(
    area_path: Path,
    area_name: str,
    performed: List[Dict[str, str]],
) -> None:
    """Append a dated recalibration section to RECALIBRATE_LOG.md."""
    path = area_path / "RECALIBRATE_LOG.md"
    fm: Dict[str, str] = {}
    body = ""
    if path.exists():
        try:
            fm, body = read_frontmatter(path)
        except Exception:
            pass
    fm.setdefault("type", "log")
    fm.setdefault("entity", area_name)
    fm.setdefault("timestamp", now_iso())
    header = f"## {_log_timestamp()} recalibrate"
    lines = [header]
    for m in performed:
        lines.append(f'- {m["src"]} -> {m["dst"]} ({m["reason"]})')
    new_body = "\n".join(lines) + "\n"
    if body.strip():
        new_body = new_body + "\n" + body
    write_frontmatter(path, fm, new_body)


def run_recalibrate(cfg: Dict[str, Any], apply_flag: bool, out=print) -> int:
    """Plan (and optionally apply) recalibration for all configured areas."""
    status = load_status()
    for name, path in areas_from_config(cfg):
        if not path.exists():
            continue
        out(f"=== {name} ===")
        p = plan(path, name)
        out(format_plan(p))
        if apply_flag:
            performed = apply(path, name, p)
            out(f"Moved {len(performed)} item(s); rebuilt MANIFEST.md, TREE.md and START_HERE.md.")
            dbbuild.build_area(path, name, cfg, status)
    return 0