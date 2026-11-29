"""Scoped lesson replay and an explicit atomic-authority command client.

The host supplies authenticated canonical source references and persists immutable
history in the existing role lesson file/bus. A reload is access, never proof that
a lesson was applied. Transport and independent application checks belong to the host.
"""
import hashlib
import json
import re
import subprocess
import uuid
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


class LearningCommand:
    """Explicit argv-only transport; no local/synced-file fallback or owner inference.

    role_paths is the configured canonical-role to EXISTING logical lesson path
    map, including historical aliases. The authority owns actual filesystem paths,
    provenance checks and CAS. A timeout is unknown, never evidence of no effect.
    Returned consumption is access only. Application needs an independent check.
    """
    def __init__(self, command, role_paths, owner_scope, brain_scope, bus_path='fleet/lessons.log',
                 timeout_seconds=30, runner=None, clock=None):
        if type(command) is not list or not command or any(type(a) is not str or not a or '\0' in a for a in command):
            raise ValueError('learning command must be a nonempty argv list')
        if type(role_paths) is not dict or not role_paths:
            raise ValueError('canonical role path map required')
        if type(timeout_seconds) not in (int, float) or not 0 < timeout_seconds <= 60:
            raise ValueError('learning command timeout must be in (0,60]')
        for role, path in role_paths.items():
            _token(role, 'canonical role')
            self._path(path)
        if len(set(role_paths.values())) != len(role_paths):
            raise ValueError('distinct roles cannot share a lesson projection')
        self._path(bus_path)
        self.owner = _token(owner_scope, 'owner scope')
        self.brain = _token(brain_scope, 'brain scope')
        self.command, self.role_paths, self.bus = list(command), dict(role_paths), bus_path
        self.timeout = timeout_seconds
        self.runner = runner or subprocess.run
        self.clock = clock or (lambda: datetime.now(timezone.utc).isoformat())

    @staticmethod
    def _path(path):
        _token(path, 'logical source path', 1024)
        if path.startswith(('/', '\\')) or '\\' in path or any(p in ('', '.', '..') for p in path.split('/')):
            raise ValueError('source path must be a canonical brain-relative path')

    def _scope(self, role_id, scope):
        if role_id not in self.role_paths:
            raise ValueError('unconfigured canonical role')
        _context_shape(scope, SCOPE_KEYS, 'scope')
        for key, value in scope.items():
            _token(value, key)
        if scope['owner_scope'] != self.owner or scope['brain_scope'] != self.brain:
            raise ValueError('learning namespace does not match configured owner/brain')

    def _event(self, event, scope):
        observed = _event(event)
        self._scope(event['role_id'], scope)
        if event['owner_scope'] != self.owner or event['brain_scope'] != self.brain or event['scope'] != scope['work_scope']:
            raise ValueError('publication event namespace mismatch')
        if observed > _time(self.clock()):
            raise ValueError('event is future-dated')

    def read(self, role_id, scope, event=None):
        self._scope(role_id, scope)
        if event is not None:
            self._event(event, scope)
            if event['role_id'] != role_id:
                raise ValueError('readback event belongs to another role')
        return self._call('lesson_read', role_id, scope, event=event)

    def publish(self, event, scope, expected_revisions):
        self._event(event, scope)
        _shape(expected_revisions, {'role_md', 'bus'}, 'expected revisions')
        for revision in expected_revisions.values():
            if revision is not None:
                _token(revision, 'source revision', 512)
        return self._call('lesson_publish', event['role_id'], scope, event=event,
                          expected_revisions=dict(expected_revisions))

    def consume(self, role_id, scope, consumption):
        self._scope(role_id, scope)
        _context_shape(consumption, CONSUMED_KEYS, 'consumption')
        if not scope.get('context_id') or consumption.get('context_id') != scope['context_id']:
            raise ValueError('consumption requires an actual matching activation context')
        for key in ('owner_scope', 'brain_scope', 'surface_id', 'account_id', 'host_id'):
            if consumption[key] != scope[key]:
                raise ValueError('consumption belongs to another consumer')
        if consumption['role_id'] != role_id:
            raise ValueError('consumption belongs to another role')
        if _time(consumption['consumed_at']) > _time(self.clock()):
            raise ValueError('consumption is future-dated')
        # Validate the trusted record shape/time/digests without claiming application.
        lesson_delta(role_id=role_id, events=[], consumed=[consumption], now=self.clock(), scope=scope)
        return self._call('lesson_consume', role_id, scope, consumption=dict(consumption))

    @staticmethod
    def _json(raw):
        if type(raw) is not str or len(raw.encode('utf-8')) > 4 * 1024 * 1024:
            raise ValueError('invalid command response size')
        def unique(pairs):
            out = {}
            for key, value in pairs:
                if key in out:
                    raise ValueError('duplicate command response key')
                out[key] = value
            return out
        def invalid(_):
            raise ValueError('nonfinite command response')
        try:
            value = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
            canonical_json(value)
            return value
        except (RecursionError, UnicodeError) as error:
            raise ValueError('invalid command response') from error

    def _call(self, op, role_id, scope, event=None, consumption=None, expected_revisions=None):
        target = event or consumption
        eid = target['event_id'] if target else None
        digest = event_digest(event) if event is not None else consumption['event_digest'] if consumption else None
        request = dict(protocol=1, op=op, nonce=uuid.uuid4().hex, role_id=role_id,
                       scope=dict(scope), event_id=eid, event_digest=digest)
        if op == 'lesson_publish':
            request.update(event=event, expected_revisions=expected_revisions)
        if consumption is not None:
            request['consumption'] = consumption
        base = dict(ok=False, status='pending', atomic=False, event_id=eid, event_digest=digest,
                    effect_outcome='unknown' if op != 'lesson_read' else 'unobserved',
                    next_action='lesson_read_same_event' if eid else 'lesson_read', receipt=None)
        try:
            result = self.runner(self.command, input=canonical_json(request), capture_output=True,
                                 text=True, timeout=self.timeout, shell=False)
            if result.returncode != 0:
                return dict(base, gap='learning_command_failed')
            response = self._json(result.stdout)
            if type(response) is not dict:
                raise ValueError('command response must be an object')
            for key in ('protocol', 'op', 'nonce', 'role_id', 'scope', 'event_id', 'event_digest'):
                if response.get(key) != request[key] or type(response.get(key)) is not type(request[key]):
                    raise ValueError('command response identity mismatch')
            if type(response.get('ok')) is not bool or type(response.get('atomic')) is not bool:
                raise ValueError('command response proof must be boolean')
            if response.get('status') not in ('committed', 'already_committed', 'conflict', 'pending', 'unsupported'):
                raise ValueError('unknown command response status')
            if response['status'] not in ('committed', 'already_committed'):
                return dict(base, status=response['status'], atomic=response['atomic'],
                            gap='learning_' + response['status'])
            if response['ok'] is not True or response['atomic'] is not True:
                raise ValueError('command supplied no atomic completion proof')
            observed = _time(response.get('observed_at'))
            now = _time(self.clock())
            if not 0 <= (now - observed).total_seconds() <= 60:
                raise ValueError('command readback is stale or future')
            _token(response.get('source'), 'authority source', 1024)
            events, consumed = response.get('events'), response.get('consumed')
            # Checks all event/consumption schemas before any successful read result.
            lesson_delta(role_id=role_id, events=events, consumed=consumed, now=now.isoformat(), scope=scope)
            for row in events + consumed:
                if row['owner_scope'] != self.owner or row['brain_scope'] != self.brain or row['role_id'] != role_id:
                    raise ValueError('authority returned foreign namespace')
            readback = response.get('projection_readback')
            _shape(readback, {'role_md', 'bus'}, 'projection readback')
            for key, path in (('role_md', self.role_paths[role_id]), ('bus', self.bus)):
                row = readback[key]
                _shape(row, {'path', 'revision', 'content_sha256', 'present', 'event_id', 'event_digest'}, 'projection')
                if (row['path'] != path or type(row['present']) is not bool
                        or type(row['content_sha256']) is not str or not HEX.fullmatch(row['content_sha256'])):
                    raise ValueError('invalid canonical projection readback')
                if row['revision'] is not None:
                    _token(row['revision'], 'readback revision', 512)
                if row['event_id'] != eid or row['event_digest'] != digest:
                    raise ValueError('projection target mismatch')
                if eid and (row['present'] is not True or row['revision'] is None):
                    return dict(base, atomic=True, gap='learning_projection_incomplete', receipt=response)
            if eid:
                found = [row for row in events if row['event_id'] == eid]
                if not found or any(event_digest(row) != digest for row in found):
                    raise ValueError('target event bytes not observed')
            if consumption is not None and consumption not in consumed:
                raise ValueError('consumption record not observed')
            return dict(base, ok=True, status='complete', atomic=True, effect_outcome='observed',
                        next_action=None, receipt=response, gap=None)
        except subprocess.TimeoutExpired:
            return dict(base, gap='learning_command_timeout')
        except (OSError, ValueError, TypeError, KeyError):
            return dict(base, gap='learning_command_invalid_or_unavailable')
