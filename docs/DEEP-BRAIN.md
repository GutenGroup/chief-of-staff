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
right-click, Make Available Offline); it stops with the exact fix if not. It asks for your name, company name(s), north
star and an optional first client, plus three yes/no choices, all off unless you say yes:

- the Deep Brain hooks (session start, prompt search, session capture)
- the background jobs (filing every 30 minutes, rebuilding the boot pages hourly), installed as macOS LaunchAgents only
  on your command (`db.py jobs install`)
- the `~/.claude/CLAUDE.md` block, shown as a diff first; without it you get one line to add yourself

Then it shows the full plan, takes one Approve, builds everything and proves it (files a sample note, rebuilds
`START_HERE.md`, finds the note by search). Re-running changes nothing; `/chief-of-staff:deep-brain-uninstall` removes
hooks, jobs and the block and never your files.

## Commands

`/chief-of-staff:deep-brain-setup`, `-file` (file the Inbox now, or `email <client>` through your own Gmail or Outlook
connector), `-share <file>`, `-status`, `-uninstall`.

## With the Chief of Staff

If `~/.claude/cos-config.yaml` exists, setup points `data_root` at your first Company folder and `knowledge_sources` at
Personal and Company. The filing job runs your own `claude -p` with a fixed tool list (Read, Write, Edit, Glob, Grep)
and no bypass flag, so it counts against your own plan.
