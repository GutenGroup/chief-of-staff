---
description: Optional: add the commands the roles run to your own allow-list, after you say yes once
---
Run `python3 ~/.claude/chief-of-staff/bin/cos.py permissions` and show the owner the named list it prints, word for word.
Then tell the owner: "These are only shown, never added for you. To add them yourself, run this in your own terminal:
`python3 ~/.claude/chief-of-staff/bin/cos.py permissions --apply`." Do not run `--apply` from this session: it refuses inside any
Claude session. The command only adds the listed rules to the allow-list in the owner's own `~/.claude/settings.json`; it never
edits any other setting or any other tool's file. To undo, run `python3 ~/.claude/chief-of-staff/bin/cos.py permissions --remove`
in the same terminal.
