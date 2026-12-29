# Chief of Staff on ChatGPT and Codex

**Not supported or optimized; use at your own risk.** Chief of Staff is built for a Mac with Claude only.

Claude stays the lead: it runs the schedules, sends and merges. Codex gets two things, both from the same data root, so
there is one copy of every role's memory. You need the ChatGPT edition installed (README, "ChatGPT edition") and this
repository (or the Claude Code plugin, which contains it).

Every `codex-*` command prints its usage for `--help` or `-h`, and refuses an unknown argument (exit 2) without
changing anything.

## One Codex project per role

```
python3 bin/cos.py codex-sync            # create, update and remove the mirrors
python3 bin/cos.py codex-sync --check    # change nothing; exit 1 when the set does not match
python3 bin/cos.py codex-sync --dry-run  # show what would change
```

- Roles = `cos.py list-coos`: the Chief of Staff, the Production VP, the Communication VP and one COO per entry in
  `projects`. Project count = role count.
- Each project is a folder `<codex_projects_dir>/<role folder>` holding one generated `AGENTS.md`: load the role's
  skill, read `Context/<folder>/` (charter, goals, state, lessons, training files), write back to the same files.
- The mirror names the skill file by its full path and tells Codex to read it first, so the role loads also when skill
  or plugin discovery is off (`codex exec --ignore-user-config`). It is the newest `SKILL.md` among the copies Codex
  installed (`~/.codex/plugins/cache`) and the one shipped beside `cos.py`. Run `codex-sync` after every update so the
  path follows the new version.
- Limits written into every mirror: it acts only while you work in it, never schedules, sends, merges or deploys.
- Projects are registered through Codex's app server (`codex app-server`, `project/create`, `project/list`,
  `project/delete`; experimental API, tested with codex-cli 0.164 and 0.171). They carry the metadata
  `managedBy: chief-of-staff`; only those are ever changed or removed. Your own projects are left alone, and a
  hand-written `AGENTS.md` in a mirror folder is left untouched (no backup copies); merge or remove it, then re-run.
- The desktop app may need a restart to list a new project.

Run it from any hourly job. A removed COO (taken out of `projects`) loses its mirror at the next run.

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
| `codex_report_file` | `<fleet dir>/coo-reports/Codex.md` |
| `codex_skill` | the installed ChatGPT edition's chief-of-staff skill |
