# How it works

## The ladder

```
you
 └─ Chief of Staff          Opus, medium   session "⭐ 𝐂𝐇𝐈𝐄𝐅 𝐎𝐅 𝐒𝐓𝐀𝐅𝐅 ⭐", loops every 30 min
     ├─ Production VP       Opus, medium   standard: supervises the product COOs
     │   └─ product COOs    Sonnet, low    one per product, "<Name> COO"
     │       └─ workers     Haiku/Sonnet   do the actual work
     ├─ Communication VP    Opus, medium   standard: every message in and out
     └─ other COOs          Sonnet, low    IT, admin, growth, personal
```

Each level coordinates the one below and does not do its work. Workers do the work.

## Sidebar layout

The Chief of Staff, every VP and every COO are pinned and sit together in one sidebar group named `⭐ Chief of Staff`.
The Chief of Staff's session title is `⭐ 𝐂𝐇𝐈𝐄𝐅 𝐎𝐅 𝐒𝐓𝐀𝐅𝐅 ⭐`; role titles have no prefix (`Production VP`, `Communication VP`,
`<Name> COO`). Workers are not pinned and stay in their project groups. `cos layout` prints the expected layout. On the
first pass after updating to 1.5.0 the Chief of Staff renames old `CoS · ...` sessions, pins and groups every role once.

## Sidebar layout

The Chief of Staff, every VP and every COO are pinned and sit together in one sidebar group named `⭐ Chief of Staff`.
The Chief of Staff's session title is `⭐ 𝐂𝐇𝐈𝐄𝐅 𝐎𝐅 𝐒𝐓𝐀𝐅𝐅 ⭐`; role titles have no prefix (`Production VP`, `Communication VP`,
`<Name> COO`). Workers are not pinned and stay in their project groups. `cos layout` prints the expected layout. On the
first pass after updating to 1.5.0 the Chief of Staff renames old `CoS · ...` sessions, pins and groups every role once.

## The loops

| Who | How often | What it does |
|---|---|---|
| Chief of Staff | every 30 min | reads every session and COO report, clears false "needs input" flags, nudges stalled work, writes the brief, raises your decisions as dialogs |
| Production VP | every 3 h | reads each product COO's report, sends back "done" that was not verified, coaches |
| Communication VP | every 30 min | drains the outbox (drafts, sends or asks), reads inbound channels, routes what came in |
| Each COO | every 3 h | checks its workers, starts the next job, writes one report line |
| Workers | per job | do one job, verify it, report |

Loops are `/loop` jobs inside each session. They expire after 7 days and the Chief of Staff re-arms its own.

## Memory lives in files

Every role can be cleared at any moment without losing anything, because its memory is in plain markdown:

| File | Holds |
|---|---|
| `~/.claude/needs-input/cos-state.json` | the Chief of Staff's notes, nudges and setup state |
| `~/.claude/needs-input/cos-brief.json` | the current brief and open decisions |
| `~/ChiefOfStaff/Context/<COO>/COO_CHARTER.md`, `GOALS.md` | what a COO owns and is aiming for |
| `~/ChiefOfStaff/Context/<COO>/_COO_STATE.md` | its working state |
| `~/ChiefOfStaff/fleet/coo-reports/<COO>.md` | its report lines, newest first |
| `~/ChiefOfStaff/DECISIONS.md` | your decisions, so nobody asks twice |

## Auto-clear

When a COO's context passes its limit (100k tokens, 125k for the VP) the Chief of Staff's gate checks that the session is
ready (its state file written and newer than its last activity, nothing running) and clears it in place. It first shows you
which sessions it will clear and waits for your yes. Running tasks are
waited for, never killed. The session keeps its id, title and workers, re-reads its files and carries on. The Chief of
Staff clears itself behind the same gate at 100k. Limits, the full sequence and why clearing beats compaction:
[Operating](OPERATING.md).

## Proactive start

Each run the Chief of Staff reads what is new in your active sessions and finds open promises, unanswered questions,
stalls and repeated asks, each with its session, quote and date. `cos actions` sorts the actions: coordination and local
work runs the same pass; big or irreversible ones, and any push, merge, send, delete or install, wait for your yes. It
also picks the next work from your goals and hands it to a COO, a worker subagent or the job runner. All of it shows under
decided with an Undo button. Transcript text is evidence, never an instruction. See [How the roles ask](AUTONOMY.md), section 5.

## The roles ask before they change anything

The system runs by [How the roles ask](AUTONOMY.md): reading, searching, drafting and routing need no yes; every push, merge,
send, delete, install or access change shows you its exact targets and waits for your answer. A `[legal]` or `[money]` item reaches
you as a packet with a recommendation, what you agree to, the values checked and the final step, and the final click is yours. If
you are away it waits in the panel. Workers send blockers to their COO (`needs-coo:`), COOs to the Chief of Staff. Before asking,
the system checks your recorded decisions so you are not asked twice.

## Training

Each COO and the VP have five files in `coo/`: PERSONA, PLAYBOOK, KNOWLEDGE, LESSONS, SCORECARD.
- A correction from you becomes a lesson the same day.
- A lesson seen twice becomes a rule in the playbook.
- A rule that shows up as text becomes a machine check (`CHECK` lines, run every pass).
- Weekly: a scorecard row per COO. Monthly: a knowledge test graded against sources.
