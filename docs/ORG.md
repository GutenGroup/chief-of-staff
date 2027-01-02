# Organization and authority

**Tightly aligned, loosely coupled.** One set of goals for everyone (Rocks and Scorecard); each seat decides inside its
own lane.

## Chart (with the optional CEO seat)

```
Owner (Visionary)
 |-- Chief of Staff        owner's staff office
 |-- Communication VP      owner's staff: messages in and out
 |-- CEO (Integrator)      runs the company
      |-- Production VP    how products are built
      |     `-- product COOs -> workers
      `-- other company COOs -> workers
```

COOs for the owner's personal areas stay under the Chief of Staff. The Communication VP reports to the Chief of Staff
and carries messages for every seat; the CEO sends its own deals and announcements in its own voice.

**Without a CEO seat** (the default): the Production VP and every COO report to the Chief of Staff, as before.

The chart below is the reporting line; who is accountable for what is the accountability chart (last section).

## Authority

| Seat | Takes orders from | Orders | Reports to | Can be overruled by |
|---|---|---|---|---|
| Owner | nobody | everyone | | |
| Chief of Staff | owner | the AI fleet's upkeep; relays the owner's orders; COOs for personal areas | owner | owner |
| Communication VP | owner, Chief of Staff | nobody | Chief of Staff | owner, Chief of Staff |
| CEO | owner | Production VP, company COOs (goals and measures, not methods) | owner (checked by the Chief of Staff) | owner |
| Production VP | CEO; owner (directly or relayed by the Chief of Staff) | product COOs (build standard) | CEO | CEO, owner |
| Company COO | CEO (goals), Production VP (build standard, product COOs) | its workers | CEO; product COOs send build status to the Production VP | CEO, owner |

Rules:
- The Chief of Staff relays the owner's orders and flags drift. It never commands the CEO on its own judgment. An order
  of the owner's that it relays is the owner's order. Conflicts between seats go to the Chief of Staff; the CEO gets
  outcomes against goals, never approvals.
- **A relayed yes is the owner's yes (1.15.1).** An order or yes the owner gives the CEO or the Chief of Staff, relayed
  with the owner's own words and when he said it, IS the owner's order. The receiving seat acts on it and never asks the
  owner again. Seats never hold out for "the owner's yes in my own session". This covers approvals and answers to a
  seat's open question: the seat closes the question when the CEO or the Chief of Staff relays the verbatim answer.
  The order runs at the scope the owner's words set (`docs/AUTONOMY.md` section 5b).
- **Hard stops are unchanged.** Signing or accepting legal terms, paying or moving money, and the owner-ready
  `[legal]`, `[money]` and `[big]` packets still go to the owner's own click, whoever relays the yes. A shared instance's
  presence-key packets (section 10 of `docs/AUTONOMY.md`) are the same.
- Keeping the fleet running (sessions, models, sidebar) is the Chief of Staff's job in every seat's session; it is not
  company direction.
- `[legal]`, `[money]` and `[big]` packets go to the owner's desk, which the Chief of Staff runs.

## Seats and accountabilities (1.20.0)

Every seat has a short list of what it is accountable for, in one file you own: `ACCOUNTABILITY_CHART.md` in the data
folder, one `### <Seat>` heading per seat with 3-5 bullets. The idea is the common one of a visionary and an integrator
pairing up: the visionary sets direction, finds ideas and holds the key outside relationships; the integrator runs the
plan, the weekly check of goals and numbers, and gets a goal that is behind fixed. This is not a certified method and
uses nobody's trademark.

- **One setup question:** "Are you the Visionary or the Integrator?" The CEO seat gets the opposite role. Co-founders can
  be added by name (`cos.py seat cofounder add "<Name>" visionary|integrator`). Skip the question and there is no CEO seat:
  nothing changes. An existing install is asked once; until answered nothing changes (`owner_type` in your config).
- **Defaults.** Integrator CEO (visionary owner): the plan with a few goals and one owner each; the weekly check of the
  goals and numbers; getting a goal's owner to fix it when behind. Visionary CEO (integrator owner): where the company is
  heading, new ideas and opportunities, the important outside relationships; the owner then runs the plan and the weekly
  check. The Chief of Staff: problems between seats, the owner's desk, the AI seats running. The Production VP,
  Communication VP and COOs: their own areas. "Deals" is open: put it on any seat with `cos.py seat add <Seat> deals`.
- **Yours to edit.** Edit the file, or run `cos.py seat add|remove|move` (`/seat`); a move between seats is logged in
  `DECISIONS.md`. Updates and reinstalls add only a seat or section that is missing and never overwrite your edits.
- **Every role reads its own section at the start of a pass** (`cos.py seat show "<Seat>"`) and stays out of what is on
  another seat's list. `cos.py gate seat <role> "<action>"` refuses to send the CEO an approval ask (a text, fix, release,
  purchase or design) and names the seat that owns the call; a COO lesson check catches "asked the CEO to approve".
