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
- The Chief of Staff relays the owner's orders and flags drift. It never commands the CEO on its own judgment and never
  steps between the CEO and the COOs on company work. An order of the owner's that it relays is the owner's order.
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
