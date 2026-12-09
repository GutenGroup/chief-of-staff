---
name: deep-brain
description: Rules for reading from and writing into the Deep Brain knowledge areas.
---

# Deep Brain

Deep Brain is a local, file-based knowledge system rooted in the user's Dropbox.

## Read rule

Before editing any Deep Brain area, read its `START_HERE.md` and `RULES.md`.

## Write rule

- If the topic is clearly about a specific company, write into that Company's folder.
- Otherwise write into Personal.
- Unsure means Personal.
- Never copy Personal content into a Company folder.
- Share Personal content with a Company only via `/deep-brain-share`, after explicit user approval.

## File format

- Every new Markdown file must have frontmatter with `type`, `entity`, and `timestamp`.
- Use ISO dates (`YYYY-MM-DD`).
- Add new entries newest-first.
