"""costate.py - which install a session belongs to, and where its state lives. Standard library only.

One personal install plus any number of instances (docs/SHARED-INSTANCE.md) can run on one computer. Each has its own
config and state folder; nothing in one reads or writes the other's.

Order of choice:
  1. COS_CONFIG and/or COS_STATE_DIR set in the environment: exactly what they say.
  2. A session listed in the roles.json of an instance registered in ~/.claude/cos-instances.json.
  3. The personal install: ~/.claude/cos-config.yaml and ~/.claude/needs-input.

Registry: {"instances": [{"name": "...", "config": "<path>", "state_dir": "<path>"}]}. An entry missing config or
state_dir, or pointing at the personal state folder, is ignored. Nothing here writes the registry.
"""
import json
import os
import re

HOST_SESSION_VARS = ("CLAUDE_CODE_HOST_SESSION_ID", "CLAUDE_CODE_SESSION_ID")


def _home(*parts):
    return os.path.join(os.path.expanduser("~"), ".claude", *parts)


def _abs(path):
    return os.path.abspath(os.path.expanduser(str(path)))


def personal_config():
    return _home("cos-config.yaml")


def personal_state():
    return _home("needs-input")


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _flat_value(path, key):
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = re.match(r"^%s\s*:\s*(.*?)\s*(?:\s#.*)?$" % re.escape(key), line)
                if m:
                    return m.group(1).strip().strip("\"'")
    except OSError:
        pass
    return ""


def instances():
    data = _read_json(_home("cos-instances.json"))
    rows = data.get("instances") if isinstance(data, dict) else None
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not (isinstance(row, dict) and row.get("config") and row.get("state_dir")):
            continue
        state = _abs(row["state_dir"])
        if os.path.realpath(state) == os.path.realpath(personal_state()):
            continue
        out.append({"name": str(row.get("name") or ""), "config": _abs(row["config"]), "state_dir": state})
    return out


def session_ids(session=""):
    return [s for s in [session] + [os.environ.get(v, "") for v in HOST_SESSION_VARS] if s]


def listed(state_dir, session=""):
    """True when this session is listed in that state folder's roles.json."""
    roles = _read_json(os.path.join(state_dir, "roles.json"))
    ids = roles.get("sessions", roles) if isinstance(roles, dict) else roles
    keys = list(ids) if isinstance(ids, (dict, list)) else []
    have = {re.sub(r"^local_", "", str(k)) for k in keys}
    return any(re.sub(r"^local_", "", s) in have for s in session_ids(session))


def resolve(session=""):
    """{"name", "config", "state_dir", "instance": bool, "clash": [names]} for this process or session."""
    env_config = os.environ.get("COS_CONFIG")
    env_state = os.environ.get("COS_STATE_DIR")
    if env_config or env_state:
        config = _abs(env_config) if env_config else personal_config()
        state = env_state or _flat_value(config, "state_dir") or personal_state()
        state = _abs(state)
        return {"name": "", "config": config, "state_dir": state,
                "instance": os.path.realpath(state) != os.path.realpath(personal_state()), "clash": []}
    mine = [i for i in instances() if listed(i["state_dir"], session)]
    if mine:
        return dict(mine[0], instance=True, clash=[i["name"] for i in mine] if len(mine) > 1 else [])
    config = personal_config()
    state = _abs(_flat_value(config, "state_dir") or personal_state())
    return {"name": "", "config": config, "state_dir": state, "instance": False, "clash": []}


def off_switch(where):
    """The autonomy kill switch of one install. The personal one keeps its old path."""
    if where["instance"]:
        return os.path.join(where["state_dir"], "cos-autonomy-off")
    return _home("cos-autonomy-off")
