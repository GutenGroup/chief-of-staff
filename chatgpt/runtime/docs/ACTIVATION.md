# Automatic activation

The installer initializes shared files and writes a surface-specific `activation-request.json`. The invoked Chief consumes it in the same setup task. It performs setup itself; it does not give routine setup steps to the owner. A configured supported `activation_host_command` can run the callback loop directly.

Capture a fresh complete native inventory, then run:

```sh
cos runtime activate --surface codex --snapshot inventory.json --registry existing-role-registry.json --output activation.json
```

Use the actual surface. `activate` emits the next intents and remains incomplete until readback verifies them. Execute the first intent with the host's actual supported tools, preserve its source receipts in the canonical registry, refresh inventory and repeat. A pending asynchronous creation yields to readback rather than creating duplicates. Existing registered identities are reused. A different host gets its own runtime identities and shares canonical goals and task ownership.

The sequence provisions approved workspace roots, derives supported class probes, checks meaningful results, reconciles class-scoped approvals, starts persistent roles and verifies onboarding reports, files roles by native project identity, and creates one maintenance schedule. Existing user AGENTS files are preserved; generated conditional role indexes update only their marked region. Leadership shares one workspace; related growth roles share their existing business workspace. Explicit layout bindings win.

A native snapshot supplies `surface`, aware UTC `capturedAt`, `complete:true`, actual `projects`, actual `threads`, and observed capabilities (`createRole`, `dispatch`, `schedule`, `openWorkspace` where supported). Projects have real IDs and canonical roots. Threads have actual IDs, archive status and project membership. Do not infer capability from a model/provider brand. The existing registry contains `chief` and `roles` records with native identities; the chief does not need a duplicate `role` field.

A configured host command receives JSON with `operation`, `surface` and operation arguments. Operations are `inventory`, `read_registry`, `selections` and `execute`. `read_registry` returns the existing registry, not a parallel copy. `selections` returns fresh task-class-bound runtime selection receipts. `execute` receives `action` and `planId`; return `{ok, status, planId, source, observedAt}` where status is `complete` or `pending`. A successful callback without changed native readback never activates the system. Native mutation/registration persistence must use the authoritative service and preserve concurrent changes.

Class probes are useful bounded work with independent checks: a coding artifact plus edge-case tests, a primary-source search with verified facts, adversarial verification, or an operating decision checked against canonical goals and authority. Persist genuine passing and failing receipts. A completed model call, formatting check or static preference is not quality approval. Normal dispatch stays blocked until model, effort and effective task class have matching evidence. Keep an approved fallback when evaluating new releases.

A configured schedule is not a verified run. Operational activation requires an actual recent completed turn with source, policy-selection receipt, shared claim and checked output. Keep requested, CLI-accepted and actually observed settings separate. A provider that cannot echo effort retains an explicit unverified settings audit; never invent evidence or replay completed effects to obtain it. The shared job ID is `chief-of-staff:maintenance`; every enabled delegate respects the same lease. Existing native timing and user trust controls remain intact. Run `cos runtime maintain` inside that accepted ownership to refresh stale catalogs, route durable catalog-review tasks to the Plugin COO, and route independent knowledge assessments to the Production VP. Do not create a timer per model or idle role.

The four local mode callback fixtures are deterministic orchestration tests, not live provider evidence. Actual provider execution, cross-host contention and scheduled runs need separate receipts. ChatGPT web/cloud, Perplexity and future integrations must supply their own observed capabilities; they do not inherit a local runtime's green status.

## When native persistence or scheduling is unavailable

The invoked Chief continues setup through the supported local CLI controller when the installed runtime includes `bin/cos_cli_host.py`. This macOS fallback uses one per-user LaunchAgent plus actual persistent, resumable provider CLI sessions and filesystem workspaces. Its coverage is **CLI**, not native desktop projects, sidebar chats or cloud execution. If the installed controller is absent, report that exact missing adapter and route the fix to the Plugin COO; these instructions alone establish no working capability.

Resolve the installed runtime and the actual surface from the effective configuration. Invoke the installed script through Python, preserving the owner's authentication environment:

```sh
COS_SURFACE=claude python3 "$COS/bin/cos_cli_host.py" install --surface claude --output install-receipt.json
COS_SURFACE=claude python3 "$COS/bin/cos_cli_host.py" status --output controller-status.json
```

Use `codex` for a Codex-only installation. `$COS` is the effective neutral runtime directory, not a prerequisite Claude installation or repository checkout. The controller's OS entrypoint is `tick --surface auto --output <receipt>`; normal setup lets the OS invoke it. A manual tick is useful execution evidence, not proof of OS scheduling. Do not create one timer per role or provider. `cli_controller_label` defaults to `com.chiefofstaff.controller`; `cli_controller_seconds` is the shared maintenance period, default 1800 whole seconds and at least 60. One OS job polls cheaply every `cli_controller_poll_seconds` (default 60, at most the maintenance period), so startup and queued work begin promptly. Polls perform no extra Chief model turn unless the shared due-slot claim accepts it. Use an isolated label only for an explicitly isolated acceptance installation. An unrelated existing job or conflicting plist is preserved.

Before using the fallback, inspect the existing canonical native registry and runtime reference. If the controller returns `use_native_host`, keep that identity authoritative and repair or resume its native route. Do not seed a second leadership fleet or replace native role IDs with CLI IDs. A new CLI registry records actual CLI identity and coverage only; it never writes a fabricated `nativeVerification` receipt.

The controller preserves user settings, authentication, permissions and the Claude nesting guard. Installing from within Claude may register the OS controller; it must not launch a nested Claude provider there. The independent OS tick performs provider execution. Canonical goals and decisions stay shared, while each surface's operational state and reports stay isolated. Both enabled providers remain full delegates regardless of the preferred front desk.

On a fresh host, refresh the catalog from actual provider evidence and run bounded class-specific probes with independent quality checks before reconciling approvals. A configured `claude_catalog_command` may supply actual Claude catalog evidence; accepted CLI flags alone do not establish effective model or effort observations. Missing evidence stays pending. Normal dispatch requires a fresh class-scoped selected decision, and each task holds the shared claim. The maintenance claim uses one stable job identity and fixed due slots; starting consumes an occurrence, and completion must not shift the next scheduled time or cause completed effects to replay.

Completion requires actual resumable role identities, onboarding output grounded in canonical goals, useful checked work, and a recent launchd-owned maintenance tick holding the shared claim. Distinguish controller installation, configured schedule, actual OS execution, operational activation and settings verification in receipts. Verify that rerunning setup reuses identities and the same timer. Record exact unsupported host actions rather than asking the owner to perform routine setup or promoting callback fixtures to live acceptance.

`maintenance_schedule_anchor` optionally binds fixed maintenance slots to one shared canonical numeric epoch. Every enabled surface and host must use the same anchor and interval. Reuse an established scheduler record; do not derive a different anchor from each host startup or OS timer phase. A secondary waking between primary ticks computes the latest due slot from that shared anchor, then competes for the same claim. Default epoch zero is suitable only when all delegates agree. The owner's actual scheduler timestamp must come from its source record, never an invented example.

Explicit owner model choices may be registered in `owner_model_picks_file`, a JSON object keyed by surface and task class. Each record retains the core owner-provenance fields; inherited settings are not owner choices. Class-verified local fallback additions leave the base policy intact and retain their source/validation records for the Plugin COO upstream review. Shared immutable validation facts live under `fleet/model-validations/<surface>/`, while derived catalogs, sessions and runtime state remain local.

Managed new CLI sessions carry `COS_CAPTURE_ORIGIN=machine` for compatible capture adapters; fictional readiness scenarios must never become human decisions. Human-owned sessions resumed through the generic adapter are not reclassified automatically. OS-owned role sessions retain their machine provenance. This metadata does not disable hooks or grant permissions.
