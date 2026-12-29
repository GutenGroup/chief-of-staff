#!/usr/bin/env python3
"""Shared utilities for the Deep Brain plugin."""

import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PLUGIN_VERSION = "1.0.0"

SF_DATALESS = 0x40000000


def plugin_root() -> Path:
    """Return the plugin root directory."""
    root = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if root:
        return Path(root).resolve()
    return Path(__file__).resolve().parent.parent.parent


def config_dir() -> Path:
    override = os.environ.get("DEEP_BRAIN_CONFIG_DIR")
    return Path(override).expanduser() if override else Path.home() / ".deep-brain"


def config_path() -> Path:
    return config_dir() / "config.json"


def status_path() -> Path:
    return config_dir() / "status.json"


def plugin_symlink() -> Path:
    return config_dir() / "plugin"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def slugify(text: str) -> str:
    s = text.strip().lower()
    s = re.sub(r"[^\w\s-]", "", s)
    s = re.sub(r"[\s]+", "-", s)
    return s[:64]


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}"
    try:
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(path)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except Exception:
                pass
        raise


def safe_backup(path: Path) -> Optional[Path]:
    if not path.exists():
        return None
    backup = path.with_name(path.name + ".deep-brain-backup")
    if backup.exists():
        return backup
    shutil.copy2(path, backup)
    return backup


def find_dropbox() -> Optional[Path]:
    env = os.environ.get("DEEP_BRAIN_DROPBOX")
    if env:
        p = Path(env).expanduser()
        if p.is_dir():
            return p.resolve()
    base = Path.home() / "Library" / "CloudStorage"
    if base.exists():
        candidates = sorted([d for d in base.iterdir() if d.is_dir() and d.name.startswith("Dropbox")])
        if candidates:
            return candidates[0].resolve()
    fallback = Path.home() / "Dropbox"
    if fallback.is_dir():
        return fallback.resolve()
    return None


def default_brain_root() -> Path:
    dropbox = find_dropbox()
    if not dropbox:
        return Path.home() / "Dropbox" / "Deep Brain"
    return dropbox / "Deep Brain"


def load_config() -> Optional[Dict[str, Any]]:
    if not config_path().exists():
        return None
    try:
        return json.loads(config_path().read_text(encoding="utf-8"))
    except Exception:
        return None


def save_config(cfg: Dict[str, Any]) -> None:
    config_dir().mkdir(parents=True, exist_ok=True)
    atomic_write(config_path(), json.dumps(cfg, indent=2) + "\n")


def load_status() -> Dict[str, Any]:
    if not status_path().exists():
        return {}
    try:
        return json.loads(status_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_status(status: Dict[str, Any]) -> None:
    config_dir().mkdir(parents=True, exist_ok=True)
    atomic_write(status_path(), json.dumps(status, indent=2) + "\n")


def read_frontmatter(path: Path) -> Tuple[Dict[str, str], str]:
    if not path.exists():
        return {}, ""
    text = path.read_text(encoding="utf-8")
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            fm = {}
            for line in parts[1].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    fm[k.strip()] = v.strip()
            return fm, parts[2].lstrip("\n")
    return {}, text


def write_frontmatter(path: Path, fm: Dict[str, str], body: str) -> None:
    lines = ["---"]
    for k, v in fm.items():
        lines.append(f"{k}: {v}")
    lines.append("---")
    lines.append(body.rstrip())
    content = "\n".join(lines) + "\n"
    atomic_write(path, content)


def ensure_frontmatter(path: Path, defaults: Dict[str, str]) -> None:
    fm, body = read_frontmatter(path)
    changed = False
    for k, v in defaults.items():
        if k not in fm:
            fm[k] = v
            changed = True
    if changed:
        write_frontmatter(path, fm, body)


def areas_from_config(cfg: Dict[str, Any]) -> List[Tuple[str, Path]]:
    out = [("Personal", Path(cfg["personal_dir"]))]
    for c in cfg.get("companies", []):
        out.append((c["name"], Path(c["dir"])))
    return out


def is_markdown(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() == ".md"


def dataless_files(root: Path, limit: int = 200) -> List[Path]:
    """Return up to ``limit`` paths under ``root`` that are online-only placeholders."""
    out: List[Path] = []
    for dirpath, _dirnames, filenames in os.walk(str(root)):
        for name in filenames:
            p = Path(dirpath) / name
            try:
                st = os.stat(str(p))
                flags = getattr(st, "st_flags", 0)
                if flags & SF_DATALESS:
                    out.append(p)
                    if len(out) >= limit:
                        return out
            except Exception:
                pass
    return out


def hydrate_files(paths: List[Path], timeout: float = 120.0) -> int:
    """Read each online-only placeholder so Dropbox downloads it; return how many were read."""
    import time
    deadline = time.time() + timeout
    n = 0
    for p in paths:
        if time.time() > deadline:
            break
        try:
            with open(str(p), "rb") as f:
                while f.read(1 << 20):
                    pass
            n += 1
        except Exception:
            pass
    return n


def ensure_available(root: Path, limit: int = 200, wait: float = 30.0) -> List[Path]:
    """Hydrate online-only files under root; return those still online-only after waiting."""
    import time
    left = dataless_files(root, limit=limit)
    if not left:
        return []
    hydrate_files(left)
    end = time.time() + wait
    while True:
        left = dataless_files(root, limit=limit)
        if not left or time.time() >= end:
            return left
        time.sleep(2)
