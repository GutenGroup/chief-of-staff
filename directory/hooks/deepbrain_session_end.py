#!/usr/bin/env python3
"""Session-end hook: stage a condensed transcript into Personal/Inbox."""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

_BIN_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "bin", "deepbrain")
if _BIN_DIR not in sys.path:
    sys.path.insert(0, _BIN_DIR)

try:
    import dblib
except Exception:
    sys.exit(0)


def _transcript_messages(path: Path):
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    messages = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if isinstance(obj, list):
            messages.extend(obj)
        elif isinstance(obj, dict):
            messages.append(obj)
    return messages


def _user_turns(messages) -> int:
    return sum(1 for m in messages if isinstance(m, dict) and m.get("role") == "user")


def _condense(messages, per_message_cap: int = 2000, total_cap: int = 61440) -> str:
    chunks = []
    total = 0
    for m in messages:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        content = str(m.get("content", "")).strip()
        if not content:
            continue
        if len(content) > per_message_cap:
            content = content[:per_message_cap] + "\n... (truncated)"
        line = f"**{role}:** {content}"
        if total + len(line) + 1 > total_cap:
            break
        chunks.append(line)
        total += len(line) + 1
    return "\n\n".join(chunks)


def _safe_id(raw: str) -> str:
    s = raw.strip().replace("/", "-").replace(" ", "-")
    return s[:8] if len(s) >= 8 else s


def main() -> None:
    try:
        cfg = dblib.load_config()
        if not cfg or not cfg.get("hooks"):
            sys.exit(0)

        data = json.load(sys.stdin)
        if not isinstance(data, dict):
            sys.exit(0)

        transcript_path = data.get("transcript_path")
        if not transcript_path:
            sys.exit(0)

        path = Path(transcript_path).expanduser()
        if not path.exists():
            sys.exit(0)

        personal = Path(cfg["personal_dir"])
        personal.mkdir(parents=True, exist_ok=True)

        messages = _transcript_messages(path)
        if _user_turns(messages) < 6:
            sys.exit(0)

        raw_id = data.get("session_id") or data.get("id") or path.stem
        session_id = _safe_id(str(raw_id))
        date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        base = personal / "Inbox" / f"session-{date}-{session_id}.md"

        dest = base
        counter = 1
        while dest.exists():
            dest = base.with_name(f"{base.stem}-{counter}{base.suffix}")
            counter += 1

        body = _condense(messages)
        dblib.write_frontmatter(
            dest,
            {
                "type": "session",
                "entity": cfg.get("owner", "user"),
                "timestamp": dblib.now_iso(),
                "session_id": session_id,
            },
            f"# Session {date}\n\n{body}\n",
        )
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
