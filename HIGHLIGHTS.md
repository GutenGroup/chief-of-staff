# Highlights

The "## Highlights" section of the next GitHub Release: 3-6 plain-language bullets of what users can now do.
Update it in the same change as the feature. CI fails when there are fewer than 3 or more than 6 bullets.

- The Workspace panel (2.2.1) now installs its 1.8.1 update: it lists every session, so the pause check can identify them.
- A recorded pause stops a restart in code: before any stopped session or job is started again, `cos` checks the pauses itself, and a rename does not lift one tied to a session.
- While any pause is recorded, a restart of a session that cannot be identified is refused; without the Workspace panel that means every restart.
