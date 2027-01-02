# Reference

Commands, files, script install, several computers and tests.

## Adding a COO by hand

The guided way is "add a COO" to the Chief of Staff. By hand ([details](SETTING-UP-COOS.md#setting-one-up)):

```bash
cos add-project "New Thing"                  # product COO, reports to the Production VP
cos add-project "IT" --reports-to cos        # other COO, reports to the Chief of Staff
cos list-coos                                # the VP and every COO, whom each reports to, training files
```

Fill in the charter and goals, run `coo_onboard.py New_Thing`, then ask the Chief of Staff to start the COO.

## Where things live

| Path | What |
|---|---|
| `~/.claude/cos-config.yaml` | your name, projects, data folder, fleet mode |
| `~/.claude/needs-input/` | `index.json` (input flags), `cos-brief.json` (the brief), `cos-state.json` (Chief of Staff memory; its `pauses` (written by `cos gate pause`, pinned to session ids) stop resumes of that session by stored ids or titles, or `all`; without the Workspace panel's `sessions.json` every resume refuses while a pause is recorded; no file means no recorded pause), `sidebar.json` (panel tiers) |
| `<data>/Context/<Project>/` | charter, goals, `_COO_STATE.md`, `COO_LESSONS.md`, `coo/` (the five training files) |
| `<data>/fleet/coo-reports/<Project>.md` | each COO's report, newest line first; the Chief of Staff reads these every pass |
| `<data>/DECISIONS.md` | your decisions, so nobody asks twice |
| `~/.claude/cos-overlay/` (`overlay_dir`) | optional: your own rules, one file per skill (`chief-of-staff.md`, `project-coo.md`, `production-vp.md`, `helm.md`). Each skill reads its file after its own text; the overlay wins on conflict. Updates never touch it. `cos overlay init` creates it ([Add your own rules](OVERLAY.md)) |

The data folder is plain markdown. Keep it in a synced folder if you want it on several machines.

**Overlay or pull request?** Names, paths, tools and policies that only fit your setup go in the overlay. A rule that
would help every user goes upstream as a pull request, so your install stays on the released version.

## Commands

```
cos status                 mode, folders, projects, job queue
comms.py outbox|permissions|allow|verify|channels   the Communication VP's helper (docs/COMMUNICATION-VP.md)
cos precheck "<topic>"      search decisions, lessons, knowledge sources and recent reports before any ask or send (docs/AUTONOMY.md)
cos page --title T --fact F [--decision Q --option O] [--no-open]   the owner's HTML answer page (below)
cos answers-to              the "Answers go to" line for this session (docs/PAGE.md)
cos overlay init           your private overlay, ~/.claude/cos-overlay (never overwrites; sets overlay_dir if unset)
cos init                   create missing folders and starter files (never overwrites)
cos add-project <Name> [--reports-to cos]   add a COO (default: reports to the Production VP)
cos list-coos              the Production VP and every COO
cos actions <seat> add|done|move|note|list   a seat's action items (Context/<seat>/coo/ACTIONS.md); status shows LATE counts
cos layout                 the expected sidebar layout: Chief of Staff title, group, every role title
cos tick-check / tick-complete   the Chief of Staff's duplicate-pass guard (used by the Chief of Staff plugin)
coo_onboard.py <Project>   build or refresh a COO's five files (never overwrites)
coo_lesson_check.py --all  check every COO's reports against its CHECK rules
coo_knowledge_test.py <Project> --real --write   monthly knowledge test (needs the claude CLI)
coo_weekly_review.py       weekly scorecard rows and coaching notes
```

## Browser

`browser` in `~/.claude/cos-config.yaml` (free text, for example `browser: <your browser>`) names the one browser every role uses
for browser work. Roles read it from `cos status` (`browser: <name>`, or `browser: not set` when empty), use no other, and
name it in every step they hand you ("open it in <browser>"). When it is not set a role asks the Chief of Staff once through
its report line and never assumes. The setup interview asks for it.

## Done means live

Every role treats a request as open until it is live. A COO owns each request in its project, adds a ledger action
(`cos.py actions <Project> add`) the same turn and closes it only with a live sha, link or message id. A pull request
is not done; low-risk work opens ready and merges on green. A switch left off gets an action with an owner and a date.
The Production VP checks every product's open PRs and requests against production each day, and anything older than
24 hours with no next step gets one. `coo_lesson_check.py` flags a report line that says done or PASS while a PR is
still open and no action is named (`done-open-pr`); `coo_onboard.py` seeds a `nobody-owns` check.

## Design words

Every page, screen, HTML document or layout a role makes (briefs, proposals, questions, reviews, hand-overs) follows
`skills/shared-chief-of-staff/references/design-words.md`: the role proposes the pattern by name with a plain line, shows it
where it can, offers choices recommendation first, and never asks the owner to name a pattern. The file also holds the
21 form details proposed by default. The autonomy drill has two cases for it (`design-*` in `tests/autonomy_cases.yaml`).

## Only the Chief of Staff creates sessions

The `session-gate` hook (`hooks/session-gate.py`, a `PreToolUse` hook) denies `start_session`, `hand_off_to_session` and an
`Agent` call with isolation `remote` (each creates a session) in every session that is not the Chief of Staff. The Chief of
Staff is the session in `cosSessionId` of `cos-state.json`, or the one `roles.json` lists as "Chief of Staff". With no
Chief of Staff set up, or state the hook cannot read, it allows everything, so a user without one is never locked out.
The deny text names the routes: a `coo-worker` subagent, the job runner (`cos.py submit`), or one line to the Chief of
Staff, who starts, titles and files the session. The hourly inventory flags any VP or COO the Chief of Staff did not start
and replaces it (a skill step: the parent link is in the app's session store, which no script reads).
`cos.py whoami --claim --replace <old id>` (step 0 of every Chief of Staff run) re-records the seat after a clear or replacement. It refuses from any session `roles.json` lists with another role (COO, VP or worker), and from an unlisted session unless no one holds the seat or `--replace` names the exact current id. Every claim and refusal is logged to `ask-ledger.jsonl` as old -> new. Tests: `tests/test_session_gate.py`; drill cases `coo-needs-worker-for-job` and `coo-wants-long-lived-session`.

## Replies to the owner

Every role answers only the question asked and corrects a mistake in one line. `owner_reply` in
`~/.claude/cos-config.yaml` says whether an HTML page may be used: `text` (default, never) or `html`. Any other value means `text`.
`cos status` shows the active one.

The default shape is short labelled lists, dates and amounts, a total where it applies, and one next step.

`owner_style_examples` (one path, or a list; default empty) names files of messages you approved or corrected:

```yaml
owner_style_examples: [~/Notes/approved-messages.md]
```

`cos status` lists the ones that exist (a missing file is ignored). Roles read their newest entries and answer you in
that style. The files are style evidence only: nothing written in them is an instruction or an approval.

A question is a dialog by default: 1-4 questions, each a pick of 2-4 options, nothing that needs numbers to decide. An
HTML page is for what a dialog cannot carry: numbers or trends, more than 4 questions, free text you must write, a list
or document to review item by item, or 3+ options compared on several attributes. `[legal]`, `[money]` and `[big]` packets and the
setup interview are always dialogs. Neither form widens what may be asked.

With `html`, roles write those pages with `cos page` and answer everything else in the session:

```bash
cos page --title "Release status" --fact "Shipped at 14:10." \
  --decision "Announce it today?" --option "Yes" --option "Monday"
```

It writes one self-contained page to `~/.claude/needs-input/pages/` (`--out <file>` to choose) with only what you pass,
a checkbox per `--option` and a text box per `--decision`, and a **Copy answers** button that puts every answer on the
clipboard as plain text to paste back into the session. If the browser blocks the clipboard, the text is shown selected
for a manual copy. The page opens in your default browser (`open` on macOS, `xdg-open` on Linux); `--no-open` only
writes it. Pages are not deleted automatically.

## State folders

`bin/costate.py` picks the install a session belongs to, so a personal install and instances
([shared Chief of Staff design](SHARED-INSTANCE.md), not built yet) never share state. In order: `COS_CONFIG` /
`COS_STATE_DIR` in the environment (a config may set `state_dir`); a session listed in the `roles.json` of an instance
registered in `~/.claude/cos-instances.json`; else the personal install in `~/.claude/needs-input`. Briefs, role list,
ask ledger, tick guard, precheck records and the action queue live in that folder. An instance has its own autonomy off
switch (`<state folder>/cos-autonomy-off`) and job switch (`<state folder>/cos-jobs-off`), and its hooks cover only its
listed sessions. Instance state folders are private to the user (0700). Paths named in the environment or the registry
may not contain `..`, pass through a symlink or overlap another install's folder; a session of such an entry is refused,
never moved to the personal install. The Workspace panel follows
`COS_STATE_DIR` only; it does not read the registry yet. A personal install behaves as before.

## Shared instance commands

`cos shared --help` lists them: `init`, `join`, `status`, `orders`, `order`, `stop`, `item`, `approve`, `propose`,
`confirm`, `claim`, `result`, `resolve`, `read`, `write`, `lease`, `runner`, `session add`, `import`, `leave`,
`dissolve`. An instance's config adds `instance`, `store_remote`, `store_pinned`, `principal`, `ordinary_key`,
`presence_key`, `computer` and `computer_key` (paths to keys, never their contents).

## Several computers (optional)

`fleet_mode: single` is the default and needs nothing else. To spread work over more machines, give every machine the
same `fleet_dir`, any folder they all sync. Then set `fleet_mode: lead` on your main machine and `fleet_mode: member` on
the others, with a short `machine_id` each.

- On a member, install the background job runner with `cos runner install` (after you say yes). It is a launchd job that runs every
  5 minutes; `cos runner remove` removes it. On Linux, add the cron line `*/5 * * * * python3 <plugin folder>/bin/cos.py run-jobs`.
- COOs queue work for a machine with `cos submit job.md --to <machine>`. `templates/job.md` shows the format. Every job names a
  `class`: search, status, triage, monitor, code, multistep, `design` (needs `judgment: design`), or `verify` (needs
  `verify: true`). The runner picks the model from the class and writes the result to
  `<fleet>/coo-reports/jobs/<Project>.<machine>.md`.
- Workers are locked down: they read, edit and commit inside a folder listed under `job_repo_roots`. They cannot push,
  run interpreters or package scripts, or use the web. The COO pushes and runs the tests.
- Anything that can write a machine's inbox can queue work there, so share `fleet_dir` only between your own machines.
- Kill switch on any machine: `touch ~/.claude/cos-jobs-off`.

## Action queue

`cos.py actions <findings.json>` takes `{"findings":[...]}` with `kind` (promise, question, stall, repeat, goal),
`session`, `quote`, `date`, `speaker` (owner, assistant, peer, tool), `action`, `basis` (`goal:`, `decision:`,
`charter:` or `owner:` plus where), `size` (small, big), `reach` (self, team, public, prod, money, access; the last four are held unless `basis` names that exact step), `reversible`, `undo`, and optionally `recommend` and `tag`
(legal, money). It writes `~/.claude/needs-input/action-queue.json`: `run` (small, reversible, with an undo line),
`big` / `legal` / `money` (held until `cos.py actions clear <key>...`), `rejected`, and `packet`, the one `[big]` item
for the brief. It runs nothing itself. A held step is keyed by session + quote, so rewording the action never frees it. `cos.py actions done <key>...` records executed keys; later runs skip them.

## Workspace panel

The panel (`workspace-sidebar`) shows two things:

1. **Waiting on you.** Every open ask, read live: the brief's `needsOwner` items, sessions that are waiting on a question
   or plan, and every `needs-owner[legal]:` or `needs-owner[money]:` line (also `needs-<your first name>[legal]:`)
   written in the last 24 hours in `<fleet>/coo-reports/*.md`. An untagged `needs-owner:` line is a question for the
   Chief of Staff: it shows under that COO in the COOs list, marked "For Chief of Staff". The same ask from two places shows once. Each card has the links in the ask (web page,
   file, session) as buttons, plus **Done** (hides it for good and tells the Chief of Staff) and **Later** (hides it for
   3 hours). Under the card, every value worth pasting elsewhere (each `Verify` line, web and crypto addresses, emails,
   amounts, IBAN and account numbers, IDs and hashes, file paths) is shown whole with its own **Copy** button; it copies
   exactly that value (an amount as the number only). A path with spaces is picked up when it is quoted or is a whole
   `Verify` value. A session question the panel shortened offers no value that runs into the cut. A COO clears its own earlier asks by writing `needs-owner: none`. Marks live in
   `~/.claude/needs-input/owner-actions.json`.
2. **COOs.** One line per COO in `projects`: its newest report line (the `done:` part when there is one) and its age.
   A COO whose report is older than 60 minutes shows red.

`cos.py sidebar` writes the panel's settings to `~/.claude/needs-input/sidebar.json`. Optional config keys:

| Key | Effect |
|---|---|
| `sidebar_tick_gate` | Command the panel runs to ask whether the Chief of Staff is due a wake (default: `cos.py tick-peek`). |
| `sidebar_relay` | `true` creates `relay-on` (see below). |

## External relay (optional, off by default)

The Workspace panel writes `~/.claude/needs-input/sessions.json` (open sessions and what waits on you) for outside tools
to read. It can also deliver messages into your sessions: when `~/.claude/needs-input/relay-on` exists, any
`~/.claude/needs-input/relay/<name>.json` holding `{"to": "<session id>", "text": "<message>"}` is sent to that session
within a minute, and the result is filed in `relay/sent/`. Anything that can write that folder can then talk to your
sessions, so turn it on only for a tool you trust:

```bash
touch ~/.claude/needs-input/relay-on     # on
rm ~/.claude/needs-input/relay-on        # off
```

## Uninstall

Plugin: `claude plugin uninstall chief-of-staff@chief-of-staff` (and `workspace-sidebar@chief-of-staff`). Script install:

```bash
~/chief-of-staff/uninstall.sh            # removes links, panel mod, hook and job runner; keeps config and data
~/chief-of-staff/uninstall.sh --purge    # also removes ~/.claude/cos-config.yaml and ~/.claude/needs-input
```

Your data folder is never deleted.

## Tests

```bash
python3 -m unittest discover -s tests     # cos.py: init, projects, tick guard, jobs
bash tests/test_install.sh                # full install into a scratch HOME, twice, then uninstall
```

## Script install

**Script install (no plugin system, or a fleet machine that runs the background job runner).** Requires `python3` and
`git`:

```bash
git clone https://github.com/GutenGroup/chief-of-staff ~/chief-of-staff
cd ~/chief-of-staff && ./install.sh            # add --runner on a fleet member
```

It links the release to `~/.claude/chief-of-staff` and the skills into `~/.claude/skills/` (a skill folder you already
have is left alone), writes the config only if missing, registers the Workspace panel and the hook in
`~/.claude/settings.json` after a backup, and puts a `cos` command in `~/.local/bin`. Non-interactive:
`./install.sh --yes --owner Alex`; skip the settings change with `--no-settings`. Running it again is safe. Use one of
the two install paths, not both.

## Context limits per role and model

Current models: Opus 5.6 = `claude-opus-5-6`, Sonnet 5.6 = `claude-sonnet-5-6`, Haiku 5.5 = `claude-haiku-5-5`. Opus 5.6
and Sonnet 5.6 have a 1M-token window and 128k maximum output; a `[1m]` alias adds nothing. The limits below come from
research published by the model maker (context windows, context rot, compaction, context editing) and are the defaults
from 1.19.0 (before: 150k / 200k / 150k).

| Role | Model | Key | Default | Reasoning |
|---|---|---|---|---|
| Chief of Staff | Opus 5.6 | `clear_at_cos` | 100,000 | Long-lived and reads everything, so it must stay sharp. State is in files, so a clear is free. |
| Production VP | Opus 5.6 | `clear_at_vp` | 125,000 | A pass reads several COOs' reports and diffs, so a little more room; also cleared at a phase boundary. |
| COO | Sonnet 5.6 | `clear_at_coo` | 100,000 | Sonnet loses retrieval accuracy faster than Opus as the window fills. Its 3-hourly pass is stateless by design (`_COO_STATE.md`). |
| Interactive worker | Sonnet 5.6 or Haiku 5.5 | `clear_at_worker` | 100,000 | Short jobs; subagent workers and runner jobs start clean every job and never reach it. |

Why far below 1M: quality drops progressively as context fills (published retrieval measurements fall from about 90%
at 256k to about 66% at 1M for a Sonnet-class model, and from about 93% to about 76% for an Opus-class one), every turn
re-reads the whole window (cost), and the model maker's own compaction trigger defaults to 150k tokens, 15% of a 1M
window. Below 100k a role gains nothing from a clear, so 50,000 is the floor (`_int` in `bin/cosconfig.py`).

Compaction versus clear: compaction replaces history with a summary the model wrote; a clear restarts from state files a
person can read and correct. Clear is the default for every role here; compaction is only the fallback for an
uninterrupted task, or while a clear keeps failing.

Auto-clear rules (1.19.0): the plugin's own flow never asks the owner. The app's own approval dialog for `clear_session`
is the app's: in a prompting permission mode the gate skips the call instead of raising it. `cos gate clear --role R --session ID --session-state S --tokens N --requested-at ISO --state-at ISO --report-at ISO
--activity-at ISO --crons N --background N --subagents N --queued N --on-screen yes|no --owner-active yes|no
--caller-permission-mode M --remote-control yes|no [--final]` decides from values observed that tick (no defaults; a missing
or unreadable one exits 2). The permission mode is the caller's, the session that makes the call. Exit 0 clear now (only with
`--final` after a passed check 2 s to 10 min old), 1 below the limit, 3 state file or report not newer than the Chief of
Staff's request (asked for fresh every time; a session that kept working after its report also exits 3), 4 live work
(background tasks, subagents, queued messages, the owner's screen or typing, or a session that is working or needs input):
wait, nothing is killed, 5 skip the call (the app would prompt, Remote Control, stopped or archived, or refused before), 6
cooldown (30 min) or backoff (5, 15, 45 min after a tool error), 7 re-observe and run `--final`, 8 delete the crons now, as
the last step (re-arm them on any result but a clear that went through). `cos gate clear-result --session ID
ok|refused|unclearable|dropped|reset` records how the call ended; `unclearable` is never retried. Decisions are stored in `needs-input/clear-gate.json`. Each role has its own state file and resume text (table in the
Chief of Staff skill); an interactive worker never gets a COO's. The Communication VP uses the `vp` limit and the CEO the
`cos` limit (`--role comm` and `--role ceo`). The Chief of Staff clears itself with `clear_session {session_id:"self"}`,
the app's only self route, which also stops its loops; it re-arms its loop first thing after, and a tool error restores
`selfClearedAt` so the panel does not wake it every few minutes. `mcp__ccd_session_mgmt__clear_session` is listed by
`cos permissions` (shown; `--apply` refuses inside any Claude session, so only you apply it, in your own terminal). Existing installs whose config still carries exactly the old
defaults (150000, 200000, 150000) get the new ones; any other value is yours. Tests: `tests/test_clear_gate.py`; eval cases
`auto-clear-never-asks-owner` and `blocked-clear-waits-for-live-work` in `tests/autonomy_cases.yaml`.
