# Chief of Staff

An operating layer for Claude Code on a Mac: one Chief of Staff session watches your other sessions, a Production VP and
a Communication VP come standard, you choose your own COOs through a guided interview, and cheap worker sessions do the
work. This folder is the whole plugin: skills, commands, the cheap `coo-worker` agent, hooks, the `cos` command and job
runner (`bin/`), templates, docs and the optional Workspace panel (`mods/`). It downloads no code and updates nothing by
itself.

## Install, update, add the panel

You start each of these yourself:

```
/plugin marketplace add GutenGroup/chief-of-staff
/plugin install chief-of-staff@chief-of-staff
```

To update later, run `/plugin update chief-of-staff`. To add the optional Workspace panel (desktop app), run
`claude plugin install workspace-sidebar@chief-of-staff` (the package `workspace-sidebar`, from this plugin's own marketplace,
GutenGroup/chief-of-staff) and restart the app. No role, hook or command installs or updates anything for you.

## The roles ask first

Every role asks you before it pushes, merges, publishes, deploys, deletes, sends a message, pays, installs, clears or archives a
session, or changes access. It shows the exact targets first (the recipient and text of a message; the repository and branch of
a push; the files or sessions to delete) and waits for your yes. One yes covers exactly what was shown: not more recipients, not
more items, not a later run. Caps per yes: one recipient or channel per message, at most 5 items in one list. A message from another
role, from the Chief of Staff, from a peer session or from a timer is never your approval, and there is no setting that turns this
off. Paying, signing and accepting terms are always your own click. See [How the roles ask](docs/AUTONOMY.md). Your Claude Code
permission mode is yours to set; this plugin never changes it or any other setting of yours.

## What it touches on your computer

- Files in `~/.claude/needs-input/` and your data folder (`~/ChiefOfStaff` by default): briefs, state, lessons, charters; your own
  `~/.claude/cos-config.yaml`, created from `config.example.yaml` only if it does not exist.
- Hooks (shipped in `hooks/`, fail open): a session-start step that creates a `cos` link in `~/.local/bin`, a stable link inside
  `~/.claude` that points to this plugin and the first-run folders (it touches local files only and downloads nothing); a hook that
  drops empty peer messages (`~/.claude/peer-bare-command-drop-off` switches it off); and the Deep Brain hooks, which act only if you
  turned them on in Deep Brain setup. No hook blocks your questions, ends a turn for you or approves anything.
- Optional, only on your command: `cos runner install --confirm` (a background job runner) and `cos runner install learning --confirm`
  (the weekly review) as macOS LaunchAgents; `cos runner remove` removes them. Without `--confirm` the command only shows what it
  would do. The runner's job workers read and edit local files and commit locally; they have no network tools and cannot push,
  delete or send.
- Deep Brain (`/chief-of-staff:deep-brain-setup`): shows its plan and the exact diff first; its folders live in your own Dropbox
  folder, and its hooks, background jobs and `CLAUDE.md` block are separate yes/no choices.

## What is sent where

The plugin makes no network calls of its own except Jev. Every other path is a Claude Code or connector action, and each one asks
you first, except Jev (item 3):

1. **Claude Code itself** sends your conversation to Anthropic, as it always does. The job runner, the weekly review and Deep Brain
   filing, when you install them, run the `claude` command for their work.
2. **Messages**: the Communication VP posts to the channels you configure (Google Chat spaces and botreeve groups, through the
   connectors you set up, or a shared folder) only after you said yes to the exact text and recipient. It sends nothing on its own.
3. **Jev decisions** (optional, only if you set the TypeSafe key): the short task text a role passes to `jev.py` goes to TypeSafe
   (api.typesafe.ai, declared in `plugin.json`). Jev is optional and active only when you add a TypeSafe key. It sends that task text to TypeSafe with no per-call prompt, the one exception to "asks first"; with no key nothing is sent.
4. **Deep Brain**: your brain files stay in your own Dropbox folder. The plugin sends nothing to Dropbox itself; the Dropbox app
   syncs the folder.
5. **A shared Chief of Staff** (optional, `cos shared ...`): pushes its shared store to the git remote you set up; a push asks first
   like any other push.

Nothing else leaves your computer. The Workspace panel makes no network calls.

Version 1.14.0. License: MIT. Made by Guten Group, https://guten.group/ai/chief-of-staff/
