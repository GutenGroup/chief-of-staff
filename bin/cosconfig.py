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
    "clear_at_cos": 100000,
    "clear_at_vp": 125000,
    "clear_at_coo": 100000,
    "clear_at_worker": 100000,
    "owner_active_window": 60,   # minutes: the owner typed in a COO session this recently -> the Chief of Staff skips it
    "owner_ask_timeout": 4,      # hours: a COO's open ask to the owner unanswered this long -> the Chief of Staff steps in
    "overlay_dir": "~/.claude/cos-overlay",
    "autonomy": "on",
    "owner_reply": "text",       # text | html: html = `cos.py page` when a dialog cannot carry the answer
    "owner_style_examples": [],  # files of messages the owner approved: house style for answers to the owner
    "autonomy_scope": "roles",   # roles | all: who the autonomy hooks apply to (docs/AUTONOMY.md section 7)
    "browser": "",               # the browser every role uses for browser work (free text); empty = not set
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


# Through 1.18.x the example config hard-set these three and install.sh / the bootstrap copied it, so an install that
# still carries exactly this set never chose them: it gets the current defaults. Any other value is the owner's own.
OLD_CLEAR_DEFAULTS = {"clear_at_cos": 150000, "clear_at_vp": 200000, "clear_at_coo": 150000}


def _old_default_set():
    try:
        return all(int(CONFIG.get(k)) == v for k, v in OLD_CLEAR_DEFAULTS.items())
    except (TypeError, ValueError):
        return False


def _int(name):
    try:
        if name in OLD_CLEAR_DEFAULTS and _old_default_set():
            return DEFAULTS[name]
        return max(50000, int(CONFIG.get(name) or DEFAULTS[name]))
    except (TypeError, ValueError):
        return DEFAULTS[name]


CLEAR_AT = {"cos": _int("clear_at_cos"), "vp": _int("clear_at_vp"), "coo": _int("clear_at_coo"),
            "worker": _int("clear_at_worker")}
