---
description: Show or change the accountability chart: add, remove or move what a seat is accountable for
argument-hint: "[show|add|remove|move] [seat] ..."
---
Run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cos.py seat $ARGUMENTS` (no arguments = `seat show`, the whole chart). The chart is
one file, `ACCOUNTABILITY_CHART.md` in the data folder, yours to edit by hand too. Commands: `show [<Seat>]`,
`add <Seat> "<text>"` ("deals" adds the standard deals line), `remove <Seat> <number|text>`, `move <from> <to> <number|text>`
(logged in `DECISIONS.md`), `owner-type visionary|integrator|none`, `cofounder add "<Name>" visionary|integrator`.
Report the result in one line. Never rewrite a seat's list yourself; use the commands so an update never overwrites it.
