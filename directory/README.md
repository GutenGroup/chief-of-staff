# Chief of Staff

An operating layer for Claude Code on a Mac: one Chief of Staff session watches your other sessions, a Production VP and
a Communication VP come standard, you choose your own COOs through a guided interview, and cheap worker sessions do the
work. This folder is the whole plugin: skills, commands, the cheap `coo-worker` agent, hooks, the `cos` command and job
runner (`bin/`), templates, docs and the optional Workspace panel (`mods/`). It downloads no code and updates nothing by
itself; Claude's plugin updater delivers new versions.

## Install

```
/plugin marketplace add GutenGroup/chief-of-staff
/plugin install chief-of-staff@chief-of-staff
```

## One setup so it runs unattended

Run `/chief-of-staff:permissions` once. It lists, by name, the exact commands the roles run (below), you say yes once, and
it adds only those rules to the allow-list in your own `~/.claude/settings.json`. It changes no other setting and no other
tool's files. Undo: `cos permissions --remove`. Without it the plugin works, but the app asks you to approve each command.

| Permission | What it lets the roles do |
|---|---|
| `python3 .../bin/cos.py` | the system's own command: status, ticks, jobs, lessons, precheck, init, runner install/remove |
| `python3 .../bin/comms.py` | queue and read messages for the Communication VP |
| `python3 .../bin/coo_lesson_check.py`, `coo_onboard.py`, `coo_knowledge_test.py`, `coo_weekly_review.py` | COO training and review files |
| `python3 .../bin/jev.py` | optional: sends the text it is given to TypeSafe (typesafe.ai) for a decision; does nothing unless you set the TypeSafe key |
| `Edit` / `Write` of `~/.claude/needs-input/**` and your data folder | the brief, state, lessons and charters the roles keep |

Two hard stops always reach you: `[legal]` (signing, accepting terms, attesting) and `[money]` (paying, buying, moving
money); a big or irreversible step nobody ordered is held for you too, as one `[big]` packet.

## What is sent where

Nothing leaves your computer except: (1) optional Jev decisions, only if you set the TypeSafe key, which send the short
task text passed to `jev.py` to TypeSafe; (2) messages you or a COO queue for the Communication VP, which go only to the
channels you configure. The hooks only deny and inform, fail open, and stop when `~/.claude/cos-autonomy-off` exists.

Version 1.11.0. License: MIT. Made by Guten Group, https://guten.group/ai/chief-of-staff/
