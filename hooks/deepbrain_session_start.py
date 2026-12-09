#!/usr/bin/env python3
"""Session-start hook: inject context and refresh the plugin symlink."""

import os
import sys

_BIN_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "bin", "deepbrain")
if _BIN_DIR not in sys.path:
    sys.path.insert(0, _BIN_DIR)

try:
    import dblib
    import dbbuild
    import dbsetup
except Exception:
    sys.exit(0)


def main() -> None:
    try:
        cfg = dblib.load_config()
        if not cfg or not cfg.get("hooks"):
            sys.exit(0)

        for name, path in dblib.areas_from_config(cfg):
            start = path / "START_HERE.md"
            rules = path / "RULES.md"
            if start.exists():
                print(f"START_HERE: {start}")
            if rules.exists():
                print(f"RULES: {rules}")

        status = dblib.load_status()
        warning = dbbuild.stale_warning(status)
        if warning:
            print(f"STALE: {warning}")

        print(
            "Write rule: Company-only if clearly about a company; otherwise Personal. "
            "Unsure means Personal."
        )
        print(
            "Read rule: Start from the area's START_HERE.md and RULES.md before editing."
        )
        print(
            "Share rule: Move Personal content to a Company only via /deep-brain-share "
            "with explicit user approval."
        )

        dbsetup.ensure_plugin_symlink()
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
