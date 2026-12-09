Implement a user-switchable autonomy flag for the chief-of-staff plugin (this repo).

Today the autonomy hooks (hooks/ask-gate.py, stop-guard.py, pushback-catcher.py via hooks/autonomy_common.py) are inert only when the kill-switch FILE `~/.claude/cos-autonomy-off` exists (bin/costate.off_switch). Add a second, user-editable switch in the user's own cos-config.yaml: key `autonomy: on|off` (default `on`, values case-insensitive, anything else = on).

1. bin/cosconfig.py: add "autonomy": "on" to the defaults and normalise it to "on"/"off" like autonomy_scope is.
2. bin/costate.py: add `autonomy_on(where, cfg=None)` returning False when the kill-switch file exists OR the config `autonomy` is off, else True. When cfg is None, read the config file at where["config"] with a tiny regex (^autonomy\s*:\s*["']?(\w+)), no yaml dependency.
3. hooks/autonomy_common.py: `kill_switch()` must now return True when autonomy is off by either mechanism (use costate.autonomy_on). Keep everything else.
4. NEW bin/cos_autonomy.py with: `state(where, cfg)` -> ("on"|"off", reason) where reason is "kill switch file", "autonomy: off in cos-config.yaml" or "default"; `set_mode(where, mode)` -> edits ONLY the `autonomy:` line of the user's own cos-config.yaml (replace in place, or append `autonomy: <mode>` if missing, create the file with that single line if the file is missing; keep every other line byte for byte; atomic write; also when switching ON remove the kill-switch file if present) and returns a one-line message; `main(args)` implementing `cos.py autonomy` / `autonomy on` / `autonomy off` / `autonomy status` printing e.g. `autonomy: off (autonomy: off in cos-config.yaml)` and for `on` `autonomy: on`. Use cosconfig/costate for paths like the other bin modules do (look at how bin/cos_gate.py or bin/cos_codex.py import them).
5. config.example.yaml: document the new `autonomy:` key right above autonomy_scope (comment: "on = roles act on their own as the autonomy contract says; off = roles ask you before pushing, merging, sending, deleting or changing access"). Keep the value `on` in this file.
6. tests/test_autonomy_hooks.py: add tests: hooks inert when config says `autonomy: off` (ask gate lets a question through), active when `on`; kill switch file still wins; cos_autonomy.set_mode keeps other lines byte for byte, creates the file when missing, removes the kill switch file on `on`; state() reasons. Follow the existing test style in that file (scratch HOME).
Do NOT edit bin/cos.py (the caller wires `autonomy` into it).

Reply ONLY with the COMPLETE new content of every file you create or change, no commentary, in this format:
=== FILE: relative/path ===
<full file content>
=== END ===
Python 3.9 compatible, stdlib only. Do not mention any private company names. Keep changes minimal and surgical.
