# Chief of Staff on ChatGPT and Codex

The Chief of Staff and every COO have one identity across AI providers: shared goals, decisions, persona and lessons.
Each surface has its own execution session, tools and runtime state. The owner's authorization and standing rules
establish authority; the provider's name does not. Install the ChatGPT role skills and this repository (or the full
Claude Code plugin) to use the helpers below.

Every `codex-*` command prints its usage for `--help` or `-h`, and refuses an unknown argument (exit 2) without
changing anything.

## Projects are containers; chats are the roles

```
python3 bin/cos.py codex-roster          # read-only JSON role roster and source fingerprints
python3 bin/cos.py codex-sync            # register or update project containers
python3 bin/cos.py codex-sync --check    # verify registered containers and generated rules; no writes
python3 bin/cos.py codex-sync --dry-run  # show proposed container changes
python3 bin/cos.py codex-sync --help     # usage only; no registration or writes
```

The default preserves the original one-project-per-role layout. It does not start a chat, wake a COO or arm a schedule.
Choose a grouping that fits the owner's operation: a project per business or operating area can contain its product
and growth COO chats, while a Chief of Staff project can contain the Chief and VPs. This is an option, not a required
organization. Keep a distinct standing chat for each role.

Each mirror names the skill file by its full path and tells Codex to read it first, so the role loads also when skill
or plugin discovery is off (`codex exec --ignore-user-config`). It is the newest `SKILL.md` among the copies Codex
installed (`~/.codex/plugins/cache`) and the one shipped beside `cos.py`. Run `codex-sync` after every update so the
path follows the new version.

Set `codex_workspace_map` to the path of a JSON object mapping canonical role folders to workspace names to group them.
Unmapped roles retain their own projects. For example:

```json
{"Chief_of_Staff":"Leadership","Production_VP":"Leadership","Communication_VP":"Leadership",
 "Acme":"Acme","Acme_Growth":"Acme"}
```

Only projects tagged `managedBy: chief-of-staff` are changed or removed. Hand-written `AGENTS.md` files are backed up.
Generated rules point to the same canonical charter, goals, training and lessons. Codex execution state and reports
use `_COO_STATE.Codex.md` and `coo-reports/<role>.Codex.md`; they never replace another surface's runtime files.
Re-read before every shared-record change and preserve concurrent edits.

The helper registers projects through Codex's experimental app-server API. A successful `project/list` is proof of
that registry only. Verify the native desktop `list_projects` and visible role chats separately: an already open app
can hold a stale project list. Do not restart a working app merely to make a status claim. Native projectless chats
can use explicit canonical paths until the desktop sees their containers.

`codex-roster` reads the configured role records and returns each canonical role id, title, skill, reporting line,
source paths and SHA-256 content fingerprint. Missing files have an explicit fingerprint marker. A native heartbeat
can compare this manifest with its last completed receipt and wake only changed roles or roles with open work due.
Canonical lead reports are included; Codex execution reports are excluded to avoid waking a role from its own report.
For installations whose canonical records have other paths, set `codex_role_sources` to a JSON file mapping role
folders to arrays of extra absolute source paths. This extends the generic sources without hard-coding private aliases.
The helper makes no model call, registers no projects and writes no runtime files. It does not by itself start a chat or
provide a scheduler.

## Maintain the native project organization

Set `codex_organization_mode: native` when the actual desktop organization is maintained by native tools. This makes
`codex-sync` a non-mutating notice; it cannot recreate obsolete app-server role projects. Existing installations must
also stop any older installed wrapper from invoking a version that does not know this mode.

Use the native `list_projects` and every page of active `list_threads` to write a fresh snapshot with `complete: true`,
UTC `capturedAt`, `projects`, `threads`, and `capabilities: {"moveThread": true}` only when that tool is available.
Raw native project rows (`projectId`, `label`, `path`) and normalized rows (`id`, `name`, `roots`) are supported.
Snapshots over one hour old or future-dated are rejected. Keep archived threads archived.

The approved layout is data, for example:

```json
{"workspaces":[
 {"name":"Chief of Staff","projectId":"native-lead-id","roles":["Chief_of_Staff","Production_VP","Communication_VP"]},
 {"name":"Acme","projectId":"native-business-id","aliases":["old acme label"],"roles":["Acme","Acme_Growth"]}
]}
```

The registry holds `chief: {threadId, hostId}`, `roles: [{role, threadId, hostId}]` and optional
`workers: [{threadId, hostId, ownerRole, archived}]`. Explicit IDs reuse existing projects. Otherwise only a unique
native exact/alias name matches. Every role maps to one workspace; worker execution ownership is unchanged.

```sh
python3 bin/cos.py codex-organize --layout layout.json --snapshot native.json --registry roles.json --check
```

This emits a saved plan with `planId`, `generatedAt`, exact native `move_thread_to_project` tool operations, and gaps.
It never operates on an app database or silently substitutes an external registry. Missing or ambiguous projects,
renames without a native tool and native source-project consent guards stay explicit gaps. An archived chat is never
moved or unarchived. Only recorded roles and workers are candidates; unrelated chats are left alone.

The native Chief executes each supported operation through its actual tool, preserving its tool result and recording
`{planId, tool, arguments, ok, observedAt}`. The receipt time must follow the plan time. Refresh native inventory after
execution, save it as the readback snapshot, and verify:

```sh
python3 bin/cos.py codex-organize --plan plan.json --receipts receipts.json --snapshot readback.json --check
```

A receipt is accepted only for that plan and matching arguments, with `ok: true`, and a native readback at or after
its receipt time showing the expected project. A successful tool call alone is not verified organization. `--check`
exits 1 on drift/gaps, 2 on malformed/stale input, and 0 only when the result is verified. Without `--check` the command
emits the plan/result without treating unresolved gaps as a process error. This is the helper contract for a native
assistant/heartbeat, not a claim that a standalone CLI has access to app tools it was not given.

### Remove obsolete external registry duplicates

After native mode is enabled, an owner-authorized cleanup can inspect the old plugin-managed app-server containers:

```sh
python3 bin/cos.py codex-clean-registry --native-snapshot native.json
python3 bin/cos.py codex-clean-registry --apply --native-snapshot native.json
```

Only `managedBy: chief-of-staff` containers under the configured generated-project root qualify. Every native project
ID and canonical native root overlap is protected, including different ID namespaces. Each candidate is read again
and checked for active and archived member threads, all sources, with pagination; any thread or failed check preserves
it. Deletion uses the supported project API, then verifies registry readback. It never deletes source folders,
instruction files or threads. This cleans obsolete external registrations, not native projects whose delete tool is
unavailable. No app restart or database edit is needed.

## One execution owner per item

Before executing, use the configured work board or fleet coordinator's atomic claim operation and verify its
accepted receipt. Another AI surface coordinates or independently verifies the same work instead of repeating it.
A local rename, lock or directory in a synced folder is not an atomic cross-machine claim. When no supported claim
operation is available, keep to reading and coordination and route execution to its recorded owner. The plugin does
not install a new distributed lock service or claim that instructions alone enforce ownership.

Use native authorized chats and scheduling. Before creating a role or recurring run, inspect existing roles and
schedules, preserve current ownership, and avoid duplicates. Verify a role by an actual completed turn reading its
goals and a report written to its surface file. Verify recurring execution by a scheduler receipt and a later run,
not by a project folder or by the model saying it is active. Legal and money steps remain the owner's.

## Platform adapters

The common core is the five role skills and canonical records. Detect the actual runtime and tools, not the model brand: the same model family can be served in different apps.
An adapter must first inspect the tools actually
available in that session and record capabilities as observed, unavailable or unverified. Never infer a feature from
a provider name, installed skill or account plan.

| Surface | Adapter uses when available | What needs separate verification |
|---|---|---|
| Claude Code | Full plugin scripts, hooks, session tools and native loop | Current session inventory, loop receipt, tool permissions and completed run |
| Codex | Native projects, standing chats, thread tools and native automation | Desktop project visibility, role turns, scheduler acceptance and later run |
| ChatGPT | Role skills, connected canonical sources and native tasks/tools exposed in that session | Background task support, connector writes and cross-chat coordination |
| Perplexity | Common role brief and connected research/source tools exposed in that session | Persistent sessions, scheduling, write access and execution tools; none is assumed |

When a capability is absent, route that step to a capable surface through the existing coordinator and preserve the
same role identity, task id, evidence and owner. Do not simulate a native scheduler or promise unattended execution
without a supported runtime. ChatGPT and Perplexity are capability-limited adapters until their actual tools and
receipts establish more. The optional report-only CLI monitor below is not the native Codex COO runtime.

## A scheduled, report-only Chief of Staff run

```
python3 bin/cos.py codex-report --dry-run             # what it would read
python3 bin/cos.py codex-report                       # one run now
python3 bin/cos.py codex-schedule --install           # launchd, minutes 7 and 37 of every hour (macOS)
python3 bin/cos.py codex-schedule --remove
```

Report only is enforced by the script, not by the prompt:

| Risk | What stops it |
|---|---|
| MCP servers, plugins, apps, a notify program | `--ignore-user-config`, `--disable plugins apps hooks` |
| Shell, code execution, sub-agents, browser, computer use | those features disabled; the run is refused if this Codex has no switch for one of the main ones |
| Rules in your Codex config that allow commands | `--ignore-rules`, `--sandbox read-only`, approvals `never` |
| Web search | `web_search="disabled"` |
| The model writing the report | it only returns JSON; the script writes the line, strips newlines, pipes and owner tags, and always ends with `needs-owner: none` |
| Anything slipping through | any tool item in the event stream discards the answer and writes a red line |

The script itself reads the record (COO reports changed in the last 24 hours and the last brief) and hands it over, so
the model needs no file access. Your global Codex `AGENTS.md`, if any, is still read; it cannot give the run tools.

One line per run, newest on top (the newest 500 are kept), in `<fleet dir>/coo-reports/Codex.md`:

```
- 2030-01-01T00:07:00Z | status: green | done: ... | next: ... | needs-owner: none
```

A run that fails writes one `status: red` line saying why. The Claude Chief of Staff's tick guard ignores this file (`codex_report_file`) and
each `<Role>.Codex.md`, so these lines do not wake it.

## Cost

Each run is one small model call on your ChatGPT sign-in: about 20 to 30 thousand input tokens, 48 runs a day at the
default schedule. Pick a small model (`codex_model`). A run is skipped, with a red line, when your Codex usage is at or
over `codex_max_used_percent` (default 90).

## Settings (`cos-config.yaml`)

| Key | Default |
|---|---|
| `codex_bin` | the ChatGPT app's bundled codex, else `codex` on PATH |
| `codex_model` | Codex's own default |
| `codex_effort` | `low` |
| `codex_max_used_percent` | `90` |
| `codex_projects_dir` | `~/ChiefOfStaff-Codex` |
| `codex_organization_mode` | unset; `native` disables obsolete app-server role-project sync |
| `codex_workspace_map` | unset; optional JSON file mapping role folders to project names |
| `codex_role_sources` | unset; optional JSON file mapping role folders to extra canonical source paths |
| `codex_report_file` | `<fleet dir>/coo-reports/Codex.md` |
| `codex_skill` | the installed ChatGPT edition's chief-of-staff skill |
