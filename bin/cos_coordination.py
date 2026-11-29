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
from datetime import datetime, timezone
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
        self.defect_authority = c.get("coordination_defect_authority") is True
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

    @staticmethod
    def _scheduled(scheduled_for, recurring_seconds, now):
        if scheduled_for is None:
            return None
        if not _finite(now) or not _finite(scheduled_for) or scheduled_for <= 0 or scheduled_for > now:
            raise ValueError("scheduled_for must be a finite positive due timestamp, not in the future")
        if recurring_seconds is None or not _finite(scheduled_for + recurring_seconds) or scheduled_for + recurring_seconds <= scheduled_for:
            raise ValueError("scheduled_for requires a representable finite recurring interval")
        return scheduled_for

    # -- public API ---------------------------------------------------------
    def acquire(self, task_id, surface, owner_id, lease_seconds=900, recurring_seconds=None, scheduled_for=None):
        bad = self._precheck(task_id, surface, owner_id)
        if bad:
            return bad
        try:
            lease = self._positive(lease_seconds, "lease_seconds")
            rec = self._positive(recurring_seconds, "recurring_seconds", optional=True)
            scheduled = self._scheduled(scheduled_for, rec, self.clock())
        except ValueError as e:
            return self._deny(task_id, surface, owner_id, "invalid_argument", str(e))
        if self.backend == "command":
            return self._cmd("acquire", task_id, surface, owner_id, lease_seconds=lease, recurring_seconds=rec,
                             **({"scheduled_for": scheduled} if scheduled is not None else {}))
        return self._local(task_id, surface, owner_id, lambda st, now: self._acquire(st, now, task_id, surface, owner_id, lease, rec, scheduled))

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

    def defect_snapshot(self, task_id, surface, owner_id, receipt_id):
        """Read lifecycle state only for the exact live ledger holder."""
        bad = self._precheck(task_id, surface, owner_id)
        if bad:return bad
        if self.backend == 'command':
            if not self.defect_authority:
                return self._deny(task_id,surface,owner_id,'unsupported','command authority lacks configured lifecycle support')
            return self._cmd('defect_snapshot',task_id,surface,owner_id,receipt_id=receipt_id)
        request=dict(task_id=task_id,surface=surface,owner_id=owner_id,receipt_id=receipt_id)
        return self._local(task_id,surface,owner_id,lambda st,clock:self.transition('defect_snapshot',st,request))

    def defect_transition(self, task_id, surface, owner_id, receipt_id, *, event,
                          roster, trusted_receipts, policy=None):
        """Admit IDs-only events under the existing task fence; never product effects.

        Local trusted context comes from actual host tools. A remote authority
        resolves the IDs AGAIN through its own trusted adapter, outside request
        JSON. Client proof objects and policy overrides are never serialized.
        """
        bad = self._precheck(task_id, surface, owner_id)
        if bad:return bad
        request=dict(task_id=task_id,surface=surface,owner_id=owner_id,receipt_id=receipt_id,event=event)
        if self.backend == 'command':
            if not self.defect_authority:
                return self._deny(task_id,surface,owner_id,'unsupported','command authority lacks configured lifecycle support')
            return self._cmd('defect_transition',task_id,surface,owner_id,receipt_id=receipt_id,event=event)
        context=dict(roster=roster,trusted_receipts=trusted_receipts,policy=policy)
        return self._local(task_id,surface,owner_id,lambda st,clock:self.transition('defect_transition',st,request,trusted_context=context))

    def _defect(self,st,clock,task_id,surface,owner_id,receipt_id,event=None,context=None):
        claim,error=self._holder(st,clock,task_id,surface,owner_id,receipt_id,False)
        if error:return error,False
        if event is None:
            receipt=self._receipt(st,claim,False,'workflow_snapshot',clock)
            receipt['workflow']=copy.deepcopy(st.get('defect_workflow'))
            return receipt,False
        if (type(context) is not dict or not {'roster','trusted_receipts'}<=set(context)
            or set(context)-{'roster','trusted_receipts','policy'}):
            return self._deny(task_id,surface,owner_id,'unsupported','actual authority readback context required'),False
        if (type(context['roster']) is not list or type(context['trusted_receipts']) is not list
            or context.get('policy') is not None and type(context['policy']) is not dict):
            return self._deny(task_id,surface,owner_id,'proof_rejected','invalid authority readback context'),False
        from cos_defect_host import defect_task_id
        selected_ids=event.get('receipt_ids') if type(event.get('receipt_ids')) is list else []
        sources=[p for p in context['trusted_receipts'] if type(p) is dict and p.get('receipt_id') in selected_ids]
        binding=(st.get('defect_workflow') or {}).get('resource') or (sources[0].get('resource') if sources else None)
        if task_id!=defect_task_id(binding):
            return self._deny(task_id,surface,owner_id,'identity_mismatch','defect task key must bind the canonical origin/repository/record'),False
        from cos_defects import transition_defect
        result=transition_defect(st.get('defect_workflow'),event,roster=context['roster'],
                                 trusted_receipts=context['trusted_receipts'],policy=context.get('policy'),
                                 now=datetime.fromtimestamp(clock,timezone.utc).isoformat())
        if result.get('ok') is not True:
            denied=self._deny(task_id,surface,owner_id,'proof_rejected','lifecycle proof not admitted')
            denied['gaps']=result.get('gaps',[])
            return denied,False
        changed=st.get('defect_workflow')!=result['state']
        st['defect_workflow']=result['state']
        receipt=self._receipt(st,claim,False,'workflow_committed',clock)
        receipt.update(workflow=copy.deepcopy(result['state']),actions=result['actions'],gaps=result['gaps'])
        return receipt,changed

    def transition(self, op, state, request, *, trusted_context=None):
        """Apply policy without IO; mutate state only when changed.

        An authority must commit changed state atomically before returning an
        accepted receipt (not merely before execute:true). trusted_context is a
        separate actual-tool admission result, never deserialized request data.
        This pure method makes no atomicity assertion.
        """
        request = request if isinstance(request, dict) else {}
        task_id, surface, owner_id = (request.get(k) for k in ("task_id", "surface", "owner_id"))
        bad = self._precheck(task_id, surface, owner_id)
        if bad:
            return bad, False
        if request.get("op", op) != op or op not in ("acquire", "renew", "release", "assign", "defect_snapshot", "defect_transition"):
            return self._deny(task_id, surface, owner_id, "invalid_argument", "unsupported operation"), False
        if op in ('defect_snapshot','defect_transition'):
            allowed={'op','task_id','surface','owner_id','receipt_id'} | ({'event'} if op=='defect_transition' else set())
            if set(request)-allowed:
                return self._deny(task_id,surface,owner_id,'invalid_argument','serialized trust/context fields are forbidden'),False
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
            if op in ('defect_snapshot','defect_transition'):
                rid=request.get('receipt_id')
                if not isinstance(rid,str) or not rid:raise ValueError('receipt_id required')
                event=request.get('event')
                if op=='defect_transition' and not isinstance(event,dict):raise ValueError('event required')
                result,changed=self._defect(work,now,task_id,surface,owner_id,rid,event, trusted_context)
            elif op == "acquire":
                lease = self._positive(request.get("lease_seconds", 900), "lease_seconds")
                rec = self._positive(request.get("recurring_seconds"), "recurring_seconds", optional=True)
                scheduled = self._scheduled(request.get("scheduled_for"), rec, now)
                result, changed = self._acquire(work, now, task_id, surface, owner_id, lease, rec, scheduled)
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
        if st.get('defect_workflow') is not None and type(st['defect_workflow']) is not dict:
            raise ValueError('invalid stored defect workflow')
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
        schedule = st.get("schedule")
        if schedule is not None:
            if not isinstance(schedule, dict) or schedule.get("mode") != "fixed":
                raise ValueError("invalid fixed schedule")
            anchor, period, started = (schedule.get(k) for k in ("anchor", "recurring_seconds", "last_started_slot"))
            if not _finite(anchor) or anchor <= 0 or not _finite(period) or period <= 0 or not isinstance(started, int) or isinstance(started, bool) or started < 0:
                raise ValueError("invalid fixed schedule fields")
            completed = schedule.get("last_completed_slot")
            if completed is not None and (not isinstance(completed, int) or isinstance(completed, bool) or not 0 <= completed <= started):
                raise ValueError("invalid completed occurrence")
            try:
                previous_due = anchor + started * period
                expected_due = anchor + (started + 1) * period
            except OverflowError:
                raise ValueError("fixed schedule overflow")
            if expected_due <= previous_due or not _finite(expected_due) or not _finite(st.get("next_due_at")) or not math.isclose(st["next_due_at"], expected_due, rel_tol=0, abs_tol=1e-6):
                raise ValueError("invalid fixed next due")
            if claim is not None and (claim.get("recurring_seconds") != period or not _finite(claim.get("scheduled_for")) or not math.isclose(claim["scheduled_for"], anchor + started * period, rel_tol=0, abs_tol=1e-6)):
                raise ValueError("claim does not match fixed occurrence")
        elif claim is not None and "scheduled_for" in claim:
            raise ValueError("scheduled claim lacks fixed schedule")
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
                "next_due_at": st.get("next_due_at"),
                **({"scheduled_for": claim["scheduled_for"], "recurring_mode": "fixed"} if "scheduled_for" in claim else {})}

    def _acquire(self, st, now, task_id, surface, owner_id, lease, rec, scheduled=None):
        schedule = st.get("schedule")
        slot = None
        if schedule is not None and scheduled is None:
            return self._deny(task_id, surface, owner_id, "schedule_mode_required", "fixed schedule requires scheduled_for and its recurring_seconds"), False
        if scheduled is not None:
            if schedule is not None:
                quotient = (scheduled - schedule["anchor"]) / schedule["recurring_seconds"]
                if rec != schedule["recurring_seconds"] or not _finite(quotient) or quotient < 0 or not math.isclose(quotient, round(quotient), rel_tol=0, abs_tol=1e-7):
                    return self._deny(task_id, surface, owner_id, "schedule_mismatch", "occurrence must match the established fixed anchor and period"), False
                slot = round(quotient)
            else:
                slot = 0
        if not _finite(now + lease):
            return self._deny(task_id, surface, owner_id, "invalid_argument", "lease expiry must remain finite"), False
        asg = st.get("assignment")
        if asg and (asg["surface"], asg["owner_id"]) != (surface, owner_id):
            return self._deny(task_id, surface, owner_id, "assigned_elsewhere",
                              "task is assigned to %s/%s" % (asg["surface"], asg["owner_id"]), owner=asg["owner_id"]), False
        claim = st.get("claim")
        if claim:
            if (claim["surface"], claim["owner_id"]) == (surface, owner_id) and claim.get("scheduled_for") == scheduled:
                status = "expired_unreconciled" if claim["expires_at"] <= now else "idempotent"
                if status == "idempotent":
                    return self._receipt(st, claim, False, status, now), False
                return self._deny(task_id, surface, owner_id, status, "lease expired; the holder must release or renew-after-reconcile",
                                  owner=claim["owner_id"]), False
            status = "expired_unreconciled" if claim["expires_at"] <= now else "claimed"
            return self._deny(task_id, surface, owner_id, status, "task is held by another owner", owner=claim["owner_id"]), False
        if st.get("completed"):
            return self._deny(task_id, surface, owner_id, "completed", "one-shot task already completed"), False
        if schedule is not None and slot <= schedule["last_started_slot"]:
            return self._deny(task_id, surface, owner_id, "occurrence_consumed", "this or a newer fixed occurrence already started"), False
        due = st.get("next_due_at") if scheduled is None or schedule is None else None
        if due is not None and due > now:
            return self._deny(task_id, surface, owner_id, "not_due", "recurring task not due until %s" % due,
                              next_due_at=due), False
        st["counter"] += 1
        claim = {"surface": surface, "owner_id": owner_id, "receipt_id": uuid.uuid4().hex,
                 "fencing_token": st["counter"], "acquired_at": now, "expires_at": now + lease, "recurring_seconds": rec}
        if scheduled is not None:
            schedule = dict(schedule or {"mode": "fixed", "anchor": scheduled, "recurring_seconds": rec})
            schedule["last_started_slot"] = slot
            st["schedule"] = schedule
            st["next_due_at"] = scheduled + rec
            claim["scheduled_for"] = scheduled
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
        if st.get("schedule") is not None:
            # Starting consumes the slot even on failure/unknown: effects may
            # already have happened. Only a separately authorized task retries.
            if outcome == "complete":
                st["schedule"]["last_completed_slot"] = st["schedule"]["last_started_slot"]
        elif outcome == "complete":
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
        for field in ("next_due_at", "scheduled_for", "recurring_mode", "outcome", "workflow", "actions", "gaps"):
            if field in resp:
                out[field] = resp[field]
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
            if op == "acquire" and req.get("scheduled_for") is not None:
                if resp.get("recurring_mode") != "fixed" or not _finite(resp.get("scheduled_for")) or resp["scheduled_for"] != req["scheduled_for"]:
                    return "backend did not honor the exact fixed occurrence"
            if op in ("acquire", "renew", "release", "defect_snapshot", "defect_transition"):
                rid = resp.get("receipt_id")
                if not isinstance(rid, str) or not rid:
                    return "accepted response lacks receipt_id"
                if op != "acquire" and rid != req.get("receipt_id"):
                    return "response receipt_id does not match the request"
            if op in ("acquire", "renew", "defect_snapshot", "defect_transition"):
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
        if resp.get('accepted') is True and op in ('defect_snapshot','defect_transition'):
            workflow=resp.get('workflow')
            if workflow is not None and not isinstance(workflow,dict):return 'invalid lifecycle snapshot'
            if op=='defect_transition':
                event=req.get('event',{})
                if not isinstance(workflow,dict) or not isinstance(workflow.get('events'),list):return 'invalid lifecycle event history'
                from cos_defects import PHASES
                if workflow.get('phase') not in PHASES:return 'invalid lifecycle phase'
                if (not isinstance(workflow,dict) or workflow.get('schema')!='defect-workflow/1'
                    or workflow.get('defect_id')!=event.get('defect_id')
                    or not any(isinstance(e,dict) and e.get('event_id')==event.get('event_id') for e in workflow.get('events',[]))):
                    return 'authority did not admit the exact lifecycle event'
                actions=resp.get('actions')
                if not isinstance(actions,list) or any(not isinstance(a,dict) or a.get('executes') is not False or a.get('authorizes') is not False for a in actions):
                    return 'lifecycle intentions cannot authorize effects'
        return None
