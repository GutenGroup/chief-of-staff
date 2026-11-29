# Shared identity, separate runtimes

`primary_surface` chooses the preferred front desk. Every surface in `enabled_surfaces` is a full delegate, subject to the same owner rules. It may claim unassigned work. Explicit assignments and live claims remain binding. Local coordination uses an atomic lock outside synced folders; multiple machines need the configured atomic command backend. Never coordinate by locking a local Dropbox mirror.

Configuration resolves `COS_CONFIG`, the neutral configuration, then the legacy Claude configuration. Claude commands using the neutral `cos` entrypoint must set `COS_SURFACE=claude`; Codex commands set `COS_SURFACE=codex`. A subprocess cannot change the parent session's environment. The legacy `~/.claude/chief-of-staff/bin/cos.py` entrypoint selects Claude state; `codex-*` commands select Codex state before loading configuration.

## Dispatch and model maintenance

The bundled `bin/cos_runtime.py` provides `refresh-catalog`, `normalize`, `candidate`, `reconcile`, `select`, `run`, `audit`, `coordinate` and `pending-verification`. Use `--help` on each command for arguments.

1. Refresh actual provider capabilities. Codex uses supported `model/list`; Claude requires a canonical-model adapter with actual observed model IDs. CLI aliases alone are insufficient because their targets can change. Record source, timestamp, supported efforts, availability and retirement.
2. Reconcile with the previous approval ledger and genuine quality receipts. A new model or effort is a candidate until verified. Missing approval state never approves mutable policy preferences. Keep an approved available fallback during refresh.
3. For a candidate, perform bounded useful work matching its task class and verify the result. `candidate` emits supported probe settings, explicitly forbidding normal automatic adoption. A completed call is not a passing quality check. Only passing receipts with source, validation ID, task class, matching catalog version and timestamp activate a pair.
4. Before every normal dispatch, `select` persists the task-bound decision. Choose by task class, not inherited conversation defaults. Only distinct failed checks for this task count toward escalation; auth and transport errors do not. Explicit owner choices need recorded provenance. Never default to Fast/priority or assume a price.
5. `run` acquires the stable shared task ID before executing, renews during execution and checks ownership before accepting results. Recurring jobs reuse the same ID across surfaces and ticks; `next_due_at` prevents sequential duplicate passes. Fixed native schedules additionally pass the actual due-slot epoch as `--scheduled-for` with `--recurring-seconds`; all hosts use the same anchor and period. Starting consumes that occurrence even after an unknown outcome, and completion does not shift the next fixed tick. Omit `--scheduled-for` only for intentional completion-relative intervals. Never replay an occurrence denied before migration. On loss of lease stop the managed subprocess. Expired ambiguous ownership fails closed.
6. Compare actual runtime evidence against the saved selection. Requested, CLI-accepted and observed settings are separate. Codex reads persisted turn context. Claude CLI may expose canonical model usage without effective effort or service tier; keep those fields unverified. Managed Claude subprocesses pin `CLAUDE_CODE_EFFORT_LEVEL` to the selected effort because it outranks the CLI flag. Never synthesize absent observations as null.

Successful execution with incomplete settings evidence is `executed-unverified`, visible in queue counts and `pending-verification`. Follow up on the settings audit without replaying completed work. A native adapter uses the persisted `native_dispatch` parameters and fresh native readback; CLI success alone does not verify native state.

Catalog refresh belongs in existing maintenance, before dispatch when stale. It does not require one scheduled job per model. Preserve prior approval state and record candidates/retirements. Unknown capabilities produce explicit gaps, not provider parity claims.

## Capability boundaries

Claude CLI and Codex CLI have distinct adapters. Legacy worker tool allow/deny policies are not enforceable merely by adding CLI flags: inherited grants and MCP tools can escape a builtin inventory. Both restricted-worker routes fail closed until a proven scoped host adapter is configured. New authorized jobs explicitly declare native-user-config, or native-workspace-write for Codex local shell writes; neither claims MCP isolation. Existing queues and ownership are preserved. Full role execution retains installed user configuration and safety controls. Normal task execution never adds trust bypasses, ignores user config, strips rules, or disables tools.

ChatGPT web/cloud and Perplexity are separate surfaces. They must prove their own model selection, effort selection, dispatch, scheduling and observation capabilities; local CLI evidence does not cover them. Botreeve is an inactive extension seam requiring a registered implementation before configuration or execution is supported.

Native desktop projects use the documented workspace-open command and asynchronous native catalog verification. Reuse existing IDs and canonical roots; never infer successful registration from exit status alone. Native chat movement requires a fresh catalog, accepted tool receipts and subsequent readback. Archived chats are excluded.
