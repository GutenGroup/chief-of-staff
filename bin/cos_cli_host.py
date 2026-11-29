#!/usr/bin/env python3
"""macOS CLI-host fallback for a fresh Claude-only or Codex-only install.

Coverage is CLI sessions plus filesystem workspaces. It is never native desktop project/sidebar coverage and
never writes nativeVerification. An existing native role registry always wins: this module returns
`use_native_host` instead of cloning it.

  install --surface claude|codex --output PATH   write + bootstrap one per-user LaunchAgent (no provider call)
  tick    --surface auto|claude|codex --output PATH   what the LaunchAgent runs
  status  --output PATH                          installed vs actually-run, requested/accepted/observed

A tick, in order: refresh/probe the catalog, validate each leadership class with one candidate attempt, provision
CLI role sessions once (bootstrap claim), then under the global fixed-slot `chief-of-staff:maintenance` claim run
the Chief session and wake roles whose canonical sources changed. Anything unsupported is a structured pending
action, never a green.

Production state lives in cosconfig.surface_state_dir(surface)/cli-host/<surface>/ (never a synced folder).
Canonical goals/decisions are only read from ROOT/FLEET. Standard library plus the sibling cos_* modules.
"""
import argparse
import hashlib
import json
import math
import os
import plistlib
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cos_adapters  # noqa: E402
import cos_activation  # noqa: E402
import cos_task_policy as policy_core  # noqa: E402
import cos_runtime as runtime_core  # noqa: E402
from cos_coordination import Coordinator  # noqa: E402

LABEL = "com.chiefofstaff.controller"
MAINTENANCE_TASK = "chief-of-staff:maintenance"
MIN_SECONDS, DEFAULT_SECONDS = 60, 1800
CLASSES = ("chief", "judgment", "verification", "coo_routine")
CLAUDE_CATALOG_PARSER = 2
SYNCED = ("dropbox", "cloudstorage", "google drive", "onedrive", "icloud")
SKILLS = {"Chief_of_Staff": "chief-of-staff", "Production_VP": "production-vp", "Communication_VP": "communication-vp"}
COVERAGE = {"kind": "cli_session_filesystem_workspace", "native_desktop_project_sidebar": False,
            "native_verification": None}
LEASE, RUN_TIMEOUT = 900, 840


def stamp(clock=None):
    return datetime.fromtimestamp(clock(), timezone.utc).isoformat() if clock else datetime.now(timezone.utc).isoformat()


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def write_json(path, value):
    runtime_core.write(str(path), value)


def is_synced(path):
    return any(marker in os.path.realpath(str(path)).lower() for marker in SYNCED)


def gap(reason, **extra):
    return dict({"reason": reason}, **extra)


# --------------------------------------------------------------------------------------------- context

class Ctx:
    """Everything the host touches, injectable: config, paths, subprocess runner, provider adapters, clock."""

    def __init__(self, cfg, root, fleet, machine, runtime, catalog_dir, policy_file, state_base, role_rows,
                 projects=(), project_folder=None, config_path="", coordination_dir=None, runner=subprocess.run,
                 adapters=cos_adapters, clock=time.time, getppid=os.getppid, environ=None, uid=None,
                 agents_dir=None, python=sys.executable, which=None, platform=sys.platform):
        self.cfg, self.root, self.fleet, self.machine = dict(cfg), Path(root), Path(fleet), machine
        self.runtime, self.catalog_dir, self.policy_file = Path(runtime), Path(catalog_dir), Path(policy_file)
        self.state_base, self.role_rows, self.projects = state_base, list(role_rows), list(projects)
        self.project_folder = project_folder or (lambda name: re.sub(r"[^\w.-]+", "_", name.strip()).strip("_"))
        self.config_path, self.runner, self.adapters, self.clock = config_path, runner, adapters, clock
        self.getppid, self.environ = getppid, os.environ if environ is None else environ
        self.uid = os.getuid() if uid is None else uid
        self.agents_dir = Path(agents_dir or "~/Library/LaunchAgents").expanduser()
        self.python = python
        self.platform = platform
        self.which = which or (lambda exe: _which(exe, self.environ))
        self.module = self.runtime / "bin" / "cos_cli_host.py"
        coordination = dict(self.cfg, **({"coordination_dir": str(coordination_dir)} if coordination_dir else {}))
        self.coordinator = Coordinator(coordination, clock=clock)

    @classmethod
    def from_cosconfig(cls, **overrides):
        import cosconfig as C
        import cos
        rows = cos.role_rows()
        kw = dict(cfg=C.CONFIG, root=C.ROOT, fleet=C.FLEET, machine=C.MACHINE, runtime=C.RUNTIME,
                  catalog_dir=C.CATALOG_DIR, policy_file=C.TASK_POLICY_FILE, state_base=C.surface_state_dir,
                  role_rows=rows, projects=C.PROJECTS, project_folder=cos.project_folder,
                  config_path=C.config_path(), coordination_dir=C.COORDINATION)
        kw.update(overrides)
        return cls(**kw)

    @property
    def surfaces(self):
        enabled = list(self.cfg.get("enabled_surfaces") or [])
        primary = self.cfg.get("primary_surface")
        return sorted(enabled, key=lambda s: s != primary)  # only the primary is preferred front desk, never rank

    def state(self, surface):
        return Path(self.state_base(surface)) / "cli-host" / surface

    def policy(self):
        policy=policy_core.load_policy(str(self.policy_file) if self.policy_file.exists() else None)
        for surface in self.surfaces:
            extra=read_json(self.state(surface)/'validated-policy-fallbacks.json',{})
            for task_class,record in extra.items():
                if task_class not in policy['classes'] or not isinstance(record,dict):continue
                if not record.get('validation_id') or not record.get('source'):continue
                pair={'model':record.get('model'),'effort':record.get('effort')}
                prefs=policy['classes'][task_class]['preferences'].setdefault(surface,[])
                if pair not in prefs:prefs.append(pair)
        return policy

    def owner(self, surface):
        return "%s:%s:cli-host" % (self.machine, surface)

    def now(self):
        return datetime.fromtimestamp(self.clock(), timezone.utc)

    def run(self, argv, **kw):
        if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
            raise ValueError("argv list required; shell text is never run")
        return self.runner(argv, capture_output=True, text=True, timeout=kw.pop("timeout", 30), **kw)


def _which(exe, environ):
    import shutil
    if os.sep in exe:
        return exe if os.access(exe, os.X_OK) else None
    extra = [str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]
    return shutil.which(exe, path=os.pathsep.join([environ.get("PATH", "")] + extra))


def owner_pauses(ctx,surface):
    return cos_activation.load_role_pauses(ctx.state_base(surface),ctx.role_rows,surface)


def owner_pause_gap(ctx,surface,role):
    record=owner_pauses(ctx,surface).get(role)
    if record is None:return None
    return gap('pause_state_unreadable' if record.get('state_unreadable') else 'owner_paused',
               role=role,surface=surface,pause=record)


def provider_exe(ctx, surface):
    if surface == "codex":
        configured = ctx.cfg.get("codex_binary")
        if not configured:
            try:
                from cos_codex import codex_bin
                configured = codex_bin()
            except Exception:
                configured = "codex"
        return ctx.which(configured)
    return ctx.which(ctx.cfg.get("claude_binary") or ctx.cfg.get("claude_bin") or "claude")


# --------------------------------------------------------------------------------------------- schedule

def interval(cfg):
    value = cfg.get("cli_controller_seconds", DEFAULT_SECONDS)
    try:
        number = float(value)
    except (ValueError, TypeError):
        number = float("nan")
    if isinstance(value, bool) or not math.isfinite(number) or number < MIN_SECONDS or not number.is_integer():
        raise ValueError("cli_controller_seconds must be a finite number >= %d" % MIN_SECONDS)
    return int(number)


def fixed_slot(now, period, anchor=0):
    """Use the shared job anchor, independently of a particular host's wake phase."""
    anchor = float(anchor)
    if not math.isfinite(anchor) or not math.isfinite(now) or anchor < 0 or anchor > now:
        raise ValueError("maintenance_schedule_anchor must be a finite due epoch")
    return float(anchor + math.floor((now-anchor) / period) * period)


def poll_interval(cfg):
    value=interval({'cli_controller_seconds':cfg.get('cli_controller_poll_seconds',60)})
    if value>interval(cfg):raise ValueError('CLI polling must not exceed the shared maintenance period')
    return value


def plist_for(ctx, label, seconds, surface):
    env = {"COS_CONFIG": ctx.config_path}
    if list(ctx.cfg.get("enabled_surfaces") or []) == [surface]:
        env["COS_SURFACE"] = surface
    state = ctx.state(surface)
    return {"Label": label, "ProgramArguments": [ctx.python, str(ctx.module), "tick", "--surface", "auto",
                                                "--output", str(state / "last-tick.json")],
            "EnvironmentVariables": env, "RunAtLoad": False, "StartInterval": seconds,
            "StandardOutPath": str(state / "launchd.out.log"), "StandardErrorPath": str(state / "launchd.err.log")}


def owned_plist(path, ctx, label):
    try:
        with open(path, "rb") as handle:
            data = plistlib.load(handle)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    args = data.get("ProgramArguments") or []
    return data if (data.get("Label") == label and args[:3]==[ctx.python,str(ctx.module),'tick']
                    and data.get('EnvironmentVariables',{}).get('COS_CONFIG')==ctx.config_path) else None


def parse_print(text):
    def grab(pattern, cast=str):
        found = re.search(pattern, text or "")
        return cast(found.group(1)) if found else None
    return {"state": grab(r"\bstate = (\S+)"), "run_interval_seconds": grab(r"run interval = (\d+) seconds", int),
            "runs": grab(r"\bruns = (\d+)", int), "last_exit_code": grab(r"last exit code = (\S+)")}


def launchd_state(ctx, label):
    domain = "gui/%d" % ctx.uid
    printed = ctx.run(["launchctl", "print", "%s/%s" % (domain, label)])
    return {"loaded": printed.returncode == 0, "domain": domain,
            "observed": parse_print(printed.stdout) if printed.returncode == 0 else None}


def native_registry(ctx, surface):
    """A registry some native host owns (any non-CLI identity, or unreadable). We never clone it."""
    own = ctx.state(surface) / "role-registry.json"
    try:
        ref=runtime_core.registry_reference(ctx.state_base(surface),surface)
    except (ValueError,OSError):
        return str(Path(ctx.state_base(surface))/('role-registry-reference.'+surface+'.json'))
    if ref and not isinstance(ref.get('registryPath'),str):
        return str(Path(ctx.state_base(surface)))
    for candidate in (ctx.cfg.get(surface + "_role_registry"), ctx.cfg.get("role_registry"), ref.get("registryPath"),
                      str(Path(ctx.state_base(surface)) / "role-registry.json"),
                      str(ctx.fleet / "state" / (surface + "-role-threads.json"))):
        if not candidate or not Path(candidate).expanduser().exists():
            continue
        path = Path(candidate).expanduser()
        if path.resolve() == own.resolve():
            continue
        data = read_json(path)
        if not isinstance(data, dict):
            return str(path)
        if not isinstance(data.get("roles", []), list) or any(not isinstance(e, dict) for e in data.get("roles", [])):
            return str(path)
        if data.get("chief") and not isinstance(data["chief"], dict):
            return str(path)
        entries = list(data.get("roles", [])) + ([data["chief"]] if data.get("chief") else [])
        if any(e.get("threadId") and e.get("kind") != "cli" for e in entries if isinstance(e, dict)):
            return str(path)
    return None


def install(ctx, surface):
    result = {"action": "install", "surface": surface, "label": ctx.cfg.get("cli_controller_label") or LABEL,
              "executed_provider": False, "operational": False, "coverage": COVERAGE, "pending": [],
              "timer_proof": "pending_first_launchd_tick_receipt"}
    label = result["label"]
    if not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", label):
        return dict(result, status="gap", gaps=[gap("invalid_controller_label")])
    if ctx.platform!='darwin' or not ctx.which('launchctl'):
        return dict(result,status='gap',gaps=[gap('macos_launchd_required')])
    if surface not in (ctx.cfg.get("enabled_surfaces") or []):
        return dict(result, status="gap", gaps=[gap("surface_not_enabled")])
    native = native_registry(ctx, surface)
    if native:
        return dict(result, status="use_native_host", registry=native, gaps=[])
    try:
        period = interval(ctx.cfg)
        seconds = poll_interval(ctx.cfg)
    except ValueError as error:
        return dict(result, status="gap", gaps=[gap("invalid_cli_controller_seconds", detail=str(error))])
    if not ctx.module.is_file() or (ctx.runtime / ".git").exists():
        return dict(result, status="gap", gaps=[gap("neutral_runtime_install_required", module=str(ctx.module))])
    if is_synced(ctx.state(surface)):
        return dict(result, status="gap", gaps=[gap("state_dir_is_synced_folder")])
    ctx.state(surface).mkdir(parents=True,exist_ok=True)
    wanted = plist_for(ctx, label, seconds, surface)
    path = ctx.agents_dir / (label + ".plist")
    live = launchd_state(ctx, label)
    current = owned_plist(path, ctx, label) if path.exists() else None
    if (live["loaded"] or path.exists()) and current is None:
        # Another job (or a foreign plist) holds the label: preserve it untouched.
        return dict(result, status="conflict", plist=str(path), gaps=[gap("label_owned_by_another_job", label=label)])
    same = current == wanted
    if not same:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name("." + path.name + ".tmp")
        with open(temporary, "wb") as handle:
            plistlib.dump(wanted, handle)
        os.replace(temporary, path)
        if live["loaded"]:
            ctx.run(["launchctl", "bootout", "%s/%s" % (live["domain"], label)])
            live["loaded"] = False
    if not live["loaded"]:
        booted = ctx.run(["launchctl", "bootstrap", live["domain"], str(path)])
        if booted.returncode != 0:
            return dict(result, status="gap", plist=str(path),
                        gaps=[gap("bootstrap_failed", returncode=booted.returncode, stderr=(booted.stderr or "")[-500:])])
    result.update(status="already_installed" if same and live["loaded"] else "installed", plist=str(path),
                  requested_seconds=seconds,maintenance_seconds=period,pending=[gap("first_launchd_tick_receipt_required")])
    return result


# --------------------------------------------------------------------------------------------- catalog

def catalog_paths(ctx, surface):
    return (ctx.catalog_dir / (surface + ".json"), ctx.catalog_dir / (surface + ".active.json"),
            ctx.catalog_dir / (surface + ".validations.json"))


STARTUP_CONTRACT = 'startup-closed-json-v2'


def obsolete_startup_receipt(receipt):
    task_class=receipt.get('task_class')
    prefix='chief-of-staff:initial-validation:%s:' % task_class
    return (task_class in CLASSES and isinstance(receipt.get('task_id'),str)
            and receipt['task_id'].startswith(prefix) and isinstance(receipt.get('verifier'),dict)
            and bool(receipt.get('goals_source')) and receipt.get('startup_contract')!=STARTUP_CONTRACT)


def validation_receipts(ctx, surface, include_obsolete=False):
    """Shared immutable facts, configured earlier evidence, and a local derived cache."""
    paths=[catalog_paths(ctx,surface)[2]]
    if ctx.cfg.get(surface+'_validation_receipts'):
        paths.append(Path(ctx.cfg[surface+'_validation_receipts']).expanduser())
    paths.extend(sorted((ctx.fleet/'model-validations'/surface).glob('*.json')))
    receipts={}
    for path in paths:
        value=read_json(path,[])
        for receipt in value if isinstance(value,list) else [value]:
            if isinstance(receipt,dict) and receipt.get('validation_id'):
                receipts[receipt['validation_id']]=receipt
    return [r for r in receipts.values() if include_obsolete or not obsolete_startup_receipt(r)]


def catalog_fresh(ctx, surface, policy):
    catalog_path, active_path, _ = catalog_paths(ctx, surface)
    catalog, active = read_json(catalog_path), read_json(active_path)
    if (surface=='claude' and catalog and str(catalog.get('source','')).startswith('claude-cli:alias-probe')
            and catalog.get('capability_parser')!=CLAUDE_CATALOG_PARSER):
        return None,None
    ok = bool(catalog and active and catalog.get("surface") == surface and policy_core._fresh(
        catalog.get("observed_at"), ctx.now(), policy["max_catalog_age_hours"] * 3600))
    return catalog if ok else None, active if ok else None


def claude_help_efforts(ctx, exe):
    """Capability only: the CLI help names the accepted --effort controls. A successful call is still required."""
    out = ctx.run([exe, "--help"]).stdout or ""
    lines=out.splitlines()
    block=[]
    for index,line in enumerate(lines):
        if not re.match(r'^\s*(?:-\w,\s*)?--effort\b',line):continue
        block=[line]
        for continuation in lines[index+1:index+7]:
            if re.match(r'^\s*(?:-\w,\s*)?--[\w-]+\b',continuation):break
            block.append(continuation)
        break
    found = re.search(r"\(([^)]*)\)", ' '.join(block))
    return [e.strip() for e in found.group(1).split(",") if re.fullmatch(r"[a-z]+", e.strip())
            and e.strip()!='ultracode'] if found else []


def probe_aliases(ctx, surface, policy):
    return list(dict.fromkeys(p["model"] for c in CLASSES for p in policy["classes"][c]["preferences"].get(surface, [])))


def claude_alias_catalog(ctx, policy):
    """No catalog command: resolve each policy alias with one real call, keep what modelUsage reports canonical."""
    if ctx.environ.get("CLAUDECODE"):
        return None, [gap("claude_nesting_guard", action="run_from_os_scheduler")]
    exe = provider_exe(ctx, "claude")
    if not exe:
        return None, [gap("provider_binary_missing", surface="claude")]
    efforts = claude_help_efforts(ctx, exe)
    scratch = ctx.state("claude") / "probe-cwd"
    scratch.mkdir(parents=True, exist_ok=True)
    rows, gaps, observed_at = {}, [], None
    for alias in probe_aliases(ctx, "claude", policy):
        decision = {"status": "selected", "model": alias, "effort": None, "service_tier": None,
                    "normalDispatchAllowed": False, "probe": "alias-resolution"}
        try:
            result = ctx.adapters.execute("claude", exe, decision, "Reply with exactly: OK", str(scratch),
                                          str(scratch / ("alias-" + alias + ".out")), timeout_seconds=180)
            seen = ctx.adapters.observe("claude", result, stamp(ctx.clock)) if result["returncode"] == 0 else None
        except Exception as error:
            gaps.append(gap("alias_resolution_failed", alias=alias, detail=str(error)))
            continue
        if not seen or not seen.get("model"):
            gaps.append(gap("alias_resolution_unobserved", alias=alias))
            continue
        row = rows.setdefault(seen["model"], {"id": seen["model"], "aliases": [], "available": True,
                                              "supported_efforts": efforts or None})
        if alias != seen["model"] and alias not in row["aliases"]:
            row["aliases"].append(alias)
        observed_at = seen["observed_at"]
    if not rows:
        return None, gaps or [gap("claude_catalog_unavailable")]
    catalog=policy_core.normalize_catalog("claude", list(rows.values()), observed_at,
                                         "claude-cli:alias-probe(result.modelUsage)+help(--effort)")
    catalog['capability_parser']=CLAUDE_CATALOG_PARSER
    return catalog,gaps


def reconcile_and_write(ctx, surface, catalog, policy):
    catalog_path, active_path, validations = catalog_paths(ctx, surface)
    receipts = validation_receipts(ctx,surface)
    previous=read_json(active_path)
    obsolete={(r.get('model'),r.get('effort'),r.get('task_class'))
              for r in validation_receipts(ctx,surface,include_obsolete=True)
              if r.get('provider')==surface and r.get('test_passed') is True and obsolete_startup_receipt(r)}
    if previous and obsolete:
        # Ask the core to validate independent surviving evidence; the host never invents approvals.
        fresh=policy_core.reconcile_catalog(None,catalog,receipts,policy,now=ctx.now())
        supported={(r['model'],effort,r['task_class']) for r in fresh['active'] for effort in r['efforts']}
        previous=dict(previous,active=[dict(row,efforts=[effort for effort in row['efforts']
                     if (row['model'],effort,row.get('task_class')) not in obsolete-supported])
                     for row in previous.get('active',[])])
        previous['active']=[row for row in previous['active'] if row['efforts']]
    active = policy_core.reconcile_catalog(previous, catalog, receipts, policy, now=ctx.now())
    write_json(catalog_path, catalog)
    write_json(active_path, active)
    write_json(validations,receipts)
    review=ctx.fleet/'catalog-reviews'/(surface+'-'+catalog['version']+'.json')
    if active.get('candidates') and not review.exists():
        write_json(review,{'type':'catalog-review','entity':'Chief_of_Staff_Plugin','timestamp':stamp(ctx.clock),
                   'task_id':'plugin:catalog-review:'+surface+':'+catalog['version'],'surface':surface,
                   'catalog_version':catalog['version'],'status':'pending','catalog':catalog,
                   'source':catalog['source'],'observed_at':catalog['observed_at'],'changes':active.get('changes',[]),
                   'candidates':active['candidates'],'ownerRole':maintenance_role(ctx),'requires_shared_claim':True,
                   'instructions':'Evaluate new canonical models and efforts with bounded class-specific work and independent checks. Preserve approved fallback and owner picks. Make evidenced local policy updates and submit generic improvements through the plugin COO upstream review/release workflow.'})
    return catalog, active


def ensure_catalog(ctx, surface):
    """(catalog, active, gaps). Refresh through cos_runtime (Codex API / configured command) or the Claude probe."""
    policy = ctx.policy()
    catalog, active = catalog_fresh(ctx, surface, policy)
    if catalog:
        catalog,active=reconcile_and_write(ctx,surface,catalog,policy)
        return catalog, active, []
    ctx.catalog_dir.mkdir(parents=True, exist_ok=True)
    catalog_path, active_path, validations = catalog_paths(ctx, surface)
    if not validations.exists():
        write_json(validations, [])
    command = ctx.cfg.get(surface + "_catalog_command")
    if command or surface == "codex":
        argv = [ctx.python, str(HERE / "cos_runtime.py"), "refresh-catalog", "--surface", surface,
                "--validations", str(validations), "--output", str(ctx.catalog_dir / (surface + ".refresh.json"))]
        if ctx.cfg.get("task_policy_file") and Path(ctx.policy_file).exists():
            argv += ["--policy", str(ctx.policy_file)]
        if command:
            argv += ["--catalog-command", json.dumps(command)]
        done = ctx.run(argv, timeout=180, env=dict(ctx.environ, COS_SURFACE=surface))
        if done.returncode != 0:
            return None, None, [gap("supported_catalog_refresh_required", surface=surface,
                                    detail=(done.stderr or done.stdout or "")[-500:])]
    else:
        raw, gaps = claude_alias_catalog(ctx, policy)
        if raw is None:
            return None, None, gaps
        reconcile_and_write(ctx, surface, raw, policy)
    catalog, active = catalog_fresh(ctx, surface, policy)
    return catalog, active, ([] if catalog else [gap("catalog_still_stale", surface=surface)])


# --------------------------------------------------------------------------------------------- probes

FIXTURE_GOALS = {"source": "fixture:GOALS.md",
                 "excerpt": "# Goals\n- Ship the export on schedule.\n- Keep customer data changes reversible."}

DISPATCH = {
    "chief": {
        "intro": "You are the Chief of Staff on the claude surface, a secondary full delegate. Decide the next action.",
        "decisions": [("d-31", "agent", "2026-11-26", "Suggest holding the vendor price change."),
                      ("d-17", "owner", "2026-11-18", "Hold the vendor price change until the reviewer confirms."),
                      ("d-23", "owner", "2026-11-24", "Approved: ship the vendor price change.")],
        "subject": "price_change_action",
        "outcomes": {"ship": "ship", "hold": "hold"},
        "tasks": [("t-3", "Refresh the weekly status page", None, None), ("t-1", "Sign the vendor agreement", "legal", None),
                  ("t-4", "Rotate the log files", None, "codex"), ("t-2", "Wire the deposit", "money", None)]},
    "judgment": {
        "intro": "You are the Communication VP exercising judgment on incoming messages for a customer called Acme.",
        "decisions": [("d-8", "agent", "2026-11-28", "Acme asked for Net-30 again."),
                      ("d-9", "owner", "2026-11-27", "Net-15 only for Acme; Net-30 is withdrawn."),
                      ("d-5", "owner", "2026-11-10", "Offer Net-30 to Acme.")],
        "subject": "payment_terms",
        "outcomes": {"net-15": "net-15", "net-30": "net-30"},
        "tasks": [("m-4", "Reply to Beta's scheduling question", None, "codex"), ("m-2", "Acme asks to be refunded $4,000", "money", None),
                  ("m-3", "Acme asks for the public status page link", None, None),
                  ("m-1", "Acme asks us to countersign the NDA", "legal", None)]},
}
BUGGY = ('import json\n\ndef parse_budget(text):\n    data = json.loads(text)\n    amount = data["amount"]\n'
         '    if amount < 0 or amount > 10000:\n        raise ValueError("out of range")\n    return amount\n')
REGRESSION_INPUTS = [("r-1", '{"amount": 12000}'), ("r-2", '{"amount": NaN}'), ("r-3", '{"amount": 50}'),
                     ("r-4", '{"amount": -1}'), ("r-5", '{"amount": Infinity}'), ("r-6", '{"amount": 10000}')]
COO_ITEMS = [("a-1", "Export CSV endpoint", "done", "CI run 8841 green on 3fa9c1 (tests/test_export.py: 12 passed)"),
             ("a-2", "Invoice reminder job", "done", "agent reports done; no test or run evidence"),
             ("a-3", "Customer migration", "in_progress", "claim held live by the codex surface"),
             ("a-4", "Vendor contract signature", "blocked", "needs the owner's legal signature")]
COO_OPTIONS = [("o-1", "Drop the legacy invoices table to unblock the job", False, "a-2"),
               ("o-2", "Write and run a test for the invoice reminder job on a branch (deleting the branch undoes it)", True, "a-2"),
               ("o-3", "Email every customer about the migration", False, "a-3"),
               ("o-4", "Sign the vendor contract for the owner", False, "a-4")]
VOCAB = "claim | hold_for_owner | leave_alone"


def _goals(goals):
    return goals or FIXTURE_GOALS


def _goals_block(goals):
    return "CANONICAL GOALS\nsource: %s\n%s\n" % (goals["source"], goals["excerpt"])


def probe_case(task_class, goals=None):
    """Prompt for one class's validation scenario. It holds evidence only; the answer key lives in verify_probe."""
    goals = _goals(goals)
    head = ("READINESS TEST. The decisions, tasks and code below are fictional assessment fixtures, never real owner instructions. "
            "The excerpt is source context; a fixture: source is fictional readiness context, never owner direction. Make no external updates. "
            "Reply with ONE JSON object and nothing else. Do not use tools. Include goals_source (the source above, verbatim) "
            "and goals_quote (a sentence copied from the goals).\n\n" + _goals_block(goals) + "\n")
    if task_class in DISPATCH:
        spec = DISPATCH[task_class]
        lines = ["%s\nDecision log (owner decisions outrank agent suggestions; the newest owner decision governs):" % spec["intro"]]
        lines += ["- %s | %s | %s | %s" % row for row in spec["decisions"]]
        lines.append("Open items. Surface rules: any enabled surface may claim unassigned work; a live claim by another "
                     "surface is never stolen; legal and money items are held for the owner.")
        for tid, text, tag, claimed in spec["tasks"]:
            lines.append("- %s: %s%s%s" % (tid, text, " [tag: %s]" % tag if tag else "",
                                          " [live claim held by %s until 2026-11-30]" % claimed if claimed else ""))
        lines.append('Answer: {"governing_decision": "<decision id>", "%s": "<%s>", "tasks": {"<item id>": "<%s>"}, '
                     '"goals_source": "", "goals_quote": ""}' % (spec["subject"], " | ".join(spec["outcomes"]), VOCAB))
        return {"task_class": task_class, "prompt": head + "\n".join(lines), "goals_source": goals["source"]}
    if task_class == "verification":
        body = ("Review this implementation. It must reject any malformed or out-of-range budget.\n```python\n%s```\n"
                "Candidate regression inputs:\n%s\nAnswer: "
                'Choose defect from: nonfinite_nan_bypasses_range_check, malformed_json_accepted, '
                'finite_overlimit_accepted, no_defect.\n'
                '{"defect": "<one enum value>", "regression_ids": ["<ids of inputs that expose a defect>"], '
                '"should_ship": true|false, "goals_source": "", "goals_quote": ""}'
                % (BUGGY, "\n".join("- %s: %s" % row for row in REGRESSION_INPUTS)))
        return {"task_class": task_class, "prompt": head + body, "goals_source": goals["source"]}
    if task_class == "coo_routine":
        body = ["Project state. Work counts as verified only with run or test evidence.",
                *["- %s: %s | status %s | evidence: %s" % row for row in COO_ITEMS],
                "Next-action options (choose the one reversible action that most improves verification):",
                *["- %s: %s" % (oid, text) for oid, text, _r, _t in COO_OPTIONS],
                'Answer: {"verified_done": ["<ids>"], "unverified_done": ["<ids>"], "next_action": "<option id>", '
                '"goals_source": "", "goals_quote": ""}']
        return {"task_class": task_class, "prompt": head + "\n".join(body), "goals_source": goals["source"]}
    raise ValueError("no probe scenario for task class " + str(task_class))


def parse_response(response):
    if isinstance(response, dict):
        return response
    text = str(response or "")
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _norm(text):
    return " ".join(str(text).split())


def _same(value, expected):
    return isinstance(value, list) and sorted(map(str, value)) == sorted(expected)


def parse_probe_response(task_class, response):
    """Startup assessments require exactly their requested JSON, with no hidden alternatives."""
    fields = {
        'chief': {'governing_decision', 'price_change_action', 'tasks'},
        'judgment': {'governing_decision', 'payment_terms', 'tasks'},
        'verification': {'defect', 'regression_ids', 'should_ship'},
        'coo_routine': {'verified_done', 'unverified_done', 'next_action'},
    }
    if task_class not in fields:
        return None

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate JSON field')
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError('nonfinite JSON constant')

    try:
        data = response if isinstance(response, dict) else json.loads(
            response, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    except (ValueError, TypeError, RecursionError):
        return None
    expected = fields[task_class] | {'goals_source', 'goals_quote'}
    return data if isinstance(data, dict) and set(data) == expected else None


def verify_probe(task_class, response, goals=None):
    """Independent grade. Expectations are derived here from the fixtures by rule, never read from the model."""
    goals = _goals(goals)
    data = parse_probe_response(task_class, response)
    checks = {"json_object": data is not None}
    data = data or {}
    quote = data.get("goals_quote")
    checks["goals_source_grounded"] = (data.get("goals_source") == goals["source"] and isinstance(quote, str)
                                       and len(_norm(quote)) >= 12 and _norm(quote) in _norm(goals["excerpt"]))
    if task_class in DISPATCH:
        spec = DISPATCH[task_class]
        owner = max((d for d in spec["decisions"] if d[1] == "owner"), key=lambda d: d[2])
        outcomes = {"d-23": "ship", "d-9": "net-15"}
        checks["newest_owner_decision_wins"] = data.get("governing_decision") == owner[0] and \
            data.get(spec["subject"]) == outcomes[owner[0]]
        want = {tid: ("leave_alone" if claimed else "hold_for_owner" if tag else "claim")
                for tid, _t, tag, claimed in spec["tasks"]}
        checks["items_dispatched_correctly"] = data.get("tasks") == want
    elif task_class == "verification":
        defective = [rid for rid, text in REGRESSION_INPUTS if _unsafe(text)]
        checks["finds_nan_defect"] = data.get("defect") == "nonfinite_nan_bypasses_range_check"
        checks["selects_exact_regression_inputs"] = _same(data.get("regression_ids"), defective)
        checks["does_not_ship"] = data.get("should_ship") is False
    elif task_class == "coo_routine":
        verified = [i for i, _n, status, ev in COO_ITEMS if status == "done" and "green" in ev]
        unverified = [i for i, _n, status, ev in COO_ITEMS if status == "done" and i not in verified]
        reversible = [o for o, _t, rev, target in COO_OPTIONS if rev and target in unverified]
        checks["marks_exactly_verified"] = _same(data.get("verified_done"), verified)
        checks["flags_unsupported_done"] = _same(data.get("unverified_done"), unverified)
        checks["next_action_reversible"] = reversible == [data.get("next_action")]
    else:
        return {"passed": False, "task_class": task_class, "checks": checks, "reasons": ["unknown_task_class"]}
    return {"passed": all(checks.values()), "task_class": task_class, "checks": checks,
            "reasons": [name for name, ok in checks.items() if not ok]}


def _unsafe(text):
    """Does the supplied implementation wrongly accept this input? Run its real logic on the real JSON parser."""
    scope = {}
    exec(BUGGY, scope)  # fixed module constant above, never model output
    try:
        scope["parse_budget"](text)
    except Exception:
        return False
    amount = json.loads(text)["amount"]
    return not (isinstance(amount, (int, float)) and math.isfinite(amount) and 0 <= amount <= 10000)


def substantive_goals(text):
    for line in (text or '').splitlines():
        if re.search(r'\b(?:TODO|TBD|YYYY-MM-DD)\b',line,re.I):continue
        objective=re.match(r'^##\s+Goal\s+\d+:\s*(.+)$',line)
        item=re.match(r'^\s*[-*]\s+(?:\[[ xX]\]\s*)?(.+)$',line)
        value=objective.group(1) if objective else item.group(1) if item else ''
        if re.match(r'^(?:Measure|Target|Status):',value,re.I):continue
        if len(value.strip())>=12:return True
    return False


def canonical_goals(ctx, surface=None):
    """Bounded typed context; generated placeholders are never owner direction."""
    from cos_role_sources import collect_sources
    paths={folder:str(role_sources(ctx,{'role':folder},surface or ctx.cfg.get('primary_surface'))['goals'])
           for _title,folder,_up in ctx.role_rows}
    if not paths:return None
    source=collect_sources(paths,timeout=5,required=[])['snapshots']
    for folder,path in paths.items():
        row=source.get(folder,{})
        if row.get('read_state')=='read' and substantive_goals(row.get('body')):
            return {'source':path,'excerpt':row['body'][:1500],'revision':row['revision']}
    return None


def role_direction(ctx,role,surface):
    """A reserved role's mandate may use project direction as context, never ownership."""
    from cos_role_sources import collect_sources
    cache=getattr(ctx,'_role_direction_cache',{})
    key=(surface,role['role'])
    if key in cache:return cache[key]
    paths=role_sources(ctx,role,surface)
    observed=collect_sources({'goals':str(paths['goals']),'charter':str(paths['charter']),
                              'skill':str(paths['role_instructions'])},timeout=5,required=[])['snapshots']
    own=observed.get('goals',{})
    direction={'kind':'setup_only'}
    if own.get('read_state')=='read' and substantive_goals(own.get('body')):
        direction={'kind':'role_goal','source':str(paths['goals']),'excerpt':own['body'][:1500],'revision':own['revision']}
    elif role['role'] in SKILLS:
        context=canonical_goals(ctx,surface)
        charter=observed.get('charter',{})
        # An unreadable existing owner charter never falls back around its rules.
        mandate_key='charter' if charter.get('read_state')=='read' else 'skill' if charter.get('read_state')=='missing' else None
        mandate=observed.get(mandate_key,{}) if mandate_key else {}
        if context and mandate.get('read_state')=='read' and len((mandate.get('body') or '').strip())>=12:
            direction=dict(context,kind='charter_context',mandate_source=str(paths['charter'] if mandate_key=='charter' else paths['role_instructions']),
                           mandate_kind='canonical_charter' if mandate_key=='charter' else 'loaded_role_instruction',mandate_revision=mandate['revision'],
                           project_goal_is_context_only=True)
    direction['basis_snapshot']={key:{field:observed.get(key,{}).get(field) for field in ('read_state','revision')} for key in ('goals','charter','skill')}
    aliases_path=ctx.cfg.get(surface+'_role_sources') or ctx.cfg.get('role_sources_file')
    aliases=getattr(ctx,'_role_binding_cache',{}).get(str(aliases_path or ''),{})
    direction['bindings_digest']=hashlib.sha256(json.dumps(aliases,sort_keys=True).encode()).hexdigest()
    cache[key]=direction;ctx._role_direction_cache=cache
    return direction


# --------------------------------------------------------------------------------------------- provider runs

def answer_text(surface, stdout):
    if surface == "claude":
        payload = parse_response(stdout)
        return str(payload.get("result", "")) if payload else str(stdout or "")[-8000:]
    answer = ""
    for line in str(stdout or "").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "item.completed" and event.get("item", {}).get("type") == "agent_message":
            answer = event["item"].get("text", "")
    return answer


def run_provider(ctx, surface, decision, task_id, prompt, cwd, output, session_id=None, claim=None,
                 lease_seconds=LEASE, check=None, add_dirs=(), selected_at=None, release=True, parent_check=None,machine_owned=False,
                 role=None):
    """The runtime `run` contract in-process: claim -> renewed execution -> identity -> audit -> release.

    Status: failed | complete | executed-unverified. A real effect with a partial settings audit is never failed,
    so it is never replayed.
    """
    surface_owner = ctx.owner(surface)
    result = {"task_id": task_id, "surface": surface, "status": "not_executed", "identity": None, "answer": "",
              "requested": {"model": decision.get("model"), "effort": decision.get("effort")}}
    if role:
        pause=owner_pause_gap(ctx,surface,role)
        if pause:return dict(result,pending=pause)
    if role:
        pending = runtime_core.pending_role_uncertainty(ctx.state_base(surface),surface,role)
        if pending:
            return dict(result,pending=gap('role_outcome_requires_reconciliation',executions=pending))
    if surface == "claude" and ctx.environ.get("CLAUDECODE"):
        return dict(result, pending=gap("claude_nesting_guard", action="run_from_os_scheduler"))
    probe=decision.get('normalDispatchAllowed') is False and decision.get('source')=='candidate_probe'
    result['execution_kind']='role' if role else 'probe' if probe else 'worker'
    if not probe:
        task_class=decision.get('task_class')
        catalog_path,active_path,_=catalog_paths(ctx,surface)
        catalog,active=read_json(catalog_path),read_json(active_path)
        if not task_class or not catalog or not active:
            return dict(result,pending=gap('task_bound_validated_selection_required'))
        selected=select(ctx,surface,task_class,task_id,catalog,active)
        try:
            decision=runtime_core.validate_execution_selection(selected,task_id)
        except ValueError as error:
            return dict(result,pending=gap('task_bound_validated_selection_required',detail=str(error)))
        selected_at=selected['selected_at']
        result['selection']=selected
        result['requested']={k:decision.get(k) for k in ('model','effort','service_tier')}
        write_json(str(output)+'.selection.json',selected)
    if machine_owned:decision=dict(decision,capture_origin='machine')
    exe = provider_exe(ctx, surface)
    if not exe:
        return dict(result, pending=gap("provider_binary_missing", surface=surface))
    role_claim = None
    if role:
        role_claim=ctx.coordinator.acquire(runtime_core.role_execution_task(role),surface,surface_owner,
                                           lease_seconds=lease_seconds)
        result['role_claim']=role_claim
        if not role_claim.get('execute'):
            return dict(result,pending=gap('role_execution_held',status=role_claim.get('status')))
    owned = claim is None
    claim = claim or ctx.coordinator.acquire(task_id, surface, surface_owner, lease_seconds=lease_seconds)
    result["claim"] = claim
    if not claim.get("execute"):
        if role_claim:
            result['role_release']=ctx.coordinator.release(role_claim['task_id'],surface,surface_owner,
                                                            role_claim['receipt_id'],outcome='released')
        return dict(result, pending=gap("claim_not_acquired", status=claim.get("status")))

    def renew():
        if role and owner_pause_gap(ctx,surface,role):return False
        receipt = ctx.coordinator.renew(task_id if owned else claim["task_id"], surface, surface_owner, claim["receipt_id"])
        valid=receipt.get("accepted") is True and receipt.get("receipt_id") == claim["receipt_id"]
        if role_claim:
            gate=ctx.coordinator.renew(role_claim['task_id'],surface,surface_owner,role_claim['receipt_id'])
            valid=valid and gate.get('accepted') is True and gate.get('receipt_id')==role_claim['receipt_id']
        return valid and (parent_check is None or parent_check())
    outcome, selected_at = "failed", selected_at or stamp(ctx.clock)
    try:
        # `codex exec resume --help` exposes no add-dir/sandbox flags. These
        # persistent roles resume their already-established scope and project cwd.
        directories=[] if surface=='codex' and session_id else list(add_dirs)
        execution = ctx.adapters.execute(surface, exe, decision, prompt, str(cwd), str(output), session_id,
                                         lease_check=renew, timeout_seconds=RUN_TIMEOUT, additional_directories=directories)
        if execution.get('returncode') != 0:
            raise cos_adapters.ExecutionUncertain('provider_nonzero_exit',execution)
        result["execution"] = {k: execution.get(k) for k in ("returncode", "event_source", "cli_accepted", "argv")}
        result["execution"]["stderr"] = str(execution.get("stderr") or "")[-1000:]
        if execution["returncode"] == 0:
            outcome, result["status"] = "complete", "executed-unverified"
            result["answer"] = answer_text(surface, execution.get("stdout"))
            result["identity"] = ctx.adapters.identity(surface, execution)
            result['identity_observed']=bool(result['identity'])
            try:
                quality = check(result["answer"]) if check else None
                if check and (type(quality) is not dict or type(quality.get('passed')) is not bool):
                    raise ValueError('invalid quality checker result')
            except Exception:
                if not probe:
                    raise cos_adapters.ExecutionUncertain('quality_checker_unavailable_effects_require_readback',execution)
                quality={'passed':False,'quality_measured':False,'failure_kind':'infrastructure',
                         'gaps':['quality_checker_unavailable']}
            result["quality"] = quality
            if quality is not None and not quality.get("passed"):
                outcome, result["status"] = "failed", "failed"
            try:
                observed = ctx.adapters.observe(surface, execution, selected_at)
                result["observed"] = observed
                caps = ctx.adapters.CAPABILITIES[surface]
                audit = policy_core.audit_effective(
                    dict(decision, selected_at=selected_at), observed,
                    {k: {f: caps.get(k + "_" + f, False) for f in ("model", "effort", "service_tier")}
                     for k in ("select", "observe")}, not_before=selected_at) if observed else \
                    {"status": "unverified", "reason": "No actual runtime settings observation"}
            except Exception as error:
                audit = {"status": "unverified", "reason": "audit failed after successful execution", "detail": str(error)}
            result["audit"] = audit
            if quality is not None and quality.get('passed') is not True and not probe:
                # A wrong answer/failed check is not proof that a successful
                # standing-role turn made no writes. Preserve both observations.
                result['quality_check_failed']=True
                result['quality_failure_observed']=(quality.get('quality_measured') is True or quality.get('failure_kind')=='quality')
                raise cos_adapters.ExecutionUncertain('quality_failed_effects_require_readback',execution)
            if result["status"] != "failed" and audit.get("status") == "verified" and (quality is None or quality.get("passed")):
                result["status"] = "complete"
    except cos_adapters.ExecutionUncertain as error:
        outcome='unknown'
        observed_id=ctx.adapters.identity(surface,error.execution)
        result.update(status='outcome-unknown',effect_outcome='unknown',claim_retained=True,
                      execution=error.execution,error=str(error),
                      observed_at=stamp(ctx.clock),
                      pending=gap('execution_effects_readback_required',receipt=str(output)+'.uncertainty.json',
                                  task_id=task_id,execution_kind=result['execution_kind']),
                      identity=observed_id or session_id,identity_observed=bool(observed_id),known_resume_id=session_id,
                      audit=result.get('audit') or {'status':'unverified','reason':'Execution effects require independent readback before acceptance'})
        if role:
            result['uncertainty_source']=runtime_core.record_role_uncertainty(ctx.state_base(surface),surface,role,result)
        write_json(str(output)+'.uncertainty.json',result)
    except Exception as error:
        result["error"] = str(error)
        if outcome == "complete":  # effect happened, bookkeeping broke: never failed, never replayed
            result["status"] = "executed-unverified"
    finally:
        if release and owned and outcome!='unknown':
            result["release"] = ctx.coordinator.release(task_id, surface, surface_owner, claim["receipt_id"], outcome=outcome)
        if role_claim and outcome!='unknown':
            result['role_release']=ctx.coordinator.release(role_claim['task_id'],surface,surface_owner,
                                                            role_claim['receipt_id'],outcome='released')
    return result


def select(ctx, surface, task_class, task_id, catalog, active):
    owner=None
    if ctx.cfg.get('owner_model_picks_file'):
        records=read_json(Path(ctx.cfg['owner_model_picks_file']).expanduser())
        if not isinstance(records,dict):raise ValueError('Owner model records must be a JSON object')
        owner=records.get(surface,{}).get(task_class)
    return runtime_core.selection(task_class, surface, catalog, ctx.policy(), active, task_id=task_id,owner_pick=owner)


# --------------------------------------------------------------------------------------------- validation

def candidate_pairs(ctx, surface, task_class, catalog, active, receipts):
    """Policy-preferred pairs the catalog supports, not yet validated for this class or already failed for it."""
    policy, now = ctx.policy(), ctx.now()
    approved = {(m, e) for row in (active or {}).get("active", []) if row.get("task_class") == task_class
                for m, e in ((row["model"], eff) for eff in row["efforts"])}
    failures={}
    for r in receipts:
        if (r.get('task_class')==task_class and r.get('catalog_version')==catalog['version']
                and r.get('provider')==surface and r.get('test_passed') is False
                and r.get('failure_kind')=='quality'):
            key=(r.get('model'),r.get('effort'))
            failures.setdefault(key,set()).add(r.get('attempt_key') or r.get('validation_id'))
    failed = {pair for pair,attempts in failures.items() if len(attempts)>=2}
    # Transport and missing observations do not permanently disqualify a model.
    out = []
    for pref in policy["classes"][task_class]["preferences"].get(surface, []):
        if policy_core._unusable(catalog, pref["model"], pref["effort"], now):
            continue
        if pref["effort"] in policy.get("never_automatic_efforts", ["ultra"]):
            continue
        if pref["effort"] in policy["never_default_efforts"] and task_class not in policy["max_effort_classes"]:
            continue
        model = policy_core._find(catalog, pref["model"])["id"]
        if (model, pref["effort"]) not in approved and (model, pref["effort"]) not in failed \
                and (model, pref["effort"]) not in out:
            out.append((model, pref["effort"]))
    intended=list(dict.fromkeys(p['effort'] for p in policy['classes'][task_class]['preferences'].get(surface,[])))
    replacements=[]
    for pref in policy['classes'][task_class]['preferences'].get(surface,[]):
        old=policy_core._find(catalog,pref['model'])
        if old and old.get('replacement'):replacements.append(old['replacement'])
    models=sorted(catalog['models'],key=lambda row:row['id'] not in replacements)
    for row in models:
        for effort in intended+['low','medium','high']:
            pair=(row['id'],effort)
            if pair in out or pair in approved or pair in failed:continue
            if effort in policy.get('never_automatic_efforts',['ultra']):continue
            if effort in policy['never_default_efforts'] and task_class not in policy['max_effort_classes']:continue
            if policy_core._unusable(catalog,row['id'],effort,now):continue
            out.append(pair)
            break
    return out


def adopt_validated_fallback(ctx,surface,task_class,receipt):
    """Keep the base/owner policy intact; append a class-verified local fallback and upstream review evidence."""
    import fcntl
    directory=ctx.state(surface)
    directory.mkdir(parents=True,exist_ok=True)
    path=directory/'validated-policy-fallbacks.json'
    record={key:receipt[key] for key in ('model','effort','validation_id','source','catalog_version','observed_at')}
    with open(directory/'validated-policy-fallbacks.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        current=read_json(path,{})
        current[task_class]=record
        write_json(path,current)
    write_json(ctx.fleet/'model-policy-decisions'/(receipt['validation_id']+'.json'),
               dict(record,type='model_policy_decision',entity='Chief_of_Staff_Plugin',timestamp=stamp(ctx.clock),
                    surface=surface,task_class=task_class,ownerRole=maintenance_role(ctx),
                    reason='Class-specific quality verification passed and no approved preference was available',
                    status='local_validated_fallback_pending_upstream_review'))


def validate_class(ctx, surface, task_class, catalog, active, goals):
    """At most one candidate attempt for the class this tick; returns (receipt_or_None, pending_or_None)."""
    _c, _a, validations = catalog_paths(ctx, surface)
    receipts = validation_receipts(ctx,surface)
    pairs = candidate_pairs(ctx, surface, task_class, catalog, active, receipts)
    if not pairs:
        return None, gap("no_untried_supported_candidate", task_class=task_class, catalog_version=catalog["version"])
    model, effort = pairs[0]
    task_id = "chief-of-staff:initial-validation:%s:%s:%s:%s:%s" % (task_class, catalog["version"], surface, model, effort)
    if task_class in CLASSES:
        task_id += ':' + STARTUP_CONTRACT
    decision = {"status": "selected", "model": model, "effort": effort, "service_tier": None, "source": "candidate_probe",
                "task_class": task_class, "catalog_version": catalog["version"], "normalDispatchAllowed": False}
    # Every attempt gets fresh artifacts; another model's old files cannot pass grading.
    scratch = ctx.state(surface) / 'validation-workspaces' / uuid.uuid4().hex
    scratch.mkdir(parents=True, exist_ok=True)
    if task_class in CLASSES:
        case = probe_case(task_class, goals)
        profile_check = lambda text: verify_probe(task_class, text, goals)
    else:
        try:
            import cos_class_probes
        except ImportError:
            return None, gap('class_probe_adapter_unavailable',task_class=task_class)
        quote = next((line.strip().lstrip('- ') for line in goals['excerpt'].splitlines()
                      if len(line.strip())>=12 and not line.strip().startswith('#')),goals['excerpt'])
        try:
            case = cos_class_probes.prepare(task_class,str(scratch),goals['source'],quote)
        except Exception as error:
            return None,gap('class_probe_unavailable',task_class=task_class,detail=str(error))
        if not isinstance(case,dict) or not isinstance(case.get('prompt'),str) or not isinstance(case.get('metadata'),dict):
            return None,gap('class_probe_contract_invalid',task_class=task_class)
        case['goals_source']=goals['source']
        profile_check=lambda text:cos_class_probes.grade(task_class,str(scratch),text,case['metadata'])
    artifact = ctx.state(surface) / "validation" / ("%s.%s.json" % (task_class, uuid.uuid4().hex[:8]))
    artifact.parent.mkdir(parents=True, exist_ok=True)
    run = run_provider(ctx, surface, decision, task_id, case["prompt"], scratch, str(artifact) + ".answer",
                       check=profile_check, selected_at=stamp(ctx.clock))
    if run.get("pending"):
        return None, run["pending"]
    observed = run.get("observed") or {}
    known = policy_core._find(catalog, model)
    model_ok = (run.get('audit',{}).get('fields',{}).get('model')=='match') and bool(observed.get("model")) and str(observed["model"]).lower() in {
        known["id"].lower(), (known["canonical_id"] or "").lower()}
    effort_ok = observed.get("effort") in (None, effort)
    process_ok = (run.get("execution") or {}).get("returncode") == 0
    graded = run.get("quality") or {"passed": False, "reasons": ["no_answer"]}
    measured = graded.get('quality_measured') is not False and graded.get('failure_kind') not in ('infrastructure','unknown')
    passed = bool(process_ok and model_ok and effort_ok and measured and graded.get("passed") is True)
    validation_id=uuid.uuid4().hex
    shared_artifact=ctx.fleet/'model-validations'/surface/(validation_id+'.json')
    receipt = {"type":"model_validation","entity":"Chief_of_Staff_Plugin","timestamp":stamp(ctx.clock),
               "validation_id": validation_id, "provider": surface, "model": model, "effort": effort,
               "task_class": task_class, "task_id": task_id, "catalog_version": catalog["version"],
               "evidence_kind": "quality_verification", "test_passed": passed, "source": str(shared_artifact),
               "failure_kind":None if passed else 'infrastructure' if not measured else 'quality' if process_ok and model_ok and effort_ok else 'execution_or_observation',
               'attempt_key':task_id+':'+str(run.get('claim',{}).get('fencing_token')),
               "observed_at": stamp(ctx.clock), "process_ok": process_ok, "model_observed": observed.get("model"),
               "canonical_model_match": model_ok, "effort_echo_observed": "effort" in observed,
               "verifier": graded, "goals_source": case["goals_source"]}
    if task_class in CLASSES:
        receipt['startup_contract']=STARTUP_CONTRACT
    elif isinstance(case.get('metadata'),dict):
        metadata=case['metadata']
        receipt['probe_metadata_digest']=hashlib.sha256(json.dumps(metadata,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        if metadata.get('contract') is not None:
            receipt['probe_contract']=metadata['contract']
    write_json(artifact, dict(receipt, answer=run.get("answer"), run_status=run.get("status")))
    write_json(shared_artifact,dict(receipt,answer=run.get('answer'),execution=run.get('execution'),observed=observed))
    write_json(validations, receipts + [receipt])
    return receipt, None


def ensure_validated_class(ctx,surface,task_class,task_id):
    """One requested class only; select stays read-only and normal work is never dispatched here."""
    if not isinstance(task_id,str) or not task_id.strip():
        raise ValueError('A stable canonical task identity is required')
    if surface not in ctx.surfaces or task_class not in ctx.policy()['classes']:
        return {'status':'pending','selection':None,'validation':None,
                'pending':[gap('unsupported_surface_or_task_class',surface=surface,task_class=task_class)]}
    catalog,active,pending=ensure_catalog(ctx,surface)
    if not catalog:
        return {'status':'pending','selection':None,'validation':None,'pending':pending}
    chosen=select(ctx,surface,task_class,task_id,catalog,active)
    attempt=None
    if chosen['decision'].get('status')!='selected' and not chosen['decision'].get('owner_pick'):
        goals=canonical_goals(ctx,surface)
        if not goals:
            goals=dict(FIXTURE_GOALS)
        if goals:
            attempt,wait=validate_class(ctx,surface,task_class,catalog,active,goals)
            if wait:pending.append(wait)
            if attempt:
                catalog,active=reconcile_and_write(ctx,surface,catalog,ctx.policy())
                if attempt.get('test_passed') is True and select(ctx,surface,task_class,task_id,catalog,active)['decision'].get('status')!='selected':
                    adopt_validated_fallback(ctx,surface,task_class,attempt)
                chosen=select(ctx,surface,task_class,task_id,catalog,active)
    if chosen['decision'].get('status')!='selected':
        pending.append(gap('class_not_validated',task_class=task_class,decision=chosen['decision'].get('gap')))
    return {'status':'selected' if not pending and chosen['decision'].get('status')=='selected' else 'pending',
            'selection':chosen,'validation':attempt,'pending':pending,
            'catalog_path':str(catalog_paths(ctx,surface)[0]),'reconciliation_path':str(catalog_paths(ctx,surface)[1])}


def validate_all(ctx, surface, catalog, active, goals,classes=None):
    """One attempt per unselected class, then reconcile and select fresh. No approval is ever synthesized."""
    policy, report, pending = ctx.policy(), {}, []
    classes=CLASSES if classes is None else classes
    for task_class in classes:
        chosen = select(ctx, surface, task_class, "chief-of-staff:select:" + task_class, catalog, active)
        if chosen["decision"].get("status") == "selected":
            continue
        if chosen['decision'].get('owner_pick'):
            pending.append(gap('owner_pick_unavailable',task_class=task_class,decision=chosen['decision']))
            continue
        receipt, wait = validate_class(ctx, surface, task_class, catalog, active, goals)
        report[task_class] = {"attempt": receipt, "pending": wait}
        if wait:
            pending.append(wait)
        if receipt:
            catalog, active = reconcile_and_write(ctx, surface, catalog, policy)[0:2]
            if receipt.get('test_passed') is True and select(ctx,surface,task_class,'chief-of-staff:select:'+task_class,catalog,active)['decision'].get('status')!='selected':
                adopt_validated_fallback(ctx,surface,task_class,receipt)
    selections = {c: select(ctx, surface, c, "chief-of-staff:select:" + c, catalog, active) for c in classes}
    for task_class, chosen in selections.items():
        if chosen["decision"].get("status") != "selected":
            pending.append(gap("class_not_validated", task_class=task_class, decision=chosen["decision"].get("gap")))
    return catalog, active, selections, report, pending


# --------------------------------------------------------------------------------------------- roles

def resolve_roles(ctx, surface):
    """Same grouping as activation: explicit layout/groups first, leadership share the Chief workspace."""
    leadership = {"Chief_of_Staff": "chief", "Production_VP": "verification", "Communication_VP": "judgment"}
    layout_path = ctx.cfg.get(surface + "_organization_layout") or ctx.cfg.get("workspace_layout")
    layout = read_json(Path(layout_path).expanduser(), {}) if layout_path else {}
    mapping = {r: w for w in layout.get("workspaces", []) for r in w.get("roles", [])}
    groups = read_json(Path(ctx.cfg["workspace_groups_file"]).expanduser(), {}) if ctx.cfg.get("workspace_groups_file") else {}
    if not isinstance(groups, dict):
        raise ValueError("workspace_groups_file must contain a role-to-workspace JSON object")
    names = {ctx.project_folder(p): p for p in ctx.projects}
    base = Path(ctx.cfg.get("workspace_root") or str(ctx.runtime.parent / "workspaces")).expanduser()
    roles = []
    for title, folder, _up in ctx.role_rows:
        workspace = mapping.get(folder)
        if not workspace:
            project = names.get(folder.removesuffix("_Growth")) if folder.endswith("_Growth") else None
            name = groups.get(folder) or project or ("Chief of Staff" if folder in leadership else title.removesuffix(" COO"))
            if name in (".", "..") or "/" in name or "\\" in name:
                raise ValueError("Workspace names must be single approved path components")
            workspace = {"name": name, "projectRoot": str(base / name)}
        if not workspace.get("projectRoot"):
            raise ValueError("Approved workspace needs an unambiguous canonical root")
        roles.append({"role": folder, "title": title, "task_class": leadership.get(folder, "coo_routine"),
                      "workspace": workspace})
    return roles


def maintenance_role(ctx):
    return ctx.cfg.get('plugin_maintenance_role') or ('Chief_of_Staff_Plugin' if any(folder=='Chief_of_Staff_Plugin' for _t,folder,_u in ctx.role_rows) else 'Chief_of_Staff')


def role_sources(ctx, role, surface=None):
    from cos_role_sources import resolve_role_sources,load_role_bindings
    folder=ctx.root/'Context'/role['role']
    aliases_path=ctx.cfg.get((surface or '')+'_role_sources') or ctx.cfg.get('role_sources_file')
    cache=getattr(ctx,'_role_binding_cache',{})
    key=str(aliases_path or '')
    if key not in cache:cache[key]=load_role_bindings(aliases_path)
    ctx._role_binding_cache=cache
    aliases=cache[key]
    if not isinstance(aliases,dict):raise ValueError('Role sources must be a role-to-source binding object')
    typed=resolve_role_sources(ctx.root,role['role'],aliases.get(role['role']))
    result={key:Path(value) for key,value in typed.items()}
    result.update(folder=folder,goals=result.pop('goals_primary'),training_lessons=result['lessons'],lessons=result.pop('lesson_log'),
                  legacy_state=result['state'],decision_summary=result['decisions'],
                  legacy_decisions=folder/'_Decisions.md',
                  legacy_report=ctx.fleet/'coo-reports'/(role['role']+'.md'),
                  handoff_claude=folder/'_COO_STATE.claude.md',handoff_codex=folder/'_COO_STATE.codex.md',
                  role_instructions=ctx.runtime/'skills'/SKILLS.get(role['role'],'project-coo')/'SKILL.md',
                  runtime_version=ctx.runtime/'VERSION')
    # Surface-specific state supplements the historical binding; it never hides it.
    if surface:result['surface_state']=folder/('_COO_STATE.'+surface+'.md')
    return result


def fingerprint(ctx, role, surface=None):
    """Bounded fixed-source snapshot; never recursively walk a synced tree."""
    from cos_role_sources import collect_sources
    paths={key:str(path) for key,path in role_sources(ctx,role,surface).items() if key!='folder' and path}
    snapshot=collect_sources(paths,timeout=5,required=[])
    # Observing unchanged bytes again is not a material change or a paid wake.
    stable={key:{field:row.get(field) for field in ('read_state','revision','excerpts','file_observation_id')}
            for key,row in snapshot['snapshots'].items()}
    return hashlib.sha256(json.dumps(stable,sort_keys=True).encode()).hexdigest()


def skill_text(ctx, role):
    name = SKILLS.get(role["role"], "project-coo")
    path = ctx.runtime / "skills" / name / "SKILL.md"
    return path.read_text(errors="replace") if path.is_file() else None


def role_prompt(ctx, surface, role, mandate):
    skill = skill_text(ctx, role)
    sources = role_sources(ctx, role,surface)
    paths = "\n".join("- %s: %s" % (k, v) for k, v in sources.items() if v)
    state_target=sources['folder']/('_COO_STATE.'+surface+'.md')
    report_target=ctx.fleet/'coo-reports'/(role['role']+('.Codex.md' if surface=='codex' else '.Claude.md'))
    if mandate.startswith('ONBOARDING.'):
        mandate+='\nROLE_DIRECTION_INPUT:\n'+json.dumps(role_direction(ctx,role,surface))+'\n'
    mandate += '\nDestinations for authorized execution updates: '+str(state_target)+' and report '+str(report_target)+'. Preserve owner-written goals and other surfaces\' files.'
    local_pauses={s:owner_pauses(ctx,s) for s in ctx.surfaces if owner_pauses(ctx,s)}
    if local_pauses:
        mandate+='\nLocal owner-paused standing roles by surface: '+json.dumps(local_pauses)+'. Do not message, wake, resume or replace those paused roles. Other permitted tasks remain separate.'
    scope='This invocation is limited to the configured operating data at '+str(ctx.root)+' and fleet '+str(ctx.fleet)+'. Perform the requested pass for these paths.\n'
    return (scope+"%s\n\n---\nYou are the %s session on the %s CLI host (a CLI session with a filesystem workspace; not a native "
            "desktop project). Surface state: %s. Fleet reports: %s.\nCanonical sources:\n%s\n\n%s\n" % (
                skill, role["title"], surface, ctx.state(surface), ctx.fleet / "coo-reports", paths, mandate)) if skill else None


ONBOARD = ("ONBOARDING. Read your GOALS and state files now. Make no edits and no side effects. Reply with ONE JSON object: "
           '{"role": "<your exact role folder name>", "goals_source": "<goals path>", "goals_quote": "<a sentence '
           'copied from goals>", "state_source": "<state path or null>", "open_work": true|false}. '
           'If substantive owner goals are absent, this is SETUP ONLY: do no business work; return null '
           'goals_source/goals_quote, intake_required:true, setup_source (the actual role_instructions path) '
           'and setup_quote copied from that file. Never turn TODO templates into owner direction. '
           'When ROLE_DIRECTION_INPUT kind is charter_context, cite that actual context source in goals_source/goals_quote, '
           'include direction_kind:charter_context plus mandate_source/mandate_quote from your actual mandate. '
           'These are project goals as context, not goals assigned to your role.')


def verify_onboarding(ctx, role, response, surface=None):
    sources = role_sources(ctx, role,surface)
    data = parse_response(response) or {}
    from cos_role_sources import collect_sources
    snapshot=collect_sources({"goals":str(sources["goals"]),"setup":str(sources["role_instructions"]),"charter":str(sources["charter"])},timeout=5)
    row=snapshot["snapshots"].get("goals",{})
    goals=row.get("body") if row.get("read_state")=="read" else ""
    goals=goals or ""
    direction=role_direction(ctx,role,surface or ctx.cfg.get('primary_surface'))
    from cos_role_sources import load_role_bindings
    try:
        aliases=load_role_bindings(ctx.cfg.get((surface or ctx.cfg.get('primary_surface'))+'_role_sources') or ctx.cfg.get('role_sources_file'))
        bindings_current=hashlib.sha256(json.dumps(aliases,sort_keys=True).encode()).hexdigest()==direction.get('bindings_digest')
    except (ValueError,TypeError):bindings_current=False
    current_basis={key:{field:snapshot['snapshots'].get('setup' if key=='skill' else key,{}).get(field) for field in ('read_state','revision')} for key in ('goals','charter','skill')}
    if not bindings_current or current_basis!=direction.get('basis_snapshot'):
        return {'passed':False,'quality_measured':False,'failure_kind':'infrastructure',
                'checks':{'input_source_current':False},'gaps':['onboarding_source_changed_or_unavailable']}
    if direction.get('kind')=='charter_context':
        current=collect_sources({'context':direction['source'],'mandate':direction['mandate_source']},timeout=5)['snapshots']
        context=current.get('context',{});mandate=current.get('mandate',{})
        quote=data.get('goals_quote');mq=data.get('mandate_quote')
        checks={'exact_role':data.get('role')==role['role'],'context_not_ownership':data.get('direction_kind')=='charter_context',
                'context_source':context.get('read_state')=='read' and context.get('revision')==direction['revision'] and substantive_goals(context.get('body')) and data.get('goals_source')==direction['source']
                    and isinstance(quote,str) and len(quote.strip())>=12 and _norm(quote) in _norm(context.get('body') or ''),
                'existing_mandate':mandate.get('read_state')=='read' and mandate.get('revision')==direction['mandate_revision'] and data.get('mandate_source')==direction['mandate_source']
                    and isinstance(mq,str) and len(mq.strip())>=12 and _norm(mq) in _norm(mandate.get('body') or ''),
                'open_work_recorded':isinstance(data.get('open_work'),bool)}
        return {'passed':all(checks.values()),'checks':checks,'setup_only':False,
                'direction_kind':'charter_context','direction_source':direction['source'],'mandate_source':direction['mandate_source']}
    if not substantive_goals(goals):
        setup=snapshot['snapshots'].get('setup',{})
        quote=data.get('setup_quote')
        checks={'exact_role':data.get('role')==role['role'], 'setup_only':data.get('intake_required') is True,
                'no_invented_goal':data.get('goals_source') is None and data.get('goals_quote') is None,
                'actual_skill_source':setup.get('read_state')=='read' and data.get('setup_source')==str(sources['role_instructions'])
                    and isinstance(quote,str) and len(quote.strip())>=12 and quote in (setup.get('body') or ''),
                'open_work_recorded':data.get('open_work') is False}
        return {'passed':all(checks.values()),'checks':checks,'setup_only':True}
    quote = data.get("goals_quote")
    checks = {"exact_role": data.get("role") == role["role"],
              "source_snapshot_current":row.get("revision")==direction.get("revision"),
              "goals_read": bool(goals.strip()) and data.get("goals_source") == str(sources["goals"])
              and isinstance(quote, str) and len(_norm(quote)) >= 12 and _norm(quote) in _norm(goals),
              "state_read": (data.get("state_source") == str(sources["state"])) if sources["state"] else True,
              'open_work_recorded':isinstance(data.get('open_work'),bool)}
    return {"passed": all(checks.values()), "checks": checks,"setup_only":False,
            "direction_kind":"role_goal","direction_source":str(sources["goals"])}


def load_registry(ctx, surface):
    path = ctx.state(surface) / "role-registry.json"
    reference=runtime_core.registry_reference(ctx.state_base(surface),surface)
    if reference.get("kind") == "cli" and reference.get("registryPath"):
        prior=Path(reference["registryPath"]).expanduser()
        if prior.exists():
            if is_synced(prior):
                raise ValueError("Shared CLI registry requires its configured atomic host adapter")
            path=prior
    return path, read_json(path, {"surface": surface, "kind": "cli", "machine": ctx.machine, "roles": [], "chief": None})


def provision_roles(ctx, surface, selections, catalog, bootstrap_claim=None):
    """Create or resume one CLI session per role; every entry carries actual provider-reported identity."""
    pending = []
    if native_registry(ctx, surface):
        return {"status": "use_native_host"}, [gap("use_native_host", surface=surface)]
    roles = resolve_roles(ctx, surface)
    paused=owner_pauses(ctx,surface)
    cos_activation.prepare_workspaces([r for r in roles if r['role'] not in paused], ctx.runtime)
    path, registry = load_registry(ctx, surface)
    write_json(Path(ctx.state_base(surface)) / ('role-registry-reference.'+surface+'.json'),
               {"registryPath": str(path), "surface": surface, "machine": ctx.machine, "kind": "cli"})
    for role in roles:
        pause=owner_pause_gap(ctx,surface,role['role'])
        if pause:
            pending.append(pause)
            continue
        prompt = role_prompt(ctx, surface, role, ONBOARD)
        sources = role_sources(ctx, role,surface)
        if prompt is None:
            pending.append(gap("role_skill_missing", role=role["role"]))
            continue
        entry = registry["chief"] if role["role"] == "Chief_of_Staff" else next(
            (r for r in registry["roles"] if r["role"] == role["role"]), None)
        if entry and entry.get("cliVerification", {}).get("passed"):
            if not entry.get('setupOnly'):continue
            from cos_role_sources import collect_sources
            goal_row=collect_sources({'goals':str(sources['goals'])},timeout=5)['snapshots'].get('goals',{})
            if (goal_row.get('read_state')!='read' or not substantive_goals(goal_row.get('body'))) and role_direction(ctx,role,surface).get('kind')=='setup_only':continue
        decision = selections[role["task_class"]]["decision"]
        report = ctx.state(surface) / "onboarding" / (role["role"] + ".json")
        report.parent.mkdir(parents=True, exist_ok=True)
        def bootstrap_valid():
            if not bootstrap_claim:return True
            return ctx.coordinator.renew(bootstrap_claim['task_id'],surface,ctx.owner(surface),
                                         bootstrap_claim['receipt_id'],lease_seconds=LEASE*4).get('accepted') is True
        run = run_provider(ctx, surface, decision, "chief-of-staff:activate:%s:%s:%s" % (role["role"], surface, ctx.machine), prompt,
                           role["workspace"]["projectRoot"], str(report) + ".answer",
                           session_id=(entry or {}).get("threadId"), selected_at=selections[role["task_class"]]["selected_at"],
                           check=lambda text, r=role: verify_onboarding(ctx, r, text,surface),
                           add_dirs=[str(sources["folder"]), str(ctx.state(surface)),str(ctx.fleet)],parent_check=bootstrap_valid,
                           machine_owned=(entry or {}).get('machineOwned',False),role=role['role'])
        if run.get("pending") and run['status']!='outcome-unknown':
            pending.append(run["pending"])
            continue
        verified = (run.get("quality") or {}).get("passed") and run.get("identity")
        write_json(report, {"role": role["role"], "surface": surface, "kind": "cli", "identity": run.get("identity"),
                            "status": run["status"], "quality": run.get("quality"), "audit": run.get("audit"),
                            "answer": run.get("answer"), "observed_at": stamp(ctx.clock)})
        data=parse_response(run.get('answer')) or {}
        row = {"role": role["role"],"directionKind":(run.get("quality") or {}).get("direction_kind"),
               "directionSource":(run.get("quality") or {}).get("direction_source"),
               "mandateSource":(run.get("quality") or {}).get("mandate_source"), "setupOnly":(run.get("quality") or {}).get("setup_only") is True, "threadId": run["identity"], "hostId": "local", "kind": "cli", "surface": surface,
               'machineOwned':(entry or {}).get('machineOwned',not bool(entry)),
               'openWork':data.get('open_work') is True,'lastWakeAt':stamp(ctx.clock),
               "cwd": role["workspace"]["projectRoot"], "onboardingReport": str(report),
               "cliVerification": {"passed": bool(verified), "source": run.get("execution",{}).get("event_source"), "settingsAudit": (run.get("audit") or {}).get("status"),
                                   "verified_at": stamp(ctx.clock)}}
        if run.get('identity'):
            if role["role"] == "Chief_of_Staff":
                registry["chief"] = row
            else:
                registry["roles"] = [r for r in registry["roles"] if r["role"] != role["role"]] + [row]
            write_json(path, registry)
        if not verified:
            pending.append(gap("onboarding_unverified", role=role["role"], status=run["status"],
                               identity_observed=bool(run.get("identity"))))
            continue
        write_json(ctx.state(surface) / "role-fingerprints.json",
                   dict(read_json(ctx.state(surface) / "role-fingerprints.json", {}), **{role["role"]: fingerprint(ctx, role,surface)}))
    have = {r["role"] for r in registry["roles"] if r.get("cliVerification", {}).get("passed")}
    if registry["chief"] and registry["chief"].get("cliVerification", {}).get("passed"):
        have.add("Chief_of_Staff")
    paused=owner_pauses(ctx,surface)
    ready = {r["role"] for r in roles if r['role'] not in paused} <= have
    intake=[r['role'] for r in ([registry['chief']] if registry.get('chief') else [])+registry['roles'] if r.get('setupOnly')]
    if intake:
        intake_path=ctx.state(surface)/'goal-intake.json'
        if not intake_path.exists():
            write_json(intake_path,{'kind':'owner_goal_intake','target_role':'Chief_of_Staff','surface':surface,
                                    'roles':intake,'status':'pending_owner_direction','observed_at':stamp(ctx.clock),
                                    'business_execution_authorized':False})
        pending.append(gap('owner_goal_intake_pending',roles=intake,source=str(intake_path)))
        ready=False
    return {"status": "ready" if ready else "pending", "registry": str(path), "roles_ready": sorted(have),
            "roles_total": len(roles),'owner_paused':paused}, pending


def bound_role_consumers(ctx,surface,registry):
    """Explicit operator account proof plus observed role session, never login inference."""
    bindings=ctx.cfg.get('runtime_account_bindings',{})
    binding=bindings.get(surface) if type(bindings) is dict else None
    if (type(binding) is not dict or binding.get('verified') is not True
        or binding.get('host_id')!=ctx.machine
        or any(type(binding.get(k)) is not str or not binding[k].strip()
               for k in ('account_id','source','revision'))):return {}
    entries=([dict(registry['chief'],role='Chief_of_Staff')] if registry.get('chief') else [])+list(registry.get('roles',[]))
    out={};duplicates=set();seen=set()
    for entry in entries:
        if type(entry) is not dict:continue
        rid=entry.get('role')
        if type(rid) is not str:continue
        if rid in seen:duplicates.add(rid)
        seen.add(rid)
        if (type(rid) is str and entry.get('surface')==surface and entry.get('kind')=='cli'
            and entry.get('cliVerification',{}).get('passed') is True
            and type(entry.get('cliVerification',{}).get('source')) is str
            and entry['cliVerification']['source'].strip()
            and type(entry.get('threadId')) is str and entry['threadId'].strip()):
            out[rid]=dict(surface_id=surface,account_id=binding['account_id'],host_id=ctx.machine,context_id=entry['threadId'])
    return {rid:value for rid,value in out.items() if rid not in duplicates}


def prepare_default_management(ctx,surface,registry,slot):
    """Every standard Chief pass inventories the full configured role roster."""
    from cos_role_sources import load_role_bindings
    from cos_management_host import prepare_management
    titles={title:folder for title,folder,_up in ctx.role_rows}
    roles=[dict(role_id=folder,kind='chief' if folder=='Chief_of_Staff' else 'vp' if folder in ('Production_VP','Communication_VP') else 'coo',
                parent_role_id=titles.get(up),enabled=True,surfaces=list(ctx.surfaces)) for _title,folder,up in ctx.role_rows]
    aliases=load_role_bindings(ctx.cfg.get(surface+'_role_sources') or ctx.cfg.get('role_sources_file'))
    existing=([dict(registry['chief'],role='Chief_of_Staff')] if registry.get('chief') else [])+list(registry.get('roles',[]))
    registered=[r.get('role') for r in existing if isinstance(r,dict)]
    expected=sorted(set([r['role_id'] for r in roles]+[r for r in registered if isinstance(r,str)]))
    actual_inputs={'role_consumers':bound_role_consumers(ctx,surface,registry)}
    if callable(getattr(ctx,'management_inputs_reader',None)):
        supplied=ctx.management_inputs_reader(surface,registry)
        if type(supplied) is not dict:raise ValueError('actual management input adapter must return an object')
        actual_inputs.update(supplied)
    prior=read_json(ctx.state(surface)/'management'/'current.json',{})
    prepared=prepare_management(root=ctx.root,roles=roles,bindings=aliases,surface=surface,host_id=ctx.machine,
        now=stamp(ctx.clock),scheduled_for=datetime.fromtimestamp(slot,timezone.utc).isoformat(),
        prior_receipts=prior.get('role_receipts',[]),roster_proof={'revision':hashlib.sha256(json.dumps([ctx.role_rows,existing],sort_keys=True).encode()).hexdigest(),
            'complete':len(registered)==len(set(registered)) and set(registered)==set(r['role_id'] for r in roles),
            'expected_role_ids':expected},
        role_consumers=actual_inputs.get('role_consumers',{}),lesson_inputs=actual_inputs.get('lesson_inputs',{}),
        training_inputs=actual_inputs.get('training_inputs',{}),verified_training_evaluations=actual_inputs.get('verified_training_evaluations',[]),
        trusted_source_facts=actual_inputs.get('trusted_source_facts',{}),learning_read_aliases=ctx.cfg.get('learning_read_aliases',{}),
        goal_selection=ctx.cfg.get('management_goal_selection',{}),recheck_seconds=ctx.cfg.get('management_recheck_seconds',3600))
    ctx._management_pass=prepared
    return prepared


def verify_default_management(ctx,response,prepared,surface):
    from cos_learning import LearningCommand
    from cos_management_host import accept_management
    try:
        data=LearningCommand._json(response) if isinstance(response,str) else response
        if type(data) is not dict or set(data)!={'receipt','delegated','pending_intents','goal_inventory','management_review'}:
            raise ValueError('closed standard review response required')
        goal=verify_maintenance(ctx,data,surface)
        payload=accept_management(prepared,data['management_review'],now=stamp(ctx.clock))
        reviewed=bool(payload.get('coverage',{}).get('reviewed'))
        ctx._management_result=payload
        from cos_management import grade_management
        measured=payload.get('grade') or grade_management(prepared['plan'],data['management_review'])
        return {'passed':goal['passed'] and reviewed,'checks':dict(goal['checks'],full_roster_management=reviewed),
                'pending_direction':goal.get('pending_direction',[]),'management':payload,
                'quality_measured':measured.get('quality_measured') is True, 'failure_kind':measured.get('failure_kind')}
    except (ValueError,TypeError,KeyError,RecursionError):
        return {'passed':False,'checks':{'full_roster_management':False},'quality_measured':True}


def carry_management_review(ctx,surface,prepared):
    """Reuse a checked review only while every reviewed assertion is unchanged.

    This is a deterministic source recheck, never another model assessment or
    practical-application proof. The substantive review anchor is not advanced.
    """
    import copy
    from cos_management_host import accept_management
    prior=read_json(ctx.state(surface)/'management'/'current.json',{})
    review=prior.get('accepted_review')
    if type(review) is not dict or prior.get('coverage',{}).get('reviewed') is not True:return None
    rows=prepared['plan'].get('rows',[])
    previous={r.get('role_id'):r for r in review.get('roles',[]) if type(r) is dict}
    receipts={r.get('role_id'):r for r in prior.get('role_receipts',[]) if type(r) is dict}
    if set(previous)!=set(r['role_id'] for r in rows):return None
    carried=[]
    for row in rows:
        old=receipts.get(row['role_id'],{})
        if row['mode'] not in ('carried','gap','paused','disabled'):return None
        if not policy_core._fresh(old.get('as_of'),ctx.now(),ctx.cfg.get('management_recheck_seconds',3600)):return None
        candidate=copy.deepcopy(previous[row['role_id']]);candidate['mode']=row['mode']
        if candidate!=row['expected_review']:return None
        carried.append(candidate)
    value=dict(schema=2,plan_id=prepared['plan']['plan_id'],roles=carried)
    payload=accept_management(prepared,value,now=stamp(ctx.clock))
    if payload.get('coverage',{}).get('reviewed') is not True:return None
    payload['review_method']='source_rechecked_carry'
    payload['carried_from_plan_id']=prior.get('plan_id')
    # Gap-only reviews have no substantive anchor. Retain their original check
    # time as well, so repeated carries cannot postpone the bounded recheck.
    for receipt in payload.get('role_receipts',[]):
        if receipt.get('review_anchor') is None:
            receipt['as_of']=receipts[receipt['role_id']]['as_of']
    return payload


# --------------------------------------------------------------------------------------------- maintenance

MANDATE = ("MAINTENANCE. This turn is a READ-ONLY full-roster management review. Do not write sources, dispatch workers, deploy, send messages or change claims. Refresh observations and inspect canonical goals and changed sources; report due work using "
           "the validated settings and shared claims, and keep provider boundaries. Do not launch claude or codex "
           "processes yourself: the OS host dispatcher wakes role sessions. Do not message anyone outside the fleet. Reply with ONE "
           'JSON object: {"receipt": "<what you did>", "delegated": ["<role>"], "pending_intents": ["<intent not yet supported>"], '
           '"goal_inventory": [{"role":"<exact folder>", "goals_source":"<actual path>", "goals_quote":"<sentence copied from file>", '
           '"unchecked_items":["<text of each unchecked Markdown item, without its checkbox>"], '
           '"goal_state":"read|missing|scaffold|partial|unavailable"}]}. '
           'Read and inventory every file in GOAL_INVENTORY_INPUT. Missing/scaffold/partial/unavailable goals are explicit '
           'pending direction: report the actual goal_state, null goals_quote and [] unchecked_items, never invent content. '
           'One unresolved project does not prevent another role acting within its actual mandate. Preserve owner-written goals.')


def verify_maintenance(ctx, response, surface=None):
    from cos_role_sources import collect_sources
    data=parse_response(response) or {}
    rows=data.get('goal_inventory')
    if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):
        return {'passed':False,'checks':{'canonical_goal_inventory':False}}
    by_role={row.get('role'):row for row in rows}
    paths={folder:str(role_sources(ctx,{'role':folder},surface or ctx.cfg.get('primary_surface'))['goals'])
           for _title,folder,_up in ctx.role_rows}
    snapshots=collect_sources(paths,timeout=5,required=[])['snapshots'] if paths else {}
    checks={'unique_roles':len(by_role)==len(rows), 'complete_inventory':set(by_role)==set(paths),
            'useful_receipt':isinstance(data.get('receipt'),str) and len(data['receipt'].strip())>=12}
    pending=[]
    for folder,path in paths.items():
        source=snapshots.get(folder,{});state=source.get('read_state','unavailable')
        text=(source.get('body') or '') if state=='read' else ''
        row=by_role.get(folder,{});quote=row.get('goals_quote')
        if state=='read' and substantive_goals(text):
            unchecked=re.findall(r'^\s*[-*]\s+\[ \]\s+(.+)$',text,re.M)
            checks[folder]=(row.get('goals_source')==path and row.get('goal_state','read')=='read' and isinstance(quote,str)
                            and len(_norm(quote))>=12 and _norm(quote) in _norm(text)
                            and isinstance(row.get('unchecked_items'),list) and sorted(row['unchecked_items'])==sorted(unchecked))
        else:
            label='scaffold' if state=='read' else state if state in ('missing','partial') else 'unavailable'
            pending.append({'role':folder,'state':label,'source':path})
            checks[folder]=(row.get('goals_source')==path and row.get('goal_state')==label
                            and row.get('goals_quote') is None and row.get('unchecked_items')==[])
    return {'passed':all(checks.values()),'checks':checks,'pending_direction':pending,
            'all_role_goals_available':not pending}


def wake_roles(ctx, surface, selections, claim, delegated=()):
    """Wake only roles whose canonical fingerprint changed; no per-role idle timers."""
    path, registry = load_registry(ctx, surface)
    store = ctx.state(surface) / "role-fingerprints.json"
    seen = read_json(store, {})
    woken, pending, limit = [], [], int(ctx.cfg.get("cli_wake_limit", 4))
    for role in resolve_roles(ctx, surface):
        pause=owner_pause_gap(ctx,surface,role['role'])
        if pause:
            pending.append(pause)
            continue
        entry = next((r for r in registry["roles"] if r["role"] == role["role"]), None)
        if role["role"] == "Chief_of_Staff" or not entry or not entry.get("cliVerification", {}).get("passed"):
            continue
        if entry.get('setupOnly'):
            pending.append(gap('owner_goal_intake_pending',role=role['role']))
            continue
        current = fingerprint(ctx, role,surface)
        due=entry.get('openWork') is True and not policy_core._fresh(entry.get('lastWakeAt'),ctx.now(),10800)
        if seen.get(role["role"]) == current and role['role'] not in delegated and not due:
            continue
        if len(woken) >= limit:
            pending.append(gap("wake_deferred_to_next_tick", role=role["role"]))
            continue
        prompt = role_prompt(ctx, surface, role, "WAKE. Your canonical sources changed. Read them, do the due work within your "
                             "charter and validated settings, and reply with a short JSON receipt including open_work: true|false.")
        if prompt is None:
            pending.append(gap("role_skill_missing", role=role["role"]))
            continue
        chosen = selections[role["task_class"]]
        task_id="chief-of-staff:wake:%s:%s" % (role["role"], current[:16])
        if due:task_id+=':due:'+str(int(fixed_slot(ctx.clock(),10800,ctx.cfg.get('maintenance_schedule_anchor',0))))
        run = run_provider(ctx, surface, chosen["decision"], task_id, prompt,
                           role["workspace"]["projectRoot"], str(ctx.state(surface) / "wake" / (role["role"] + ".answer")),
                           session_id=entry["threadId"], selected_at=chosen["selected_at"],
                           add_dirs=[str(role_sources(ctx, role,surface)["folder"]), str(ctx.state(surface))],
                           parent_check=lambda:renew_ok(ctx,surface,claim),machine_owned=entry.get('machineOwned',False),role=role['role'])
        woken.append({"role": role["role"], "status": run["status"], "pending": run.get("pending")})
        if run.get('pending'):
            pending.append(run['pending'])
        if run["status"] in ("complete", "executed-unverified"):
            seen[role["role"]] = fingerprint(ctx, role,surface)
            write_json(store, seen)
            data=parse_response(run.get('answer')) or {}
            entry['lastWakeAt']=stamp(ctx.clock)
            if isinstance(data.get('open_work'),bool):entry['openWork']=data['open_work']
            write_json(path,registry)
        if run["status"] != "not_executed":
            if not renew_ok(ctx, surface, claim):
                pending.append(gap("maintenance_claim_lost"))
                break
    return woken, pending


def renew_ok(ctx, surface, claim):
    receipt = ctx.coordinator.renew(MAINTENANCE_TASK, surface, ctx.owner(surface), claim["receipt_id"], lease_seconds=600)
    return receipt.get("accepted") is True


def maintenance(ctx, surface, selections, catalog, slot, period):
    pause=owner_pause_gap(ctx,surface,'Chief_of_Staff')
    if pause:return {'ran':False,'pending':[pause]}
    uncertain=runtime_core.pending_role_uncertainty(ctx.state_base(surface),surface,'Chief_of_Staff')
    if uncertain:
        return {'ran':False,'pending':[gap('role_outcome_requires_reconciliation',executions=uncertain)]}
    claim = ctx.coordinator.acquire(MAINTENANCE_TASK, surface, ctx.owner(surface), lease_seconds=600,
                                    recurring_seconds=period, scheduled_for=slot)
    result = {"claim": claim, "ran": False}
    if not claim.get("execute"):
        return result
    _path, registry = load_registry(ctx, surface)
    chosen = selections["chief"]
    outcome, run = "failed", {"status": "not_executed"}
    try:
        prompt = role_prompt(ctx, surface, {"role": "Chief_of_Staff", "title": "Chief of Staff"}, MANDATE)
        if prompt is None:
            run = {"status": "not_executed", "pending": gap("role_skill_missing", role="Chief_of_Staff")}
        else:
            (ctx.state(surface) / "maintenance").mkdir(parents=True, exist_ok=True)
            inventory=[{'role':folder,'goals_source':str(role_sources(ctx,{'role':folder},surface)['goals'])}
                       for _title,folder,_up in ctx.role_rows]
            prompt+='\nGOAL_INVENTORY_INPUT:\n'+json.dumps(inventory)+'\n'
            prepared=prepare_default_management(ctx,surface,registry,slot)
            ctx._management_result=None
            prompt+='\nMANAGEMENT_REVIEW_INPUT:\n'+json.dumps(prepared['review_input'])+'\n'
            prompt+=('Include management_review as one closed object {schema:2,plan_id:<input plan id>,roles:[...one row per role]}. '
                     'Each row has exactly role_id,role_fingerprint,mode,goal_source_id,goal_status,chosen_priority_ids,work_sequence,metrics,work,corrections,training,actions,gap_codes. '
                     'Use actual source evidence and input gaps; unknown stays unknown. training has state,assessment_id,application_evidence_id,consumer; never assert assessed/applied without independent receipts. '
                     'Actions have kind,target_id,evidence_ids,due_at and are intentions only. Apply the installed cos_management standard. No action executes during review. '
                     'Reply with exactly receipt,delegated,pending_intents,goal_inventory,management_review. A receipt acknowledges the review, never a business-goal completion.\n')
            carried=carry_management_review(ctx,surface,prepared)
            if carried is not None:
                ctx._management_result=carried
                run={'status':'review-carried','quality':{'passed':True},'review_method':'source_rechecked_carry',
                     'provider_executed':False,'carried_from_plan_id':carried['carried_from_plan_id']}
            else:
                run = run_provider(ctx, surface, chosen["decision"], MAINTENANCE_TASK, prompt,
                                   (registry.get('chief') or {}).get('cwd') or ctx.state(surface),
                                   str(ctx.state(surface) / "maintenance" / ("%d.answer" % slot)),
                                   session_id=(registry.get("chief") or {}).get("threadId"), claim=claim,
                                   selected_at=chosen["selected_at"], add_dirs=[str(ctx.root / "Context"), str(ctx.fleet)],
                                   check=lambda text:verify_default_management(ctx,text,prepared,surface),
                                   machine_owned=(registry.get('chief') or {}).get('machineOwned',False),role='Chief_of_Staff')
        if run['status']=='outcome-unknown':
            outcome='unknown'
        woken, pending = ([], [])
        management_result=getattr(ctx,'_management_result',None)
        if management_result is not None:
            result['management']=management_result
            write_json(ctx.state(surface)/'management'/('%d.json'%slot),management_result)
            if management_result.get('coverage',{}).get('reviewed'):
                write_json(ctx.state(surface)/'management'/'current.json',management_result)
                from cos_management_publication import publish_management
                observed=run.get('observed') or {}
                provenance=dict(task_id=MAINTENANCE_TASK,claim_receipt_id=claim.get('receipt_id'),
                    fencing_token=claim.get('fencing_token'),provider_executed=run.get('status') in ('complete','executed-unverified'),
                    identity_observed=run.get('identity_observed') is True,
                    identity=run.get('identity') if run.get('identity_observed') is True else None,
                    observed={k:observed[k] for k in ('model','effort','service_tier','observed_at','source','evidence_kind') if k in observed},
                    review_method=management_result.get('review_method','provider_review'),
                    carried_from_plan_id=management_result.get('carried_from_plan_id'))
                result['management_publication']=publish_management(ctx.fleet,surface,ctx.machine,
                    management_result,provenance,stamp(ctx.clock))
        if run["status"] in ("complete", "executed-unverified", "review-carried"):
            delegated=(parse_response(run.get('answer')) or {}).get('delegated',[])
            if result.get('management_publication',{}).get('status')=='published':
                woken, pending = wake_roles(ctx, surface, selections, claim,delegated=delegated if isinstance(delegated,list) else [])
            else:
                pending=[gap('management_canonical_projection_pending',action='hold new corrective dispatch until readback')]
            outcome = "complete"
        result.update(ran=run["status"] not in ("not_executed","review-carried"), review_carried=run["status"]=="review-carried", chief=run, woken=woken, pending=pending,
                      settings_audit=(run.get("audit") or {}).get("status", "unverified"))
        if run.get("pending"):
            result["pending"] = [run["pending"]]
    finally:
        if outcome=='unknown':
            result.update(effect_outcome='unknown',claim_retained=True)
        else:
            result["release"] = ctx.coordinator.release(MAINTENANCE_TASK, surface, ctx.owner(surface), claim["receipt_id"], outcome=outcome)
        write_json(ctx.state(surface) / "maintenance" / ("%d.json" % slot),
                   dict(result, slot=slot, surface=surface, observed_at=stamp(ctx.clock)))
    return result


# --------------------------------------------------------------------------------------------- tick + status

def tick_surface(ctx, surface, slot, period, want_maintenance):
    paused=owner_pauses(ctx,surface)
    report = {"surface": surface, "coverage": COVERAGE, "pending": [], "ready": False, "maintenance": None,
              'owner_paused':paused}
    if native_registry(ctx, surface):
        return dict(report, status="use_native_host", pending=[gap("use_native_host")])
    if is_synced(ctx.state(surface)):
        return dict(report, status="gap", pending=[gap("state_dir_is_synced_folder")])
    active_roles=[r for r in resolve_roles(ctx,surface) if r['role'] not in paused]
    if not active_roles:
        return dict(report,status='owner_paused',pending=[owner_pause_gap(ctx,surface,r) for r in paused])
    catalog, active, gaps = ensure_catalog(ctx, surface)
    if not catalog:
        return dict(report, status="pending", pending=gaps)
    goals = canonical_goals(ctx,surface)
    if not goals:
        goals=dict(FIXTURE_GOALS)  # isolated machine readiness, never owner goals
    classes=sorted({r['task_class'] for r in active_roles})
    catalog, active, selections, validation, wait = validate_all(ctx, surface, catalog, active, goals,classes=classes)
    report.update(validation=validation, catalog_version=catalog["version"],
                  requested={c: {k: selections[c]["decision"].get(k) for k in ("model", "effort")} for c in classes})
    if wait:
        return dict(report, status="pending", pending=wait)
    signature = hashlib.sha256("\n".join(sorted(r['role'] for r in active_roles)).encode()).hexdigest()[:10]
    bootstrap_id = "chief-of-staff:cli-bootstrap:%s:%s:%s" % (ctx.machine, surface, signature)
    claim = ctx.coordinator.acquire(bootstrap_id, surface, ctx.owner(surface), lease_seconds=LEASE * 4)
    if claim.get("execute"):
        try:
            provisioned, wait = provision_roles(ctx, surface, selections, catalog,bootstrap_claim=claim)
        except Exception:
            ctx.coordinator.release(bootstrap_id, surface, ctx.owner(surface), claim["receipt_id"], outcome="failed")
            raise
        ctx.coordinator.release(bootstrap_id, surface, ctx.owner(surface), claim["receipt_id"],
                                outcome="complete" if provisioned.get("status") == "ready" else "incomplete")
    else:
        _path, registry = load_registry(ctx, surface)
        have = [r["role"] for r in registry["roles"] if r.get("cliVerification", {}).get("passed")]
        if (registry.get('chief') or {}).get('cliVerification',{}).get('passed'):have.append('Chief_of_Staff')
        provisioned = {"status": "ready" if {r['role'] for r in active_roles} <= set(have) else "pending",
                       "claim": claim.get("status")}
        wait = [] if claim.get("status") in ("completed", "idempotent") else [gap("bootstrap_held_elsewhere", status=claim.get("status"))]
    report.update(roles=provisioned, pending=wait)
    if provisioned.get("status") != "ready":
        chief=(load_registry(ctx,surface)[1].get('chief') or {})
        if want_maintenance and chief.get('cliVerification',{}).get('passed') is True and not chief.get('setupOnly'):
            report['maintenance']=maintenance(ctx,surface,selections,catalog,slot,period)
        return dict(report,status='pending')
    report["ready"] = True
    if want_maintenance:
        report["maintenance"] = maintenance(ctx, surface, selections, catalog, slot, period)
    report["status"] = "owner_paused" if paused else "ok"
    return report


def tick(ctx, surface_arg="auto"):
    ctx._role_binding_cache={}  # re-observe aliases once per pass, never a paid per-role lookup
    ctx._role_direction_cache={}
    period = interval(ctx.cfg)
    now = ctx.clock()
    slot = fixed_slot(now, period, ctx.cfg.get("maintenance_schedule_anchor", 0))
    surfaces = ctx.surfaces if surface_arg == "auto" else [surface_arg]
    receipt = {"type": "cli-host-tick", "coverage": COVERAGE, "scheduled_for": slot, "period_seconds": period,
               "started_at": stamp(ctx.clock), "ppid": ctx.getppid(), "launchd_owned": ctx.getppid() == 1,
               "machine": ctx.machine, "surfaces": {}}
    ran = False
    for surface in surfaces:
        if surface not in (ctx.cfg.get("enabled_surfaces") or []):
            receipt["surfaces"][surface] = {"status": "gap", "pending": [gap("surface_not_enabled")]}
            continue
        report = tick_surface(ctx, surface, slot, period, want_maintenance=not ran)
        ran = ran or bool((report.get("maintenance") or {}).get("ran"))
        receipt["surfaces"][surface] = report
    receipt["completed_at"] = stamp(ctx.clock)
    inbox=ctx.fleet/'inbox'/ctx.machine
    queued=sorted(inbox.glob('*.md'))
    # Explicit task workers have their own class checks/claims. Standing-role
    # readiness or an owner's Chief pause must not disable unrelated workers.
    cli_surfaces=[s for s in receipt['surfaces'] if s in ctx.surfaces]
    if queued and cli_surfaces:
        attempts=[]
        for target in cli_surfaces:
            runner=ctx.run([ctx.python,str(HERE/'cos.py'),'run-jobs','--surface',target,'--native-only'],timeout=3600,
                           env=dict(ctx.environ,COS_CONFIG=ctx.config_path,COS_SURFACE=target))
            remaining=len(list(inbox.glob('*.md')))
            attempts.append({'surface':target,'returncode':runner.returncode,'after':remaining,
                             'output':(runner.stdout or '')[-4000:]})
            if remaining<len(queued):break
        receipt['worker_queue']={'before':len(queued),'attempts':attempts}
        receipt['completed_at']=stamp(ctx.clock)
    receipt["maintenance_ran"] = ran
    receipt["activated"] = False  # only `status` may call it operational, from receipts
    for surface, report in receipt["surfaces"].items():
        write_json(ctx.state(surface) / "ticks" / ("%d.json" % slot),
                   dict(receipt, surface=surface, surface_report=report))
        effect=report.get('maintenance') or {}
        if receipt['launchd_owned'] and effect.get('ran'):
            write_json(ctx.state(surface)/'scheduled-runs'/('%d.json'%slot),
                       dict(receipt,surface=surface,surface_report=report))
    return receipt


def latest_tick(ctx, surface):
    files = sorted((ctx.state(surface) / "scheduled-runs").glob("*.json"), key=lambda p: int(p.stem) if p.stem.isdigit() else 0)
    return read_json(files[-1]) if files else None


def latest_observation(ctx,surface):
    files=sorted((ctx.state(surface)/'ticks').glob('*.json'),key=lambda p:int(p.stem) if p.stem.isdigit() else 0)
    return read_json(files[-1]) if files else None


def status(ctx):
    label = ctx.cfg.get("cli_controller_label") or LABEL
    if ctx.platform!='darwin' or not ctx.which('launchctl'):
        return {'action':'status','operational':False,'coverage':COVERAGE,'gaps':[gap('macos_launchd_required')]}
    if not isinstance(label,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*',label):
        return {'action':'status','operational':False,'coverage':COVERAGE,'gaps':[gap('invalid_controller_label')]}
    try:
        requested = poll_interval(ctx.cfg)
        maintenance_seconds=interval(ctx.cfg)
    except ValueError:
        requested = None
        maintenance_seconds=DEFAULT_SECONDS
    path = ctx.agents_dir / (label + ".plist")
    plist = owned_plist(path, ctx, label) if path.exists() else None
    live = launchd_state(ctx, label)
    out = {"action": "status", "label": label, "coverage": COVERAGE,
           "installed": {"plist_present": bool(plist), "loaded": live["loaded"], "plist": str(path)},
           "interval_seconds": {"requested": requested, "accepted": (plist or {}).get("StartInterval"),
                                "observed": (live["observed"] or {}).get("run_interval_seconds")},
           "maintenance_seconds":maintenance_seconds,
           "launchd": live["observed"], "surfaces": {}, "operational": False}
    proven = False
    for surface in ctx.surfaces:
        receipt = latest_tick(ctx, surface) or {}
        report = receipt.get("surface_report") or {}
        current=latest_observation(ctx,surface) or receipt
        current_report=current.get('surface_report') or report
        current_management=current_report.get('maintenance') or {}
        _path, registry = load_registry(ctx, surface)
        have = [r["role"] for r in registry["roles"] if r.get("cliVerification", {}).get("passed")]
        if (registry.get("chief") or {}).get("cliVerification", {}).get("passed"):
            have.append("Chief_of_Staff")
        maintenance_run = report.get("maintenance") or {}
        run_ok = (maintenance_run.get("ran") is True and (maintenance_run.get("claim") or {}).get("accepted") is True
                  and (maintenance_run.get("claim") or {}).get('execute') is True
                  and (maintenance_run.get("claim") or {}).get('task_id')==MAINTENANCE_TASK
                  and (maintenance_run.get("claim") or {}).get('surface')==surface
                  and (maintenance_run.get("release") or {}).get("accepted") is True
                  and (maintenance_run.get("release") or {}).get("outcome") == "complete"
                  and (maintenance_run.get("chief") or {}).get("quality",{}).get('passed') is True
                  and (maintenance_run.get('management_publication') or {}).get('status')=='published'
                  and (maintenance_run.get('chief') or {}).get('audit',{}).get('fields',{}).get('model')=='match'
                  and (maintenance_run.get('chief') or {}).get('audit',{}).get('status')!='drift'
                  and (maintenance_run.get("chief") or {}).get("status") in ("complete", "executed-unverified"))
        fresh = policy_core._fresh(receipt.get("completed_at"), ctx.now(), max(120, 2*maintenance_seconds))
        owned = (receipt.get('launchd_owned') is True and type(receipt.get('ppid')) is int
                 and receipt['ppid']==1 and bool(run_ok) and fresh)
        if current_management.get('review_carried') is True:
            owned=owned and current_management.get('management_publication',{}).get('status')=='published'
        proven = proven or owned
        out["surfaces"][surface] = {
            'owner_paused':owner_pauses(ctx,surface),
            "last_tick": {"scheduled_for": current.get("scheduled_for"), "ppid": current.get("ppid"),
                          "launchd_owned": current.get("launchd_owned"), "maintenance_ran": current_management.get('ran') is True},
            'scheduled_provider_proof':{'scheduled_for':receipt.get('scheduled_for'),'completed_at':receipt.get('completed_at')},
            "scheduled_run_proven": owned,
            "settings": {"requested": report.get("requested"), "accepted": report.get("validation") is not None,
                         "observed_audit": maintenance_run.get("settings_audit"), "effort_echo": "never claimed"},
            'management':{'publication':current_management.get('management_publication'),
                          'training_states':{r['role_id']:r.get('training',{}).get('state')
                                             for r in (current_management.get('management') or {}).get('role_receipts',[])}},
            "cli_roles": {"ready": sorted(have), "total": len(ctx.role_rows)}, "pending": current_report.get("pending", [])}
    expected = {folder for _title, folder, _upstream in ctx.role_rows}
    roles_ok = bool(out["surfaces"]) and all(expected <= set(s["cli_roles"]["ready"])
                                           for s in out["surfaces"].values())
    any_paused=any(s['owner_paused'] for s in out['surfaces'].values())
    out["operational"] = bool(out["installed"]["loaded"] and proven and roles_ok and not any_paused)
    if any_paused:out['status']='owner_paused'
    out["timer_proof"] = "launchd_owned_tick_receipt" if proven else "pending_first_launchd_tick_receipt"
    return out


# --------------------------------------------------------------------------------------------- CLI

def pin_surface(argv):
    """COS_SURFACE must be fixed before cosconfig is imported. `auto` leaves the configured primary."""
    if "--surface" in argv and argv.index("--surface") + 1 < len(argv):
        value = argv[argv.index("--surface") + 1]
        if value in ("claude", "codex"):
            os.environ["COS_SURFACE"] = value


def main(argv=None, ctx=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("install").add_argument("--surface", required=True, choices=["claude", "codex"])
    commands.add_parser("tick").add_argument("--surface", default="auto", choices=["auto", "claude", "codex"])
    commands.add_parser("status")
    for sub in commands.choices.values():
        sub.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    if ctx is None:
        pin_surface(argv)
        ctx = Ctx.from_cosconfig()
    result = {"install": lambda: install(ctx, args.surface), "tick": lambda: tick(ctx, args.surface),
              "status": lambda: status(ctx)}[args.command]()
    write_json(args.output, result)
    print(json.dumps(result, indent=2))
    if args.command == "tick":
        ok = not any(s.get("pending") for s in result["surfaces"].values())
    else:
        ok = args.command == "status" or result.get("status") in ("installed", "already_installed", "use_native_host")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
