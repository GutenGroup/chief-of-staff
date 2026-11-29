"""cos_coordination.py - per-task claim coordination for Chief of Staff surfaces (Claude, Codex).

Coordinator(config).status/acquire/renew/release/assign. Standard library only.

Flat config keys: primary_surface, enabled_surfaces, coordination_dir (default
~/.config/chief-of-staff/coordination), coordination_backend (local|command),
coordination_scope (local|cross-host), coordination_command (argv list),
coordination_timeout_seconds (default 30).

local backend: same host only. One JSON state file per task (name = sha256 of the task id), guarded by
fcntl.flock, replaced atomically on the same filesystem. Never used for cross-host or synced folders.
command backend: the configured argv owns atomicity; it gets one JSON request on stdin and must answer
one JSON object with atomic:true and matching identities. Anything else is a denial.

Rules: any enabled surface may acquire an unassigned task (primary_surface is front-desk routing, never a
claim rank). An assigned task admits only its assigned surface+owner. An expired lease is never taken over:
the old process may still run, so it reads "expired_unreconciled" until the holder releases it or a
fencing-aware command backend proves the barrier. Every denial carries execute:false.
"""
import copy
import hashlib
import json
import math
import os
import subprocess
import time
import uuid

try:
    import fcntl
except ImportError:  # not POSIX: the local backend then refuses to run
    fcntl = None

SUPPORTED = ("claude", "codex")  # botreeve is a future extension seam, INACTIVE
MAX_TIMEOUT = 3600.0  # upper bound for one command call; anything larger is a config error
DEFAULT_DIR = "~/.config/chief-of-staff/coordination"
SYNCED_MARKERS = ("dropbox", "cloudstorage", "google drive", "onedrive", "icloud")


def _finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _pos_int(v):
    return isinstance(v, int) and not isinstance(v, bool) and v > 0


def _valid_token(v):
    """Fencing token: a positive integer, or an opaque non-empty printable string the backend owns."""
    if _pos_int(v):
        return True
    return isinstance(v, str) and 0 < len(v) <= 256 and v.isprintable() and v == v.strip()


def _task_key(task_id):
    return hashlib.sha256(task_id.encode("utf-8")).hexdigest()[:40]


class Coordinator:
    def __init__(self, config, clock=time.time):
        c = dict(config or {})
        self.clock = clock
        self.primary = c.get("primary_surface")
        enabled = c.get("enabled_surfaces")
        if isinstance(enabled, str):
            enabled = [s.strip() for s in enabled.split(",") if s.strip()]
        self.enabled = list(enabled or [])
        self.dir = os.path.expanduser(c.get("coordination_dir") or DEFAULT_DIR)
        self.backend = c.get("coordination_backend") or "local"
        self.scope = c.get("coordination_scope") or ("local" if self.backend == "local" else "cross-host")
        self.command = c.get("coordination_command")
        self.timeout = 30.0
        self._timeout_error = None
        raw = c.get("coordination_timeout_seconds")
        if raw is not None:
            if _finite(raw) and 0 < raw <= MAX_TIMEOUT:
                self.timeout = float(raw)
            else:
                self._timeout_error = "coordination_timeout_seconds must be a finite number in (0, %d]" % MAX_TIMEOUT
        self.errors = self._validate()

    # -- config -------------------------------------------------------------
    def _validate(self):
        errs = []
        if not self.enabled:
            errs.append("enabled_surfaces is empty")
        for s in self.enabled:
            if s not in SUPPORTED:
                errs.append("surface %r is not an active provider (supported: %s)" % (s, ", ".join(SUPPORTED)))
        if self.primary not in self.enabled:
            errs.append("primary_surface %r is not an enabled surface" % (self.primary,))
        if self._timeout_error:
            errs.append(self._timeout_error)
        if self.backend not in ("local", "command"):
            errs.append("coordination_backend %r unsupported" % (self.backend,))
        if self.scope not in ("local", "cross-host"):
            errs.append("coordination_scope %r unsupported" % (self.scope,))
        if self.backend == "local":
            if self.scope != "local":
                errs.append("unsupported: the local backend cannot coordinate across hosts (needs a command driver)")
            if fcntl is None:
                errs.append("unsupported: local backend needs fcntl")
            if any(m in os.path.realpath(self.dir).lower() for m in SYNCED_MARKERS):
                errs.append("unsupported: coordination_dir is a synced folder; local claims are same-host only")
        elif self.backend == "command":
            if not (isinstance(self.command, list) and self.command and all(isinstance(a, str) and a for a in self.command)):
                errs.append("coordination_command must be a non-empty argv list")
        return errs

    def status(self):
        return {
            "ok": not self.errors,
            "errors": list(self.errors),
            "backend": self.backend,
            "scope": self.scope,
            "primary_surface": self.primary,
            "enabled_surfaces": list(self.enabled),
            "supported_surfaces": list(SUPPORTED),
            "cross_host": self.backend == "command" and self.scope == "cross-host" and not self.errors,
            "fencing_aware_expiry": False if self.backend == "local" else None,
        }

    # -- shared helpers -----------------------------------------------------
    def _deny(self, task_id, surface, owner_id, status, reason, **extra):
        r = {"task_id": task_id, "surface": surface, "owner_id": owner_id, "receipt_id": None,
             "fencing_token": None, "expires_at": None, "accepted": False, "execute": False,
             "owner": extra.pop("owner", None), "status": status, "reason": reason}
        r.update(extra)
        return r

    def _precheck(self, task_id, surface, owner_id, **ids):
        if self.errors:
            return self._deny(task_id, surface, owner_id, "config_invalid", "; ".join(self.errors))
        for name, v in (("task_id", task_id), ("surface", surface), ("owner_id", owner_id)):
            if not isinstance(v, str) or not v or "\x00" in v or len(v) > 512:
                return self._deny(task_id, surface, owner_id, "invalid_argument", "%s must be a non-empty string" % name)
        if surface not in self.enabled:
            return self._deny(task_id, surface, owner_id, "surface_not_enabled", "surface %r is not enabled" % surface)
        return None

    @staticmethod
    def _positive(v, name, optional=False):
        if v is None and optional:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            raise ValueError("%s must be a positive number" % name)
        return v

    # -- public API ---------------------------------------------------------
    def acquire(self, task_id, surface, owner_id, lease_seconds=900, recurring_seconds=None):
        bad = self._precheck(task_id, surface, owner_id)
        if bad:
            return bad
        try:
            lease = self._positive(lease_seconds, "lease_seconds")
            rec = self._positive(recurring_seconds, "recurring_seconds", optional=True)
        except ValueError as e:
            return self._deny(task_id, surface, owner_id, "invalid_argument", str(e))
        if self.backend == "command":
            return self._cmd("acquire", task_id, surface, owner_id, lease_seconds=lease, recurring_seconds=rec)
        return self._local(task_id, surface, owner_id, lambda st, now: self._acquire(st, now, task_id, surface, owner_id, lease, rec))

    def renew(self, task_id, surface, owner_id, receipt_id, lease_seconds=900):
        bad = self._precheck(task_id, surface, owner_id)
        if bad:
            return bad
        try:
            lease = self._positive(lease_seconds, "lease_seconds")
        except ValueError as e:
            return self._deny(task_id, surface, owner_id, "invalid_argument", str(e))
        if not receipt_id or not isinstance(receipt_id, str):
            return self._deny(task_id, surface, owner_id, "invalid_argument", "receipt_id required")
        if self.backend == "command":
            return self._cmd("renew", task_id, surface, owner_id, receipt_id=receipt_id, lease_seconds=lease)
        return self._local(task_id, surface, owner_id, lambda st, now: self._renew(st, now, task_id, surface, owner_id, receipt_id, lease))

    def release(self, task_id, surface, owner_id, receipt_id, outcome="complete"):
        bad = self._precheck(task_id, surface, owner_id)
        if bad:
            return bad
        if not receipt_id or not isinstance(receipt_id, str):
            return self._deny(task_id, surface, owner_id, "invalid_argument", "receipt_id required")
        if not isinstance(outcome, str) or not outcome:
            return self._deny(task_id, surface, owner_id, "invalid_argument", "outcome required")
        if self.backend == "command":
            return self._cmd("release", task_id, surface, owner_id, receipt_id=receipt_id, outcome=outcome)
        return self._local(task_id, surface, owner_id, lambda st, now: self._release(st, now, task_id, surface, owner_id, receipt_id, outcome))

    def assign(self, task_id, by_surface, to_surface, owner_id, reason):
        bad = self._precheck(task_id, by_surface, owner_id)
        if bad:
            return bad
        if to_surface not in self.enabled:
            return self._deny(task_id, to_surface, owner_id, "surface_not_enabled", "surface %r is not enabled" % (to_surface,))
        if self.backend == "command":
            return self._cmd("assign", task_id, to_surface, owner_id, by_surface=by_surface, reason=reason)
        return self._local(task_id, to_surface, owner_id, lambda st, now: self._assign(st, now, task_id, by_surface, to_surface, owner_id, reason))

    def transition(self, op, state, request):
        """Apply policy without IO; mutate state only when changed.

        An authority must commit changed state atomically before returning
        execute:true. This pure method makes no atomicity assertion.
        """
        request = request if isinstance(request, dict) else {}
        task_id, surface, owner_id = (request.get(k) for k in ("task_id", "surface", "owner_id"))
        bad = self._precheck(task_id, surface, owner_id)
        if bad:
            return bad, False
        if request.get("op", op) != op or op not in ("acquire", "renew", "release", "assign"):
            return self._deny(task_id, surface, owner_id, "invalid_argument", "unsupported operation"), False
        if not isinstance(state, dict):
            return self._deny(task_id, surface, owner_id, "state_error", "state is not an object"), False
        work = copy.deepcopy(state)
        if not work:
            work.update(task_id=task_id, counter=0)
        try:
            self._check_state(work, task_id)
        except ValueError:
            return self._deny(task_id, surface, owner_id, "state_error", "invalid stored task state"), False
        try:
            now = self.clock()
            if not _finite(now):
                raise ValueError("clock must be finite")
            if op == "acquire":
                lease = self._positive(request.get("lease_seconds", 900), "lease_seconds")
                rec = self._positive(request.get("recurring_seconds"), "recurring_seconds", optional=True)
                result, changed = self._acquire(work, now, task_id, surface, owner_id, lease, rec)
            elif op in ("renew", "release"):
                rid = request.get("receipt_id")
                if not isinstance(rid, str) or not rid:
                    raise ValueError("receipt_id required")
                if op == "renew":
                    lease = self._positive(request.get("lease_seconds", 900), "lease_seconds")
                    result, changed = self._renew(work, now, task_id, surface, owner_id, rid, lease)
                else:
                    outcome = request.get("outcome", "complete")
                    if not isinstance(outcome, str) or not outcome:
                        raise ValueError("outcome required")
                    result, changed = self._release(work, now, task_id, surface, owner_id, rid, outcome)
            else:
                by = request.get("by_surface")
                bad = self._precheck(task_id, by, owner_id)
                if bad:
                    bad["surface"] = surface
                    return bad, False
                result, changed = self._assign(work, now, task_id, by, surface, owner_id, request.get("reason", ""))
            self._check_state(work, task_id)
        except (KeyError, TypeError, ValueError, OverflowError):
            return self._deny(task_id, surface, owner_id, "invalid_argument", "invalid operation arguments"), False
        if changed:
            state.clear()
            state.update(work)
        return result, bool(changed)

    # -- local backend ------------------------------------------------------
    def _local(self, task_id, surface, owner_id, fn):
        try:
            tdir = os.path.join(self.dir, "tasks")
            os.makedirs(tdir, mode=0o700, exist_ok=True)
            key = _task_key(task_id)
            path = os.path.join(tdir, key + ".json")
            with open(os.path.join(tdir, key + ".lock"), "a+") as lk:
                fcntl.flock(lk, fcntl.LOCK_EX)
                try:
                    st = {}
                    if os.path.exists(path):
                        with open(path) as f:
                            st = json.load(f)
                        self._check_state(st, task_id)
                    else:
                        st = {"task_id": task_id, "counter": 0}
                    result, changed = fn(st, self.clock())
                    if changed:
                        tmp = "%s.%s.tmp" % (path, uuid.uuid4().hex)
                        with open(tmp, "w") as f:
                            json.dump(st, f)
                            f.flush()
                            os.fsync(f.fileno())
                        os.replace(tmp, path)
                    return result
                finally:
                    fcntl.flock(lk, fcntl.LOCK_UN)
        except (OSError, ValueError) as e:  # unreadable or corrupt state: fail closed
            return self._deny(task_id, surface, owner_id, "state_error", "%s: %s" % (type(e).__name__, e))

    @staticmethod
    def _check_state(st, task_id):
        """Structural validation of a loaded task file; any problem raises ValueError (state_error, no write)."""
        if not isinstance(st, dict):
            raise ValueError("state is not an object")
        if st.get("task_id") != task_id:
            raise ValueError("stored task_id does not match the task")
        ctr = st.get("counter")
        if not isinstance(ctr, int) or isinstance(ctr, bool) or ctr < 0:
            raise ValueError("counter is not a non-negative integer")
        claim = st.get("claim")
        if claim is not None:
            if not isinstance(claim, dict):
                raise ValueError("claim is not an object")
            for k in ("surface", "owner_id", "receipt_id"):
                if not isinstance(claim.get(k), str) or not claim[k]:
                    raise ValueError("claim.%s is not a non-empty string" % k)
            if not _pos_int(claim.get("fencing_token")) or claim["fencing_token"] > ctr:
                raise ValueError("claim.fencing_token is not a positive integer within the counter")
            if not _finite(claim.get("expires_at")):
                raise ValueError("claim.expires_at is not a finite number")
            rs = claim.get("recurring_seconds")
            if rs is not None and not (_finite(rs) and rs > 0):
                raise ValueError("claim.recurring_seconds is invalid")
        asg = st.get("assignment")
        if asg is not None:
            if not isinstance(asg, dict):
                raise ValueError("assignment is not an object")
            for k in ("surface", "owner_id"):
                if not isinstance(asg.get(k), str) or not asg[k]:
                    raise ValueError("assignment.%s is not a non-empty string" % k)
        due = st.get("next_due_at")
        if due is not None and not _finite(due):
            raise ValueError("next_due_at is not a finite number")
        if "completed" in st and not isinstance(st["completed"], bool):
            raise ValueError("completed is not a boolean")

    def _receipt(self, st, claim, execute, status, now):
        return {"task_id": st["task_id"], "surface": claim["surface"], "owner_id": claim["owner_id"],
                "receipt_id": claim["receipt_id"], "fencing_token": claim["fencing_token"],
                "expires_at": claim["expires_at"], "accepted": True, "execute": execute,
                "owner": claim["owner_id"], "status": status, "reason": None,
                "next_due_at": st.get("next_due_at")}

    def _acquire(self, st, now, task_id, surface, owner_id, lease, rec):
        asg = st.get("assignment")
        if asg and (asg["surface"], asg["owner_id"]) != (surface, owner_id):
            return self._deny(task_id, surface, owner_id, "assigned_elsewhere",
                              "task is assigned to %s/%s" % (asg["surface"], asg["owner_id"]), owner=asg["owner_id"]), False
        claim = st.get("claim")
        if claim:
            if (claim["surface"], claim["owner_id"]) == (surface, owner_id):
                status = "expired_unreconciled" if claim["expires_at"] <= now else "idempotent"
                if status == "idempotent":
                    return self._receipt(st, claim, False, status, now), False
                return self._deny(task_id, surface, owner_id, status, "lease expired; the holder must release or renew-after-reconcile",
                                  owner=claim["owner_id"]), False
            status = "expired_unreconciled" if claim["expires_at"] <= now else "claimed"
            return self._deny(task_id, surface, owner_id, status, "task is held by another owner", owner=claim["owner_id"]), False
        if st.get("completed"):
            return self._deny(task_id, surface, owner_id, "completed", "one-shot task already completed"), False
        due = st.get("next_due_at")
        if due is not None and due > now:
            return self._deny(task_id, surface, owner_id, "not_due", "recurring task not due until %s" % due,
                              next_due_at=due), False
        st["counter"] += 1
        claim = {"surface": surface, "owner_id": owner_id, "receipt_id": uuid.uuid4().hex,
                 "fencing_token": st["counter"], "acquired_at": now, "expires_at": now + lease, "recurring_seconds": rec}
        st["claim"] = claim
        return self._receipt(st, claim, True, "acquired", now), True

    def _holder(self, st, now, task_id, surface, owner_id, receipt_id, allow_expired):
        claim = st.get("claim")
        if not claim:
            return None, self._deny(task_id, surface, owner_id, "no_claim", "no active claim")
        if (claim["surface"], claim["owner_id"], claim["receipt_id"]) != (surface, owner_id, receipt_id):
            return None, self._deny(task_id, surface, owner_id, "identity_mismatch", "task/surface/owner/receipt do not match the claim",
                                    owner=claim["owner_id"])
        if claim["expires_at"] <= now and not allow_expired:
            return None, self._deny(task_id, surface, owner_id, "expired_unreconciled", "lease expired; release instead of renew",
                                    owner=claim["owner_id"])
        return claim, None

    def _renew(self, st, now, task_id, surface, owner_id, receipt_id, lease):
        claim, err = self._holder(st, now, task_id, surface, owner_id, receipt_id, False)
        if err:
            return err, False
        claim["expires_at"] = now + lease
        return self._receipt(st, claim, False, "renewed", now), True

    def _release(self, st, now, task_id, surface, owner_id, receipt_id, outcome):
        claim, err = self._holder(st, now, task_id, surface, owner_id, receipt_id, True)
        if err:
            return err, False
        if outcome == "complete":
            if claim.get("recurring_seconds"):
                st["next_due_at"] = now + claim["recurring_seconds"]
            else:
                st["completed"] = True
        st["claim"] = None
        st["last_outcome"] = outcome
        r = self._receipt(st, claim, False, "released", now)
        r["outcome"] = outcome
        return r, True

    def _assign(self, st, now, task_id, by_surface, to_surface, owner_id, reason):
        claim = st.get("claim")
        if claim and (claim["surface"], claim["owner_id"]) != (to_surface, owner_id):
            return self._deny(task_id, to_surface, owner_id, "claimed", "task is held by another owner; assignment cannot steal it",
                              owner=claim["owner_id"]), False
        st["assignment"] = {"surface": to_surface, "owner_id": owner_id, "by_surface": by_surface,
                            "reason": reason, "at": now}
        return {"task_id": task_id, "surface": to_surface, "owner_id": owner_id, "receipt_id": None,
                "fencing_token": None, "expires_at": None, "accepted": True, "execute": False,
                "owner": owner_id, "status": "assigned", "reason": reason}, True

    # -- command backend ----------------------------------------------------
    def _cmd(self, op, task_id, surface, owner_id, **extra):
        req = dict(extra, op=op, task_id=task_id, surface=surface, owner_id=owner_id)
        try:
            p = subprocess.run(self.command, input=json.dumps(req), capture_output=True, text=True,
                               timeout=self.timeout, shell=False)
        except subprocess.TimeoutExpired:
            return self._deny(task_id, surface, owner_id, "backend_timeout", "coordination command timed out")
        except OSError as e:
            return self._deny(task_id, surface, owner_id, "backend_error", "cannot run coordination command: %s" % type(e).__name__)
        if p.returncode != 0:
            return self._deny(task_id, surface, owner_id, "backend_error", "coordination command exited %d" % p.returncode)
        try:
            resp = json.loads(p.stdout)
        except ValueError:
            return self._deny(task_id, surface, owner_id, "backend_invalid", "coordination command did not return JSON")
        why = self._bad_response(op, req, resp, self.clock())
        if why:
            return self._deny(task_id, surface, owner_id, "backend_invalid", why)
        accepted = resp.get("accepted") is True
        out = {"task_id": task_id, "surface": surface, "owner_id": owner_id,
               "receipt_id": resp.get("receipt_id") or None,
               "fencing_token": resp.get("fencing_token") if accepted else None,
               "expires_at": resp.get("expires_at") if accepted else None, "accepted": accepted,
               "execute": bool(accepted and op == "acquire" and resp.get("execute") is True),
               "owner": resp.get("owner"), "status": str(resp.get("status") or ("accepted" if accepted else "denied")),
               "reason": resp.get("reason") if isinstance(resp.get("reason"), str) else None}
        if "next_due_at" in resp:
            out["next_due_at"] = resp["next_due_at"]
        return out

    @staticmethod
    def _bad_response(op, req, resp, now):
        if not isinstance(resp, dict):
            return "response is not a JSON object"
        if resp.get("atomic") is not True:
            return "backend did not assert atomic:true"
        for k in ("task_id", "surface", "owner_id"):
            if resp.get(k) != req[k]:
                return "response %s does not match the request" % k
        if resp.get("accepted") is True:
            if op in ("acquire", "renew", "release"):
                rid = resp.get("receipt_id")
                if not isinstance(rid, str) or not rid:
                    return "accepted response lacks receipt_id"
                if op != "acquire" and rid != req.get("receipt_id"):
                    return "response receipt_id does not match the request"
            if op in ("acquire", "renew"):
                ft = resp.get("fencing_token")
                if not _valid_token(ft):
                    return "accepted response fencing_token is missing or not a positive integer / safe opaque string"
                exp = resp.get("expires_at")
                if not _finite(exp):
                    return "accepted response expires_at is missing or not a finite number"
                if exp <= now:
                    return "accepted response expires_at is not in the future"
            elif resp.get("expires_at") is not None and not _finite(resp.get("expires_at")):
                return "response expires_at is not a finite number"
            if "next_due_at" in resp and resp["next_due_at"] is not None and not _finite(resp["next_due_at"]):
                return "response next_due_at is not a finite number"
        return None
