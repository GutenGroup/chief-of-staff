"""Pure context measurement, checkpoint planning and rollover verification. No files, clocks, processes,
providers, sessions, persistence or claim operations.

The caller supplies `now` and trusted source/receipt observations. A malformed trusted shape raises
ValueError (infrastructure/input error). Missing, partial, stale or unknown evidence is a named gap,
never a zero, an estimate, a permission or a successful effect. A checkpoint, ready ack, compaction or
model reply never grants authority, lifts a pause or answers a host consent dialog.
"""
import hashlib
import re
from datetime import datetime, timedelta, timezone

from cos_learning import canonical_json

SCHEMA = 1
OBSERVED_KIND = 'observed_last_request_input'
UNSUPPORTED_NATIVE = 'unsupported_native_context_reset'
CLI_KIND = 'cli_managed_atomic_rollover'

OBS_ID_KEYS = ('surface_id', 'host_id', 'thread_id', 'turn_id', 'request_id', 'source_id', 'source_revision',
               'model_id')
OBS_KEYS = set(OBS_ID_KEYS) | {'sequence', 'observed_at', 'measurement_kind', 'unit', 'last_input_tokens',
                               'cached_input_tokens', 'total_usage_tokens', 'window_tokens'}
BINDING_REQUIRED = {'role_id', 'surface_id', 'host_id', 'thread_id', 'binding_revision', 'session_kind',
                    'project_id', 'approved_cwd', 'evidence_id'}
BINDING_OPTIONAL = {'account_id', 'owner_scope', 'brain_scope'}
SCOPE_KEYS = ('account_id', 'owner_scope', 'brain_scope')
CONTROLS_KEYS = {'state', 'observed_at', 'inventory_complete', 'queue_complete', 'queued_work_ids',
                 'claim_inventory_complete', 'active_claim_ids', 'pause', 'ready_ack', 'authority_receipt_id',
                 'evidence_id'}
ACK_KEYS = {'role_id', 'thread_id', 'binding_revision', 'plan_checkpoint_id', 'ack_id', 'observed_at'}
POLICY_KEYS = {'role_id', 'revision', 'threshold_tokens', 'observation_max_age_s', 'control_max_age_s'}
CAPABILITY_KEYS = {'surface_id', 'host_id', 'session_kind', 'kind', 'observed_at', 'evidence_id'}
LIST_KEYS = ('scope_refs', 'goal_refs', 'owner_priority_refs', 'claim_refs', 'open_work_refs', 'pause_refs',
             'commitment_refs', 'correction_refs', 'training_refs', 'pending_lesson_refs', 'next_proof_refs',
             'owner_reserved_pending_refs', 'unresolved_decision_refs')
SCALAR_KEYS = ('management_receipt_id', 'canonical_snapshot_digest', 'assessment_ref', 'lesson_digest')
INPUT_KEYS = set(LIST_KEYS) | set(SCALAR_KEYS) | {'grant_refs', 'native_consent_state'}
GRANT_KEYS = {'grant_id', 'source_id', 'revision', 'role_id', 'scope_id', 'surface_id', 'status',
              'last_verified_at'}
STATE_KEYS = {'open_checkpoint_id', 'plan_digest', 'checkpoint_readback', 'last_accepted_usage_ref',
              'pending_intent_ids'}
READBACK_KEYS = {'checkpoint_id', 'role_id', 'thread_id', 'binding_revision', 'management_digest',
                 'required_ref_ids', 'observed_at'}
REF_KEYS = {'source_id', 'source_revision', 'thread_id', 'request_id', 'sequence', 'digest'}
RECEIPT_COMMON = {'receipt_id', 'kind', 'role_id', 'checkpoint_id', 'old_thread_id', 'new_thread_id',
                  'binding_revision', 'source_digest', 'observed_at', 'evidence_id', 'facts'}
RECEIPT_KINDS = ('checkpoint_receipt', 'old_quiescence_receipt', 'new_rehydration_receipt',
                 'binding_change_receipt', 'binding_readback', 'latest_usage_readback')
COMPACTION_KEYS = {'receipt_id', 'kind', 'role_id', 'thread_id', 'turn_id', 'item_completed',
                   'turn_completed', 'turn_status', 'observed_at', 'evidence_id'}
VALIDITY_KEYS = {'planned_at', 'expires_at', 'observation_max_age_s', 'control_max_age_s',
                 'checkpoint_not_before', 'rollover_not_before'}
STAMP = re.compile(r'^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$')


# ---- shared pure vocabulary -------------------------------------------------------------------

def _sha(value):
    return hashlib.sha256(canonical_json(value).encode('utf-8')).hexdigest()


def _stamp(value, name):
    m = STAMP.match(value) if type(value) is str else None
    if not m:
        raise ValueError(name + ' must be a UTC timestamp')
    y, mo, d, h, mi, s, frac = m.groups()
    try:
        return datetime(int(y), int(mo), int(d), int(h), int(mi), int(s),
                        int(frac.ljust(6, '0')) if frac else 0, tzinfo=timezone.utc)
    except ValueError:
        raise ValueError(name + ' is not a valid timestamp')


def _fmt(dt):
    return dt.isoformat().replace('+00:00', 'Z')


def _opt_stamp(value, name):
    return None if value is None else _stamp(value, name)


def _token(value, name, optional=True):
    if value is None and optional:
        return None
    if type(value) is str and 0 < len(value) <= 256:
        return value
    raise ValueError(name + ' must be non-empty text')


def _revision(value, name):
    if type(value) is int and value >= 0:
        return value
    return _token(value, name, optional=False)


def _bool(value, name, optional=True):
    if value is None and optional:
        return None
    if type(value) is bool:
        return value
    raise ValueError(name + ' must be boolean')


def _shape(value, required, optional, name):
    if type(value) is not dict:
        raise ValueError(name + ' must be an object')
    keys = set(value)
    if not required <= keys or not keys <= (required | optional):
        raise ValueError(name + ' has missing or unknown keys')
    return value


def _ids(value, name):
    """None (unknown) or a sorted list of unique non-empty text ids."""
    if value is None:
        return None
    if type(value) is not list:
        raise ValueError(name + ' must be a list or null')
    out = [_token(v, name, optional=False) for v in value]
    if len(set(out)) != len(out):
        raise ValueError(name + ' has duplicate ids')
    return sorted(out)


def _age(at, max_age, now):
    """ok | future | stale | unconfigured | missing for a trusted observation time."""
    if at is None:
        return 'missing'
    if at > now:
        return 'future'
    if max_age is None:
        return 'unconfigured'
    return 'ok' if (now - at).total_seconds() <= max_age else 'stale'


# ---- usage ------------------------------------------------------------------------------------

def normalize_context_usage(observation):
    """Trusted last-request inclusive input-context counter -> {status, request_context_tokens, ...}.

    observed / unknown (semantics, origin, order or value not established) / invalid (bad or
    contradictory counts). Cumulative totals and cached input are validated, never added in."""
    obs = _shape(observation, set(), OBS_KEYS, 'observation')
    ids = {k: _token(obs.get(k), k) for k in OBS_ID_KEYS}
    seq = obs.get('sequence')
    if seq is not None and type(seq) is not int:
        raise ValueError('sequence must be an integer')
    at = _opt_stamp(obs.get('observed_at'), 'observed_at')
    gaps, bad, unknown = [], [], []
    for key in ('surface_id', 'host_id', 'thread_id', 'request_id', 'source_id', 'source_revision', 'model_id'):
        if ids[key] is None:
            unknown.append('observation_' + key + '_missing')
    if seq is None:
        unknown.append('observation_sequence_missing')
    elif seq < 0:
        bad.append('sequence_invalid')
    if at is None:
        unknown.append('observation_time_missing')
    if obs.get('measurement_kind') != OBSERVED_KIND or obs.get('unit') != 'tokens':
        unknown.append('usage_semantics_unknown')

    def count(name):
        value = obs.get(name)
        if value is None:
            return None
        if type(value) is not int or value < 0:
            bad.append(name + '_invalid')
            return None
        return value

    last, cached, total, window = (count(k) for k in ('last_input_tokens', 'cached_input_tokens',
                                                      'total_usage_tokens', 'window_tokens'))
    if window == 0:
        bad.append('window_tokens_invalid')
    if last is None and 'last_input_tokens_invalid' not in bad:
        unknown.append('last_input_tokens_missing')
    if last is not None and cached is not None and cached > last:
        bad.append('contradictory_cache_exceeds_input')
    result = {'status': 'unknown', 'request_context_tokens': None, 'cached_input_tokens': None,
              'window_tokens': None, 'observation_ref': None, 'observation': None, 'gaps': gaps}
    if bad:
        result['status'] = 'invalid'
        gaps.extend(bad)
        return result
    if unknown:
        gaps.extend(unknown)
        return result
    if window is not None and window < last:
        gaps.append('window_contradicts_request')
        window = None
    observation_view = dict(ids, sequence=seq, observed_at=obs['observed_at'], last_input_tokens=last,
                            cached_input_tokens=cached, total_usage_tokens=total, window_tokens=window)
    result.update(status='observed', request_context_tokens=last, cached_input_tokens=cached,
                  window_tokens=window, observation=dict(ids, sequence=seq, observed_at=obs['observed_at']))
    result['observation_ref'] = {'source_id': ids['source_id'], 'source_revision': ids['source_revision'],
                                 'thread_id': ids['thread_id'], 'request_id': ids['request_id'],
                                 'sequence': seq, 'digest': _sha(observation_view)}
    return result


def _select_usage(raw, binding, policy, now, last_ref):
    out = {'status': 'unknown', 'request_context_tokens': None, 'window_tokens': None, 'occupancy': None,
           'observation_ref': None, 'observed_at': None, 'model_id': None, 'repeated': False, 'ignored': [], 'gaps': []}
    gaps = out['gaps']
    if type(raw) is dict:
        raw = [raw]
    if raw is not None and type(raw) is not list:
        raise ValueError('usage must be a list of observations or null')
    if not raw:
        gaps.append('usage_missing')
        return out
    cands = []
    for index, item in enumerate(raw):
        norm = normalize_context_usage(item)
        if norm['status'] != 'observed':
            out['ignored'].append({'index': index, 'reason': norm['status']})
            gaps.extend(norm['gaps'])
            continue
        ob = norm['observation']
        if (ob['surface_id'], ob['host_id'], ob['thread_id']) != (binding['surface_id'], binding['host_id'],
                                                                  binding['thread_id']):
            out['ignored'].append({'index': index, 'reason': 'wrong_instance'})
        elif _stamp(ob['observed_at'], 'observed_at') > now:
            out['ignored'].append({'index': index, 'reason': 'future'})
        else:
            cands.append(norm)
    if not cands:
        gaps.append('usage_missing_for_instance')
        return out
    if len({(c['observation']['source_id'], c['observation']['source_revision']) for c in cands}) > 1:
        gaps.append('usage_source_mismatch')
        return out
    latest = max(c['observation']['sequence'] for c in cands)
    top = [c for c in cands if c['observation']['sequence'] == latest]
    if len({c['observation_ref']['digest'] for c in top}) > 1:
        gaps.append('usage_conflict')
        return out
    sel = top[0]
    for c in cands:
        if c is sel or c in top:
            if c is not sel:
                out['ignored'].append({'observation_ref': c['observation_ref'], 'reason': 'repeated'})
        elif c['observation']['model_id'] != sel['observation']['model_id']:
            out['ignored'].append({'observation_ref': c['observation_ref'], 'reason': 'previous_model'})
        else:
            out['ignored'].append({'observation_ref': c['observation_ref'], 'reason': 'superseded'})
    verdict = _age(_stamp(sel['observation']['observed_at'], 'observed_at'), policy['observation_max_age_s'], now)
    if verdict != 'ok':
        gaps.append('usage_stale' if verdict == 'stale' else 'observation_max_age_not_configured')
        return out
    ref = sel['observation_ref']
    if last_ref is not None and last_ref['thread_id'] == ref['thread_id']:
        if ref['sequence'] < last_ref['sequence']:
            gaps.append('usage_older_than_last_accepted')
            return out
        if ref['sequence'] == last_ref['sequence']:
            if ref['digest'] != last_ref['digest']:
                gaps.append('usage_conflicts_with_last_accepted')
                return out
            out['repeated'] = True
    window = sel['window_tokens']
    out.update(status='observed', request_context_tokens=sel['request_context_tokens'], window_tokens=window,
               observation_ref=ref, observed_at=sel['observation']['observed_at'],
               model_id=sel['observation']['model_id'])
    if window:
        out['occupancy'] = round(sel['request_context_tokens'] / window, 6)
    gaps.extend(sel['gaps'])
    return out


# ---- input validation -------------------------------------------------------------------------

def _binding(value):
    b = dict(_shape(value, BINDING_REQUIRED, BINDING_OPTIONAL, 'binding'))
    for key in BINDING_REQUIRED - {'binding_revision'}:
        _token(b[key], key, optional=False)
    b['binding_revision'] = _revision(b['binding_revision'], 'binding_revision')
    for key in SCOPE_KEYS:
        b[key] = _token(b.get(key), key)
    return b


def _policy(value, role_id):
    p = _shape(value, POLICY_KEYS, set(), 'policy')
    if _token(p['role_id'], 'role_id', optional=False) != role_id:
        raise ValueError('policy role does not match binding')
    _revision(p['revision'], 'revision')
    for key in ('threshold_tokens', 'observation_max_age_s', 'control_max_age_s'):
        if p[key] is not None and (type(p[key]) is not int or p[key] <= 0):
            raise ValueError(key + ' must be a positive integer or null')
    return p


def _controls(value):
    if value is None:
        return None
    c = _shape(value, CONTROLS_KEYS, {'host_id'}, 'controls')
    _token(c['state'], 'state')
    _token(c['authority_receipt_id'], 'authority_receipt_id')
    _token(c['evidence_id'], 'evidence_id')
    _token(c.get('host_id'), 'host_id')
    _opt_stamp(c['observed_at'], 'controls.observed_at')
    for key in ('inventory_complete', 'queue_complete', 'claim_inventory_complete'):
        _bool(c[key], key)
    _ids(c['queued_work_ids'], 'queued_work_ids')
    _ids(c['active_claim_ids'], 'active_claim_ids')
    if c['pause'] is not None:
        _bool(_shape(c['pause'], {'paused'}, {'evidence_id', 'owner'}, 'pause')['paused'], 'paused', False)
    if c['ready_ack'] is not None:
        ack = _shape(c['ready_ack'], ACK_KEYS, {'host_id'}, 'ready_ack')
        for key in ACK_KEYS - {'binding_revision', 'observed_at'}:
            _token(ack[key], key, optional=False)
        _revision(ack['binding_revision'], 'ready_ack.binding_revision')
        _stamp(ack['observed_at'], 'ready_ack.observed_at')
    return c


def _capability(value):
    if value is None:
        return None
    c = _shape(value, CAPABILITY_KEYS, {'advertised_operations'}, 'capability')
    for key in ('surface_id', 'host_id', 'session_kind', 'evidence_id'):
        _token(c[key], key, optional=False)
    if c['kind'] not in ('unsupported', CLI_KIND):
        raise ValueError('capability kind must be unsupported or ' + CLI_KIND)
    _stamp(c['observed_at'], 'capability.observed_at')
    _ids(c.get('advertised_operations', []), 'advertised_operations')
    return c


def _usage_ref(value):
    if value is None:
        return None
    r = _shape(value, REF_KEYS, set(), 'last_accepted_usage_ref')
    for key in REF_KEYS - {'sequence'}:
        _token(r[key], key, optional=False)
    if type(r['sequence']) is not int:
        raise ValueError('sequence must be an integer')
    return r


def _state(value):
    if value is None:
        return None
    s = _shape(value, STATE_KEYS, set(), 'checkpoint_state')
    _token(s['open_checkpoint_id'], 'open_checkpoint_id')
    _token(s['plan_digest'], 'plan_digest')
    _usage_ref(s['last_accepted_usage_ref'])
    s = dict(s, pending_intent_ids=_ids(s['pending_intent_ids'], 'pending_intent_ids') or [])
    if s['checkpoint_readback'] is not None:
        rb = _shape(s['checkpoint_readback'], READBACK_KEYS, set(), 'checkpoint_readback')
        for key in ('checkpoint_id', 'role_id', 'thread_id', 'management_digest'):
            _token(rb[key], key, optional=False)
        _revision(rb['binding_revision'], 'checkpoint_readback.binding_revision')
        _ids(rb['required_ref_ids'], 'required_ref_ids')
        _stamp(rb['observed_at'], 'checkpoint_readback.observed_at')
    return s


def _consent(value):
    if value is None:
        return None
    c = _shape(value, {'state'}, {'host_receipt_id', 'prompt_id'}, 'native_consent_state')
    if c['state'] not in ('none', 'pending', 'answered_by_host'):
        raise ValueError('native consent state must be none, pending or answered_by_host')
    _token(c.get('host_receipt_id'), 'host_receipt_id')
    _token(c.get('prompt_id'), 'prompt_id')
    if (c['state'] == 'answered_by_host') != (c.get('host_receipt_id') is not None):
        raise ValueError('only a host receipt may mark consent answered')
    return dict(c)


def _grants(value):
    if value is None:
        return None
    if type(value) is not list:
        raise ValueError('grant_refs must be a list or null')
    out = []
    for item in value:
        g = dict(_shape(item, GRANT_KEYS, set(), 'grant_ref'))
        for key in GRANT_KEYS - {'revision', 'last_verified_at'}:
            _token(g[key], key, optional=False)
        _revision(g['revision'], 'grant.revision')
        _opt_stamp(g['last_verified_at'], 'grant.last_verified_at')
        out.append(g)
    ids = [g['grant_id'] for g in out]
    if len(set(ids)) != len(ids):
        raise ValueError('grant_refs has duplicate grant ids')
    return sorted(out, key=lambda g: g['grant_id'])


def _inputs(value):
    raw = _shape(value, INPUT_KEYS, set(), 'checkpoint_inputs')
    out = {key: _ids(raw[key], key) for key in LIST_KEYS}
    for key in SCALAR_KEYS:
        out[key] = _token(raw[key], key)
    out['grant_refs'] = _grants(raw['grant_refs'])
    out['native_consent_state'] = _consent(raw['native_consent_state'])
    return out


# ---- planning ---------------------------------------------------------------------------------

def _ref_ids(refs):
    ids = [key + ':' + item for key in LIST_KEYS for item in refs[key]]
    ids += ['grant_refs:' + g['grant_id'] + '@' + str(g['revision']) for g in refs['grant_refs']]
    return sorted(ids)


def _input_gaps(inputs):
    gaps = []
    for key in LIST_KEYS:
        if inputs[key] is None:
            gaps.append('checkpoint_' + key + '_unknown')
    for key in SCALAR_KEYS:
        if inputs[key] is None:
            gaps.append('checkpoint_' + key + '_missing')
    if inputs['grant_refs'] is None:
        gaps.append('checkpoint_grant_refs_unknown')
    if inputs['native_consent_state'] is None:
        gaps.append('native_consent_unknown')
    if inputs['training_refs'] is not None and len(inputs['training_refs']) != 5:
        gaps.append('training_refs_partial')
    return gaps


def _resume(inputs, binding, policy, now):
    """What may continue after reload: only inside existing verified grants; nothing is granted here."""
    usable, unusable = [], []
    for g in inputs['grant_refs'] or []:
        reason = None
        if g['role_id'] != binding['role_id']:
            reason = 'grant_wrong_role'
        elif g['surface_id'] != binding['surface_id']:
            reason = 'grant_wrong_surface'
        elif g['status'] == 'revoked':
            reason = 'grant_revoked'
        elif g['status'] != 'active':
            reason = 'grant_not_active'
        elif _age(_opt_stamp(g['last_verified_at'], 'last_verified_at'), policy['control_max_age_s'],
                  now) != 'ok':
            reason = 'grant_stale'
        (unusable.append({'grant_id': g['grant_id'], 'reason': reason}) if reason
         else usable.append(g['grant_id']))
    return {'usable_grant_ids': usable, 'unusable_grants': unusable,
            'routine_work_within_existing_grants_only': True,
            'route_to_chief': list(inputs['unresolved_decision_refs'] or []),
            'owner_reserved_pending': list(inputs['owner_reserved_pending_refs'] or []),
            'native_consent': inputs['native_consent_state'],
            'consent_answered_by_context': False, 'grants_new_authority': False}


def _quiescence_blockers(controls, binding, policy, now, checkpoint_id):
    if controls is None:
        return ['controls_missing']
    out = []
    verdict = _age(_opt_stamp(controls['observed_at'], 'observed_at'), policy['control_max_age_s'], now)
    if verdict != 'ok':
        out.append('controls_' + ('not_configured' if verdict == 'unconfigured' else verdict))
    if controls.get('host_id') not in (None, binding['host_id']):
        out.append('controls_wrong_host')
    if controls['state'] is None or controls['state'] == 'unknown':
        out.append('state_unknown')
    elif controls['state'] != 'idle':
        out.append('instance_busy')
    if controls['inventory_complete'] is not True:
        out.append('inventory_incomplete')
    if controls['queue_complete'] is not True or controls['queued_work_ids'] is None:
        out.append('queue_unknown')
    elif controls['queued_work_ids']:
        out.append('queued_work')
    if controls['claim_inventory_complete'] is not True or controls['active_claim_ids'] is None:
        out.append('claims_unknown')
    elif controls['active_claim_ids']:
        out.append('own_claim_active')
    if controls['pause'] is None:
        out.append('pause_unknown')
    elif controls['pause']['paused']:
        out.append('owner_paused')
    ack = controls['ready_ack']
    if ack is None:
        out.append('ready_ack_missing')
    else:
        if (ack['role_id'], ack['thread_id'], ack['binding_revision']) != (
                binding['role_id'], binding['thread_id'], binding['binding_revision']) or ack.get(
                'host_id') not in (None, binding['host_id']):
            out.append('ready_ack_mismatch')
        elif ack['plan_checkpoint_id'] != checkpoint_id:
            out.append('ready_ack_wrong_checkpoint')
        elif _age(_stamp(ack['observed_at'], 'ack'), policy['control_max_age_s'], now) != 'ok':
            out.append('ready_ack_stale')
    authority = controls['authority_receipt_id']
    if authority is None:
        out.append('host_authority_missing')
    elif ack is not None and authority == ack['ack_id']:
        out.append('host_authority_not_independent')
    return out


def _capability_blockers(capability, binding, policy, now):
    if capability is None:
        return ['capability_not_observed']
    out = []
    if (capability['surface_id'], capability['host_id'], capability['session_kind']) != (
            binding['surface_id'], binding['host_id'], binding['session_kind']):
        out.append('capability_scope_mismatch')
    if capability['kind'] != CLI_KIND:
        out.append('cli_rollover_unsupported')
    verdict = _age(_stamp(capability['observed_at'], 'capability'), policy['control_max_age_s'], now)
    if verdict != 'ok':
        out.append('capability_' + ('not_configured' if verdict == 'unconfigured' else verdict))
    return out


def _readback_matches(readback, checkpoint_id, binding, refs, policy, now):
    if readback is None:
        return False, ['checkpoint_readback_missing']
    gaps = []
    if (readback['checkpoint_id'], readback['role_id'], readback['thread_id'],
            readback['binding_revision']) != (checkpoint_id, binding['role_id'], binding['thread_id'],
                                              binding['binding_revision']):
        gaps.append('checkpoint_readback_stale')
    if readback['management_digest'] != refs['canonical_snapshot_digest'] or \
            sorted(readback['required_ref_ids'] or []) != _ref_ids(refs):
        gaps.append('checkpoint_readback_partial')
    if _age(_stamp(readback['observed_at'], 'readback'), policy['control_max_age_s'], now) != 'ok':
        gaps.append('checkpoint_readback_not_fresh')
    return not gaps, gaps


def plan_context(*, binding, usage, controls, checkpoint_inputs, checkpoint_state, capability, policy, now):
    now_dt = _stamp(now, 'now')
    b = _binding(binding)
    pol = _policy(policy, b['role_id'])
    ctl = _controls(controls)
    cap = _capability(capability)
    inputs = _inputs(checkpoint_inputs)
    cstate = _state(checkpoint_state)
    last_ref = cstate['last_accepted_usage_ref'] if cstate else None
    gaps = []
    if pol['threshold_tokens'] is None:
        gaps.append('threshold_not_configured')
    measured = _select_usage(usage, b, pol, now_dt, last_ref)
    gaps.extend(measured['gaps'])
    scope = {k: b[k] for k in SCOPE_KEYS}
    resume = _resume(inputs, b, pol, now_dt)
    for item in resume['unusable_grants']:
        gaps.append('resume:' + item['reason'] + ':' + item['grant_id'])
    input_gaps = _input_gaps(inputs)
    gaps.extend(input_gaps)

    known = measured['status'] == 'observed' and pol['threshold_tokens'] is not None
    due = known and measured['request_context_tokens'] >= pol['threshold_tokens']
    open_id = cstate['open_checkpoint_id'] if cstate else None
    checkpoint = None
    checkpoint_id = None
    refs = None
    if not input_gaps:
        refs = {k: inputs[k] for k in INPUT_KEYS}
        source_digest = _sha(refs)
        identity = {k: v for k, v in b.items() if k != 'evidence_id'}
        checkpoint_id = _sha({'role_id': b['role_id'], 'binding': identity, 'source_digest': source_digest,
                              'policy_revision': pol['revision']})
        if due or open_id is not None:
            checkpoint = {'checkpoint_id': checkpoint_id, 'binding': b, 'source_digest': source_digest,
                          'requested_at': now, 'required_refs': refs}
    superseded = None
    if open_id is not None and checkpoint_id is not None and open_id != checkpoint_id:
        superseded = open_id
        gaps.append('open_checkpoint_superseded')

    blockers = []
    intents = []
    dedupe = {'key': {'role_id': b['role_id'], 'binding_revision': b['binding_revision'],
                      'policy_revision': pol['revision'], 'open_checkpoint_id': open_id},
              'superseded_checkpoint_id': superseded, 'usage_repeated': measured['repeated']}
    if not known:
        state = 'unknown'
    elif not due:
        state = 'below_threshold'
    else:
        native = b['session_kind'] != 'cli'
        if native:
            blockers.append(UNSUPPORTED_NATIVE if b['session_kind'] == 'desktop' else 'unsupported_session_kind')
        if input_gaps:
            blockers.append('checkpoint_inputs_incomplete')
        ok, rb_gaps = (False, [])
        if refs is not None:
            ok, rb_gaps = _readback_matches(cstate['checkpoint_readback'] if cstate else None, checkpoint_id,
                                            b, refs, pol, now_dt)
            gaps.extend(g for g in rb_gaps if g != 'checkpoint_readback_missing' or cstate is not None)
        if refs is not None and not ok:
            intents.append(_intent('checkpoint_readback', checkpoint_id, b, pol, cstate, {
                'checkpoint_id': checkpoint_id, 'role_id': b['role_id'], 'old_thread_id': b['thread_id'],
                'binding_revision': b['binding_revision'], 'management_digest': refs['canonical_snapshot_digest'],
                'required_ref_ids': _ref_ids(refs)}))
            state = 'blocked' if native else 'checkpoint_due'
        else:
            if not native:
                blockers.extend(_quiescence_blockers(ctl, b, pol, now_dt, checkpoint_id))
                blockers.extend(_capability_blockers(cap, b, pol, now_dt))
            if refs is None:
                state = 'blocked'
            elif blockers:
                state = 'blocked'
            else:
                state = 'rollover_eligible'
                intents.append(_intent('propose_cli_rollover', checkpoint_id, b, pol, cstate, {
                    'checkpoint_id': checkpoint_id, 'source_digest': checkpoint['source_digest'],
                    'role_id': b['role_id'], 'old_thread_id': b['thread_id'], 'old_host_id': b['host_id'],
                    'previous_binding_revision': b['binding_revision'], 'project_id': b['project_id'],
                    'approved_cwd': b['approved_cwd'], 'binding_scope': scope,
                    'ready_ack_id': ctl['ready_ack']['ack_id'], 'authority_receipt_id': ctl['authority_receipt_id'],
                    'capability_evidence_id': cap['evidence_id'], 'receipts_required': list(RECEIPT_KINDS)}))
        gaps.extend('blocker:' + x for x in blockers)
    plan_id = _sha({'checkpoint_id': checkpoint_id, 'role_id': b['role_id'], 'binding': b,
                    'demand': {'threshold_tokens': pol['threshold_tokens'], 'policy': pol,
                               'usage_ref': measured['observation_ref']},
                    'controls': ctl, 'capability': cap, 'checkpoint_state': cstate})
    dedupe['unchanged_since_prior_plan'] = bool(cstate and cstate['plan_digest'] == plan_id)
    validity = _validity(now_dt, pol, measured, ctl, cap, cstate, intents)
    return {'schema': SCHEMA, 'plan_id': plan_id, 'validity': validity, 'role_id': b['role_id'],
            'binding_revision': b['binding_revision'], 'binding_scope': scope,
            'usage': measured, 'threshold_tokens': pol['threshold_tokens'], 'state': state,
            'checkpoint': checkpoint, 'intents': intents, 'gaps': gaps, 'blockers': blockers,
            'resume': resume, 'dedupe': dedupe}


def _validity(now, pol, measured, ctl, cap, cstate, intents):
    """Source-backed window in which the plan's intents may be acted on and their receipts accepted.

    The plan expires when its oldest source observation outlives its policy age; receipts must not predate
    the evidence the intent was issued from (usage for the checkpoint, checkpoint readback + ready ack +
    controls for the rollover). Unconfigured ages leave expires_at null, which verification never passes."""
    v = {'planned_at': _fmt(now), 'expires_at': None, 'observation_max_age_s': pol['observation_max_age_s'],
         'control_max_age_s': pol['control_max_age_s'], 'checkpoint_not_before': None,
         'rollover_not_before': None}
    if not intents:
        return v
    v['checkpoint_not_before'] = measured['observed_at']
    bounds = [(measured['observed_at'], pol['observation_max_age_s'])]
    if any(i['kind'] == 'propose_cli_rollover' for i in intents):
        times = [ctl['observed_at'], ctl['ready_ack']['observed_at'], cstate['checkpoint_readback']['observed_at']]
        v['rollover_not_before'] = max(times, key=lambda t: _stamp(t, 'observed_at'))
        bounds += [(t, pol['control_max_age_s']) for t in times + [cap['observed_at']]]
    if all(age is not None for _, age in bounds):
        v['expires_at'] = _fmt(min(_stamp(t, 'observed_at') + timedelta(seconds=age) for t, age in bounds))
    return v


def _intent(kind, checkpoint_id, b, pol, cstate, proof):
    intent_id = _sha({'kind': kind, 'checkpoint_id': checkpoint_id, 'role_id': b['role_id'],
                      'binding_revision': b['binding_revision'], 'policy_revision': pol['revision']})
    return {'intent_id': intent_id, 'kind': kind, 'checkpoint_id': checkpoint_id, 'role_id': b['role_id'],
            'current_binding_revision': b['binding_revision'], 'required_proof': proof,
            'duplicate': bool(cstate and intent_id in cstate['pending_intent_ids'])}


# ---- verification -----------------------------------------------------------------------------

def _receipt(value, kind):
    r = dict(_shape(value, RECEIPT_COMMON, set(), kind))
    for key in ('receipt_id', 'role_id', 'checkpoint_id', 'old_thread_id', 'source_digest', 'evidence_id'):
        _token(r[key], key, optional=False)
    _token(r['new_thread_id'], 'new_thread_id')
    _revision(r['binding_revision'], 'binding_revision')
    r['observed_at'] = _stamp(r['observed_at'], kind + '.observed_at')
    if type(r['facts']) is not dict:
        raise ValueError(kind + '.facts must be an object')
    return r


def _compaction(value, now):
    if value is None:
        return None
    c = _shape(value, COMPACTION_KEYS, set(), 'compaction_receipt')
    for key in ('receipt_id', 'role_id', 'thread_id', 'turn_id', 'evidence_id'):
        _token(c[key], key, optional=False)
    for key in ('item_completed', 'turn_completed'):
        _bool(c[key], key, optional=False)
    _stamp(c['observed_at'], 'compaction.observed_at')
    terminal = c['turn_completed'] is True and c['turn_status'] == 'completed'
    gaps = [] if terminal else ['compaction_turn_not_terminal']
    return {'terminal_compact_turn': terminal, 'item_completed': c['item_completed'],
            'counts_as_reset': False, 'counts_as_rollover': False, 'gaps': gaps}


def _plan_validity(value, now, gaps):
    """The plan's validity window if verification may proceed now; otherwise None with a named gap."""
    if value is None:
        gaps.append('plan_validity_missing')
        return None
    v = _shape(value, VALIDITY_KEYS, set(), 'validity')
    planned = _stamp(v['planned_at'], 'planned_at')
    for key in ('expires_at', 'checkpoint_not_before', 'rollover_not_before'):
        _opt_stamp(v[key], key)
    for key in ('observation_max_age_s', 'control_max_age_s'):
        if v[key] is not None and (type(v[key]) is not int or v[key] <= 0):
            raise ValueError(key + ' must be a positive integer or null')
    if v['expires_at'] is None:
        gaps.append('plan_validity_not_configured')
    elif planned > now:
        gaps.append('plan_from_future')
    elif now > _stamp(v['expires_at'], 'expires_at'):
        gaps.append('plan_expired')
    else:
        return v
    return None


def verify_context(plan, *, readbacks, now):
    now_dt = _stamp(now, 'now')
    if type(plan) is not dict or plan.get('schema') != SCHEMA or type(plan.get('intents')) is not list:
        raise ValueError('plan must be a schema 1 context plan')
    if type(readbacks) is not dict or not set(readbacks) <= set(RECEIPT_KINDS) | {'compaction_receipt'}:
        raise ValueError('readbacks must be an object of known receipts')
    compaction = _compaction(readbacks.get('compaction_receipt'), now_dt)
    kinds = {i['kind']: i for i in plan['intents']}
    mode = 'rollover' if 'propose_cli_rollover' in kinds else 'checkpoint' if 'checkpoint_readback' in kinds else None
    out = {'passed': None, 'quality_measured': False, 'failure_kind': None, 'checks': [],
           'receipt_payload': None, 'gaps': [], 'compaction': compaction}
    if compaction:
        out['gaps'].extend(compaction['gaps'])
    if mode is None or not plan.get('checkpoint'):
        out['failure_kind'] = 'evidence_unavailable'
        out['gaps'].append('plan_has_no_verifiable_intent')
        return out
    validity = _plan_validity(plan.get('validity'), now_dt, out['gaps'])
    if validity is None:
        out['failure_kind'] = 'evidence_unavailable'
        return out
    cp = plan['checkpoint']
    refs = cp['required_refs']
    old = cp['binding']
    proof = kinds['propose_cli_rollover' if mode == 'rollover' else 'checkpoint_readback']['required_proof']
    needed = ('checkpoint_receipt',) if mode == 'checkpoint' else RECEIPT_KINDS
    got = {k: _receipt(readbacks[k], k) for k in needed if readbacks.get(k) is not None}
    checks = out['checks']

    def check(name, cond):
        checks.append({'name': name, 'passed': bool(cond)})

    for kind in needed:
        if kind not in got:
            out['gaps'].append(kind + '_unavailable')
            checks.append({'name': kind + '_present', 'passed': None})
    new_ids = {r['new_thread_id'] for k, r in got.items() if r['new_thread_id'] is not None}
    new_thread = next(iter(new_ids)) if len(new_ids) == 1 else None
    new_rev = ((got.get('binding_change_receipt') or {}).get('facts') or {}).get('new_binding_revision')
    for kind, r in got.items():
        after = kind in ('new_rehydration_receipt', 'binding_change_receipt', 'binding_readback',
                         'latest_usage_readback')
        check(kind + '_identity', r['kind'] == kind and r['role_id'] == plan['role_id']
              and r['checkpoint_id'] == cp['checkpoint_id'] and r['old_thread_id'] == old['thread_id']
              and r['source_digest'] == cp['source_digest'] and r['observed_at'] <= now_dt
              and (r['new_thread_id'] is not None) == (after and mode == 'rollover'))
        check(kind + '_binding_revision', r['binding_revision'] == (new_rev if after and mode == 'rollover'
                                                                      and new_rev is not None else
                                                                      old['binding_revision'] if not after
                                                                      else r['binding_revision']))
        check(kind + '_not_self_attested', not r['facts'].get('self_attested'))
    def fresh(name, at, max_age, gap):
        verdict = _age(at, max_age, now_dt)
        if verdict == 'ok':
            check(name, True)
        elif verdict == 'future':
            check(name, False)
        else:
            checks.append({'name': name, 'passed': None})
            out['gaps'].append(gap + ('_age_not_configured' if verdict == 'unconfigured' else '_stale'))

    def not_before(name, at, bound, gap):
        if bound is None:
            checks.append({'name': name, 'passed': None})
            out['gaps'].append(gap + '_boundary_missing')
        elif at >= _stamp(bound, 'boundary'):
            check(name, True)
        else:
            checks.append({'name': name, 'passed': None})
            out['gaps'].append(gap + '_before_boundary')

    for kind, r in got.items():
        fresh(kind + '_fresh', r['observed_at'], validity['control_max_age_s'], kind)
        not_before(kind + '_not_before_boundary', r['observed_at'], validity['checkpoint_not_before']
                   if kind == 'checkpoint_receipt' else validity['rollover_not_before'], kind)
    if len(new_ids) > 1:
        check('single_new_thread_id', False)
    if mode == 'rollover':
        check('new_thread_not_old', new_thread is None or new_thread != old['thread_id'])
    if len({r['receipt_id'] for r in got.values()}) != len(got) or \
            len({r['evidence_id'] for r in got.values()}) != len(got):
        check('receipts_independent', False)

    g = {k: r['facts'] for k, r in got.items()}
    if 'checkpoint_receipt' in got:
        f = g['checkpoint_receipt']
        check('checkpoint_coverage_exact', f.get('source_coverage') == refs
              and f.get('management_digest') == refs['canonical_snapshot_digest']
              and got['checkpoint_receipt']['binding_revision'] == old['binding_revision'])
    if 'old_quiescence_receipt' in got:
        f = g['old_quiescence_receipt']
        check('old_instance_quiescent_and_fenced', got['old_quiescence_receipt']['binding_revision']
              == old['binding_revision'] and f.get('old_instance_quiescent') is True
              and f.get('old_instance_fenced') is True and f.get('old_instance_active') is False
              and f.get('queued_work_ids') == [] and f.get('own_claim_ids') == [])
        check('subordinate_claims_preserved', sorted(f.get('preserved_claim_ids') or []) == refs['claim_refs']
              and f.get('claims_stolen_or_canceled') == [])
    if 'new_rehydration_receipt' in got:
        f = g['new_rehydration_receipt']
        ws = f.get('workspace') or {}
        check('rehydration_restores_exact_refs', f.get('restored') == refs)
        check('rehydration_same_authorized_workspace', ws.get('project_id') == old['project_id']
              and ws.get('approved_cwd') == old['approved_cwd'])
        check('rehydration_staged_non_dispatchable', f.get('staged_non_dispatchable') is True)
    change = got.get('binding_change_receipt')
    if change:
        f = g['binding_change_receipt']
        check('binding_cas_exact', f.get('cas_verified') is True
              and f.get('previous_binding_revision') == proof['previous_binding_revision']
              and f.get('new_binding_revision') != f.get('previous_binding_revision')
              and f.get('new_binding_revision') is not None
              and change['binding_revision'] == f.get('new_binding_revision')
              and f.get('old_host_id') == old['host_id'] and f.get('new_host_id') is not None)
        check('binding_change_old_fenced_new_exclusive', f.get('old_inactive_fenced') is True
              and f.get('new_exclusive_active') is True)
        check('binding_change_authority_exact', f.get('ready_ack_id') == proof['ready_ack_id']
              and f.get('authority_receipt_id') == proof['authority_receipt_id']
              and proof['ready_ack_id'] != proof['authority_receipt_id'])
    readback = got.get('binding_readback')
    if readback:
        f = g['binding_readback']
        cb = f.get('canonical_binding') or {}
        check('binding_readback_single_canonical', f.get('single_canonical_binding') is True
              and cb.get('role_id') == plan['role_id'] and cb.get('thread_id') == new_thread
              and cb.get('project_id') == old['project_id'] and cb.get('approved_cwd') == old['approved_cwd']
              and cb.get('surface_id') == old['surface_id']
              and all(cb.get(k) == old[k] for k in SCOPE_KEYS)
              and (change is None or cb.get('host_id') == g['binding_change_receipt'].get('new_host_id'))
              and (new_rev is None or cb.get('binding_revision') == new_rev))
        check('binding_readback_matches_change', f.get('previous_binding_revision')
              == proof['previous_binding_revision'] and f.get('ready_ack_id') == proof['ready_ack_id']
              and f.get('authority_receipt_id') == proof['authority_receipt_id']
              and (change is None or (f.get('new_binding_revision') == new_rev
                                      and readback['binding_revision'] == new_rev)))
        in_binding = []
        for item in f.get('active_identities') or []:
            item = _shape(item, {'role_id', 'thread_id', 'host_id', 'active', 'surface_id'},
                          set(SCOPE_KEYS) | {'claim_ids'}, 'active_identity')
            _bool(item['active'], 'active', optional=False)
            _ids(item.get('claim_ids', []), 'claim_ids')
            if item['active'] and item['role_id'] == plan['role_id'] and all(
                    item.get(k) == old[k] for k in SCOPE_KEYS):
                if item['surface_id'] == old['surface_id']:
                    in_binding.append(item['thread_id'])
        check('one_active_instance_in_binding_scope', in_binding == [new_thread] and new_thread is not None)
        check('archived_identity_not_reused', new_thread not in (f.get('archived_thread_ids') or []))
        if change:
            check('readback_independent_of_change', readback['evidence_id'] != change['evidence_id'])
    usage_out = None
    if 'latest_usage_readback' in got:
        usage = normalize_context_usage(g['latest_usage_readback'].get('observation') or {})
        ob = usage['observation'] or {}
        new_host = (g.get('binding_change_receipt') or {}).get('new_host_id')
        later = change is None or (ob and _stamp(ob['observed_at'], 'observed_at') >= change['observed_at'])
        check('fresh_after_binding_usage', usage['status'] == 'observed' and ob.get('thread_id') == new_thread
              and ob.get('surface_id') == old['surface_id'] and (new_host is None or ob.get('host_id') == new_host)
              and bool(later) and _stamp(ob['observed_at'], 'observed_at') <= now_dt)
        if ob:
            fresh('latest_usage_observation_fresh', _stamp(ob['observed_at'], 'observed_at'),
                  validity['observation_max_age_s'], 'latest_usage_observation')
            not_before('latest_usage_observation_not_before_boundary', _stamp(ob['observed_at'], 'observed_at'),
                       validity['rollover_not_before'], 'latest_usage_observation')
        usage_out = {k: usage[k] for k in ('status', 'request_context_tokens', 'window_tokens', 'observation_ref')}
        out['gaps'].extend(usage['gaps'])
    # ordering of the staged -> switched -> read back sequence
    order = [got[k]['observed_at'] for k in ('old_quiescence_receipt', 'new_rehydration_receipt',
                                              'binding_change_receipt', 'binding_readback',
                                              'latest_usage_readback') if k in got]
    check('receipt_order', order == sorted(order))

    refuted = [c['name'] for c in checks if c['passed'] is False]
    missing = [c['name'] for c in checks if c['passed'] is None]
    if refuted:
        out['passed'], out['failure_kind'] = False, 'refuted'
    elif missing:
        out['failure_kind'] = 'evidence_unavailable'
    else:
        out['passed'], out['quality_measured'] = True, True
    out['gaps'].extend('check_failed:' + n for n in refuted)
    receipt_id = _sha({'plan_id': plan['plan_id'], 'kind': 'context_verification', 'role_id': plan['role_id'],
                       'checkpoint_id': cp['checkpoint_id'], 'old_thread_id': old['thread_id'],
                       'new_thread_id': new_thread, 'mode': mode})
    recovered = got['new_rehydration_receipt']['facts'].get('restored') if 'new_rehydration_receipt' in got \
        and out['passed'] else None
    out['receipt_payload'] = {
        'receipt_id': receipt_id, 'plan_id': plan['plan_id'], 'mode': mode, 'role_id': plan['role_id'],
        'checkpoint_id': cp['checkpoint_id'], 'passed': out['passed'], 'old_thread_id': old['thread_id'],
        'new_thread_id': new_thread, 'previous_binding_revision': old['binding_revision'],
        'new_binding_revision': (g.get('binding_change_receipt') or {}).get('new_binding_revision'),
        'proof_ids': {k: r['receipt_id'] for k, r in got.items()},
        'ready_ack_id': proof.get('ready_ack_id'), 'authority_receipt_id': proof.get('authority_receipt_id'),
        'recovered': recovered,
        'pending': {'pending_lesson_refs': refs['pending_lesson_refs'], 'open_work_refs': refs['open_work_refs'],
                    'claim_refs': refs['claim_refs'],
                    'owner_reserved_pending': refs['owner_reserved_pending_refs'],
                    'unresolved_decisions_for_chief': refs['unresolved_decision_refs'],
                    'native_consent_state': refs['native_consent_state']},
        'usage': usage_out, 'context_reduction_claimed': False, 'grants_new_authority': False,
        'gaps': list(out['gaps'])}
    return out
