#!/usr/bin/env python3
"""cos_lease.py - one running instance (docs/SHARED-INSTANCE.md section 5, build step 3). Standard library only.

The loop lease decides the holder: the one computer that runs the instance's loop, jobs, nudges, clears and outward
actions. A lease is a document only listed computer keys can move (cos_shared verifies every change). Another computer
takes over only after it has itself watched the lease go unrenewed for TAKEOVER seconds on its own clock, so the wall
clocks of different computers are never compared. A holder that has not renewed within TTL stops counting itself.
"""
import json
import os
import re
import subprocess
import time

import cos_shared as S

TTL = 600         # a holder that has not renewed for this long no longer holds
RENEW = 180       # renew this often
TAKEOVER = 900    # another computer must watch it unrenewed this long


class Clock:
    """Readings that compare across processes of one boot. time.monotonic does not (it can restart near zero in every
    process), so this uses the system's uptime clock and names the boot it belongs to."""

    def boot(self):
        try:
            with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as f:
                return f.read().strip()
        except OSError:
            pass
        try:
            r = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"], capture_output=True, text=True,
                               timeout=5)
            return r.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""  # unknown boot: nothing saved is ever usable

    def mono(self):
        for name in ("CLOCK_UPTIME_RAW", "CLOCK_BOOTTIME"):
            if hasattr(time, name):
                return time.clock_gettime(getattr(time, name))
        raise S.StoreError("no uptime clock on this system; it cannot hold a lease")

    def wall(self):
        return time.time()


class Lease:
    def __init__(self, store, name="loop", clock=None):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", name):
            raise S.StoreError("not a lease name: %r" % name)
        if not str(store.signer or "").startswith("computers/"):
            raise S.StoreError("a lease is held by a computer key")
        self.store = store
        self.name = name
        self.path = "leases/%s.json" % name
        self.clock = clock or Clock()

    # ---- own observations, on this computer's clock only
    def _notes_file(self):
        return os.path.join(self.store.cache, "cos-lease-%s.json" % self.name)

    def _notes(self):
        try:
            with open(self._notes_file(), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _note(self, key, value):
        notes = self._notes()
        notes[key] = value
        tmp = "%s.%d.tmp" % (self._notes_file(), os.getpid())
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(notes, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self._notes_file())

    def _age(self, seen, pick):
        """Seconds since an observation, by this computer's own two clocks: pick=max to expire early, pick=min to
        take over late. -1 when unusable (nothing seen, another boot, or a clock that went back)."""
        boot = self.clock.boot()
        if not seen or not boot or seen.get("boot") != boot:
            return -1
        ages = (self.clock.mono() - seen["mono"], self.clock.wall() - seen["wall"])
        return pick(ages) if min(ages) >= 0 else -1

    def _now(self, **extra):
        return dict(extra, boot=self.clock.boot(), mono=self.clock.mono(), wall=self.clock.wall())

    def _watched(self, current):
        """How long this computer has seen exactly this renewal."""
        mark = [current["number"], current["renewal"]]
        seen = self._notes().get("seen")
        if not seen or seen.get("mark") != mark or self._age(seen, min) < 0:
            self._note("seen", self._now(mark=mark))
            return 0
        return self._age(seen, min)

    def current(self, state=None):
        state = state or self.store.refresh()
        return state.get("leases", {}).get(self.name)

    def _mine(self, current):
        return bool(current) and current["holder"] == self.store.signer

    def _fresh(self, current):
        wrote = self._notes().get("wrote")
        return self._mine(current) and bool(wrote) and wrote.get("number") == current["number"] \
            and 0 <= self._age(wrote, max) <= TTL

    def _next(self, current, holder):
        if self._mine(current):
            number, renewal = current["number"], current["renewal"] + 1
        else:
            number, renewal = (current["number"] + 1 if current else 1), 0
        return {"holder": holder, "number": number, "renewal": renewal}

    def _body(self, data):
        return json.dumps(dict(data, by=self.store.signer), sort_keys=True) + "\n"

    def publish(self, current, data, files=None, message=None, guard=None):
        """Write the lease (and `files` with it, in one commit) only while it is still exactly `current`."""
        def unchanged(state):
            if state.get("leases", {}).get(self.name) != current:
                raise S.Conflict("the %s lease moved; nothing written" % self.name)
            if guard:
                guard(state)

        started = self._now(number=data["number"])  # counted from before the push: never later than the truth
        self.store._publish(dict(files or {}, **{self.path: self._body(data)}),
                            message or "lease %s %d" % (self.name, data["number"]), unchanged)
        self._note("wrote", started)

    def take(self):
        """Take or renew the lease. Returns its number when this computer holds it now, else 0."""
        current = self.current()
        if current and current["holder"] and not self._mine(current) and self._watched(current) < TAKEOVER:
            return 0
        data = self._next(current, self.store.signer)
        try:
            self.publish(current, data)
        except S.Conflict:
            return 0
        return data["number"]

    def held(self):
        """The lease number while this computer holds a fresh lease; 0 otherwise, including when offline."""
        try:
            current = self.current()
        except S.StoreError:
            return 0
        return current["number"] if self._fresh(current) else 0

    def keep(self):
        """For the runner, every few minutes: renew when due. Returns the number held, else 0."""
        try:
            current = self.current()
            wrote = self._notes().get("wrote")
            if self._fresh(current) and 0 <= self._age(wrote, max) < RENEW:
                return current["number"]
            return self.take()
        except S.Offline:
            return 0

    def release(self):
        current = self.current()
        if not self._mine(current):
            return False
        self.publish(current, {"holder": "", "number": current["number"], "renewal": current["renewal"] + 1})
        return True


def from_config(config, state_dir, clock=None):
    """The instance's loop lease for this computer, from its config: store_remote, store_pinned, computer,
    computer_key and optionally store_cache."""
    missing = [k for k in ("store_remote", "store_pinned", "computer", "computer_key") if not config.get(k)]
    if missing:
        raise S.StoreError("the instance config lacks: %s" % ", ".join(missing))
    store = S.Store(os.path.expanduser(str(config.get("store_cache") or os.path.join(state_dir, "store"))),
                    str(config["store_remote"]), str(config["store_pinned"]),
                    key=os.path.expanduser(str(config["computer_key"])),
                    signer="computers/%s/key" % config["computer"])
    return Lease(store, clock=clock)
