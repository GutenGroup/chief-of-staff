# Leases: full delegates, no double runs

Fleet mode only (`fleet_mode: lead | member`). In `single` mode `cos.py lease` always answers RUN and writes nothing.

Every Chief of Staff and COO on any device is a full delegate: it decides, routes and asks the owner with the same
authority. Rank does not stop a double run; a **lease** per recurring job does.

## Rules

- One lease per recurring job: `chief-of-staff`, `chief-of-staff-inventory`, `coo-<Project>`, each scheduled run.
  Files: `<fleet_dir>/state/leases/<job>/<device>.json` with `job`, `device`, `holder`, `claimed`, `heartbeat`, `expires`.
- Start of every recurring run: `cos.py lease take <job> --every <minutes>` (the job's loop interval: 30 for `chief-of-staff`, 180 for `coo-<Project>`). Exit **0** = run (taken or renewed), **1** = skip (another
  device holds it with a fresh heartbeat), **3** = contested (skip), **2** = usage.
- The configured `lead_machine` holds leases by default: it wins a same-moment race.
- **Failover.** The heartbeat is renewed only when a run starts, so `--every` stores the loop interval in the claim (`interval`, minutes).
  A claim is stale after max(60 minutes, 2 x interval), from the interval stored in that claim. No interval = 60
  minutes; a malformed interval or time = contested. Another device's clock is never believed: each device notes when
  it first saw a claim in its current form and takes over only after it has **itself** watched it unchanged that long,
  on its own uptime clock (after a reboot the watch starts again). So the first run that finds a silent holder skips.
  The takeover is logged with `cos.py decided`. A returning lead does not take it back until the holder
  runs `cos.py lease release <job>` or the owner says so (`cos.py lease release <job> --device <holder>`).
- **Interactive work** the owner starts on a device always runs there: `--interactive` never claims and never skips. A
  second COO on a device without the project lease works as its delegate: both append to the same report file.
- `cos.py lease status [<job>]` lists every claim.

## Why it is safe on a synced folder

There is no atomic lock, so: one file per claimant (no two devices write the same file); after writing a claim the
device waits `COS_LEASE_SETTLE` seconds (default 30) and re-reads before acting; every device applies the same
tie-break (lead first, then earlier claim, then device name); a sync-conflicted copy, an unreadable or a malformed
claim marks the job **contested** and the run is skipped, never doubled.

**Limit, stated plainly:** the settle is a wait, not a lock. If the synced folder takes longer than the settle to carry a
claim to the other device, two devices can still both run the same job once. Raise `COS_LEASE_SETTLE` if your sync is slower.
