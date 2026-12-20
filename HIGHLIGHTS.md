# Highlights

The "## Highlights" section of the next GitHub Release: 3-6 plain-language bullets of what users can now do.
Update it in the same change as the feature. CI fails when there are fewer than 3 or more than 6 bullets.

- The Claude directory edition always asks first: it never sends, pushes, merges, deletes, installs, clears or archives unless you said yes to that exact step.
- No autonomy switch in the directory edition: nothing lets the roles act without asking.
- Installs are user-started: `cos runner install` (and the weekly review job) only runs when you ask; the directory edition also needs `--confirm`.
- `cos submit` refuses a brief the job runner would reject (for example an empty brief after the front matter).
- Messages through the Communication VP need your yes. Jev is optional, active only when you add a TypeSafe key, and sends task text to TypeSafe with no per-call prompt: the one exception.
- Fixes the nine blocking findings from the directory portal review.
