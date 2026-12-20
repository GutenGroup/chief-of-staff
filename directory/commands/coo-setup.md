---
description: The guided interview that chooses your COOs (dialogs only; recommends, you decide)
---
First run `mkdir -p ~/.claude/needs-input && touch ~/.claude/needs-input/interview-active` (the ask gate allows
interview dialogs while that file exists) and remove it with `rm -f ~/.claude/needs-input/interview-active` at the end.
Load the `chief-of-staff` skill and run its section "First run and 'add a COO': the guided interview" from step 1,
even if setup was done before. Every question is an AskUserQuestion dialog with the recommended answer first.
Offer the optional CEO seat (step 6 of the interview). The owner decides which COOs exist; you only recommend. Tell the owner in one line that the roles always ask before they push, merge, send, delete or change access, and that their Claude Code permission mode is theirs to set. Add a step: set `knowledge_sources` in `~/.claude/cos-config.yaml` to
the folders the system searches before deciding (see `docs/AUTONOMY.md` section 3). Read `${CLAUDE_PLUGIN_ROOT}/docs/SETTING-UP-COOS.md` first.
