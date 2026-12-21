---
description: Plan (and with --apply, move) notes into the right learned categories, then rebuild the Deep Brain information tree.
---

# `/deep-brain-recalibrate`

Re-sorts a Deep Brain area from what has been learned. It plans first and writes nothing.

1. Run the plan and show its output exactly:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/bin/deepbrain/db.py recalibrate
```

2. Show the user the moves, the "Needs a decision" list and the merge proposals. Ask for one approval. Merge proposals
   are never applied by this command; a merge is a separate, explicit decision.

3. If approved, apply the moves:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/bin/deepbrain/db.py recalibrate --apply
```

Nothing is deleted or overwritten. A name clash gets a numbered suffix. Every move is written to
`RECALIBRATE_LOG.md` in the area, and the area's `MANIFEST.md`, `TREE.md` and `START_HERE.md` are rebuilt.

Items the planner cannot place stay where they are under `Inbox/` or at the area root; decide them by hand or file them
with `/chief-of-staff:deep-brain-file`.
