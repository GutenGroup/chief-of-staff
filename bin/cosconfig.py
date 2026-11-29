"""cosconfig.py - one place that reads the Chief of Staff config.

Config file: $COS_CONFIG, then ~/.config/chief-of-staff/config.yaml, then the
legacy ~/.claude/cos-config.yaml. Existing legacy installs keep their state paths.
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
import json
import re
import socket
import subprocess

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
    "owner_reply": "text",       # text | html: html = `cos.py page` when a dialog cannot carry the answer
    "owner_style_examples": [],  # files of messages the owner approved: house style for answers to the owner
    "autonomy_scope": "roles",   # roles | all: who the autonomy hooks apply to (docs/AUTONOMY.md section 7)
    "knowledge_sources": [],     # folders and files `cos precheck` searches besides the data root
    "primary_surface": "claude",
    "enabled_surfaces": ["claude"],
    "state_dir": "",
    "claude_state_dir": "",
    "codex_state_dir": "",
    "runtime_dir": "",
    "coordination_dir": "",
    "task_policy_file": "",
    "catalog_dir": "",
}


def neutral_dir():
    return os.path.join(os.path.expanduser(os.environ.get("XDG_CONFIG_HOME") or "~/.config"), "chief-of-staff")


def config_path():
    explicit = os.environ.get("COS_CONFIG")
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    neutral = os.path.join(neutral_dir(), "config.yaml")
    legacy = os.path.expanduser("~/.claude/cos-config.yaml")
    return neutral if os.path.isfile(neutral) or not os.path.isfile(legacy) else legacy


def _scalar(v):
    v = v.strip()
    if v.startswith("[") and v.endswith("]"):
        return [_scalar(x) for x in v[1:-1].split(",") if x.strip()]
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return json.loads(v) if v[0] == '"' else v[1:-1]
    if v.lower() in ("true", "yes"):
        return True
    if v.lower() in ("false", "no"):
        return False
    return v


def parse_yaml_subset(text):
    out, key = {}, None
    for raw in text.splitlines():
        quote, escaped, end = None, False, len(raw)
        for index, char in enumerate(raw):
            if escaped:
                escaped = False
            elif quote == '"' and char == "\\":
                escaped = True
            elif quote:
                if char == quote:
                    quote = None
            elif char in ("'", '"'):
                quote = char
            elif char == "#" and (index == 0 or raw[index - 1].isspace()):
                end = index
                break
        line = raw[:end].rstrip()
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
    if not isinstance(cfg.get("projects"), list):
        cfg["projects"] = [cfg["projects"]] if cfg.get("projects") else []
    primary = str(cfg.get("primary_surface") or "claude").strip().lower()
    if primary not in ("claude", "codex"):
        raise ValueError("primary_surface must be claude or codex")
    surfaces = cfg.get("enabled_surfaces")
    # Old configs did not declare providers. Keep their historical Claude ownership.
    if "enabled_surfaces" not in data:
        surfaces = [primary]
    if not isinstance(surfaces, list) or not surfaces or any(s not in ("claude", "codex") for s in surfaces):
        raise ValueError("enabled_surfaces must list claude and/or codex")
    if primary not in surfaces:
        raise ValueError("primary_surface must be enabled")
    cfg["primary_surface"], cfg["enabled_surfaces"] = primary, list(dict.fromkeys(surfaces))
    if "overlay_dir" not in data and os.path.abspath(path) != os.path.abspath(os.path.expanduser("~/.claude/cos-config.yaml")):
        cfg["overlay_dir"] = os.path.join(neutral_dir(), "overlay")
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


CONFIG = load()
PRIMARY_SURFACE = CONFIG["primary_surface"]
ENABLED_SURFACES = CONFIG["enabled_surfaces"]
SURFACE = os.environ.get("COS_SURFACE") or PRIMARY_SURFACE
if SURFACE not in ("claude", "codex"):
    raise ValueError("COS_SURFACE must be claude or codex")
_legacy_config = os.path.abspath(config_path()) == os.path.abspath(os.path.expanduser("~/.claude/cos-config.yaml"))
def surface_state_dir(surface):
    if surface not in ("claude", "codex"):
        raise ValueError("unknown execution surface")
    return os.path.abspath(os.path.expanduser(CONFIG.get(surface + "_state_dir") or CONFIG.get("state_dir") or
            ("~/.claude/needs-input" if _legacy_config and surface == "claude" else os.path.join(neutral_dir(), "state", surface))))

STATE = surface_state_dir(SURFACE)
RUNTIME = os.path.abspath(os.path.expanduser(CONFIG.get("runtime_dir") or os.path.join(neutral_dir(), "runtime")))
COORDINATION = os.path.abspath(os.path.expanduser(CONFIG.get("coordination_dir") or os.path.join(neutral_dir(), "coordination")))
TASK_POLICY_FILE = os.path.abspath(os.path.expanduser(CONFIG.get("task_policy_file") or os.path.join(neutral_dir(), "task-policy.json")))
CATALOG_DIR = os.path.abspath(os.path.expanduser(CONFIG.get("catalog_dir") or os.path.join(neutral_dir(), "catalogs")))
ROOT, FLEET, MACHINE = resolve(CONFIG)
MACHINE = re.sub(r"[^\w-]+", "", str(MACHINE))[:64] or "this-machine"  # one safe path component
OWNER = CONFIG.get("owner_name") or "you"
PROJECTS = [str(p) for p in CONFIG.get("projects") or []]
if CONFIG.get("plugin_maintenance_role") == "Chief_of_Staff_Plugin" and not any(
        re.sub(r"[\s_]+", "_", p).casefold() == "chief_of_staff_plugin" for p in PROJECTS):
    PROJECTS.append("Chief of Staff Plugin")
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
