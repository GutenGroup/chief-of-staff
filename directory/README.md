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

## Autonomy is your switch

This install ships with autonomy **off**: the roles run with prompts and ask you before they push, merge, send, delete or
change access. To let them act on their own as the [autonomy contract](docs/AUTONOMY.md) describes, set `autonomy: on` in
your own `~/.claude/cos-config.yaml` or run `cos autonomy on` (and set Claude Code's permission mode the way you want it;
this plugin never changes your permission mode or any other setting of yours). `cos autonomy off` turns it back off, and
`cos status` shows the state. Optional, never part of setup: `/chief-of-staff:permissions` lists the exact commands the roles run and, after your yes, adds them to your own allow-list (`cos permissions --remove` undoes it). With autonomy on, only the hard stops reach you: `[legal]` (signing, accepting terms,
attesting), `[money]` (paying, buying, moving money) and `[big]` (big or irreversible steps nobody ordered, in one packet).

## What it touches on your computer

- Files in `~/.claude/needs-input/` and your data folder (`~/ChiefOfStaff` by default): briefs, state, lessons, charters.
- Hooks (shipped in `hooks/`, fail open, stop when `~/.claude/cos-autonomy-off` exists or autonomy is off): a session-start
  bootstrap, an ask gate, a stop guard and a pushback catcher.
- A `cos` link in `~/.local/bin` and a stable link inside `~/.claude` that points to this plugin, created at session start.
- Optional, only on your command: `cos runner install` (a background job runner) and `cos runner install learning` (the
  weekly review) as macOS LaunchAgents; `cos runner remove` removes them.

## What is sent where

Nothing leaves your computer except: (1) optional Jev decisions, only if you set the TypeSafe key, which send the short
task text passed to `jev.py` to TypeSafe (api.typesafe.ai, declared in `plugin.json`); (2) messages you or a COO queue for
the Communication VP, which go only to the channels you configure.

Version 1.12.1. License: MIT. Made by Guten Group, https://guten.group/ai/chief-of-staff/
