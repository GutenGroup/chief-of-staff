# Local installation without another AI provider

The local runtime needs Python 3. Its helper scripts, templates, documentation and role instructions are included in
the Codex/ChatGPT plugin under `runtime/`. A Codex-only installation needs neither another assistant nor a repository
checkout. Cloud ChatGPT role skills do not gain local execution merely because these files are packaged.

From an installed local plugin, run:

```sh
python3 /absolute/path/to/plugin/runtime/bin/cos_install.py --surface codex --yes
```

From a source checkout, the equivalent is:

```sh
./install.sh --surface codex --yes
```

The installer copies the runtime to `~/.config/chief-of-staff/runtime`. Updating or removing a cached plugin folder
does not break this copy. `~/.local/bin/cos` is linked only if nothing else owns that command. No hooks, permissions,
native chats or schedules are enabled by the local installer. The selected native adapter starts and verifies them
within the owner's authorization. A complete setup requires an actual role turn and scheduler execution receipt.

## Four local operating modes

Choose the primary and enabled surfaces explicitly on a new installation:

```sh
./install.sh --surface claude --primary-surface claude --enabled-surfaces claude --yes
./install.sh --surface codex --primary-surface codex --enabled-surfaces codex --yes
./install.sh --surface claude --primary-surface claude --enabled-surfaces claude,codex --yes
./install.sh --surface codex --primary-surface codex --enabled-surfaces claude,codex --yes
```

These are alternatives, not four commands to run on the same installation. Adding an enabled surface later preserves
the existing primary and records. The installer refuses to remove an enabled surface or silently change the primary;
an operational primary change must first settle or transfer active execution ownership through the runtime adapter.
The legacy no-`--surface` installer remains compatible with existing installations.

Only an explicit Claude install creates missing native compatibility links under `~/.claude/`; existing plugin
entrypoints, skills, settings and permissions are preserved. A Codex-only install does not create that directory.

## Shared configuration, separate execution state

Configuration is selected in this order:

1. The explicit `COS_CONFIG` file.
2. `~/.config/chief-of-staff/config.yaml` (or `$XDG_CONFIG_HOME/chief-of-staff/config.yaml`).
3. Legacy `~/.claude/cos-config.yaml`, when it exists and no neutral configuration exists.

Both surfaces use the selected `data_root`, `fleet_dir`, roles, goals, decisions and lessons. Set `COS_SURFACE` to the
actual executing adapter; it is not inferred from a model name. The configuration's `primary_surface` is the default
for interactive helpers when no surface is specified. `enabled_surfaces` lists the allowed local surfaces.

New execution state lives under `~/.config/chief-of-staff/state/<surface>`. A legacy migration preserves the original
configuration and shared data root and pins Claude's existing state location with `claude_state_dir`. Codex keeps its
own state. Explicit `claude_state_dir` and `codex_state_dir` override `state_dir`; do not point independent adapters at
one another's runtime files. `coordination_dir` is shared **local** control state, never a distributed lock on a synced
folder. Cross-machine claims use the configured atomic coordinator.

Configuration and owner records are outside the runtime copy and survive updates. Existing runtime destinations that
the installer does not own are refused. The generic task policy is seeded only when bundled and missing; an existing
policy or observed model catalog is never replaced.
