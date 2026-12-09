# Deep Brain

One command, `/chief-of-staff:deep-brain-setup`, gives a consultant or small-business owner their own Deep Brain: a
Dropbox folder with a fixed structure, rule files and templates that every Claude session on their Mac reads first and
writes back to. Mac and Claude only; your Dropbox and Claude plan are all it needs, no server, nothing leaves your Dropbox.

## Two areas, Dropbox sharing is the access control

| Area | Path | Who sees it |
|---|---|---|
| Personal | `Dropbox/Deep Brain/Personal/` | you only (never shared) |
| Company | `Dropbox/Deep Brain/<Company>/` | you and the teammates you invite (a normal Dropbox shared folder) |

Claude writes a client, project, team or company fact to Company and everything else to Personal; when unsure it is
Personal. It never copies a Personal file into Company: `/chief-of-staff:deep-brain-share <file>` does that, after you
approve.

## Setup: one dialog, one approval

Setup checks macOS, Claude Code, Dropbox, and that the folder is inside Dropbox and set to *Available offline* (Finder,
right-click, Make Available Offline); it stops with the exact fix if not. It asks for your name and company name(s),
plus three yes/no choices, all off unless you say yes:

- the Deep Brain hooks (session start, prompt search, session capture)
- the background jobs (filing every 30 minutes, rebuilding the boot pages hourly), installed as macOS LaunchAgents only
  on your command (`db.py jobs install`)
- the `~/.claude/CLAUDE.md` block, shown as a diff first; without it you get one line to add yourself

Setup creates only what every area needs: `Inbox/` (with `processed/`), `Archive/`, `RULES.md`, `DECISIONS.md`, and the
generated `START_HERE.md`, `MANIFEST.md` and `TREE.md`. It seeds no categories and no templates folders. Then it shows the
full plan, takes one Approve, builds everything and proves it (files a sample note to `Archive/`, rebuilds
`START_HERE.md`, finds the note by search). Re-running changes nothing; `/chief-of-staff:deep-brain-uninstall` removes
hooks, jobs and the block and never your files.

## Categories are learned, not pre-made

Nothing about people or topics is built in. When the filer first sees a person or a topic in your own material, it
creates a category for it and records the category in the area's `_CATEGORIES.md` (one line each: name, kind, since,
what it holds):

- a person goes to `People/<Category>/<Name>.md`, a profile with a dated log, newest first
- a context note (a client, project, topic, decision, meeting) goes to `Context/<Category>/<slug>.md`

Before creating a category the filer reuses a learned one with the same meaning (case, punctuation and plural ignored).
Anything unclear stays in `Inbox/`; nothing is guessed.

## Recalibrate: re-sort and rebuild the map

`/chief-of-staff:deep-brain-recalibrate` (or `db.py recalibrate`) plans first and writes nothing:

- notes sitting in the wrong place (a person note outside `People/`, a context note at the area root or in `Notes/`)
  are listed as `file -> new location (reason)`
- notes it cannot place are listed under "Needs a decision" and left alone
- near-duplicate categories are listed as merge proposals; they are never merged automatically

`db.py recalibrate --apply` moves the planned notes. It never deletes or overwrites: a name clash gets a numbered suffix
(`mom-2.md`). Every move is written to `RECALIBRATE_LOG.md` in that area, so each one can be reversed by hand. Then it
rebuilds `MANIFEST.md`, `TREE.md` and `START_HERE.md`.

## The information tree

Every build writes, per area:

- `TREE.md`: a "where to look" map from question to folder (a person, a context note, what we decided, what is waiting,
  raw material), built from the learned categories
- `MANIFEST.md`: every folder with its purpose, file count and newest files, then every file
- `START_HERE.md`: points to both

An AI session reads `START_HERE.md`, then `TREE.md`, and goes straight to the folder.

## Commands

`/chief-of-staff:deep-brain-setup`, `-file` (file the Inbox now, or `email <client>` through your own Gmail or Outlook
connector), `-recalibrate` (plan, `--apply` to move), `-share <file>`, `-status`, `-uninstall`.

## With the Chief of Staff

If `~/.claude/cos-config.yaml` exists, setup points `data_root` at your first Company folder and `knowledge_sources` at
Personal and Company. The filing job runs your own `claude -p` with a fixed tool list (Read, Write, Edit, Glob, Grep)
and no bypass flag, so it counts against your own plan.
