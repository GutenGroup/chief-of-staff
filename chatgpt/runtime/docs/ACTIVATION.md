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

A configured schedule is not a verified run. Activation requires an actual recent completed turn with source, policy-selection receipt, shared claim and actual model/effort observations. The shared job ID is `chief-of-staff:maintenance`; every enabled delegate respects the same lease. Existing native timing and user trust controls remain intact. Run `cos runtime maintain` inside that accepted ownership to refresh stale catalogs, route durable catalog-review tasks to the Plugin COO, and route independent knowledge assessments to the Production VP. Do not create a timer per model or idle role.

The four local mode callback fixtures are deterministic orchestration tests, not live provider evidence. Actual provider execution, cross-host contention and scheduled runs need separate receipts. ChatGPT web/cloud, Perplexity and future integrations must supply their own observed capabilities; they do not inherit a local runtime's green status.
