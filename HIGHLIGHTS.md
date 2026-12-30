# Highlights

The "## Highlights" section of the next GitHub Release: 3-6 plain-language bullets of what users can now do.
Update it in the same change as the feature. CI fails when there are fewer than 3 or more than 6 bullets.

- GitHub edition: autonomy is your switch (`autonomy: on|off` in your own config, `cos autonomy on|off`). Off, the roles ask before they push, merge, send, delete or change access. On, they can no longer ask you to sign in or send a code: the ask is refused and pointed at their own access (`access_registry:` names each service's route).
- The Claude directory edition always asks first: it never sends, pushes, merges, deletes, installs, clears or archives unless you said yes to that exact step, and it has no autonomy switch. Its Communication VP records a send only with your quoted yes, its workers have no shell, and its README lists every outbound path.
- `cos runner install` sets up the background job runner (and `cos runner install learning` the weekly review) only when you ask; the directory edition also needs `--confirm`.
- Deep Brain is included: `/chief-of-staff:deep-brain-setup` builds your own Dropbox brain (Personal and Company areas) that every Claude session reads first; hooks, background jobs and the CLAUDE.md block are opt-in. Filing now says when it fails (exit code and Claude's own message) instead of claiming it finished.
- Quiet mode: the Chief of Staff stays out of a COO you are working with. A COO's turn end triggers a silent stall check; it unblocks a stalled COO itself and reaches you only for legal, money or big packets. No nudges while you typed there in the last 60 minutes. A yes you give the CEO or the Chief of Staff, relayed with your own words, counts as your yes: the roles act on it and stop asking again; legal, money and big steps still wait for your own click.
- Done means live: a COO owns every request until it is live, closes each action only with a live sha, link or message id, and treats an opened PR as not done. The Production VP checks every product's open PRs and requests daily, and a report that says done with a PR still open is flagged.
