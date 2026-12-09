---
description: Optional: add the commands the roles run to your own allow-list, after you say yes once
---
Run `python3 ~/.claude/chief-of-staff/bin/cos.py permissions` and show the owner the named list it prints, word for word.
Ask one AskUserQuestion dialog: "Add these permissions to your own settings so the roles stop asking?" with options
"Yes, add them" (recommended), "No, keep asking". On yes, run `python3 ~/.claude/chief-of-staff/bin/cos.py permissions --apply`
and report the lines it prints. On no, change nothing. The command only adds the listed rules to the allow-list in the
owner's own `~/.claude/settings.json`; it never edits any other setting or any other tool's file. To undo:
`python3 ~/.claude/chief-of-staff/bin/cos.py permissions --remove`.
