# Highlights

The "## Highlights" section of the next GitHub Release: 3-6 plain-language bullets of what users can now do.
Update it in the same change as the feature. CI fails when there are fewer than 3 or more than 6 bullets.

- A recorded pause now stops a restart in code: before any stopped session or job is started again, `cos` checks the pauses itself.
- `cos gate pause` records a pause tied to the session, so renaming the session does not lift it.
- While any pause is recorded, a restart of a session that cannot be identified is refused; without the Workspace panel that means every restart.
