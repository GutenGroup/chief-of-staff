---
name: deep-brain-uninstall
description: Remove Deep Brain integration from this Mac. Brain files are never touched.
---

# `/deep-brain-uninstall`

Removes the Deep Brain integration after one confirmation.

## Usage

```text
/deep-brain-uninstall
```

## What it does

1. Shows the list below and asks one confirmation dialog; nothing is removed before the yes.
2. After the yes, runs:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/bin/deepbrain/db.py uninstall --yes
```

3. Reports the result.

## What is removed

- The `<!-- deep-brain:begin -->...<!-- deep-brain:end -->` block from `~/.claude/CLAUDE.md`
- The `~/.deep-brain/plugin` symlink
- The `~/.deep-brain/status.json` file
- The `com.deepbrain.filing.plist` and `com.deepbrain.builder.plist` LaunchAgents

Your brain files in Dropbox are never touched.
