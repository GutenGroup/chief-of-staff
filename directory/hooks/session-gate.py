#!/usr/bin/env python3
"""PreToolUse: only the Chief of Staff creates sessions (docs/REFERENCE.md, "Only the Chief of Staff creates sessions").

Denies `start_session`, `hand_off_to_session` and `Agent` with isolation "remote" (each makes a new session) in every
session that is not the Chief of Staff. Applies to every session, not only the ones in roles.json.
The Chief of Staff is the session named by `cosSessionId` in cos-state.json, or the one that roles.json lists as
"Chief of Staff" (the star session). It fails open: no Chief of Staff set up, unreadable state, or any error = allow,
so a public user without a Chief of Staff is never locked out. Standard library only.
"""
import datetime
import json
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin"))
try:
    import costate
except Exception:
    sys.exit(0)

WHERE = None

CREATE_TOOLS = ("start_session", "hand_off_to_session")
DENY = ("Only the Chief of Staff creates sessions (COOs, VPs, workers). Do not start one from this session. Use a "
        "coo-worker subagent (Agent tool, subagent_type chief-of-staff:coo-worker, normal or worktree isolation), the "
        "job runner (python3 ~/.claude/chief-of-staff/bin/cos.py submit), or ask the Chief of Staff to start it "
        "(one line in your report up, with the title and the brief).")


def is_create(data):
    name = str(data.get("tool_name") or "")
    if name.rsplit("__", 1)[-1] in CREATE_TOOLS and name.startswith("mcp__"):
        return True
    if name == "Agent":
        return str((data.get("tool_input") or {}).get("isolation") or "").lower() == "remote"
    return False


def strip_id(s):
    return re.sub(r"^local_", "", str(s or ""))


def ni(*parts):
    return os.path.join(WHERE["state_dir"], *parts)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def cos_ids():
    """(ids of the Chief of Staff, readable). Empty ids with readable True = no Chief of Staff set up."""
    ids = set()
    st = read_json(ni("cos-state.json"))
    if st is None:
        return ids, not os.path.exists(ni("cos-state.json"))  # missing file = not set up; unreadable = fail open
    if isinstance(st, dict) and st.get("cosSessionId"):
        ids.add(strip_id(st["cosSessionId"]))
    roles = read_json(ni("roles.json")) or {}
    rows = roles.get("sessions", roles) if isinstance(roles, dict) else {}
    if isinstance(rows, dict):
        for sid, role in rows.items():
            if re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKC", str(role)).lower()) == "chiefofstaff":
                ids.add(strip_id(sid))
    return ids, True


def handler(data, session):
    if not is_create(data):
        return None
    ids, readable = cos_ids()
    if not readable or not ids:
        return None
    mine = {strip_id(session), strip_id(os.environ.get("CLAUDE_CODE_HOST_SESSION_ID", ""))} - {""}
    if not mine:
        return None  # cannot tell who is asking: fail open
    if mine & ids:
        return None
    try:
        with open(ni("ask-ledger.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "hook": "session-gate", "type": "create-session", "decision": "deny",
                                "session": session, "summary": str(data.get("tool_name"))[:80]}) + "\n")
    except OSError:
        pass
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": DENY}}


def main():
    try:
        try:
            data = json.load(sys.stdin)
        except Exception:
            return 0
        if not isinstance(data, dict):
            return 0
        session = str(data.get("session_id") or "")
        global WHERE
        WHERE = costate.resolve(session)
        out = handler(data, session)
        if out:
            sys.stdout.write(json.dumps(out))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
