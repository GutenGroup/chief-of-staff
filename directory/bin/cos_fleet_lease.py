#!/usr/bin/env python3
"""cos_fleet_lease.py - leases for recurring runs (fleet mode). Every Chief of Staff and COO on any device is a full delegate;
double runs are prevented by a lease per recurring job, not by rank.

  cos.py lease take <job> [--every <minutes>] [--interactive]   RUN (exit 0) = this device holds the lease (taken or renewed): do the run
                                            SKIP (exit 1) = another device holds it with a fresh heartbeat
                                            CONTESTED (exit 3) = a conflicted copy, an unreadable or a malformed claim: skip
                                            --every: this job's loop interval, stored in the claim; the claim is stale after
                                            max(60 min, 2 x interval), read from the claim itself on every device
                                            --interactive: the owner started this here; always runs, never claims. When
                                            another device holds the lease it says so: work as its delegate (same report file)
  cos.py lease release <job> [--device M]   give the lease up (--device: the owner frees another device's claim)
  cos.py lease status [<job>]               every claim: device, holder, heartbeat age, live or stale

Files: <fleet>/state/leases/<job>/<device>.json, one file per claimant, so no two devices write the same file.
Single mode: always RUN, nothing is written. Exit 2 = usage.
"""
import json
import math
import os
import re
import sys
import time

import cos_lease
import cosconfig as C

CLOCK = cos_lease.Clock()   # uptime and boot id: readings that compare across runs on this computer

STALE_S = 60 * 60          # floor: a claim is stale after max(this, 2 x its stored interval)
SETTLE_S = 30.0            # the shared folder has no atomic lock: wait for sync, then re-read before acting
NAME_RX = re.compile(r"^[\w][\w.-]*$", re.A)
FILE_RX = re.compile(r"^[\w-]+\.json$", re.A)


def settle_s():
    try:
        return max(0.0, float(os.environ.get("COS_LEASE_SETTLE", SETTLE_S)))
    except ValueError:
        return SETTLE_S


def lease_root():
    return os.path.join(C.FLEET, "state", "leases")


def safe_job(name):
    name = re.sub(r"\s+", "-", (name or "").strip())
    return name if NAME_RX.match(name) and ".." not in name else ""


def read_claims(folder):
    """-> (claims, contested). claims: device -> dict. contested: a reason string or ''."""
    claims, contested = {}, ""
    try:
        names = sorted(os.listdir(folder))
    except FileNotFoundError:
        return claims, ""
    except OSError as e:
        return claims, "unreadable folder (%s)" % e.__class__.__name__
    for n in names:
        if n.startswith(".") and n.endswith(".tmp"):
            continue
        dev = n[:-5]
        if not FILE_RX.match(n) or not dev:
            contested = contested or "conflicted or foreign file %s" % n
            continue
        try:
            with open(os.path.join(folder, n), encoding="utf-8") as f:
                d = json.load(f)
            if not isinstance(d, dict) or d.get("device") != dev:
                raise ValueError("device mismatch")
            d["heartbeat"] = float(d["heartbeat"])
            d["claimed"] = float(d["claimed"])
            if not (math.isfinite(d["heartbeat"]) and math.isfinite(d["claimed"])):
                raise ValueError("not a time")
            gone = d.get("supersedes", {})
            if not isinstance(gone, dict) or not all(isinstance(v, (int, float)) for v in gone.values()):
                raise ValueError("bad supersedes")
            d["holder"] = str(d.get("holder") or "")
            if d.get("interval") is not None:   # absent = 60 minutes; present but bad = contested
                iv = d["interval"]
                if isinstance(iv, bool) or not isinstance(iv, (int, float)) or not 0 < iv < 1e7 or iv != iv:
                    raise ValueError("bad interval")
        except (OSError, ValueError, KeyError, TypeError):
            contested = contested or "unreadable or malformed claim %s" % n
            continue
        claims[dev] = d
    return claims, contested


# ---------------------------------------------------------------- liveness, judged on this computer's own clock
def notes_file():
    return os.path.join(C.STATE, "lease-watch-%s.json" % C.MACHINE)


def _notes():
    try:
        with open(notes_file(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def silent_for(job, d):
    """Seconds this computer has itself watched another device's claim stay exactly as it is. Its time values are
    never compared with this clock. 0 the first time, after a change, a reboot or a clock that went back."""
    key, mark = "%s/%s" % (job, d["device"]), [d["claimed"], d["heartbeat"]]
    notes, boot = _notes(), CLOCK.boot()
    seen = notes.get(key)
    if seen and boot and seen.get("boot") == boot and seen.get("mark") == mark:
        ages = (CLOCK.mono() - seen["mono"], CLOCK.wall() - seen["wall"])
        if min(ages) >= 0:
            return min(ages)
    notes[key] = {"mark": mark, "boot": boot, "mono": CLOCK.mono(), "wall": CLOCK.wall()}
    os.makedirs(C.STATE, exist_ok=True)
    tmp = "%s.%d.tmp" % (notes_file(), os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(notes, f)
    os.replace(tmp, notes_file())
    return 0


def age_s(job, d):
    """How long a claim has been without a heartbeat: for this computer's own claim, by the time it wrote itself;
    for another's, by how long this computer has watched it unchanged."""
    if d["device"] == C.MACHINE:
        age = time.time() - d["heartbeat"]
        return age if age > -60 else float(stale_s(d))
    return silent_for(job, d)


def stale_s(d):
    """Seconds without a heartbeat after which this claim is stale: judged from the interval stored in the claim."""
    return max(STALE_S, 2 * 60 * d["interval"]) if d.get("interval") else STALE_S


def live(job, d):
    return age_s(job, d) < stale_s(d)


def order(d, lead):
    """Deterministic tie-break, identical on every device: the lead first, then the earlier claim, then the name."""
    return (0 if d["device"] == lead else 1, d["claimed"], d["device"])


def write_claim(folder, d):
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(os.path.dirname(folder), ".%s.%d.tmp" % (d["device"], os.getpid()))
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, os.path.join(folder, d["device"] + ".json"))


def holder_of(job, claims, lead):
    # A claim another claim took over stays out until it changes: no computer has to watch it die a second time.
    replaced = {(dev, beat) for d in claims.values() for dev, beat in d.get("supersedes", {}).items()}
    alive = [d for d in claims.values() if (d["device"], d["heartbeat"]) not in replaced and live(job, d)]
    return min(alive, key=lambda d: order(d, lead)) if alive else None


def log_decided(text):
    import cos
    cos.cmd_decided([text])


def fmt(job, d):
    age = age_s(job, d)
    return "%s: device %s, holder %s, %s %d min, stale after %d min, %s" % (
        job, d["device"], d["holder"] or "-",
        "heartbeat" if d["device"] == C.MACHINE else "watched silent", age // 60, stale_s(d) // 60,
        "live" if age < stale_s(d) else "stale")


def take(job, interactive=False, every=None):
    if C.MODE == "single":
        print("RUN: single mode, no lease")
        return 0
    folder = os.path.join(lease_root(), job)
    me, lead = C.MACHINE, str(C.CONFIG.get("lead_machine") or "")
    holder_label = os.environ.get("COS_LEASE_HOLDER") or os.environ.get("CLAUDE_CODE_SESSION_ID", "")[:12]
    claims, bad = read_claims(folder)
    t = time.time()
    if interactive:
        h = holder_of(job, claims, lead)
        if h and h["device"] != me:
            print("RUN: interactive here; %s holds the lease (device %s): work as its delegate, log to the same report file"
                  % (job, h["device"]))
        else:
            print("RUN: interactive here, no lease taken")
        return 0
    if bad:
        print("CONTESTED: %s: %s. Skip this run." % (job, bad))
        return 3
    h = holder_of(job, claims, lead)
    if h and h["device"] != me:
        print("SKIP: %s is held by device %s (watched silent %d min)" % (job, h["device"], age_s(job, h) // 60))
        return 1
    mine = claims.get(me)
    if h and mine and live(job, mine):   # renew; the claim time stays so the order never changes
        mine.update(heartbeat=t, holder=holder_label or mine["holder"], interval=every)
        mine["expires"] = t + stale_s(mine)
        write_claim(folder, mine)
        print("RUN: %s renewed" % job)
        return 0
    # Vacant, or every other claim stale: claim it, settle, re-read. The lead wins a same-moment race.
    stale_others = [d for k, d in claims.items() if k != me]
    dead = [(d, age_s(job, d)) for d in stale_others if not live(job, d)]
    claim = {"job": job, "device": me, "holder": holder_label, "claimed": t, "heartbeat": t, "interval": every,
             "supersedes": {d["device"]: d["heartbeat"] for d, _ in dead}}
    claim["expires"] = t + stale_s(claim)
    write_claim(folder, claim)
    time.sleep(settle_s())
    claims, bad = read_claims(folder)
    if bad:
        _drop(folder, me)
        print("CONTESTED: %s: %s. Skip this run." % (job, bad))
        return 3
    h = holder_of(job, claims, lead)
    if not h or h["device"] != me:
        _drop(folder, me)
        print("SKIP: %s went to device %s in the same moment" % (job, h["device"] if h else "?"))
        return 1
    if dead:
        old, age = min(dead, key=lambda pair: pair[1])
        log_decided("took the %s lease from device %s (no heartbeat for %d min) | cos lease take | "
                    "cos lease release %s --device %s" % (job, old["device"], age // 60, job, me))
        print("RUN: %s taken over from device %s (stale heartbeat)" % (job, old["device"]))
    else:
        print("RUN: %s taken" % job)
    return 0


def _put_back(folder, device, before):
    """This device's claim as it was before a failed take: the old bytes, or no claim."""
    if before is None:
        _drop(folder, device)
        return
    tmp = os.path.join(os.path.dirname(folder), ".%s.%d.tmp" % (device, os.getpid()))
    try:
        with open(tmp, "wb") as f:
            f.write(before)
        os.replace(tmp, os.path.join(folder, device + ".json"))
    except OSError:
        _drop(folder, device)  # better no claim than a fresh one nobody is acting on


def _drop(folder, device):
    try:
        os.remove(os.path.join(folder, device + ".json"))
    except OSError:
        pass


def release(job, device):
    if C.MODE == "single":
        print("single mode, no lease")
        return 0
    device = re.sub(r"[^\w-]+", "", device)
    path = os.path.join(lease_root(), job, device + ".json")
    if not os.path.exists(path):
        print("no claim by %s on %s" % (device, job))
        return 0
    os.remove(path)
    print("released %s (device %s)" % (job, device))
    return 0


def status(job):
    if C.MODE == "single":
        print("single mode, no leases")
        return 0
    n = 0
    jobs = [job] if job else (sorted(os.listdir(lease_root())) if os.path.isdir(lease_root()) else [])
    for j in jobs:
        if j.startswith("."):
            continue
        claims, bad = read_claims(os.path.join(lease_root(), j))
        for d in sorted(claims.values(), key=lambda d: d["device"]):
            print(fmt(j, d))
            n += 1
        if bad:
            print("%s: CONTESTED: %s" % (j, bad))
            n += 1
    if not n:
        print("no leases")
    return 0


def main(argv):
    if len(argv) < 1 or argv[0] not in ("take", "release", "status"):
        print(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    interactive = "--interactive" in rest
    rest = [a for a in rest if a != "--interactive"]
    every = None
    if "--every" in rest:
        i = rest.index("--every")
        try:
            every = float(rest[i + 1])
            if not 0 < every < 1e7:
                raise ValueError
        except (IndexError, ValueError):
            print(__doc__)
            return 2
        every = int(every) if every == int(every) else every
        rest = rest[:i] + rest[i + 2:]
    device = C.MACHINE
    if "--device" in rest:
        i = rest.index("--device")
        if i + 1 >= len(rest):
            print(__doc__)
            return 2
        device = rest[i + 1]
        rest = rest[:i] + rest[i + 2:]
    if cmd == "status":
        job = safe_job(rest[0]) if rest else ""
        return status(job) if (job or not rest) else 2
    job = safe_job(" ".join(rest))
    if not job:
        print("usage: cos lease %s <job>" % cmd)
        return 2
    if cmd != "take":
        return release(job, device)
    folder, mine = os.path.join(lease_root(), job), os.path.join(lease_root(), job, C.MACHINE + ".json")
    before = None
    try:
        with open(mine, "rb") as f:
            before = f.read()
    except OSError:
        pass
    try:
        return take(job, interactive, every)
    except Exception as e:  # a crash must never read as a normal SKIP, nor leave a fresh claim behind
        _put_back(folder, C.MACHINE, before)
        print("CONTESTED: %s: the lease could not be judged (%s: %s). Skip this run." % (job, e.__class__.__name__,
                                                                                      str(e)[:200]))
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
