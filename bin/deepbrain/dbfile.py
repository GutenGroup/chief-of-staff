#!/usr/bin/env python3
"""File Inbox items into the right area folders using Claude."""

import os
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List

from dblib import (
    areas_from_config,
    atomic_write,
    config_dir,
    today_iso,
    load_config,
    load_status,
    now_iso,
    plugin_root,
    save_status,
    slugify,
    write_frontmatter,
)

import dbbuild
import dbtree


def _lock_path() -> Path:
    return config_dir() / "file.lock"


def _acquire_lock() -> bool:
    path = _lock_path()
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode("utf-8"))
        os.close(fd)
        return True
    except FileExistsError:
        try:
            pid = int(path.read_text(encoding="utf-8").strip() or "0")
            if pid and not _process_alive(pid):
                path.unlink()
                return _acquire_lock()
        except Exception:
            pass
    except Exception:
        pass
    return False


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except Exception:
        return True


def _release_lock() -> None:
    try:
        _lock_path().unlink(missing_ok=True)
    except Exception:
        pass


def _is_inbox_item(path: Path) -> bool:
    if not path.is_file():
        return False
    name = path.name
    if name.startswith("."):
        return False
    if name.endswith(".failed"):
        return False
    if name.endswith(".receipt.md"):
        return False
    return True


def _item_ready(path: Path) -> bool:
    try:
        return time.time() - path.stat().st_mtime > 120
    except Exception:
        return False


def _build_prompt(
    area_name: str,
    area_path: Path,
    brain_root: Path,
    item_path: Path,
    item_text: str,
) -> str:
    tmpl_path = plugin_root() / "templates" / "deepbrain" / "filing-prompt.md"
    prompt = ""
    if tmpl_path.exists():
        prompt = tmpl_path.read_text(encoding="utf-8")
    learned = dbtree.read_categories(area_path)
    known = "; ".join(
        f"{c['name']} ({c['kind']})" for c in learned
    ) or "none yet"
    context = [
        "",
        "---",
        f"BRAIN ROOT: {brain_root}",
        f"AREA: {area_name}",
        f"INBOX ITEM: {item_path.name}",
        f"LEARNED CATEGORIES (read _CATEGORIES.md first; reuse a match before creating one): {known}",
        "",
        f"This item arrived in the {area_name} Inbox and must be filed only inside the {area_name} area.",
        "If this area is a Company, do not file it under Personal.",
        "If this area is Personal, do not file it under any Company folder.",
        "When you file the item, append any decision to the area's DECISIONS.md newest-first.",
        "Print one receipt line per file you wrote or updated: FILED: <area>/<relative-path>",
        "List the main note first. Every named person in the item also gets a People file (see the prompt).",
        "---",
        "",
        item_text,
    ]
    return prompt + "\n".join(context)


def _claude_command(prompt: str, headless: bool) -> List[str]:
    stub = os.environ.get("DEEP_BRAIN_CLAUDE")
    if stub:
        return shlex.split(stub) + [prompt]
    cmd = ["claude", "-p"]
    if headless:
        cmd.append("--headless")
    cmd.extend(
        [
            "--allowedTools",
            "Read,Write,Edit,Glob,Grep",
            "--add-dir",
            str(Path.home()),  # allow access to brain root under home
            "--max-turns",
            "30",
            prompt,
        ]
    )
    return cmd


def _parse_receipts(stdout: str) -> List[str]:
    return [l.strip() for l in stdout.splitlines() if l.strip().startswith("FILED:")]


def _parse_receipt(stdout: str) -> str:
    r = _parse_receipts(stdout)
    return r[0] if r else ""


def _verify_receipt(receipt: str, brain_root: Path) -> bool:
    """Return True if the receipt names a file that was actually created."""
    rest = receipt[len("FILED:"):].strip()
    if "/" not in rest:
        return False
    area_name, rel = rest.split("/", 1)
    return (brain_root / area_name / rel).is_file()


def _archive_dest(archive: Path, item: Path) -> Path:
    dest = archive / item.name
    if not dest.exists():
        return dest
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return archive / f"{item.stem}-{ts}{item.suffix}"


def _failed_path(item: Path) -> Path:
    return item.parent / (item.name + ".failed")


def _write_failed_note(item: Path, reason: str) -> None:
    path = _failed_path(item)
    if path.exists():
        return
    atomic_write(path, f"Filing failed for {item.name}\nReason: {reason}\n")


def run(headless: bool = False, as_json: bool = False) -> int:
    cfg = load_config()
    if not cfg:
        print("No Deep Brain config found. Run setup first.", file=sys.stderr)
        return 1

    if not _acquire_lock():
        print("Filing already in progress.", file=sys.stderr)
        return 0

    try:
        status = load_status()
        status.setdefault("file_attempts", {})
        brain_root = Path(cfg["brain_root"])
        any_work = False
        filed = 0
        files_written: List[str] = []
        failures = []

        for area_name, area_path in areas_from_config(cfg):
            inbox = area_path / "Inbox"
            processed = inbox / "processed"
            archive = area_path / "Archive"
            processed.mkdir(parents=True, exist_ok=True)

            if not inbox.exists():
                continue

            for item in sorted(inbox.iterdir()):
                if not _is_inbox_item(item):
                    continue
                if not _item_ready(item):
                    continue

                key = str(item)
                attempts = status["file_attempts"].get(key, 0)
                if attempts >= 3:
                    _write_failed_note(
                        item,
                        "Maximum filing attempts reached. Manual review required."
                    )
                    continue

                try:
                    item_text = item.read_text(encoding="utf-8", errors="replace")
                except Exception as exc:
                    status["file_attempts"][key] = attempts + 1
                    any_work = True
                    continue

                prompt = _build_prompt(
                    area_name, area_path, brain_root, item, item_text
                )
                cmd = _claude_command(prompt, headless)

                try:
                    result = subprocess.run(
                        cmd,
                        capture_output=True,
                        text=True,
                        timeout=600,
                    )
                except subprocess.TimeoutExpired:
                    status["file_attempts"][key] = attempts + 1
                    any_work = True
                    continue
                except Exception as exc:
                    status["file_attempts"][key] = attempts + 1
                    any_work = True
                    continue

                receipts = [r for r in _parse_receipts(result.stdout) if _verify_receipt(r, brain_root)]
                receipt = receipts[0] if receipts else ""
                if not receipt:
                    status["file_attempts"][key] = attempts + 1
                    any_work = True
                    said = (result.stdout or result.stderr or "").strip().replace("\n", " ")[:200]
                    failures.append("%s: claude exited %s without a valid receipt (%s)" % (item.name, result.returncode, said or "no output"))
                    continue

                # Success
                archive.mkdir(parents=True, exist_ok=True)  # created on the first filed item only
                for r in receipts:
                    rest = r.split(":", 1)[1].strip()
                    files_written.append(rest)
                    rel_ = rest.split("/", 1)[1]
                    dbtree.record_from_receipt(area_path, rel_, today_iso())
                dest = _archive_dest(archive, item)
                shutil.move(str(item), str(dest))

                receipt_file = processed / (item.name + ".receipt.md")
                write_frontmatter(
                    receipt_file,
                    {
                        "type": "receipt",
                        "entity": area_name,
                        "timestamp": now_iso(),
                        "source": item.name,
                    },
                    f"{receipt}\n",
                )

                failed = _failed_path(item)
                if failed.exists():
                    failed.unlink()

                status["file_attempts"].pop(key, None)
                any_work = True
                filed += 1

        status["last_filing"] = now_iso()
        save_status(status)

        if failures:
            print("Filed %d, failed %d:" % (filed, len(failures)), file=sys.stderr)
            for f in failures:
                print("  " + f, file=sys.stderr)
        elif as_json:
            pass
        elif any_work:
            print("Filing complete (%d filed); rebuilding manifests." % filed)
        else:
            print("Nothing to file.")

        rc = dbbuild.run()
        if as_json:
            import json
            print(json.dumps({"filed": filed, "failed": len(failures),
                              "files": files_written, "failures": failures}))
        return 1 if failures else rc
    finally:
        _release_lock()


if __name__ == "__main__":
    sys.exit(run())
