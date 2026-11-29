# Interrupted execution and requested-class validation

Owner pauses live in the selected surface's local `cos-state.json` under `pauses`. Keys resolve to canonical standing roles; records may contain `{at, reason, surface}`. An explicit surface target is respected even with a shared local state directory. Legacy unscoped records conservatively apply to any surface reading that file. Setup, onboarding, wake and maintenance preserve the paused identity and report `owner_paused`; they do not validate or create a replacement standing role or Chief schedule. No automatic path clears the owner's pause. Other hosts, unpaused roles and independently authorized worker tasks remain separate. Worker queue eligibility does not depend on every standing role being ready.

A started provider process can make changes before it times out, loses its lease or exits unsuccessfully. Those outcomes are `outcome-unknown`, with `effect_outcome: unknown` and `claim_retained: true`. Actual partial output, event source and observed session identity are retained when available. A requested model, an exit code or an absent final answer proves neither completion nor absence of effects.

The original task claim stays held. Standing CLI role execution also holds the shared, provider-neutral `chief-of-staff:role-execution:<role>` gate; changing a source fingerprint, provider or task ID cannot bypass it. Local per-role receipts explain the hold but do not provide cross-host atomicity themselves. The configured coordinator provides that authority. Queued workers use separate task-scoped markers and their canonical task claims: their owning COO is metadata, not a company-wide lock. An uncertain worker blocks the same task across providers, while unrelated workers and the standing COO can proceed. A proven pre-spawn refusal releases its task safely because no child started.

The Chief routes an uncertain result to independent effects readback. Check the real artifacts and native operation state, then record a fresh `execution_effects_readback` receipt binding `task_id`, `surface`, `role`, the original `receipt_id`, `check_id`, `source` and aware `observed_at`. `verified` and `execution_stopped` must both be true; `resolution` must be `complete` or `no_effects`. Check the saved actual session/process identity and any continuing remote operation, especially if the parent did not exit or termination reported errors. An effects file alone does not prove the original execution stopped. This is a trusted independent check, not a flag the interrupted model may invent. A timeout alone never authorizes `no_effects`.

Use the installed helper on the originating host so its local uncertainty marker is reconciled too:

```sh
COS_SURFACE=codex python3 "$COS/bin/cos_runtime.py" reconcile-execution --surface codex --role Acme --evidence actual-readback.json --coordination-config coordinator.json --output reconciliation.json
```

A queued worker supplies `--execution-kind worker` and its owning `--role` metadata; a worker without role metadata can supply `--receipt uncertain-result.json`. An interrupted class probe uses `--execution-kind probe --receipt <the pending receipt path>`. Accepted completion consumes the original task; verified no-effects explicitly authorizes its retry. Only standing roles have a reusable role gate, released after task reconciliation succeeds. Failed or ambiguous reconciliation keeps the relevant hold and source evidence. A partial settings audit after a successfully completed, still-owned execution remains `executed-unverified`; it does not repeat completed effects.

For a new requested task class, call `ensure-class` before normal selection/dispatch. It checks only that class, refreshes actual catalog evidence if required and runs one bounded candidate quality probe when no class-scoped approval exists. It does not dispatch normal work or warm every idle class:

```sh
COS_SURFACE=codex python3 "$COS/bin/cos_runtime.py" ensure-class --surface codex --task-class coding --task-id canonical-work-item --output class-selection.json
```

The result contains `status`, `selection`, `validation`, `pending`, `catalog_path` and `reconciliation_path`. Exit zero means a fresh task-bound selection is available; exit two means pending. Consume the returned selection, not a cached pre-validation ledger. Coding, simple-search and advanced-research probes use the installed pure probe adapter; a missing or unsupported adapter stays pending. Each attempt has a new artifact workspace and a stable class/catalog/model/effort claim. Infrastructure or filesystem UNKNOWN results do not consume the measured-quality failure budget. Model preferences and accepted CLI settings never create their own approval.
