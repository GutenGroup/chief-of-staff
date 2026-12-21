---
name: deep-brain
description: Rules for reading from and writing into the Deep Brain knowledge areas.
---

# Deep Brain

Deep Brain is a local, file-based knowledge system rooted in the user's Dropbox.

## Read rule

Before editing any Deep Brain area, read its `START_HERE.md` and `RULES.md`. To find something, read `TREE.md`
(question -> folder) and `MANIFEST.md` (every folder), then go straight to the folder.

## Write rule

- If the topic is clearly about a specific company, write into that Company's folder.
- Otherwise write into Personal.
- Unsure means Personal.
- Never copy Personal content into a Company folder.
- Share Personal content with a Company only via `/deep-brain-share`, after explicit user approval.

## Categories

- Categories are learned from the user's own material, never pre-made.
- A person: `People/<Category>/<Name>.md` with a profile and a dated log (newest first).
- A context note: `Context/<Category>/<slug>.md`.
- The area's `_CATEGORIES.md` lists every category (name, kind, since, what it holds). Read it first.
- Reuse a matching category before creating one. Unclear items stay in `Inbox/`.
- Do not move notes between categories by hand; `/chief-of-staff:deep-brain-recalibrate` plans the moves.

## File format

- Every new Markdown file must have frontmatter with `type`, `entity`, and `timestamp`.
- Use ISO dates (`YYYY-MM-DD`).
- Add new entries newest-first.
