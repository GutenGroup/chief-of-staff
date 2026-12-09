---
description: The guided interview that chooses your COOs (dialogs only; recommends, you decide)
---
First run `mkdir -p ~/.claude/needs-input && touch ~/.claude/needs-input/interview-active` (the ask gate allows
interview dialogs while that file exists) and remove it with `rm -f ~/.claude/needs-input/interview-active` at the end.
Load the `chief-of-staff` skill and run its section "First run and 'add a COO': the guided interview" from step 1,
even if setup was done before. Every question is an AskUserQuestion dialog with the recommended answer first.
Offer the optional CEO seat (step 6 of the interview). The owner decides which COOs exist; you only recommend. Offer the one-time permissions setup (`/chief-of-staff:permissions`): it shows the exact commands the roles run and,
after one yes, adds them to the owner's own allow-list so the roles stop asking; never run it without that yes. Add a step: set `knowledge_sources` in `~/.claude/cos-config.yaml` to
the folders the system searches before deciding (see `docs/AUTONOMY.md` section 3). Read `~/.claude/chief-of-staff/docs/SETTING-UP-COOS.md` first.
