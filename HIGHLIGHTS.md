# Highlights

The "## Highlights" section of the next GitHub Release: 3-6 plain-language bullets of what users can now do.
Update it in the same change as the feature. CI fails when there are fewer than 3 or more than 6 bullets.

- Codex users: `cos.py codex-sync` gives every role (Chief of Staff, VPs, each COO) its own Codex project on the same files, one copy of the memory.
- Codex mirrors act only when you work in them; they never schedule, send or merge.
- `cos.py codex-schedule` runs a report-only Chief of Staff pass on Codex: every tool off, one status line per run.
- `cos.py codex-sync --check` fails when the Codex projects no longer match your list of roles.
