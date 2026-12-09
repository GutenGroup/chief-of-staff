# Highlights

The "## Highlights" section of the next GitHub Release: 3-6 plain-language bullets of what users can now do.
Update it in the same change as the feature. CI fails when there are fewer than 3 or more than 6 bullets.

- Autonomy is your switch: `autonomy: on|off` in your own config (`cos autonomy on|off`). Off, the roles ask before they push, merge, send, delete or change access; on, the full unattended experience.
- The Claude directory edition is the whole plugin (autonomy off by default, one line switches it on): skills, commands, hooks, the `cos` command, job runner and Workspace panel, with every path inside the plugin and nothing downloaded.
- `cos runner install` sets up the background job runner (and `cos runner install learning` the weekly review) only when you ask.
- Deep Brain is included: `/chief-of-staff:deep-brain-setup` builds your own Dropbox brain (Personal and Company areas) that every Claude session reads first; hooks, background jobs and the CLAUDE.md block are opt-in.
- Deep Brain filing now tells you when it fails (exit code and Claude's own message) instead of saying it finished.
- Includes 1.10.1: Chief of Staff is built for a Mac with Claude only.
