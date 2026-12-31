"""costate.py - which install a session belongs to, and where its state lives. Standard library only.

One personal install plus any number of instances (docs/SHARED-INSTANCE.md) can run on one computer. Each has its own
config and state folder; nothing in one reads or writes the other's.

Order of choice:
  1. COS_CONFIG and/or COS_STATE_DIR set in the environment: exactly what they say.
  2. A session listed in the roles.json of an instance registered in ~/.claude/cos-instances.json.
  3. The personal install: ~/.claude/cos-config.yaml and ~/.claude/needs-input.

Registry: {"instances": [{"name": "...", "config": "<path>", "state_dir": "<path>"}]}. An entry missing config or
state_dir, or pointing at the personal state folder, is ignored. Nothing here writes the registry.

Paths named in the environment or the registry may not contain "..", may not be or pass through a symlink (below the
home folder; outside it, the folder itself and its parent), and an instance's state folder may not sit inside, or
hold, another install's. A bad path raises BadPath: a session that belongs to such an entry never falls back to the
personal install. Instance state folders are private to the user (0700).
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


class BadPath(ValueError):
    pass


def checked(path, what):
    """The absolute path, or BadPath for "..", or a symlink that could lead out of the named place."""
    raw = os.path.expanduser(str(path))
    if ".." in raw.split(os.sep):
        raise BadPath('%s may not contain "..": %s' % (what, path))
    full = os.path.abspath(raw)
    home = os.path.abspath(os.path.expanduser("~"))
    if full.startswith(home + os.sep):
        parts, step = [], home
        for name in full[len(home) + 1:].split(os.sep):
            step = os.path.join(step, name)
            parts.append(step)
    else:
        parts = [os.path.dirname(full), full]
    for step in parts:
        if os.path.islink(step):
            raise BadPath("%s may not pass through a symlink (%s): %s" % (what, step, path))
    return full


def _overlaps(a, b):
    a, b = os.path.realpath(a), os.path.realpath(b)
    return a == b or a.startswith(b + os.sep) or b.startswith(a + os.sep)


def _separate(state, others):
    for other in others:
        if _overlaps(state, other):
            raise BadPath("state folder %s overlaps another install's: %s" % (state, other))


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
        if _abs(row["state_dir"]) == _abs(personal_state()):
            continue
        entry = {"name": str(row.get("name") or ""), "config": _abs(row["config"]),
                 "state_dir": _abs(row["state_dir"]), "bad": ""}
        try:
            entry["config"] = checked(row["config"], "registry config")
            entry["state_dir"] = checked(row["state_dir"], "registry state_dir")
            _separate(entry["state_dir"], [personal_state()])
        except BadPath as e:
            entry["bad"] = str(e)
        out.append(entry)
    for i, entry in enumerate(out):
        for other in out[:i] + out[i + 1:]:
            if not entry["bad"] and _overlaps(entry["state_dir"], other["state_dir"]):
                entry["bad"] = "state folder %s overlaps instance %s" % (entry["state_dir"], other["name"])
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
        config = checked(env_config, "COS_CONFIG") if env_config else personal_config()
        named = env_state or _flat_value(config, "state_dir")
        state = checked(named, "COS_STATE_DIR" if env_state else "state_dir") if named else personal_state()
        instance = _abs(state) != _abs(personal_state())
        if instance:
            _separate(state, [personal_state()])
        return {"name": "", "config": config, "state_dir": _abs(state), "instance": instance, "clash": []}
    mine = [i for i in instances() if listed(i["state_dir"], session)]
    if mine:
        if mine[0]["bad"]:
            raise BadPath(mine[0]["bad"])
        return dict(mine[0], instance=True, clash=[i["name"] for i in mine] if len(mine) > 1 else [])
    config = personal_config()
    state = _abs(_flat_value(config, "state_dir") or personal_state())
    return {"name": "", "config": config, "state_dir": state, "instance": False, "clash": []}


def ensure_state(where):
    """Create an instance's state folder, private to the user. The personal folder is left as it is."""
    if where["instance"]:
        os.makedirs(where["state_dir"], mode=0o700, exist_ok=True)
        os.chmod(where["state_dir"], 0o700)


def jobs_off_switch(where):
    """The job runner's kill switch of one install."""
    if where["instance"]:
        return os.path.join(where["state_dir"], "cos-jobs-off")
    return _home("cos-jobs-off")


def off_switch(where):
    """The autonomy kill switch of one install. The personal one keeps its old path."""
    if where["instance"]:
        return os.path.join(where["state_dir"], "cos-autonomy-off")
    return _home("cos-autonomy-off")


def _autonomy_value(path):
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = re.match(r"^autonomy\s*:\s*[\"']?(\w+)", line, re.I)
                if m:
                    return m.group(1).lower()
    except OSError:
        pass
    return ""


def autonomy_on(where, cfg=None):
    """True when autonomy hooks may run: no kill-switch file and autonomy is not set to off in config."""
    if os.path.exists(off_switch(where)):
        return False
    if cfg is not None:
        val = str(cfg.get("autonomy") or "on").strip().lower()
    else:
        val = _autonomy_value(where["config"])
    return val != "off"
