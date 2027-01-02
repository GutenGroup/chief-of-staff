# Operating the system

How the Chief of Staff, the Production VP and the COOs keep running for weeks: where their memory lives, when they
clear, which model and effort each job gets, and how the loops keep going. Every number here is a default you can
change.

## Autonomy and permission mode

Autonomy is one line in your own `~/.claude/cos-config.yaml`: `autonomy: on|off` (`cos autonomy on|off`, `cos status` shows
it). On, the roles act on their own as the [autonomy contract](AUTONOMY.md) says; off, they ask you before any push,
merge, send, delete or access change. Your Claude Code permission mode is yours to set; the plugin never changes it, and
`cos status` shows one line while your sessions run with prompts. The hard stops, `[legal]`, `[money]` and `[big]`,
reach you in every setting. Optional, never part of setup: `/chief-of-staff:permissions` lists the exact commands the roles run and, after your yes, adds them to your own allow-list (`cos permissions --remove` undoes it).

## Memory and clearing

**No role keeps anything important in its conversation.** Its memory is in files, rewritten every pass:

| Role | Its memory | Its training files |
|---|---|---|
| Chief of Staff | `~/.claude/needs-input/cos-state.json` (last run, nudges, what it is watching, up to 10 standing notes, clear log, model audit) and `cos-brief.json` (the brief) | `DECISIONS.md` in the data folder |
| Production VP | `Context/Production_VP/_COO_STATE.md` | `Context/Production_VP/coo/` (persona, playbook, knowledge, lessons, scorecard) |
| Each COO | `Context/<Project>/_COO_STATE.md` (worker ids and status, open PRs, open loops with owners, due times, standing rules) | `Context/<Project>/coo/` (same five files) |

Because of that, any role can be cleared at any moment and pick up where it left off.

**When each role clears** (tokens in its context window):

| Role | Clears at | Config key |
|---|---|---|
| Chief of Staff (Opus 5.6) | 100,000 | `clear_at_cos` |
| Production VP (Opus 5.6) | 125,000 | `clear_at_vp` |
| Each COO (Sonnet 5.6) | 100,000 | `clear_at_coo` |
| Interactive worker session | 100,000 | `clear_at_worker` |

Subagent workers and job-runner jobs start clean every job, so they never reach a limit. The numbers and their reasons
are in [Reference](REFERENCE.md#context-limits-per-role-and-model).
Change them in `~/.claude/cos-config.yaml`; `cos status` shows the values in use (50,000 is the floor).

**The clear sequence for a COO or the VP** (the Chief of Staff runs it hourly):

1. It reads the session's usage. At or over its limit it asks the session to write its state file (each role has its
   own: a COO or VP `_COO_STATE.md`, an interactive worker `workers/<title>.md`), complete and dated, and reply
   `state written, ready to clear` with its counts of crons, background tasks and running subagents.
2. `cos gate clear` decides from values observed that tick (no defaults; a missing one is refused). The state file and the
   session's report must both be newer than the Chief of Staff's request, asked for fresh every time, and the session must
   be idle (a working or waiting session is waited for), nothing running or queued, not on your screen, you not typing in
   it, and the caller's permission mode must not show the app's approval dialog (only a bypass mode or an allow rule counts;
   auto mode may still prompt). Running work is waited for, never killed. The crons are deleted last, and re-armed if the
   clear then does not happen. The gate asks for a re-check right before the call, allows no second clear within 30 minutes,
   backs off 5, 15, then 45 minutes after a tool error, and never retries a session the app said it will not clear.
3. A pinned session that is not on screen is unpinned right before the call and re-pinned after it.
4. Right after the clear it sends: "You were cleared. Re-read your skill and your state file, re-arm your loop, report
   one line." The session keeps its id, title, sidebar group and worker links.

**The Chief of Staff clears itself**, behind the same gate. At its own limit it finishes the pass, writes `cos-state.json`,
runs the gate with its own values and, only on a yes, sets `selfClearedAt` and calls `clear_session` with `session_id: "self"`. The app runs the call when its turn ends, so a result with no error is success.
That call clears when its turn ends and stops its loop, so its first turn after the clear re-arms `/chief-of-staff` and
keeps the same seat (`roles.json` and `cosSessionId` are untouched). The Workspace panel wakes it about two minutes later.
It is the app's only self-clear route. A tool error restores `selfClearedAt`, so the panel does not wake it every few
minutes, and the gate backs off.

**Your permission mode.** The plugin's own flow never asks you to clear a session. The app's approval dialog for
`clear_session` is the app's own: in a prompting permission mode it would show, so the gate skips the call instead of
raising it, and the role simply works on. In a bypass mode, or with the rule added by `cos permissions` (optional, shown only, and only ever applied by you in your
own terminal), the clear goes through; auto mode may still prompt. A session served by a Remote Control client cannot be
cleared. The Communication VP uses the VP limit and the CEO the Chief of Staff limit.

**Why clearing beats compaction.** Compaction squeezes a long conversation into a summary the model wrote for itself:
details drop out without anyone deciding which, old mistakes can survive as "facts", and the summary still costs
tokens on every turn. A clear starts from files you can read, edit and correct. What survives a clear is exactly what
the role wrote down on purpose.

## Max context

Opus 5.6 and Sonnet 5.6 both come with a 1M token window (128k maximum output). A role could keep going until the window is full. It doesn't,
for two reasons:

- **Cost.** Every turn re-reads the whole context. A role at 600k tokens pays about four times as much per turn as the
  same role at 150k, for the same pass.
- **Quality.** Models attend less well to the middle of a very long context. A fresh role reading a 2-page state file
  makes better calls than one digging through 600k tokens of old turns.

So the limits sit far below the maximum. The VP gets a little more (125k) because one of its
passes reads several product COOs' reports and diffs. Raise a limit only if a role clears more than about once a day
and you can see it losing the thread. Lower one if your usage is high.

## Models and effort

The Chief of Staff checks every session it reads (`model` and `effort`) and moves drifted ones back. COOs set the
same for every worker they start.

| Task | Model | Effort |
|---|---|---|
| Search, status, triage, monitors | Haiku | low |
| Mechanical code: edits, tests, migrations, boilerplate | Sonnet (or a cheaper coding agent you trust) | low |
| Multistep or unclear code | Sonnet | medium |
| Original design, architecture, judgment | Opus | medium |
| Verification, security review | the worker's model | high, for that step only, then back down |
| COO routine pass | Sonnet | low |
| COO planning or decision pass | Sonnet | medium |
| Production VP | Opus | medium, delegate-only |
| Chief of Staff | Opus | medium |

**Effort stays low by default.** Higher effort buys more checking of its own work and more decisions made on your
behalf; it does not make the model smarter. On a clearly specified task low and high land close together. On a vague
task high effort just fills the gaps with more guesses. So the rule is: **spend effort on the spec and the verify,
never the build.** Get the task clear first (the COO's brief says what done looks like and how to check it), build on
low, then raise effort only for the verification step.

**Never `max`, never fast mode by default.** A worker left on Opus `max` for a routine edit can burn many times the
credits of a Sonnet `low` worker for the same result. That is why the audit runs every pass: sessions the Chief of
Staff or a COO started are fixed and logged (`model_audit` in `cos-state.json`); sessions you started are never
changed, you get one line in the brief instead.

## Loops and cadence

| Who | Loop | Started by |
|---|---|---|
| Chief of Staff | every 30 min (`*/30 * * * *`, prompt `/chief-of-staff`) | itself, on its first run |
| Production VP | every 3 h (`/loop 3h /project-coo`) | the Chief of Staff, at setup |
| Each COO | every 3 h (`/loop 3h /project-coo`) | the Chief of Staff, at setup or `/add-coo` |

- **Duplicate-tick guard.** The loop and the Workspace panel can both wake the Chief of Staff. Each pass starts with
  `cos tick-check`: when nothing it reads has changed since the last complete pass, it prints `SKIP` and the pass ends
  at once. A pass that ran to the end records itself with `cos tick-complete`. A direct question from you always runs.
- **Loops expire after 7 days.** Claude Code ends `/loop` jobs after a week. The Chief of Staff checks `CronList` at
  the start of every run and re-arms its own loop when it is gone. A COO silent for more than 4 hours (one missed
  3-hour pass plus margin) gets resumed with a full brief, which includes re-arming its loop. You hear about it only if
  it stays down after one resume.
- **A pass with no change writes nothing and sends nothing.** Quiet weeks cost little.

## Decisions with Jev (optional)

With a Jev key the roles ask a small calibrated model four questions before they act: who should get this work, how
much effort it needs, whether an action is safe to take alone, and whether to retry after a failure. Without a key they
use their own judgment. See [With and without Jev](JEV.md).

## A shared instance

One computer holds the instance's loop. Keep its lease with the line `cos shared runner` prints, every 3 minutes. If
that computer stays silent, another may take over after watching it for 15 minutes.
