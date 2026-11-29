"""Pure, scoped lesson replay. No storage, claims, clocks or application certification.

The host supplies authenticated canonical source references and persists immutable
history in the existing role lesson file/bus. A reload is access, never proof that
a lesson was applied. Transport and independent application checks belong to the host.
"""
import hashlib
import json
import re
from datetime import datetime, timezone


SCOPE_KEYS = {'owner_scope', 'brain_scope', 'work_scope', 'surface_id', 'account_id', 'host_id'}
EVENT_KEYS = {'schema', 'owner_scope', 'brain_scope', 'role_id', 'event_id', 'origin_id',
              'origin_surface', 'origin_account', 'origin_host', 'recorded_at', 'scope',
              'kind', 'origin_kind', 'lesson_ref', 'evidence_refs', 'supersedes'}
CONSUMED_KEYS = {'owner_scope', 'brain_scope', 'role_id', 'surface_id', 'account_id', 'host_id',
                 'event_id', 'event_digest', 'consumed_at', 'application_evidence_id'}
HEX = re.compile(r'^[0-9a-f]{64}$')
STAMP = re.compile(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)$')


def canonical_json(value):
    """Bounded exact JSON values; deterministic UTF-8 encoding, no type coercion."""
    nodes = [0]

    def check(item, depth):
        nodes[0] += 1
        if depth > 16 or nodes[0] > 50000:
            raise ValueError('JSON input exceeds structural bound')
        if type(item) is dict:
            for key, child in item.items():
                if type(key) is not str:
                    raise ValueError('JSON object key must be text')
                check(key, depth + 1)
                check(child, depth + 1)
        elif type(item) is list:
            if len(item) > 4000:
                raise ValueError('JSON array exceeds bound')
            for child in item:
                check(child, depth + 1)
        elif type(item) is str:
            if len(item) > 16384:
                raise ValueError('JSON text exceeds bound')
        elif item is not None and type(item) not in (bool, int, float):
            raise ValueError('unsupported JSON type')

    check(value, 0)
    try:
        text = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
        if len(text.encode('utf-8')) > 4 * 1024 * 1024:
            raise ValueError('JSON input exceeds byte bound')
        return text
    except (TypeError, OverflowError, UnicodeError, RecursionError) as error:
        raise ValueError('invalid JSON input') from error


def event_digest(event):
    return hashlib.sha256(canonical_json(event).encode('utf-8')).hexdigest()


def _token(value, name, limit=256):
    if type(value) is not str or not value or value != value.strip() or len(value) > limit or not value.isprintable():
        raise ValueError('invalid ' + name)
    return value


def _time(value):
    if type(value) is not str or not STAMP.fullmatch(value):
        raise ValueError('timestamp must be UTC RFC3339')
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc)
    except ValueError as error:
        raise ValueError('invalid UTC timestamp') from error


def event_id_for(*, owner_scope, brain_scope, role_id, origin_id):
    identity = dict(owner_scope=owner_scope, brain_scope=brain_scope, role_id=role_id, origin_id=origin_id)
    for key, value in identity.items():
        _token(value, key)
    return event_digest(identity)


def _shape(value, keys, name):
    if type(value) is not dict or set(value) != keys:
        raise ValueError('invalid ' + name + ' fields')


def _context_shape(value, keys, name):
    if type(value) is not dict or set(value) not in (keys, keys | {'context_id'}):
        raise ValueError('invalid ' + name + ' fields')
    if 'context_id' in value:
        _token(value['context_id'], 'context_id')


def _event(value):
    _shape(value, EVENT_KEYS, 'event')
    if type(value['schema']) is not int or value['schema'] != 1:
        raise ValueError('unsupported event schema')
    for key in EVENT_KEYS - {'schema', 'lesson_ref', 'evidence_refs', 'supersedes'}:
        _token(value[key], key)
    if value['kind'] not in ('lesson', 'correction') or value['origin_kind'] not in ('owner', 'chief', 'machine', 'unknown'):
        raise ValueError('invalid event kind or provenance')
    _shape(value['lesson_ref'], {'source_id', 'revision', 'quote'}, 'lesson reference')
    for key, text in value['lesson_ref'].items():
        _token(text, 'lesson reference ' + key, 8192 if key == 'quote' else 512)
    evidence = value['evidence_refs']
    if type(evidence) is not list or len(evidence) > 64 or len(set(map(canonical_json, evidence))) != len(evidence):
        raise ValueError('invalid evidence references')
    for ref in evidence:
        _token(ref, 'evidence reference', 512)
    target = value['supersedes']
    if value['kind'] == 'lesson' and target is not None:
        raise ValueError('lesson cannot supersede another event')
    if value['kind'] == 'correction' and (type(target) is not str or not HEX.fullmatch(target) or not evidence):
        raise ValueError('correction needs target and source-backed evidence')
    expected = event_id_for(**{key: value[key] for key in ('owner_scope', 'brain_scope', 'role_id', 'origin_id')})
    if value['event_id'] != expected:
        raise ValueError('event identity mismatch')
    return _time(value['recorded_at'])


def lesson_delta(*, role_id, events, consumed, now, scope):
    """Return scoped effective reload IDs; trusted references are checked by the host.

    Unknown/legacy origin stays unknown. Machine and Chief corrections cannot
    supersede owner or unknown authority. Competing branches never pick a winner.
    The aggregate digest binds immutable history; consumption binds each event's
    exact bytes and this particular provider/account/host, not a global cursor.
    Optional scope/consumption context_id binds an actual activation or affected
    worker task: contextless or other-context access cannot suppress that reload.
    """
    _token(role_id, 'role_id')
    _context_shape(scope, SCOPE_KEYS, 'scope')
    for key, value in scope.items():
        _token(value, key)
    at = _time(now)
    if type(events) is not list or len(events) > 1000 or type(consumed) is not list or len(consumed) > 4000:
        raise ValueError('invalid event or consumption collection')
    canonical_json(events)
    canonical_json(consumed)
    groups, gaps, conflicts = {}, set(), set()
    for event in events:
        observed = _event(event)
        if any(event[key] != scope[key] for key in ('owner_scope', 'brain_scope')) or event['role_id'] != role_id:
            gaps.add('unrelated_event_namespace')
            continue
        if event['scope'] != scope['work_scope']:
            gaps.add('unrelated_event_work_scope')
            continue
        groups.setdefault(event['event_id'], {})[canonical_json(event)] = (event, observed)
    usable, history, blocked = {}, [], set()
    for eid, payloads in groups.items():
        history.extend(payloads)
        if len(payloads) != 1:
            conflicts.add('event_payload_conflict:' + eid)
            blocked.add(eid)
            continue
        event, observed = next(iter(payloads.values()))
        if observed > at:
            gaps.add('future_event:' + eid)
            blocked.add(eid)
        else:
            usable[eid] = event
    parents, children = {}, {}
    for eid, event in usable.items():
        if event['kind'] != 'correction':
            continue
        target = usable.get(event['supersedes'])
        if target is None:
            conflicts.add('correction_target_unavailable:' + eid)
            blocked.add(eid)
            continue
        if _time(event['recorded_at']) < _time(target['recorded_at']):
            conflicts.add('correction_time_conflict:' + eid)
            blocked.add(eid)
            continue
        if event['origin_kind'] != 'owner' and (event['origin_kind'] == 'unknown' or target['origin_kind'] in ('owner', 'unknown')):
            conflicts.add('correction_authority_conflict:' + eid)
            blocked.add(eid)
            continue
        parents[eid] = target['event_id']
        children.setdefault(target['event_id'], set()).add(eid)
    for eid in parents:
        path, cursor = set(), eid
        while cursor in parents:
            if cursor in path:
                blocked.update(path)
                conflicts.add('correction_cycle:' + min(path))
                break
            path.add(cursor)
            cursor = parents[cursor]
    for parent, branches in children.items():
        if len(branches) > 1:
            conflicts.add('competing_corrections:' + parent)
            cursor = parent
            while cursor not in blocked:
                blocked.add(cursor)
                if cursor not in parents:
                    break
                cursor = parents[cursor]
            blocked.update(branches)
    # A blocked correction may not license its descendants or silently retire its ancestor.
    changed = True
    while changed:
        new = {eid for eid, parent in parents.items() if parent in blocked} - blocked
        changed = bool(new)
        blocked.update(new)
    superseded = {parent for eid, parent in parents.items() if eid not in blocked}
    effective = set(usable) - blocked - superseded
    seen = set()
    for row in consumed:
        _context_shape(row, CONSUMED_KEYS, 'consumption')
        for key in CONSUMED_KEYS - {'consumed_at', 'application_evidence_id'}:
            _token(row[key], key)
        if not HEX.fullmatch(row['event_id']) or not HEX.fullmatch(row['event_digest']):
            raise ValueError('invalid consumption digest')
        if row['application_evidence_id'] is not None:
            _token(row['application_evidence_id'], 'application evidence', 512)
        read_at = _time(row['consumed_at'])
        if row['role_id'] != role_id or any(row[key] != scope[key] for key in ('owner_scope', 'brain_scope', 'surface_id', 'account_id', 'host_id')):
            continue
        # A prior session/worker's access is historical, not proof this activation reloaded.
        if 'context_id' in scope and row.get('context_id') != scope['context_id']:
            continue
        eid = row['event_id']
        if eid not in effective:
            continue
        if row['event_digest'] != event_digest(usable[eid]):
            gaps.add('stale_consumption_digest:' + eid)
        elif read_at > at or read_at < _time(usable[eid]['recorded_at']):
            gaps.add('invalid_consumption_time:' + eid)
        else:
            seen.add(eid)
    digest = event_digest({'history': sorted(history), 'conflicts': sorted(conflicts)})
    return {'event_digest': digest, 'reload_ids': sorted(effective - seen),
            'already_consumed_ids': sorted(seen), 'conflicts': sorted(conflicts), 'gaps': sorted(gaps)}
