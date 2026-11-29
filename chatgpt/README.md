# Chief of Staff (ChatGPT edition)

Role skills for running many work streams like a small company: a Chief of Staff, a Production VP, a Communication VP,
one COO per project and the Helm operating model. The `chief-of-staff` app (https://guten.group/api/cos-mcp/) adds three read-only tools: explain
a role, show a demo brief, and point to the open source install. It holds no user data.

## Local Codex runtime (included)

The package includes the local helper scripts, templates, documentation and role instructions in `runtime/`.
It needs Python 3 and the local Codex app, with no repository clone or other assistant installation:

```sh
python3 /absolute/path/to/this/plugin/runtime/bin/cos_install.py --surface codex --yes
```

This creates shared configuration under `~/.config/chief-of-staff/` and copies the runtime there so package updates
do not break it. It preserves existing records and configuration. It never enables hooks, changes permissions or
pretends that installing files starts chats or schedules. The native adapter then starts and verifies the roles.
See `runtime/docs/CODEX.md` for shared identity and operational setup.

In a cloud chat without local execution these bundled files are documentation, not a running local service. The
three read-only app tools still have no access to private records, scheduling, or local execution.

Version 1.8.0. License: MIT. Made by Guten Group, https://guten.group/ai/chief-of-staff/. Source: https://github.com/GutenGroup/chief-of-staff
