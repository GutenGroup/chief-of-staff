"""Host wiring for existing lesson files. No discovery, model calls or training certification.

Caller identity/grants and resolved canonical source paths are trusted host input,
not model-selected roles. A same-user CLI is not an OS sandbox. Command authority
independently checks its configured caller grant outside the request JSON.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
import uuid

import cos_learning as learning


def _physical(path):
    candidate = Path(path).expanduser().absolute()
    if any(marker in str(candidate).casefold() for marker in ('dropbox', 'cloudstorage', 'onedrive', 'icloud', 'google drive')):
        raise ValueError('synced identity/storage path')
    if candidate != candidate.resolve():
        raise ValueError('symlink identity/storage path')
    return candidate


def _namespace(request):
    """Own bounded child only; immutable create-if-absent identities, no role directories."""
    import fcntl
    root = _physical(request['data_root'])
    # Preflight supplied targets without modifying role storage or inventing paths.
    learning.LearningLocal(root, request['role_paths'], 'preflight-owner', 'preflight-brain', request['bus_path'])
    directory = _physical(request['identity_dir'])
    directory.mkdir(parents=True, exist_ok=True)
    _physical(directory)
    lock_path = directory / 'namespace.lock'
    if lock_path.is_symlink():
        raise ValueError('symlink identity lock')
    fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode) or os.fstat(fd).st_nlink != 1:
            raise ValueError('identity lock is not an unaliased regular file')
        cutoff = time.monotonic() + 2
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= cutoff:
                    raise ValueError('identity lock unavailable')
                time.sleep(.01)
        if os.fstat(fd).st_ino != os.stat(lock_path, follow_symlinks=False).st_ino:
            raise ValueError('identity lock replaced')

        def immutable(path, initial, expected_keys):
            _physical(path)
            if not path.exists():
                handle, temporary = tempfile.mkstemp(prefix='.namespace-', dir=str(directory))
                try:
                    with os.fdopen(handle, 'wb') as stream:
                        stream.write(learning.canonical_json(initial).encode())
                        stream.flush()
                        os.fsync(stream.fileno())
                    try:
                        os.link(temporary, path)  # atomic creation; never overwrite an owner edit
                    except FileExistsError:
                        pass
                finally:
                    os.unlink(temporary)
                learning.LearningLocal._sync_dir(directory)
            with open(path, 'rb') as stream:
                before = os.fstat(stream.fileno())
                body = stream.read(65537)
                after = os.fstat(stream.fileno())
            named = os.stat(path, follow_symlinks=False)
            if (len(body) > 65536 or before.st_nlink != 1
                    or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                    != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                    or (named.st_dev, named.st_ino) != (before.st_dev, before.st_ino)):
                raise ValueError('identity changed during read')
            value = learning.LearningCommand._json(body.decode())
            learning._shape(value, expected_keys, 'namespace')
            if type(value['schema']) is not int or value['schema'] != 1:
                raise ValueError('invalid namespace schema')
            return value

        owner = immutable(directory / 'owner.json', dict(schema=1, owner_scope='owner-' + uuid.uuid4().hex),
                          {'schema', 'owner_scope'})
        if not re.fullmatch(r'owner-[0-9a-f]{32}', owner['owner_scope']):
            raise ValueError('invalid owner namespace')
        root_digest = hashlib.sha256(str(root).encode()).hexdigest()
        brain = immutable(directory / ('brain-' + root_digest + '.json'),
                          dict(schema=1, owner_scope=owner['owner_scope'], root_digest=root_digest,
                               brain_scope='brain-' + uuid.uuid4().hex),
                          {'schema', 'owner_scope', 'root_digest', 'brain_scope'})
        if (brain['owner_scope'] != owner['owner_scope'] or brain['root_digest'] != root_digest
                or not re.fullmatch(r'brain-[0-9a-f]{32}', brain['brain_scope'])):
            raise ValueError('namespace binding changed')
        if immutable(directory / 'owner.json', owner, {'schema', 'owner_scope'}) != owner:
            raise ValueError('owner namespace changed during brain initialization')
        return dict(owner_scope=owner['owner_scope'], brain_scope=brain['brain_scope'], data_root=str(root))
    finally:
        os.close(fd)


class LearningHost:
    def __init__(self, config, *, data_root, fleet_dir, identity_dir, role_paths, consumer,
                 caller_role_id, publish_roles=None, read_aliases=None, clock=None):
        self.backend, self.status, self.gaps = None, 'pending', []
        self.clock = clock or (lambda: learning.datetime.now(learning.timezone.utc).isoformat())
        self.aliases = {}
        self.caller = caller_role_id
        try:
            self.aliases = dict(read_aliases or {})
            learning._shape(consumer, {'surface_id', 'account_id', 'host_id', 'context_id'}, 'actual consumer')
            for key, value in consumer.items():
                learning._token(value, key)
            learning._token(caller_role_id, 'actual caller role')
            if type(role_paths) is not dict or not role_paths:
                raise ValueError('resolved canonical role map required')
            for alias, target in self.aliases.items():
                if alias == target or target in self.aliases or target not in role_paths:
                    raise ValueError('ambiguous read alias')
                if alias in role_paths and role_paths[alias] != role_paths[target]:
                    raise ValueError('read alias does not share declared canonical projection')
            self.paths = {role: path for role, path in role_paths.items() if role not in self.aliases}
            if len({p.casefold() for p in self.paths.values()}) != len(self.paths):
                raise ValueError('canonical writable projection collision')
            canonical_caller = self.aliases.get(caller_role_id, caller_role_id)
            if canonical_caller not in self.paths:
                raise ValueError('caller is not in the actual role assignment')
            grants = [canonical_caller] if publish_roles is None else publish_roles
            if type(grants) not in (list, tuple, set) or any(role not in self.paths for role in grants):
                raise ValueError('invalid host publish grants')
            self.publish_roles = set() if caller_role_id in self.aliases else set(grants)
            self.consumer = dict(consumer)
            root = Path(os.path.abspath(os.path.expanduser(str(data_root))))
            fleet = Path(os.path.abspath(os.path.expanduser(str(fleet_dir))))
            relative = fleet.relative_to(root)
            bus_path = str(relative / 'lessons.log')
            learning.LearningCommand._path(bus_path)
            backend = config.get('learning_backend', 'local')
            storage_scope = config.get('learning_scope', config.get('coordination_scope', 'local'))
            owner, brain = config.get('learning_owner_scope'), config.get('learning_brain_scope')
            if storage_scope == 'cross-host' or backend == 'command':
                if backend != 'command' or not owner or not brain:
                    raise ValueError('cross-host requires explicit command and canonical scopes')
                self.owner, self.brain = owner, brain
                self.backend = learning.LearningCommand(config.get('learning_command'), self.paths, owner, brain,
                                                        bus_path, clock=self.clock)
            elif backend == 'local' and storage_scope == 'local':
                if bool(owner) != bool(brain):
                    raise ValueError('explicit local scopes must be paired')
                # All filesystem namespace work stays under the own-child total deadline.
                result = learning._bounded_command([sys.executable, __file__, '--namespace'],
                    input=learning.canonical_json(dict(data_root=str(root), identity_dir=str(identity_dir),
                                                       role_paths=self.paths, bus_path=bus_path)), timeout=5)
                if result.returncode:
                    raise ValueError('local namespace unavailable')
                namespace = learning.LearningCommand._json(result.stdout)
                self.owner, self.brain = owner or namespace['owner_scope'], brain or namespace['brain_scope']
                self.backend = learning.LearningLocal(namespace['data_root'], self.paths, self.owner, self.brain,
                                                      bus_path, clock=self.clock)
            else:
                raise ValueError('unsupported learning backend/scope')
            self.status = 'ready'
        except Exception:
            self.backend = None
            self.gaps = ['learning_factory_configuration_or_namespace_pending']

    def _base(self, role):
        requested = role if type(role) is str else None
        return dict(status='pending', requested_role_id=requested, canonical_role_id=self.aliases.get(requested, requested),
                    gaps=list(self.gaps), events=[], source_receipts=[])

    def _scope(self, work_scope):
        learning._token(work_scope, 'actual work scope')
        return dict(self.consumer, owner_scope=self.owner, brain_scope=self.brain, work_scope=work_scope)

    def _view(self, receipt, role, scope):
        events = [e for e in receipt['events'] if e['role_id'] == role and e['scope'] == scope['work_scope']]
        return learning.lesson_delta(role_id=role, events=events, consumed=receipt['consumed'], now=self.clock(), scope=scope), events

    def reload(self, role_id, work_scope):
        out = self._base(role_id)
        if self.backend is None:
            return out
        try:
            learning._token(role_id, 'actual requested role')
            scope = self._scope(work_scope)
        except ValueError:
            return dict(out, gaps=['actual_learning_role_and_work_scope_required'])
        role = out['canonical_role_id']
        if role not in self.paths:
            return dict(out, gaps=['unconfigured_learning_role'])
        try:
            snapshot = self.backend.read(role, scope)
            if not snapshot['ok']:
                return dict(out, gaps=[snapshot['gap']])
            delta, events = self._view(snapshot['receipt'], role, scope)
            if delta['gaps'] or delta['conflicts']:
                return dict(out, gaps=delta['gaps'] + delta['conflicts'])
            by_id = {event['event_id']: event for event in events}
            frontier = set(delta['reload_ids'] + delta['already_consumed_ids'])
            needed = set(frontier)
            for eid in list(frontier):
                cursor = by_id[eid]
                while cursor['supersedes']:
                    target = cursor['supersedes']
                    if target not in by_id:
                        return dict(out, gaps=['lesson_ancestor_unavailable'])
                    needed.add(target)
                    cursor = by_id[target]
            proofs = [snapshot['receipt']]
            for eid in sorted(needed):
                checked = self.backend.read(role, scope, event=by_id[eid])
                if not checked['ok']:
                    return dict(out, gaps=[checked['gap']])
                current, _ = self._view(checked['receipt'], role, scope)
                if current['event_digest'] != delta['event_digest']:
                    return dict(out, gaps=['lesson_history_changed_during_reload'])
                proofs.append(checked['receipt'])
            return dict(out, status='ready', gaps=[], delta=delta, scope=scope,
                        events=[by_id[eid] for eid in delta['reload_ids']],
                        frontier_events=[by_id[eid] for eid in sorted(frontier)], source_receipts=proofs)
        except Exception:
            return dict(out, gaps=['learning_reload_unverified'])

    def publish(self, event):
        requested = self.caller
        out = self._base(requested)
        if self.backend is None:
            return out
        if type(event) is not dict:
            return dict(out, gaps=['invalid_learning_event'])
        if self.caller in self.aliases or event.get('role_id') not in self.publish_roles:
            return dict(out, gaps=['learning_publish_not_granted'])
        if event.get('origin_kind') not in ('machine', 'chief'):
            return dict(out, gaps=['trusted_owner_producer_required'])
        if any(event.get('origin_' + field) != self.consumer[field + '_id'] for field in ('surface', 'account', 'host')):
            return dict(out, gaps=['learning_origin_does_not_match_actual_caller'])
        try:
            scope = self._scope(event['scope'])
            role = event['role_id']
            snapshot = self.backend.read(role, scope)
            if not snapshot['ok']:
                reconciled = self.backend.read(role, scope, event=event)
                if reconciled['ok']:
                    return dict(out, status='recorded', canonical_role_id=role, gaps=[],
                                event_id=event['event_id'], publication=reconciled)
                return dict(out, gaps=[snapshot['gap']], event_id=event.get('event_id'))
            revisions = {key: row['revision'] for key, row in snapshot['receipt']['projection_readback'].items()}
            result = self.backend.publish(event, scope, revisions)
            return dict(out, status='recorded' if result['ok'] else 'pending',
                        canonical_role_id=role, gaps=[] if result['ok'] else [result['gap']],
                        event_id=event['event_id'], publication=result)
        except Exception:
            return dict(out, gaps=['learning_publication_unknown'], event_id=event.get('event_id'))

    def _record(self, role_id, work_scope, event, observed_at, evidence_id):
        if type(event) is not dict:
            return dict(self._base(role_id), gaps=['invalid_learning_event'])
        out = self.reload(role_id, work_scope)
        if out['status'] != 'ready':
            return out
        matching = [row for row in out['frontier_events'] if row['event_id'] == event.get('event_id')
                    and learning.event_digest(row) == learning.event_digest(event)]
        if not matching:
            return dict(out, status='pending', gaps=['lesson_no_longer_effective'])
        record = dict(out['scope'])
        record.pop('work_scope')
        record.update(role_id=out['canonical_role_id'], event_id=event['event_id'],
                      event_digest=learning.event_digest(event), consumed_at=observed_at,
                      application_evidence_id=evidence_id)
        try:
            result = self.backend.consume(out['canonical_role_id'], out['scope'], record)
            return dict(out, status='access_recorded' if evidence_id is None and result['ok'] else
                        'application_pointer_recorded_unverified' if result['ok'] else 'pending',
                        gaps=[] if result['ok'] else [result['gap']], consumption=result)
        except Exception:
            return dict(out, status='pending', gaps=['learning_consumption_unknown'])

    def record_access(self, role_id, work_scope, event, observed_at):
        return self._record(role_id, work_scope, event, observed_at, None)

    def record_application(self, role_id, work_scope, event, evidence_id, observed_at):
        try:
            learning._token(evidence_id, 'independent application evidence pointer', 512)
        except ValueError:
            return dict(self._base(role_id), gaps=['application_pointer_required'])
        return self._record(role_id, work_scope, event, observed_at, evidence_id)


if __name__ == '__main__':
    if sys.argv[1:] != ['--namespace']:
        raise SystemExit(2)
    try:
        request = learning.LearningCommand._json(sys.stdin.read(65537))
        print(learning.canonical_json(_namespace(request)))
    except Exception:
        raise SystemExit(2)
