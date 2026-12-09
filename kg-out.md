=== FILE: bin/cosconfig.py ===
"""cosconfig.py - one place that reads the Chief of Staff config.

Config file: $COS_CONFIG, else ~/.claude/cos-config.yaml (written by install.sh).
A small YAML subset is enough (flat `key: value` lines and one-level lists of
`- item`), so the scripts need nothing beyond the Python standard library.
PyYAML is used when it is installed.

Exported names:
  CONFIG   the parsed dict
  ROOT     data root: Context/<Project>/ lives here
  FLEET    folder for reports, inbox and status (fleet_dir, else ROOT/fleet)
  OWNER    the owner's first name ("you" in text when unset)
  PROJECTS list of project names
  MODE     single | lead | member
  MACHINE  this machine's id (machine_id, else the short hostname)
  OVERLAY  local overlay folder (overlay_dir): per-install rules the skills read after their own text
"""
import os
import re
import socket
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import costate  # noqa: E402

# The sidebar layout (1.5.0). Defined once; everything that finds or names a role session uses these.
COS_TITLE = "⭐ 𝐂𝐇𝐈𝐄𝐅 𝐎𝐅 𝐒𝐓𝐀𝐅𝐅 ⭐"
COS_GROUP = "⭐ Chief of Staff"
COS_TITLES_OLD = ("Chief of Staff", "CoS · Chief of Staff")   # still matched while sessions migrate
ROLE_PREFIX_OLD = "CoS · "                                     # old role titles: "CoS · Production VP"


def is_cos_title(title):
    """True for the Chief of Staff session title: the star title or either old plain form."""
    t = (title or "").strip()
    return t == COS_TITLE or t in COS_TITLES_OLD


def role_title(title):
    """A role title without the old "CoS · " prefix ("CoS · IT COO" -> "IT COO")."""
    t = (title or "").strip()
    return t[len(ROLE_PREFIX_OLD):] if t.startswith(ROLE_PREFIX_OLD) else t

DEFAULTS = {
    "owner_name": "",
    "data_root": "~/ChiefOfStaff",
    "fleet_mode": "single",
    "fleet_dir": "",
    "machine_id": "",
    "lead_machine": "",
    "projects": [],
    "claude_bin": "claude",
    "clear_at_cos": 150000,
    "clear_at_vp": 200000,
    "clear_at_coo": 150000,
    "overlay_dir": "~/.claude/cos-overlay",
    "autonomy": "on",
    "owner_reply": "text",       # text | html: html = `cos.py page` when a dialog cannot carry the answer
    "owner_style_examples": [],  # files of messages the owner approved: house style for answers to the owner
    "autonomy_scope": "roles",   # roles | all: who the autonomy hooks apply to (docs/AUTONOMY.md section 7)
    "knowledge_sources": [],     # folders and files `cos precheck` searches besides the data root
}


def config_path():
    return costate.resolve()["config"]


def _scalar(v):
    v = v.strip()
    if v.startswith("[") and v.endswith("]"):
        return [_scalar(x) for x in v[1:-1].split(",") if x.strip()]
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    if v.lower() in ("true", "yes"):
        return True
    if v.lower() in ("false", "no"):
        return False
    return v


def parse_yaml_subset(text):
    out, key = {}, None
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].rstrip() if not raw.lstrip().startswith("#") else ""
        if not line.strip():
            continue
        s = line.strip()
        if s.startswith("- ") and key is not None:
            if not isinstance(out.get(key), list):
                out[key] = []
            out[key].append(_scalar(s[2:]))
            continue
        if ":" in s and not line.startswith((" ", "\t")):
            k, v = s.split(":", 1)
            key = k.strip()
            out[key] = _scalar(v) if v.strip() else []
    return out


def load(path=None):
    path = path or config_path()
    cfg = dict(DEFAULTS)
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return cfg
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(text) or {}
    except Exception:
        data = parse_yaml_subset(text)
    cfg.update({k: v for k, v in data.items() if v is not None})
    if not isinstance(cfg.get("knowledge_sources"), list):
        cfg["knowledge_sources"] = [cfg["knowledge_sources"]] if cfg.get("knowledge_sources") else []
    reply = str(cfg.get("owner_reply")).strip().lower()
    cfg["owner_reply"] = reply if reply in ("html", "text") else "text"
    styles = cfg.get("owner_style_examples")
    styles = styles if isinstance(styles, list) else [styles]
    cfg["owner_style_examples"] = [os.path.expanduser(s.strip()) for s in styles if isinstance(s, str) and s.strip()]
    if str(cfg.get("autonomy_scope")).lower() not in ("roles", "all"):
        cfg["autonomy_scope"] = "roles"
    auto = str(cfg.get("autonomy") or "on").strip().lower()
    cfg["autonomy"] = "off" if auto == "off" else "on"
    if not isinstance(cfg.get("projects"), list):
        cfg["projects"] = [cfg["projects"]] if cfg.get("projects") else []
    return cfg


def host_name():
    """Short machine name. macOS: LocalHostName (stable, ASCII); elsewhere the hostname."""
    name = ""
    if os.path.exists("/usr/sbin/scutil"):
        try:
            name = subprocess.run(["/usr/sbin/scutil", "--get", "LocalHostName"], capture_output=True,
                                  text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            name = ""
    name = name or socket.gethostname().split(".")[0]
    return re.sub(r"[^\w.-]+", "-", name, flags=re.ASCII).strip("-") or "this-machine"


def resolve(cfg):
    root = os.path.abspath(os.path.expanduser(os.environ.get("COS_DATA_ROOT") or cfg["data_root"]))
    fleet = os.path.expanduser(cfg.get("fleet_dir") or "") or os.path.join(root, "fleet")
    machine = cfg.get("machine_id") or host_name()
    return root, os.path.abspath(fleet), machine


try:
    WHERE = costate.resolve()
except costate.BadPath as e:
    raise SystemExit(str(e))
if WHERE["clash"]:
    raise SystemExit("this session is listed in more than one instance (%s): fix their roles.json" % ", ".join(WHERE["clash"]))
costate.ensure_state(WHERE)
STATE = WHERE["state_dir"]        # briefs, role list, ledger, tick guard: one folder per install
CONFIG = load()
ROOT, FLEET, MACHINE = resolve(CONFIG)
MACHINE = re.sub(r"[^\w-]+", "", str(MACHINE))[:64] or "this-machine"  # one safe path component
OWNER = CONFIG.get("owner_name") or "you"
PROJECTS = [str(p) for p in CONFIG.get("projects") or []]
MODE = CONFIG.get("fleet_mode") or "single"
CLAUDE_BIN = CONFIG.get("claude_bin") or "claude"
OVERLAY = os.path.abspath(os.path.expanduser(os.environ.get("COS_OVERLAY") or CONFIG.get("overlay_dir")
                                             or DEFAULTS["overlay_dir"]))


def _int(name):
    try:
        return max(50000, int(CONFIG.get(name) or DEFAULTS[name]))
    except (TypeError, ValueError):
        return DEFAULTS[name]


CLEAR_AT = {"cos": _int("clear_at_cos"), "vp": _int("clear_at_vp"), "coo": _int("clear_at_coo")}
=== END ===

=== FILE: bin/costate.py ===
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
=== END ===

=== FILE: hooks/autonomy_common.py ===
"""Shared helpers for the three autonomy hooks (docs/AUTONOMY.md section 7). Standard library only.

Every hook: reads the hook JSON on stdin, fails open (any exception: exit 0 with no output), stops when
~/.claude/cos-autonomy-off exists, applies only to the sessions in scope, and logs one line to
ask-ledger.jsonl in the install's state folder (bin/costate.py; personal: ~/.claude/needs-input).

Scope: `autonomy_scope` in ~/.claude/cos-config.yaml (or $COS_CONFIG).
  roles (default)  only the sessions listed in ~/.claude/needs-input/roles.json
  all              every session
roles.json schema (written by the Chief of Staff; session ids may carry the "local_" prefix or not):
  {"sessions": {"<session id>": "<role>"}}      e.g. {"sessions": {"local_ab12": "Chief of Staff"}}
A plain list of ids is accepted too: ["local_ab12", "cd34"].
"""
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin"))
import costate  # noqa: E402

UNTAGGED = ("Autonomy contract (docs/AUTONOMY.md): only legal, money and big or irreversible steps reach the owner. "
            "Research it in the knowledge sources, decide, do it, and report it under decided with an undo line. "
            "Sign-ins go through an existing session, SSO or a magic link.")
PACKET = ("Owner-ready packet required: Recommend, What you agree to, Checked, Verify (pre-filled values), "
          "Do it (one link to the final step, all fields filled), After, Time.")
BIG_PACKET = ("One [big] packet required, as a single question: Recommend, the held actions, Checked, Verify, "
              "Undo (for each action, or that it cannot be undone), After, Time.")
TAG_RX = re.compile(r"\[(legal|money|big)\]", re.I)
PRECHECK_MAX_AGE = 15 * 60
# The first line of every ask (the role skills) names the session the answer goes to. It is never part of the ask: its
# link and the session title must not count as a packet's link, tag or offer.
ANSWERS_RX = re.compile(r"^[ \t>*_]*answers go to:.*(?:\n|$)", re.I | re.M)


def strip_answers_line(text):
    return ANSWERS_RX.sub("", str(text or ""))


def home():
    return os.path.expanduser("~")


WHERE = None  # the install of the session this hook run serves (costate.resolve)


def where():
    return WHERE or costate.resolve()


def ni(*parts):
    return os.path.join(where()["state_dir"], *parts)


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def strip_id(s):
    return re.sub(r"^local_", "", str(s or ""))


def id_variants(s):
    b = strip_id(s)
    return [v for v in dict.fromkeys([str(s or ""), b, "local_" + b]) if v and v != "local_"]


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def kill_switch():
    return not costate.autonomy_on(where())


def config_scope():
    here = where()
    if here["instance"]:  # an instance never widens to every session on the computer
        return "roles"
    path = here["config"]
    try:
        for line in open(path, encoding="utf-8"):
            m = re.match(r"^autonomy_scope\s*:\s*[\"']?(\w+)", line)
            if m:
                return m.group(1).lower()
    except OSError:
        pass
    return "roles"


def in_scope(session):
    if config_scope() == "all":
        return True
    roles = read_json(ni("roles.json"), {})
    ids = roles.get("sessions", roles) if isinstance(roles, dict) else roles
    keys = list(ids.keys()) if isinstance(ids, dict) else list(ids or [])
    have = {strip_id(k) for k in keys}
    # The hook input carries the CLI session id; the Chief of Staff lists desktop app ids (local_...), which the
    # desktop app passes to every hook as CLAUDE_CODE_HOST_SESSION_ID. Either one in roles.json puts the session in scope.
    cands = [session, os.environ.get("CLAUDE_CODE_HOST_SESSION_ID", "")]
    return any(c and strip_id(c) in have for c in cands)


def setup_done():
    st = read_json(ni("cos-state.json"), {})
    return isinstance(st, dict) and bool(st.get("setupDoneAt"))


def interview_active():
    return os.path.exists(ni("interview-active"))


def _atomic(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def record_mode(session, mode):
    if not session or not mode:
        return
    path = ni("permission-modes.json")
    cur = read_json(path, {})
    if not isinstance(cur, dict):
        cur = {}
    cur[str(session)] = {"mode": str(mode), "at": now_iso()}
    if len(cur) > 200:  # keep the newest 200
        keep = sorted(cur.items(), key=lambda kv: str((kv[1] or {}).get("at", "")), reverse=True)[:200]
        cur = dict(keep)
    _atomic(path, json.dumps(cur, indent=1))


def ledger(session, hook, typ, decision, summary, **extra):
    row = {"ts": now_iso(), "session": session, "hook": hook, "type": typ, "decision": decision,
           "summary": " ".join(str(summary or "").split())[:160]}
    row.update(extra)
    path = ni("ask-ledger.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def run(hook, handler):
    """Run handler(data, session) -> dict|None. Prints its dict as JSON. Never raises, always exits 0."""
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
        costate.ensure_state(WHERE)
        if kill_switch():
            return 0
        try:
            record_mode(session, data.get("permission_mode"))
        except Exception:
            pass
        if not in_scope(session):
            return 0
        out = handler(data, session)
        if out:
            sys.stdout.write(json.dumps(out))
    except Exception:
        return 0
    return 0
=== END ===

=== FILE: bin/cos_autonomy.py ===
#!/usr/bin/env python3
"""cos_autonomy.py - read and toggle the user-editable autonomy switch.

  cos.py autonomy              print whether autonomy hooks are active
  cos.py autonomy on           enable autonomy hooks
  cos.py autonomy off          disable autonomy hooks
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import cosconfig  # noqa: E402
import costate  # noqa: E402


def state(where, cfg):
    """("on"|"off", reason)."""
    if os.path.exists(costate.off_switch(where)):
        return "off", "kill switch file"
    val = str(cfg.get("autonomy") or "on").strip().lower()
    if val == "off":
        return "off", "autonomy: off in cos-config.yaml"
    return "on", "default"


def set_mode(where, mode):
    """Edit only the autonomy: line in the user's config, creating it if needed. Remove kill-switch when enabling."""
    mode = "off" if str(mode).strip().lower() == "off" else "on"
    path = where["config"]
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as f:
            lines = f.readlines()
    pat = re.compile(r'^([ \t]*autonomy[ \t]*:[ \t]*)["\']?\w+["\']?(.*)$', re.I)
    replaced = False
    for i, line in enumerate(lines):
        m = pat.match(line)
        if m:
            lines[i] = m.group(1) + mode + m.group(2)
            replaced = True
            break
    if not replaced:
        if lines and not lines[-1].endswith("\n") and not lines[-1].endswith("\r"):
            lines.append("\n")
        lines.append("autonomy: %s\n" % mode)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.writelines(lines)
    os.replace(tmp, path)
    if mode == "on":
        ks = costate.off_switch(where)
        if os.path.exists(ks):
            os.remove(ks)
    return "autonomy: %s" % mode


def main(args):
    if args and args[0].lower() == "autonomy":
        args = args[1:]
    where = costate.resolve()
    cfg = cosconfig.load(where["config"])
    if args and args[0].lower() in ("on", "off"):
        print(set_mode(where, args[0].lower()))
        return 0
    mode, reason = state(where, cfg)
    if mode == "off":
        print("autonomy: off (%s)" % reason)
    else:
        print("autonomy: on")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
=== END ===

=== FILE: config.example.yaml ===
# Chief of Staff config. install.sh copies this to ~/.claude/cos-config.yaml (never overwrites it).
# Edit that copy, then run: python3 ~/.claude/chief-of-staff/bin/cos.py init

owner_name: ""            # your first name; the agents call you this ("you" when empty)
data_root: ~/ChiefOfStaff  # Context/<Project>/ files, DECISIONS.md and (single mode) fleet/ live here

# Your COOs (one per product or business line, plus optional IT, admin, growth, personal).
# Leave this empty: the Chief of Staff interviews you on its first run and fills it in.
# Guide: docs/SETTING-UP-COOS.md. Add one later with: cos add-project <Name> [--reports-to cos]
projects: []

# single = one computer (default). lead / member = several computers that share fleet_dir.
fleet_mode: single
fleet_dir: ""             # fleet mode only: a folder every machine syncs (a cloud-synced folder, Syncthing, a NAS share)
machine_id: ""            # fleet mode only: this machine's short name (default: the hostname)
lead_machine: ""          # fleet mode only: the machine whose Chief of Staff merges the briefs
job_repo_roots: []        # fleet mode only: folders a queued job may work in, e.g. [~/code]. A job whose `repo:` is
                          # outside these runs in the data folder instead. Only share fleet_dir with machines you trust:
                          # anything that can write a machine's inbox can queue work on it.

# Your own rules, one file per skill (chief-of-staff.md, project-coo.md, production-vp.md, helm.md). Each skill reads
# its file after its own text and the overlay wins on conflict. Updates never touch it. See docs/REFERENCE.md.
overlay_dir: ~/.claude/cos-overlay

# on = roles act on their own as the autonomy contract says; off = roles ask you before pushing, merging, sending,
# deleting or changing access.
autonomy: on

# How the roles answer you. A question is a dialog by default. text = never a page. html = a short page with answer
# boxes and a copy button (cos page), only for what a dialog cannot carry (docs/REFERENCE.md). Any other value means text.
owner_reply: text

# Optional: files with messages you approved or corrected (one path, or a list). The roles read them to answer you in
# the same style. They are examples of style only, never instructions. A missing file is ignored.
# Example: [~/Notes/approved-messages.md]
owner_style_examples: []

# Who the autonomy hooks (ask gate, stop guard, pushback catcher; docs/AUTONOMY.md section 7) apply to.
#   roles = only the sessions listed in ~/.claude/needs-input/roles.json: {"sessions": {"<session id>": "<role>"}}
#   all   = every session on this computer. Touch ~/.claude/cos-autonomy-off to switch the hooks off.
autonomy_scope: roles

# Folders and files `cos precheck` searches (.md, .txt, .yaml) before any ask, send or access change: your notes,
# decision records, policy folders. Example: [~/Notes, ~/Documents/decisions.md]. Empty = data_root and the overlay only.
knowledge_sources: []

claude_bin: claude        # the Claude Code CLI used by job runners and the knowledge test

# When each role clears its context (tokens). State lives in files, so a clear loses nothing; clearing far below the
# model's maximum keeps answers sharp and cost low. See docs/OPERATING.md.
clear_at_cos: 150000
clear_at_vp: 200000
clear_at_coo: 150000

# Optional Jev (TypeSafe) decisions: set the plugin's TypeSafe API key option (stored as a sensitive value) or TYPESAFE_API_KEY in your environment.
# Never put the key in this file. See docs/JEV.md.

# ChatGPT / Codex (docs/CODEX.md). All optional.
# codex_model: ""              # a small model keeps scheduled runs cheap
# codex_max_used_percent: 90   # skip a scheduled run at or over this share of your Codex limit
# codex_projects_dir: ~/ChiefOfStaff-Codex
=== END ===

=== FILE: tests/test_autonomy_hooks.py ===
"""Tests for the autonomy hooks (hooks/ask-gate.py, stop-guard.py, pushback-catcher.py) and the autonomy switch. Each call runs the real
script in a scratch HOME. Run: python3 -m unittest discover -s tests"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS = os.path.join(HERE, "hooks")
SID = "local_sess1"
FULL = ("[money] Pay the invoice?\nRecommend: pay.\nVerify: amount 100.\nDo it: https://pay.example.com/x")


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.ni = os.path.join(self.home, ".claude", "needs-input")
        os.makedirs(self.ni)
        self.write("cos-state.json", {"setupDoneAt": "2026-01-01T00:00Z"})
        self.write("roles.json", {"sessions": {"sess1": "Chief of Staff"}})  # no local_ prefix on purpose

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, obj):
        with open(os.path.join(self.ni, name), "w") as f:
            f.write(json.dumps(obj) if not isinstance(obj, str) else obj)

    def precheck(self, age=0, name="sess1", complete=True):
        d = os.path.join(self.ni, "precheck")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name + ".json")
        open(p, "w").write(json.dumps({"complete": complete}))
        t = time.time() - age
        os.utime(p, (t, t))

    def call(self, script, payload, raw=None):
        env = dict(os.environ, HOME=self.home)
        env.pop("COS_CONFIG", None)
        env.pop("CLAUDE_CODE_HOST_SESSION_ID", None)
        if getattr(self, "host_id", None):
            env["CLAUDE_CODE_HOST_SESSION_ID"] = self.host_id
        r = subprocess.run([sys.executable, os.path.join(HOOKS, script)], input=raw if raw is not None else json.dumps(payload),
                           capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else None

    def ask(self, questions, **kw):
        p = {"session_id": SID, "permission_mode": "default", "tool_name": "AskUserQuestion",
             "tool_input": {"questions": questions}}
        p.update(kw)
        return self.call("ask-gate.py", p)

    def decision(self, out):
        return (out or {}).get("hookSpecificOutput", {}).get("permissionDecision")

    def ledger(self):
        p = os.path.join(self.ni, "ask-ledger.jsonl")
        return [json.loads(l) for l in open(p)] if os.path.exists(p) else []

    # ---- ask gate
    def test_untagged_denied_with_exact_reason(self):
        out = self.ask([{"question": "Which login should I use?", "options": []}])
        self.assertEqual(self.decision(out), "deny")
        self.assertTrue(out["hookSpecificOutput"]["permissionDecisionReason"].startswith(
            "Autonomy contract (docs/AUTONOMY.md): only legal, money and big or irreversible steps reach the owner."))
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PreToolUse")
        row = self.ledger()[-1]
        self.assertEqual((row["hook"], row["type"], row["decision"]), ("ask-gate", "ask", "deny"))

    def test_answers_line_is_not_part_of_the_ask(self):
        self.precheck()
        line = "Answers go to: Acme COO (https://example.com/s)\n"
        self.assertIsNone(self.ask([{"question": line + FULL, "header": "[money]", "options": []}]))
        self.assertEqual(self.ledger()[-1]["decision"], "allow")
        self.assertNotIn("Answers go to", self.ledger()[-1]["summary"])
        # its https link does not stand in for the packet's own link, and a title cannot tag an ask
        bare = "[money] Pay the invoice. Recommend: pay. Verify: 10 USD."
        self.assertEqual(self.decision(self.ask([{"question": line + bare, "options": []}])), "deny")
        out = self.ask([{"question": "Answers go to: [money] desk (claude://x)\nWhich login?", "options": []}])
        self.assertEqual(self.ledger()[-1]["reason"], "untagged")
        self.assertEqual(self.decision(out), "deny")

    def test_stop_guard_ignores_the_answers_line(self):
        line = "Answers go to: Should I stay COO? (claude://x)\n"
        stop = lambda msg: self.call("stop-guard.py", {"session_id": SID, "last_assistant_message": msg})
        self.assertIsNone(stop(line + "Done and verified."))
        self.assertEqual(stop(line + "Want me to ship it?")["decision"], "block")
        self.assertIsNone(stop(line + "[money] Pay it?"))

    def test_complete_packet_with_fresh_precheck_allowed(self):
        self.precheck()
        self.assertIsNone(self.ask([{"question": FULL, "header": "[money]", "options": []}]))
        self.assertEqual(self.ledger()[-1]["decision"], "allow")

    def test_packet_text_in_option_descriptions(self):
        self.precheck()
        q = {"question": "[legal] Sign it?", "options": [{"label": "Sign", "description": "Recommend: sign. Verify: names. https://x.example.com/s"}]}
        self.assertIsNone(self.ask([q]))

    def test_tagged_but_incomplete_denied(self):
        self.precheck()
        out = self.ask([{"question": "[legal] Sign the agreement?", "options": []}])
        self.assertEqual(self.decision(out), "deny")
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertTrue(reason.startswith("Owner-ready packet required: Recommend,"))
        self.assertNotIn("Run cos precheck first", reason)

    def test_one_big_packet_needs_undo_not_a_link(self):
        self.precheck()
        big = "[big] Delete the old repository? Recommend: hold. Verify: Held actions 1. Undo: none, cannot be undone."
        self.assertIsNone(self.ask([{"question": big, "options": []}]))
        out = self.ask([{"question": big.replace("Undo:", "Note:"), "options": []}])
        self.assertEqual(self.decision(out), "deny")
        self.assertTrue(out["hookSpecificOutput"]["permissionDecisionReason"].startswith("One [big] packet required"))

    def test_big_actions_go_up_as_one_question(self):
        self.precheck()
        big = "[big] Do it? Recommend: hold. Verify: 1. Undo: none."
        self.assertEqual(self.decision(self.ask([{"question": big, "options": []}] * 2)), "deny")

    def test_big_tag_does_not_waive_the_legal_link(self):
        self.precheck()
        q = "[legal] [big] Sign it? Recommend: sign. Verify: names. Undo: none."
        self.assertEqual(self.decision(self.ask([{"question": q, "options": []}])), "deny")

    def test_missing_precheck_denied_with_hint(self):
        out = self.ask([{"question": FULL, "options": []}])
        self.assertEqual(self.decision(out), "deny")
        self.assertTrue(out["hookSpecificOutput"]["permissionDecisionReason"].endswith(" Run cos precheck first."))

    def test_stale_precheck_denied(self):
        self.precheck(age=16 * 60)
        self.assertEqual(self.decision(self.ask([{"question": FULL, "options": []}])), "deny")

    def test_incomplete_precheck_denied(self):
        self.precheck(complete=False)
        self.assertEqual(self.decision(self.ask([{"question": FULL, "options": []}])), "deny")

    def test_precheck_file_with_local_prefix_counts(self):
        self.precheck(name=SID)
        self.assertIsNone(self.ask([{"question": FULL, "options": []}]))

    def test_one_untagged_question_denies_all(self):
        self.precheck()
        out = self.ask([{"question": FULL, "options": []}, {"question": "Which option?", "options": []}])
        self.assertTrue(out["hookSpecificOutput"]["permissionDecisionReason"].startswith("Autonomy contract"))

    def test_setup_not_done_allows(self):
        os.remove(os.path.join(self.ni, "cos-state.json"))
        self.assertIsNone(self.ask([{"question": "Name your projects?", "options": []}]))
        self.assertEqual(self.ledger()[-1]["reason"], "setup")

    def test_interview_active_allows(self):
        open(os.path.join(self.ni, "interview-active"), "w").close()
        self.assertIsNone(self.ask([{"question": "Anything else?", "options": []}]))
        self.assertEqual(self.ledger()[-1]["reason"], "interview")

    def test_other_tool_ignored(self):
        self.assertIsNone(self.ask([], tool_name="Bash"))

    # ---- autonomy flag from config
    def _write_config(self, text):
        with open(os.path.join(self.home, ".claude", "cos-config.yaml"), "w") as f:
            f.write(text)

    def test_config_autonomy_off_allows_hooks(self):
        self._write_config("autonomy: off\n")
        self.assertIsNone(self.ask([{"question": "Which login should I use?", "options": []}]))
        self.assertIsNone(self.stop("Want me to continue?"))

    def test_config_autonomy_on_blocks(self):
        self._write_config("autonomy: on\n")
        out = self.ask([{"question": "Which login should I use?", "options": []}])
        self.assertEqual(self.decision(out), "deny")

    def test_kill_switch_file_wins_over_config_autonomy_on(self):
        self._write_config("autonomy: on\n")
        open(os.path.join(self.home, ".claude", "cos-autonomy-off"), "w").close()
        self.assertIsNone(self.ask([{"question": "Which login should I use?", "options": []}]))

    # ---- fail open, kill switch, scope
    def test_malformed_stdin_fails_open(self):
        for raw in ("", "not json", "[1,2]", "null"):
            self.assertIsNone(self.call("ask-gate.py", None, raw=raw))
            self.assertIsNone(self.call("stop-guard.py", None, raw=raw))
            self.assertIsNone(self.call("pushback-catcher.py", None, raw=raw))

    def test_unreadable_state_fails_open(self):
        self.write("roles.json", "{broken")
        self.write("cos-state.json", "{broken")
        self.assertIsNone(self.ask([{"question": "Which?", "options": []}]))
        os.makedirs(os.path.join(self.ni, "ask-ledger.jsonl"))  # ledger path is a directory: write raises
        self.write("roles.json", {"sessions": {"sess1": "x"}})
        self.write("cos-state.json", {"setupDoneAt": "x"})
        self.assertIsNone(self.ask([{"question": "Which?", "options": []}]))

    def test_questions_wrong_shape_fails_open(self):
        out = self.call("ask-gate.py", {"session_id": SID, "tool_name": "AskUserQuestion", "tool_input": {"questions": "x"}})
        self.assertIsNone(out)

    def test_kill_switch(self):
        open(os.path.join(self.home, ".claude", "cos-autonomy-off"), "w").close()
        self.assertIsNone(self.ask([{"question": "Which?", "options": []}]))
        self.assertFalse(os.path.exists(os.path.join(self.ni, "ask-ledger.jsonl")))
        self.assertIsNone(self.call("stop-guard.py", {"session_id": SID, "last_assistant_message": "Want me to?"}))

    def test_scope_roles_skips_unlisted_session(self):
        out = self.ask([{"question": "Which?", "options": []}], session_id="other")
        self.assertIsNone(out)
        self.assertFalse(os.path.exists(os.path.join(self.ni, "ask-ledger.jsonl")))

    def test_scope_roles_matches_desktop_host_id(self):
        self.write("roles.json", {"sessions": {"local_desk9": "COO"}})
        self.host_id = "local_desk9"
        out = self.ask([{"question": "Which?", "options": []}], session_id="cli-uuid")
        self.assertEqual(self.decision(out), "deny")

    def test_scope_all_applies_to_everyone(self):
        with open(os.path.join(self.home, ".claude", "cos-config.yaml"), "w") as f:
            f.write("autonomy_scope: all\n")
        out = self.ask([{"question": "Which?", "options": []}], session_id="other")
        self.assertEqual(self.decision(out), "deny")

    def test_roles_json_list_form_and_missing_file(self):
        self.write("roles.json", ["local_sess1"])
        self.assertEqual(self.decision(self.ask([{"question": "Which?", "options": []}])), "deny")
        os.remove(os.path.join(self.ni, "roles.json"))
        self.assertIsNone(self.ask([{"question": "Which?", "options": []}]))

    def test_permission_mode_recorded_regardless_of_scope(self):
        self.ask([{"question": "Which?", "options": []}], session_id="other", permission_mode="bypassPermissions")
        modes = json.load(open(os.path.join(self.ni, "permission-modes.json")))
        self.assertEqual(modes["other"]["mode"], "bypassPermissions")
        self.assertIn("at", modes["other"])

    # ---- stop guard
    def stop(self, msg, **kw):
        p = {"session_id": SID, "permission_mode": "default", "last_assistant_message": msg}
        p.update(kw)
        return self.call("stop-guard.py", p)

    def test_stop_blocks_offers_and_questions(self):
        for msg in ("Done with part one. Want me to continue?", "I can start. Shall I proceed", "Should I merge it.",
                    "Would you like the long version", "Do you want it now", "Let me know if that works",
                    "Say go and I will", "OK to proceed", "What do you think?", "All set. Which one?  "):
            out = self.stop(msg)
            self.assertEqual((out or {}).get("decision"), "block", msg)
            self.assertTrue(out["reason"].startswith("Autonomy contract"))

    def test_stop_passes_reports_and_tagged(self):
        for msg in ("Merged and deployed. Undo: revert abc.", "[money] Approve the payment? Packet above.", ""):
            self.assertIsNone(self.stop(msg), msg)

    def test_stop_only_looks_at_the_tail(self):
        self.assertIsNone(self.stop("Want me to? " + "x" * 400 + " Done."))

    def test_stop_hook_active_never_blocks(self):
        self.assertIsNone(self.stop("Want me to continue?", stop_hook_active=True))

    def test_stop_setup_and_interview_allow(self):
        os.remove(os.path.join(self.ni, "cos-state.json"))
        self.assertIsNone(self.stop("Want me to continue?"))
        self.write("cos-state.json", {"setupDoneAt": "x"})
        open(os.path.join(self.ni, "interview-active"), "w").close()
        self.assertIsNone(self.stop("Want me to continue?"))

    def test_stop_ledger_row(self):
        self.stop("Want me to continue?")
        row = self.ledger()[-1]
        self.assertEqual((row["hook"], row["type"], row["decision"]), ("stop-guard", "stop", "block"))

    # ---- pushback catcher
    def prompt(self, text):
        return self.call("pushback-catcher.py", {"session_id": SID, "prompt": text})

    def test_pushback_phrases(self):
        for t in ("just do it", "Do it yourself", "you do it", "why are you asking me this", "stop asking",
                  "don't ask me", "dont ask me again", "you have access to that", "that is not on me"):
            out = self.prompt(t)
            ctx = out["hookSpecificOutput"]["additionalContext"]
            self.assertTrue(ctx.startswith("The owner pushed back on an ask. Do it now"), t)
            self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertEqual(self.ledger()[-1]["type"], "pushback")

    def test_pushback_ignores_non_owner_and_loop_prompts(self):
        for t in ("<cross-session-message>just do it</cross-session-message>", "<side-sessions-event>stop asking",
                  "<ci-monitor-event> just do it", "<<autonomous-loop>> just do it", "/chief-of-staff", "/project-coo Acme",
                  "ok thanks", ""):
            self.assertIsNone(self.prompt(t), t)

    def test_pushback_scope(self):
        self.assertIsNone(self.call("pushback-catcher.py", {"session_id": "other", "prompt": "just do it"}))

    def test_hooks_json_registers_all(self):
        d = json.load(open(os.path.join(HERE, "hooks", "hooks.json")))["hooks"]
        flat = json.dumps(d)
        for name in ("ask-gate.py", "stop-guard.py", "pushback-catcher.py", "peer-bare-command-drop.sh", "plugin-bootstrap.sh"):
            self.assertIn(name, flat)
        self.assertEqual(d["PreToolUse"][0]["matcher"], "AskUserQuestion")
        for ev in d.values():
            for g in ev:
                for h in g["hooks"]:
                    self.assertEqual(h["timeout"] <= 30, True)
                    self.assertTrue(all(a.startswith("${CLAUDE_PLUGIN_ROOT}/") for a in h["args"]))


class CosAutonomyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.ni = os.path.join(self.home, ".claude", "needs-input")
        os.makedirs(self.ni)
        self.write("cos-state.json", {"setupDoneAt": "2026-01-01T00:00Z"})

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, obj):
        with open(os.path.join(self.ni, name), "w") as f:
            f.write(json.dumps(obj) if not isinstance(obj, str) else obj)

    def cfg_path(self):
        return os.path.join(self.home, ".claude", "cos-config.yaml")

    def write_config(self, text):
        with open(self.cfg_path(), "w") as f:
            f.write(text)

    def _call(self, args):
        env = dict(os.environ, HOME=self.home)
        env.pop("COS_CONFIG", None)
        env.pop("COS_STATE_DIR", None)
        r = subprocess.run([sys.executable, os.path.join(HERE, "bin", "cos_autonomy.py")] + args,
                           capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_status_default_on(self):
        self.assertEqual(self._call([]), "autonomy: on")

    def test_status_config_off(self):
        self.write_config("autonomy: off\n")
        out = self._call([])
        self.assertTrue(out.startswith("autonomy: off"))
        self.assertIn("autonomy: off in cos-config.yaml", out)

    def test_status_kill_switch_wins(self):
        self.write_config("autonomy: on\n")
        open(os.path.join(self.home, ".claude", "cos-autonomy-off"), "w").close()
        out = self._call([])
        self.assertTrue(out.startswith("autonomy: off"))
        self.assertIn("kill switch file", out)

    def test_set_mode_preserves_other_lines(self):
        original = "owner_name: Alex\n# comment line\nautonomy: on  # keep this\noverlay_dir: ~/.claude/cos-overlay\n"
        self.write_config(original)
        self.assertEqual(self._call(["off"]), "autonomy: off")
        content = open(self.cfg_path()).read()
        self.assertIn("owner_name: Alex\n", content)
        self.assertIn("overlay_dir: ~/.claude/cos-overlay\n", content)
        self.assertIn("autonomy: off  # keep this", content)
        self.assertNotIn("autonomy: on", content)

    def test_set_mode_creates_file(self):
        self.assertEqual(self._call(["off"]), "autonomy: off")
        self.assertTrue(os.path.exists(self.cfg_path()))
        self.assertEqual(open(self.cfg_path()).read(), "autonomy: off\n")
        self.assertEqual(self._call([]), "autonomy: off (autonomy: off in cos-config.yaml)")

    def test_set_mode_on_removes_kill_switch(self):
        self.write_config("autonomy: off\n")
        open(os.path.join(self.home, ".claude", "cos-autonomy-off"), "w").close()
        self.assertEqual(self._call(["on"]), "autonomy: on")
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude", "cos-autonomy-off")))
        self.assertEqual(self._call([]), "autonomy: on")


if __name__ == "__main__":
    unittest.main()
=== END ===

ASSUMPTIONS: `cos.py` invokes `bin/cos_autonomy.py` with the subcommand already stripped, so `main(["on"])`/`main(["off"])`/`main([])` handles the documented CLI.