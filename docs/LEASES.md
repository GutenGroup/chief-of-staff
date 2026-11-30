# Leases: full delegates, no double runs

Fleet mode only (`fleet_mode: lead | member`). In `single` mode `cos.py lease` always answers RUN and writes nothing.

Every Chief of Staff and COO on any device is a full delegate: it decides, routes and asks the owner with the same
authority. Rank does not stop a double run; a **lease** per recurring job does.

## Rules

- One lease per recurring job: `chief-of-staff`, `chief-of-staff-inventory`, `coo-<Project>`, each scheduled run.
  Files: `<fleet_dir>/state/leases/<job>/<device>.json` with `job`, `device`, `holder`, `claimed`, `heartbeat`, `expires`.
- Start of every recurring run: `cos.py lease take <job>`. Exit **0** = run (taken or renewed), **1** = skip (another
  device holds it with a fresh heartbeat), **3** = contested (skip), **2** = usage.
- The configured `lead_machine` holds leases by default: it wins a same-moment race.
- **Failover.** A holder whose heartbeat is older than 60 minutes (two ticks) loses the lease to the first other device
  that runs; the takeover is logged with `cos.py decided`. A returning lead does not take it back until the holder
  runs `cos.py lease release <job>` or the owner says so (`cos.py lease release <job> --device <holder>`).
- **Interactive work** the owner starts on a device always runs there: `--interactive` never claims and never skips. A
  second COO on a device without the project lease works as its delegate: both append to the same report file.
- `cos.py lease status [<job>]` lists every claim.

## Why it is safe on a synced folder

There is no atomic lock, so: one file per claimant (no two devices write the same file); after writing a claim the
device waits `COS_LEASE_SETTLE` seconds (default 3) and re-reads before acting; every device applies the same
tie-break (lead first, then earlier claim, then device name); a sync-conflicted copy, an unreadable or a malformed
claim marks the job **contested** and the run is skipped, never doubled.
