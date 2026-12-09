#!/usr/bin/env python3
"""Prompt hook: search the brain and inject top hits."""

import json
import os
import sys

_BIN_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "bin", "deepbrain")
if _BIN_DIR not in sys.path:
    sys.path.insert(0, _BIN_DIR)

try:
    import dbsearch
    import dblib
except Exception:
    sys.exit(0)


def main() -> None:
    try:
        cfg = dblib.load_config()
        if not cfg or not cfg.get("hooks"):
            sys.exit(0)

        data = json.load(sys.stdin)
        prompt = ""
        if isinstance(data, dict):
            prompt = data.get("prompt") or data.get("message") or ""
        if not prompt:
            sys.exit(0)

        terms = dbsearch.tokenize(prompt)
        if len(terms) < 2:
            sys.exit(0)

        results = dbsearch.search(" ".join(terms), limit=5)
        if not results:
            sys.exit(0)

        lines = [f"{rel} | {line}" for rel, line, _ in results]
        out = "\n".join(lines)
        if len(out) > 1500:
            out = out[:1500]
        print(out)
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
