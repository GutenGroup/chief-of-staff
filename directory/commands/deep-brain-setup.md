---
description: Plan or apply the Deep Brain folder tree and optional hooks, jobs, and Claude context block.
---

# `/deep-brain-setup`

Plan or set up the Deep Brain folder tree, seeded files, and optional launchd jobs / Claude context block.

Before applying, ask for the owner's full name, company names, and the personal north star statement.

Then ask one dialog with three yes/no choices:
1. Turn on the Deep Brain hooks (auto-context on every prompt and session-end staging)?
2. Install the background filing and build jobs?
3. Add the Deep Brain marker block to `~/.claude/CLAUDE.md`?

Run plan first and show its output exactly:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/bin/deepbrain/db.py plan --owner "<owner>" --company "<company>" --north-star "<north star>" --hooks <yes|no> --jobs <yes|no> --claude-md <yes|no>
```

Show the user the full plan output (including the CLAUDE.md unified diff) verbatim. Then ask one approval question. If approved, run:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/bin/deepbrain/db.py setup --apply --owner "<owner>" --company "<company>" --north-star "<north star>" --hooks <yes|no> --jobs <yes|no> --claude-md <yes|no>
```

If the user skipped the jobs option, they can install the jobs later with `/deep-brain-jobs` (which runs `python3 ${CLAUDE_PLUGIN_ROOT}/bin/deepbrain/db.py jobs install`).
