#!/usr/bin/env python3
"""Build MANIFEST.md and START_HERE.md for each area."""

import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Tuple

from dblib import (
    areas_from_config,
    atomic_write,
    load_config,
    load_status,
    read_frontmatter,
    save_status,
    today_iso,
    PLUGIN_VERSION,
)


def _parse_timestamp(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def one_line_summary(path: Path) -> str:
    fm, body = read_frontmatter(path)
    if "summary" in fm:
        return fm["summary"].strip()
    for line in body.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and not line.startswith("---"):
            return line[:120]
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("#"):
            return line.lstrip("#").strip()[:120]
    return "(no content)"


def title_from_path(path: Path) -> str:
    fm, body = read_frontmatter(path)
    if "title" in fm:
        return fm["title"].strip()
    if "entity" in fm:
        return fm["entity"].strip()
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("#"):
            return line.lstrip("#").strip()
    return path.stem.replace("-", " ").replace("_", " ")


def gather_files(area_path: Path) -> List[Path]:
    files = []
    for p in sorted(area_path.rglob("*.md")):
        if p.name in ("MANIFEST.md", "START_HERE.md"):
            continue
        files.append(p)
    return files


def build_manifest(area_path: Path, area_name: str, cfg: Dict[str, Any]) -> str:
    expires = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d")
    lines = [
        "---",
        "type: manifest",
        f"entity: {area_name}",
        f"generated: {today_iso()}",
        f"expires: {expires}",
        f"version: {PLUGIN_VERSION}",
        "---",
        f"# {area_name} Manifest",
        "",
        "| Path | Title | Date | Summary |",
        "|------|-------|------|---------|",
    ]
    for p in gather_files(area_path):
        rel = p.relative_to(area_path).as_posix()
        title = title_from_path(p)
        fm, _ = read_frontmatter(p)
        date = fm.get("timestamp", fm.get("date", fm.get("created", "")))[:10]
        summary = one_line_summary(p)
        lines.append(f"| {rel} | {title} | {date} | {summary} |")
    lines.append("")
    return "\n".join(lines) + "\n"


def recent_decisions(area_path: Path, limit: int = 10) -> List[str]:
    decisions = area_path / "DECISIONS.md"
    if not decisions.exists():
        return []
    fm, body = read_frontmatter(decisions)
    out = []
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("- ") and ":" in line:
            out.append(line)
        if len(out) >= limit:
            break
    return out


def open_items(area_path: Path, days: int = 7) -> List[Tuple[str, str]]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    items = []
    for p in sorted(area_path.rglob("*_STATE.md")):
        fm, body = read_frontmatter(p)
        ts = fm.get("timestamp", "")
        dt = None
        if ts:
            try:
                dt = _parse_timestamp(ts)
            except Exception:
                dt = None
        if dt is None or dt >= cutoff:
            for line in body.splitlines():
                line = line.strip()
                if line.startswith("- [ ]") or line.startswith("- [?]"):
                    rel = p.relative_to(area_path).as_posix()
                    items.append((rel, line))
    return items


def touched_clients(area_path: Path, days: int = 14) -> List[str]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    clients: Dict[str, datetime] = {}
    clients_dir = area_path / "Clients"
    if not clients_dir.exists():
        return []
    for p in sorted(clients_dir.rglob("*.md")):
        fm, _ = read_frontmatter(p)
        ts = fm.get("timestamp", "")
        if not ts:
            continue
        try:
            dt = _parse_timestamp(ts)
        except Exception:
            continue
        if dt >= cutoff:
            name = p.relative_to(clients_dir).parts[0]
            clients[name] = max(clients.get(name, dt), dt)
    return sorted(clients.keys())


def inbox_count(area_path: Path) -> int:
    inbox = area_path / "Inbox"
    if not inbox.exists():
        return 0
    return len([p for p in inbox.iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix != ".failed"])


def north_star_text(cfg: Dict[str, Any], area_name: str, area_path: Path) -> str:
    if area_name == "Personal":
        ns = Path(cfg.get("north_star_path", area_path / "NORTH_STAR.md"))
        if ns.exists():
            _, body = read_frontmatter(ns)
            for line in body.splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    return line[:300]
            for line in body.splitlines():
                line = line.strip()
                if line.startswith("#"):
                    return line.lstrip("#").strip()[:300]
            return "(empty)"
    rules = area_path / "RULES.md"
    if rules.exists():
        _, body = read_frontmatter(rules)
        for line in body.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                return line[:300]
    return "(no north star)"


def stale_warning(status: Dict[str, Any]) -> str:
    last_filing = status.get("last_filing")
    if not last_filing:
        return "Filing job has not run yet."
    try:
        dt = _parse_timestamp(last_filing)
    except Exception:
        return "Filing job timestamp unreadable."
    age_min = (datetime.now(timezone.utc) - dt).total_seconds() / 60
    if age_min > 90:
        return f"Filing job is stale ({int(age_min)} min since last run)."
    return ""


def build_start_here(area_path: Path, area_name: str, cfg: Dict[str, Any], status: Dict[str, Any]) -> str:
    ns = north_star_text(cfg, area_name, area_path)
    decisions = recent_decisions(area_path)
    opens = open_items(area_path)
    clients = touched_clients(area_path)
    inbox = inbox_count(area_path)
    warning = stale_warning(status)
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    expires = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        "---",
        "type: start-here",
        f"entity: {area_name}",
        f"generated: {generated}",
        f"expires: {expires}",
        f"version: {PLUGIN_VERSION}",
        "---",
        f"# START HERE — {area_name}",
        "",
        f"**North star:** {ns}",
        "",
        f"**Inbox:** {inbox} item(s)",
        "",
    ]
    if warning:
        lines.append(f"**Stale warning:** {warning}")
        lines.append("")
    if decisions:
        lines.append("## Last 10 decisions")
        for d in decisions:
            lines.append(d)
        lines.append("")
    if opens:
        lines.append("## Open items (last 7 days)")
        for rel, item in opens:
            lines.append(f"- {rel}: {item}")
        lines.append("")
    if clients:
        lines.append("## Clients touched (last 14 days)")
        for c in clients:
            lines.append(f"- {c}")
        lines.append("")
    lines.append("---")
    lines.append("_Generated by Deep Brain. Read this first, then check MANIFEST.md._")
    lines.append("")
    return "\n".join(lines) + "\n"


def write_if_changed(path: Path, content: str) -> bool:
    if path.exists():
        if path.read_text(encoding="utf-8") == content:
            return False
    atomic_write(path, content)
    return True


def build_area(area_path: Path, area_name: str, cfg: Dict[str, Any], status: Dict[str, Any]) -> None:
    manifest = build_manifest(area_path, area_name, cfg)
    start = build_start_here(area_path, area_name, cfg, status)
    write_if_changed(area_path / "MANIFEST.md", manifest)
    write_if_changed(area_path / "START_HERE.md", start)


def run() -> int:
    cfg = load_config()
    if not cfg:
        print("No Deep Brain config found. Run setup first.", file=sys.stderr)
        return 1
    status = load_status()
    built = False
    for name, path in areas_from_config(cfg):
        if path.exists():
            build_area(path, name, cfg, status)
            built = True
    status["last_build"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    save_status(status)
    if built:
        print("Built manifests.")
    return 0
