"""Defect lifecycle inside the existing job/action ledger; no storage or effects.

The host supplies actual tool/claim/deployment/checker readbacks separately from
model events. Passing arbitrary model JSON as trusted_receipts is not verification.
Actions are intentions for existing COOs/executors, never grants or host consent.
"""
import copy
from datetime import datetime, timezone

from cos_learning import canonical_json, event_digest

SCHEMA = 'defect-workflow/1'
PHASES = {'open', 'repairing', 'awaiting_deployment', 'awaiting_replay', 'closed', 'held_unknown'}
EVENTS = {'discovery', 'repair_claim', 'repair', 'deployment', 'replay', 'uncertainty', 'reconciliation'}
MAX_HISTORY = 128


def _token(value):
    if type(value) is not str or not value.strip() or value != value.strip() or len(value) > 1024:
        raise ValueError('identity_missing_or_invalid')
    return value


def _time(value):
    if type(value) is not str:
        raise ValueError('timestamp_missing_or_invalid')
    try:
        at = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('timestamp_missing_or_invalid') from None
    if at.tzinfo is None:
        raise ValueError('timestamp_missing_or_invalid')
    return at.astimezone(timezone.utc)


def _cases(rows):
    if type(rows) is not list or not 0 < len(rows) <= 64:
        raise ValueError('original_cases_required')
    result = {}
    for row in rows:
        if type(row) is not dict:
            raise ValueError('case_invalid')
        key = _token(row.get('case_id'))
        if key in result:
            raise ValueError('case_duplicate')
        result[key] = {k: _token(row.get(k)) for k in ('case_id', 'input_digest', 'expected_digest')}
    return result


def _resource(value):
    if type(value) is not dict or set(value) != {'origin', 'repository', 'record_id'}:
        raise ValueError('canonical_resource_identity_required')
    return {key:_token(value[key]) for key in ('origin', 'repository', 'record_id')}


def _refs(value):
    if type(value) is not list or not 0 < len(value) <= 64:
        raise ValueError('actual_evidence_references_required')
    return [_token(v) for v in value]


def _action(state, kind, target, **fields):
    return dict(action_id=event_digest([state['defect_id'], kind, target, fields]), kind=kind,
                defect_id=state['defect_id'], target_role=target, executes=False, authorizes=False, **fields)


def _route(state, roles):
    owner = roles.get(state['owner_role'])
    if owner and owner.get('kind') == 'coo' and owner.get('state') == 'active':
        return [_action(state, 'route_existing_coo', state['owner_role'])]
    chief = [r for r, row in roles.items() if row.get('kind') == 'chief' and row.get('state') == 'active']
    return [_action(state, 'escalate_chief', chief[0], reason='owner_paused_missing_or_unknown')] if len(chief) == 1 else []


def transition_defect(state, event, *, roster, trusted_receipts, now, policy=None):
    """Accept one source-backed transition, preserving all caller-owned ledger fields.

    event={event_id,kind,defect_id,receipt_ids}; actual receipts use kind matching
    the event and common {receipt_id,defect_id,source,observed_at,verified:true,
    evidence_kind:execution_readback}. Replay also references a fresh deployment
    receipt. Historical admitted evidence is retained, not re-dated on each pass.
    """
    original = copy.deepcopy(state)
    out = dict(ok=False, state=original, actions=[], gaps=[])
    try:
        canonical_json([state, event, roster, trusted_receipts, policy])
        at = _time(now)
        age = (policy or {}).get('receipt_max_age_seconds', 300)
        if type(age) is not int or not 0 < age <= 86400:
            raise ValueError('receipt_age_invalid')
        if type(event) is not dict or set(event) != {'event_id', 'kind', 'defect_id', 'receipt_ids'}:
            raise ValueError('event_shape_invalid')
        eid, did = _token(event['event_id']), _token(event['defect_id'])
        if event['kind'] not in EVENTS or type(event['receipt_ids']) is not list or not 0 < len(event['receipt_ids']) <= 8:
            raise ValueError('event_kind_or_proofs_invalid')
        ids = [_token(i) for i in event['receipt_ids']]
        if len(ids) != len(set(ids)):
            raise ValueError('proof_identity_duplicate')
        if type(roster) is not list or len(roster) > 200:
            raise ValueError('roster_invalid')
        roles = {}
        for role in roster:
            rid = _token(role.get('role_id'))
            if rid in roles:
                raise ValueError('roster_identity_ambiguous')
            roles[rid] = role
        if type(trusted_receipts) is not list or len(trusted_receipts) > MAX_HISTORY:
            raise ValueError('trusted_proofs_invalid')
        proofs = {}
        for receipt in trusted_receipts:
            rid = _token(receipt.get('receipt_id'))
            if rid in proofs and canonical_json(proofs[rid]) != canonical_json(receipt):
                raise ValueError('proof_identity_conflict')
            proofs[rid] = receipt
        selected = []
        for rid in ids:
            proof = proofs.get(rid)
            if not proof or proof.get('defect_id') != did or proof.get('verified') is not True \
                    or proof.get('evidence_kind') != 'execution_readback':
                raise ValueError('actual_host_proof_required')
            _token(proof.get('source'))
            selected.append(proof)
        digest = event_digest([event, selected])
        work = copy.deepcopy(state) if state is not None else None
        if work is not None:
            if work.get('schema') != SCHEMA or work.get('defect_id') != did or work.get('phase') not in PHASES:
                raise ValueError('ledger_identity_or_phase_invalid')
            seen = work.get('events')
            if type(seen) is not list:
                raise ValueError('ledger_history_invalid')
            old = next((row for row in seen if row.get('event_id') == eid), None)
            if old:
                if old.get('digest') != digest:
                    raise ValueError('event_replay_conflict')
                return dict(out, ok=True, state=work, replay=True, historical_only=True)
            if len(seen) >= MAX_HISTORY:
                raise ValueError('ledger_history_requires_checkpoint')
            if work['phase'] == 'held_unknown' and event['kind'] != 'reconciliation':
                raise ValueError('original_execution_requires_reconciliation')
        for proof in selected:
            if not 0 <= (at - _time(proof.get('observed_at'))).total_seconds() <= age:
                raise ValueError('proof_stale_or_future')
            resource = _resource(proof.get('resource'))
            if work is not None and resource != work['resource']:
                raise ValueError('canonical_resource_mismatch')
        matching = [p for p in selected if p.get('kind') == event['kind']]
        if len(matching) != 1:
            raise ValueError('event_proof_kind_ambiguous')
        proof, actions = matching[0], []
        kind = event['kind']
        if kind == 'discovery':
            owner = _token(proof.get('owner_role'))
            cases = _cases(proof.get('cases'))
            failed = proof.get('failed_case_ids')
            if type(failed) is not list or not failed or not set(failed) <= set(cases):
                raise ValueError('actual_original_failure_required')
            _token(proof.get('checker_id'))
            binding = {k: _token(proof.get(k)) for k in ('project_id', 'environment', 'target_id')}
            if work is None:
                work = dict(schema=SCHEMA, defect_id=did, owner_role=owner, cases=cases, events=[],
                            failed_revisions=[], resource=_resource(proof['resource']), **binding)
            elif (work['owner_role'], work['cases'], {k:work[k] for k in binding}) != (owner, cases, binding):
                raise ValueError('original_owner_case_or_target_changed')
            # Another tester finding the same fault cannot cancel an in-flight repair.
            if work.get('phase') in (None, 'open', 'closed'):
                work['phase'] = 'open'
                actions = _route(work, roles)
            work['discovery_receipt'] = proof['receipt_id']
        elif work is None:
            raise ValueError('existing_defect_required')
        elif kind == 'repair_claim':
            claim = {k: _token(proof.get(k)) for k in ('claim_id', 'task_id', 'owner_identity', 'owner_role')}
            owner = roles.get(claim['owner_role'], {})
            if claim['owner_role'] != work['owner_role'] or owner.get('state') != 'active' or owner.get('kind') != 'coo':
                raise ValueError('existing_active_owner_required')
            if proof.get('accepted') is not True or type(proof.get('fencing_token')) is not int or proof['fencing_token'] <= 0:
                raise ValueError('actual_atomic_claim_required')
            if proof.get('expires_at') is not None and _time(proof['expires_at']) <= at:
                raise ValueError('claim_expired')
            if work['phase'] != 'open':
                raise ValueError('existing_claim_or_phase_preserved')
            work.update(phase='repairing', claim=dict(claim, fencing_token=proof['fencing_token']))
        elif kind == 'repair':
            if work['phase'] != 'repairing' or proof.get('claim_id') != work['claim']['claim_id'] \
                    or proof.get('author_id') != work['claim']['owner_identity']:
                raise ValueError('repair_claim_or_author_mismatch')
            revision = _token(proof.get('source_revision'))
            if proof.get('checks_passed') is not True or proof.get('claim_released') is not True:
                raise ValueError('actual_repair_checks_required')
            _refs(proof.get('check_receipt_ids'))
            work.update(phase='awaiting_deployment', repair=dict(source_revision=revision,
                        author_id=proof['author_id'], receipt_id=proof['receipt_id']))
            actions = [_action(work, 'verify_deployed_revision', work['owner_role'], source_revision=revision)]
        elif kind == 'deployment':
            if work['phase'] not in ('awaiting_deployment', 'awaiting_replay', 'closed'):
                raise ValueError('deployment_not_due')
            _deployment(work, proof)
            work.update(phase='awaiting_replay', deployment=copy.deepcopy(proof))
            actions = [_action(work, 'independent_replay', work['owner_role'],
                               required_case_ids=sorted(work['cases']), deployment_revision=proof['revision'])]
        elif kind == 'replay':
            if work['phase'] not in ('awaiting_replay', 'closed'):
                raise ValueError('replay_not_due')
            deployed = proofs.get(proof.get('deployment_receipt_id'))
            if not deployed or deployed not in selected or deployed.get('kind') != 'deployment':
                raise ValueError('fresh_actual_deployment_readback_required')
            _deployment(work, deployed)
            if deployed['revision'] != work['deployment']['revision']:
                raise ValueError('superseded_deployment_readback')
            if any(proof.get(k) != work[k] for k in ('environment', 'target_id')) \
                    or proof.get('deployment_revision') != deployed['revision'] \
                    or proof.get('source_revision') != deployed['source_revision']:
                raise ValueError('replay_target_or_revision_mismatch')
            checker = _token(proof.get('checker_id'))
            if checker == work['repair']['author_id']:
                raise ValueError('independent_checker_required')
            results = proof.get('results')
            if type(results) is not list or len(results) != len(work['cases']):
                raise ValueError('all_original_cases_required')
            checked = {}
            for result in results:
                cid = _token(result.get('case_id'))
                if cid in checked or cid not in work['cases'] or any(result.get(k) != work['cases'][cid][k]
                        for k in ('input_digest', 'expected_digest')):
                    raise ValueError('original_case_or_oracle_mismatch')
                if type(result.get('passed')) is not bool:
                    raise ValueError('actual_case_result_required')
                _refs(result.get('evidence_refs'))
                checked[cid] = result['passed']
            passed = all(checked.values())
            work.update(phase='closed' if passed else 'open', replay_receipt=proof['receipt_id'])
            if not passed:
                revision = work['repair']['source_revision']
                work['failed_revisions'] = sorted(set(work['failed_revisions']) | {revision})
                actions = _route(work, roles)
                if len(work['failed_revisions']) >= 2:
                    chiefs = [r for r,v in roles.items() if v.get('kind') == 'chief' and v.get('state') == 'active']
                    if len(chiefs) == 1:
                        actions.append(_action(work, 'escalate_chief', chiefs[0], reason='two_failed_repair_revisions',
                                               failed_revisions=work['failed_revisions']))
        elif kind == 'uncertainty':
            claim_id = _token(proof.get('claim_id'))
            if proof.get('phase') != work['phase'] or proof.get('owner_role') != work['owner_role'] \
                    or proof.get('claim_retained') is not True:
                raise ValueError('original_retained_claim_required')
            _token(proof.get('task_id'))
            if work['phase'] == 'repairing' and work.get('claim', {}).get('claim_id') != claim_id:
                raise ValueError('original_retained_claim_required')
            work.update(previous_phase=work['phase'], phase='held_unknown', uncertainty=copy.deepcopy(proof))
            actions = [_action(work, 'verify_original_execution', work['owner_role'], claim_id=claim_id)]
        elif kind == 'reconciliation':
            if work['phase'] != 'held_unknown' or proof.get('original_receipt_id') != work['uncertainty']['receipt_id'] \
                    or proof.get('claim_id') != work['uncertainty']['claim_id'] \
                    or proof.get('task_id') != work['uncertainty']['task_id'] \
                    or proof.get('execution_stopped') is not True or proof.get('claim_reconciled') is not True \
                    or proof.get('resolution') not in ('verified_complete', 'verified_no_effects'):
                raise ValueError('actual_original_effects_reconciliation_required')
            work['phase'] = ('open' if work['previous_phase'] == 'repairing'
                             and proof['resolution'] == 'verified_no_effects' else work['previous_phase'])
            work['reconciliation_receipt'] = proof['receipt_id']
            actions = _route(work, roles) if work['phase'] == 'open' else []
        work['events'].append(dict(event_id=eid, digest=digest, kind=kind, receipt_ids=ids, at=now))
        return dict(out, ok=True, state=work, actions=actions)
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        return dict(out, gaps=[str(error) if type(error) is ValueError else 'malformed_defect_input'])


def _deployment(state, proof):
    if any(proof.get(k) != state[k] for k in ('environment', 'target_id')) \
            or proof.get('source_revision') != state['repair']['source_revision']:
        raise ValueError('actual_deployed_repair_revision_required')
    _token(proof.get('revision'))


def eligible_checks(checks, defects, claims, *, now, worker_id=None):
    """Known waiting repair blocks its cases only; never the whole COO/QA queue."""
    eligible, pending = [], []
    try:
        at = _time(now)
    except (ValueError, TypeError):
        return dict(eligible=[], pending=[dict(reason='current_time_unknown')])
    if any(type(x) is not list or len(x) > 200 for x in (checks, defects, claims)):
        return dict(eligible=[], pending=[dict(reason='bounded_queue_required')])
    states = {}
    for defect in defects:
        if type(defect) is not dict or not isinstance(defect.get('defect_id'), str):
            pending.append(dict(reason='defect_record_malformed'))
            continue
        did = defect['defect_id']
        states[did] = defect if did not in states else None
    seen = set()
    for check in checks:
        try:
            cid = _token(check.get('check_id'))
            if cid in seen:
                raise ValueError('duplicate_check_identity')
            seen.add(cid)
            if _time(check.get('due_at')) > at:
                continue
            if check.get('paused') is not False:
                raise ValueError('pause_unknown_or_active')
            defect = states.get(check.get('defect_id'))
            if check.get('defect_id') and not defect:
                raise ValueError('defect_relation_unknown')
            if defect and defect['phase'] not in ('awaiting_replay', 'closed'):
                raise ValueError('awaiting_repair_or_original_reconciliation')
            owners = [c for c in claims if c.get('task_id') == check.get('task_id')
                      and c.get('state') in ('accepted', 'executing', 'unknown')]
            if any(c.get('state') == 'unknown' or c.get('owner_identity') != worker_id or worker_id is None
                   or c.get('accepted') is not True for c in owners):
                raise ValueError('existing_claim_preserved')
            eligible.append(cid)
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            pending.append(dict(check_id=check.get('check_id') if type(check) is dict else None,
                                reason=str(error) if type(error) is ValueError else 'malformed_check'))
    return dict(eligible=eligible, pending=pending)
