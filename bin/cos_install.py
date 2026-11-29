#!/usr/bin/env python3
"""Install a local runtime from a repository or bundled edition, without another AI installation.

This installs files and initializes records only. Native chats, permissions, hooks and
schedules are configured and verified by the selected surface's adapter.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

sys.dont_write_bytecode = True
import cosconfig as C

MARKER = ".managed-by-chief-of-staff"
FOLDERS = ("bin", "templates", "docs", "skills", "agents", "assets", "launchd", "hooks")
FILES = ("VERSION", "LICENSE", "config.example.yaml", "install.sh")


def copy_runtime(source, target):
    """Replace only a runtime this installer owns; never install a dependency symlink."""
    source, target = source.resolve(), target.absolute()
    if source == target.resolve():
        return
    if target.is_symlink() or (target.exists() and not (target / MARKER).is_file()):
        raise ValueError("runtime destination exists and is not owned by Chief of Staff: " + str(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".runtime-", dir=target.parent))
    backup = target.with_name(target.name + ".previous")
    try:
        for folder in FOLDERS:
            if (source / folder).is_dir():
                shutil.copytree(source / folder, stage / folder,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
        for name in FILES:
            if (source / name).is_file():
                shutil.copy2(source / name, stage / name)
        if (source / "chatgpt/skills").is_dir():
            shutil.copytree(source / "chatgpt/skills", stage / "chatgpt/skills")
        for required in ("bin/cos.py", "bin/cosconfig.py", "templates/COO_CHARTER.md", "chatgpt/skills/chief-of-staff/SKILL.md", "VERSION"):
            if not (stage / required).is_file():
                raise ValueError("local runtime bundle is incomplete: " + required)
        (stage / MARKER).write_text("Chief of Staff local runtime\n", encoding="utf-8")
        if backup.exists():
            raise ValueError("previous runtime backup exists; inspect it before updating: " + str(backup))
        if target.exists():
            target.rename(backup)
        try:
            stage.rename(target)
        except Exception:
            if backup.exists():
                backup.rename(target)
            raise
        if backup.exists():
            shutil.rmtree(backup)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def append_setting(text, key, value):
    import re
    if re.search(r"^" + re.escape(key) + r"\s*:", text, re.M):
        return text
    return text.rstrip() + "\n" + key + ": " + json.dumps(value, ensure_ascii=False) + "\n"


def replace_setting(text, key, value):
    import re
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if re.match(r"^" + re.escape(key) + r"[ \t]*:", line):
            end, comments = index + 1, []
            while end < len(lines):
                candidate = lines[end]
                if not candidate.strip() or candidate.lstrip().startswith("#"):
                    comments.append(candidate)
                elif candidate.startswith((" ", "\t", "- ", "-\t")):
                    pass
                else:
                    break
                end += 1
            return "".join(lines[:index] + [key + ": " + json.dumps(value, ensure_ascii=False) + "\n"]
                           + comments + lines[end:])
    return append_setting(text, key, value)


def configuration(args, target):
    """Copy legacy configuration verbatim before adding only missing runtime metadata."""
    if target.is_file():
        cfg = C.load(str(target))
        if args.primary_surface and args.primary_surface != cfg["primary_surface"]:
            raise ValueError("existing primary_surface is preserved; change it through cos runtime prefer with a verified routing basis")
        enabled = args.enabled_surfaces or list(dict.fromkeys(cfg["enabled_surfaces"] + [args.surface]))
        if not set(cfg["enabled_surfaces"]).issubset(enabled) or cfg["primary_surface"] not in enabled:
            raise ValueError("installation can add a surface, not remove an existing surface or primary")
        if enabled != cfg["enabled_surfaces"]:
            text = replace_setting(target.read_text(encoding="utf-8"), "enabled_surfaces", enabled)
            backup = target.with_name(target.name + ".bak-install-" + uuid.uuid4().hex[:12])
            shutil.copy2(target, backup)
            fd, temporary = tempfile.mkstemp(prefix=".config-", dir=target.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(text)
                C.load(temporary)
                os.replace(temporary, target)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            return "added surface; previous configuration backed up"
        return "kept"
    legacy = Path.home() / ".claude/cos-config.yaml"
    if legacy.is_file() and target.absolute() != legacy.absolute():
        text = legacy.read_text(encoding="utf-8")
        old = C.load(str(legacy))
        enabled = args.enabled_surfaces or list(dict.fromkeys(old["enabled_surfaces"] + [args.surface]))
        primary = args.primary_surface or old["primary_surface"]
        # Existing fields are never silently changed during migration.
        if "primary_surface:" in text and primary != old["primary_surface"]:
            raise ValueError("legacy primary selection conflicts with requested primary; migrate without changing it first")
        if not set(old["enabled_surfaces"]).issubset(enabled) or primary not in enabled or args.surface not in enabled:
            raise ValueError("migration cannot remove an enabled surface or primary")
        text = append_setting(text, "primary_surface", primary)
        text = replace_setting(text, "enabled_surfaces", enabled)
        text = append_setting(text, "claude_state_dir", old.get("claude_state_dir") or old.get("state_dir") or "~/.claude/needs-input")
        text = append_setting(text, "overlay_dir", old["overlay_dir"])
        status = "migrated legacy configuration; original preserved"
    else:
        primary = args.primary_surface or args.surface
        enabled = args.enabled_surfaces or [args.surface]
        if primary not in enabled or args.surface not in enabled:
            raise ValueError("primary and installing surface must both be enabled")
        data = {
            "owner_name": args.owner, "data_root": args.data_root or "~/ChiefOfStaff",
            "projects": [p.strip() for p in args.projects.split(",") if p.strip()],
            "fleet_mode": "single", "fleet_dir": "", "primary_surface": primary,
            "enabled_surfaces": enabled, "overlay_dir": str(Path(C.neutral_dir()) / "overlay"),
            "codex_organization_mode": "native", "plugin_maintenance_role":"Chief_of_Staff_Plugin",
        }
        if args.runtime_dir:
            data["runtime_dir"] = os.path.abspath(os.path.expanduser(args.runtime_dir))
        text = "# Shared configuration; native adapters keep their own execution state.\n" + "".join(
            key + ": " + json.dumps(value, ensure_ascii=False) + "\n" for key, value in data.items())
        status = "created"
    target.parent.mkdir(parents=True, exist_ok=True)
    # Validate before publishing. O_EXCL protects a concurrent first installation.
    fd, temporary = tempfile.mkstemp(prefix=".config-", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        C.load(temporary)
        os.link(temporary, target)
    finally:
        os.unlink(temporary)
    return status


def managed_cache_root(path):
    """Recognize the exact legacy plugin-cache layout, never an arbitrary checkout."""
    try:
        resolved = path.resolve(strict=True)
        cache = (Path.home() / '.claude/plugins/cache').resolve()
        parts = resolved.relative_to(cache).parts
        if len(parts) != 3 or parts[1] != 'chief-of-staff':
            return False
        manifest = json.loads((resolved / '.claude-plugin/plugin.json').read_text())
        return (type(manifest) is dict and manifest.get('name') == 'chief-of-staff' and manifest.get('version') == parts[2]
                and (resolved / 'bin/cos.py').is_file())
    except (OSError, ValueError, TypeError, RuntimeError):
        return False


def entrypoint(link, target, legacy=False):
    """Atomically replace only an identified managed symlink; preserve custom entries."""
    status = 'preserved_custom'
    if not os.path.lexists(link):
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
        status = 'created'
    elif link.is_symlink():
        original = os.readlink(link)
        before = link.lstat()
        try:
            resolved = link.resolve()
        except (OSError, RuntimeError):
            return {'path': str(link), 'effectivePath': None, 'status': 'preserved_custom'}
        if resolved == target.resolve():
            status = 'current'
        elif legacy and (managed_cache_root(resolved) or
                         (resolved.name == 'cos.py' and resolved.parent.name == 'bin'
                          and managed_cache_root(resolved.parent.parent))):
            temporary = link.with_name('.' + link.name + '.migrate-' + uuid.uuid4().hex)
            try:
                temporary.symlink_to(target)
                after = link.lstat()
                if (before.st_dev, before.st_ino, original) != (after.st_dev, after.st_ino, os.readlink(link)):
                    raise ValueError('entrypoint changed concurrently and was preserved: ' + str(link))
                os.replace(temporary, link)
                status = 'migrated_managed_legacy'
            finally:
                if os.path.lexists(temporary):
                    temporary.unlink()
    try:
        effective = str(link.resolve())
    except (OSError, RuntimeError):
        effective = None
    return {'path': str(link), 'effectivePath': effective, 'status': status}


def provider_links(surface, runtime):
    """Expose native entrypoints, migrating only the validated managed legacy root."""
    if surface != "claude":
        return []
    claude = Path.home() / ".claude"
    links = [(claude / "chief-of-staff", runtime)] + [
        (claude / "skills" / name, runtime / "skills" / name)
        for name in ("chief-of-staff", "project-coo", "helm", "production-vp", "communication-vp")]
    added = []
    for link, target in links:
        result = entrypoint(link, target, legacy=link == claude / 'chief-of-staff')
        if result['status'] in ('created', 'migrated_managed_legacy'):
            added.append(str(link))
    return added


def restore_config(path, previous, published):
    """Undo only this install's config write, without trampling an intervening edit."""
    current = path.read_bytes() if path.is_file() else None
    if current != published:
        raise ValueError("runtime installation failed; configuration changed concurrently and was preserved")
    if previous is None:
        path.unlink()
        return
    fd, temporary = tempfile.mkstemp(prefix=".config-rollback-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(previous)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--surface", choices=("claude", "codex"), required=True)
    parser.add_argument("--activation-mode", choices=("auto", "native", "cli"),
                        help="Invoked host selects native tools or the supported CLI controller")
    parser.add_argument("--primary-surface", choices=("claude", "codex"))
    parser.add_argument("--enabled-surfaces", type=lambda s: s.split(","))
    parser.add_argument("--runtime-dir")
    parser.add_argument("--owner", default="")
    parser.add_argument("--projects", default="")
    parser.add_argument("--data-root")
    parser.add_argument("--yes", "-y", action="store_true")
    parser.add_argument("--no-settings", action="store_true", help="compatibility flag; settings are never changed")
    args = parser.parse_args(argv)
    if args.enabled_surfaces and (not args.enabled_surfaces or any(s not in ("claude", "codex") for s in args.enabled_surfaces)):
        parser.error("enabled surfaces must be claude and/or codex")
    neutral = Path(C.neutral_dir())
    neutral.mkdir(parents=True, exist_ok=True)
    config = Path(os.path.expanduser(os.environ.get("COS_CONFIG") or str(neutral / "config.yaml"))).absolute()
    with (neutral / "install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        previous = config.read_bytes() if config.is_file() else None
        status = configuration(args, config)
        published = config.read_bytes()
        try:
            cfg = C.load(str(config))
            configured_runtime = cfg.get("runtime_dir") or str(neutral / "runtime")
            if args.runtime_dir and Path(os.path.expanduser(args.runtime_dir)).absolute() != Path(os.path.expanduser(configured_runtime)).absolute():
                raise ValueError("existing runtime_dir is preserved")
            runtime = Path(os.path.expanduser(configured_runtime)).absolute()
            # launchd retains COS_CONFIG, not the invoking shell's XDG environment.
            # Persist resolved local paths so an isolated/custom install stays isolated.
            text=published.decode('utf-8')
            resolved={'runtime_dir':str(runtime),'coordination_dir':str(neutral/'coordination'),
                      'catalog_dir':str(neutral/'catalogs'),'task_policy_file':str(neutral/'task-policy.json')}
            if not cfg.get('state_dir'):
                for surface in cfg['enabled_surfaces']:
                    default=(str(Path.home()/'.claude/needs-input') if config.absolute()==(Path.home()/'.claude/cos-config.yaml').absolute() and surface=='claude'
                             else str(neutral/'state'/surface))
                    resolved[surface+'_state_dir']=default
            for key,value in resolved.items():
                if not cfg.get(key):text=replace_setting(text,key,value)
            if text.encode('utf-8')!=published:
                if config.read_bytes()!=published:raise ValueError('Configuration changed concurrently; runtime paths were preserved')
                if previous is not None:
                    shutil.copy2(config,config.with_name(config.name+'.bak-runtime-paths-'+uuid.uuid4().hex[:12]))
                fd,temporary=tempfile.mkstemp(prefix='.config-paths-',dir=config.parent)
                try:
                    with os.fdopen(fd,'w',encoding='utf-8') as handle:handle.write(text)
                    C.load(temporary)
                    os.replace(temporary,config)
                finally:
                    if os.path.exists(temporary):os.unlink(temporary)
                published=config.read_bytes()
                cfg=C.load(str(config))
            copy_runtime(Path(__file__).resolve().parent.parent, runtime)
        except Exception:
            if previous != published:
                restore_config(config, previous, published)
            raise
        links = provider_links(args.surface, runtime)
        policy = Path(os.path.expanduser(cfg.get("task_policy_file") or str(neutral / "task-policy.json")))
        policy_seed = runtime / "templates/task-policy.json"
        if policy_seed.is_file() and not policy.exists():
            policy.parent.mkdir(parents=True, exist_ok=True)
            try:
                with policy.open("x", encoding="utf-8") as f:
                    f.write(policy_seed.read_text(encoding="utf-8"))
            except FileExistsError:
                pass
        env = dict(os.environ, COS_CONFIG=str(config), COS_SURFACE=args.surface, PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run([sys.executable, str(runtime / "bin/cos.py"), "init"], env=env,
                                cwd=str(Path.home()), check=False)
        if result.returncode:
            return result.returncode
        command = Path.home() / ".local/bin/cos"
        command.parent.mkdir(parents=True, exist_ok=True)
        launcher = entrypoint(command, runtime / 'bin/cos.py', legacy=True)
        # The invoked role owns activation: hand it an executable native-host request,
        # not a manual setup checklist for the owner. Re-running reuses canonical identities.
        activation_dir = Path(os.path.expanduser(cfg.get(args.surface + "_state_dir") or cfg.get("state_dir") or
                               str(neutral / "state" / args.surface)))
        activation_dir.mkdir(parents=True, exist_ok=True)
        activation_request = activation_dir / "activation-request.json"
        activation_mode = args.activation_mode or cfg.get("activation_mode", "auto")
        request = {"type":"runtime-activation", "surface":args.surface, "status":"pending", "mode":activation_mode,
                   "executor":"supported-cli-host-controller" if activation_mode == "cli" else "invoked-chief-of-staff", "config":str(config),
                   "instructions":"Continue automatically with actual native tools: refresh catalog, run bounded class quality probes, persist canonical roles/workspace identities, install one shared-lease maintenance schedule and verify an actual turn. Use runtime activate plans; never substitute manual owner setup or claim installed files are running roles."}
        activation_request.write_text(json.dumps(request, indent=2) + "\n", encoding="utf-8")
        if activation_mode == "cli":
            activated = subprocess.run([sys.executable, str(runtime / "bin/cos_cli_host.py"), "install",
                           "--surface", args.surface, "--output", str(activation_dir / "cli-controller-install.json")],
                           env=env, cwd=str(Path.home()))
            if activated.returncode not in (0,2):
                return activated.returncode
        elif cfg.get("activation_host_command"):
            activated = subprocess.run([sys.executable, str(runtime / "bin/cos_runtime.py"), "activate",
                           "--surface", args.surface, "--host-command", json.dumps(cfg["activation_host_command"]),
                           "--output", str(activation_dir / "activation-result.json")], env=env, cwd=str(Path.home()))
            if activated.returncode not in (0,2):
                return activated.returncode
        receipt = {"surface": args.surface, "config": str(config), "configuration": status,
                   "runtime": str(runtime), "runtimeInitialized": True,
                   "nativeEntrypointLinksAdded": links,
                   "commandEntrypoint": launcher,
                   "settingsChanged": False, "hooksEnabled": False, "permissionsChanged": False,
                   "nativeChatsStarted": False, "nativeScheduleStarted": False,
                   "activationRequest":str(activation_request), "activationMode":activation_mode,
                   "activationExecutor":request["executor"],
                   "cliControllerRequested":activation_mode == "cli"}
        print(json.dumps(receipt, indent=2))
        print("Invoked Chief of Staff: continue the activation request with the selected supported host; verify actual role and scheduler readback before reporting activation complete.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as e:
        print("install: " + str(e), file=sys.stderr)
        sys.exit(2)
