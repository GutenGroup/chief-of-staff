"""Pure worker-registration plan. Native filing and persistence belong to adapters."""
import copy
from pathlib import PurePosixPath


def _identity(row):
    return row.get('hostId', 'local'), row.get('threadId')


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip() and '\x00' not in value


def _path(value):
    if not _text(value) or not value.startswith('/') or any(p in ('.', '..') for p in value.split('/')):
        return None
    return PurePosixPath(value)


def _archived_ids(value):
    """An explicit archive manifest is authoritative; never infer ownership from titles."""
    result = set()
    if isinstance(value, dict):
        if _text(value.get('threadId')):
            result.add(_identity(value))
        elif _text(value.get('id')) and ('hostId' in value or value.get('kind') in ('codex', 'chatgpt')):
            result.add((value.get('hostId', 'local'), value['id']))
        for key, item in value.items():
            if key in ('threadIds', 'archivedThreadIds') and isinstance(item, list):
                result.update(('local', x) for x in item if _text(x))
            else:
                result.update(_archived_ids(item))
    elif isinstance(value, list):
        for item in value:
            result.update(_archived_ids(item))
    return result


def register_worker(registry, observation, approved_roots, archive_manifest=None):
    """Return {ok, registry, worker, gaps}; never mutate inputs or call native APIs.

    observation: trusted runtime threadId, hostId, ownerRole, taskId, cwd.
    approved_roots: ownerRole -> canonical absolute project-root list, approved
    independently by the owner/native adapter. Paths must already be resolved
    against symlinks by that adapter; this pure function performs no filesystem IO.
    """
    def gap(code):
        return {'ok': False, 'registry': None, 'worker': None, 'gaps': [code]}
    if not isinstance(registry, dict) or not isinstance(observation, dict) or not isinstance(approved_roots, dict):
        return gap('invalid_input')
    required = ('threadId', 'hostId', 'ownerRole', 'taskId', 'cwd')
    if any(not _text(observation.get(k)) for k in required):
        return gap('missing_observed_identity_or_cwd')
    roles, workers = registry.get('roles', []), registry.get('workers', [])
    if not isinstance(roles, list) or not isinstance(workers, list) or any(not isinstance(r, dict) for r in roles + workers):
        return gap('invalid_registry_rows')
    if any(not _text(r.get('role')) or not _text(r.get('threadId')) or not _text(r.get('hostId', 'local')) for r in roles):
        return gap('invalid_registry_roles')
    if any(not _text(w.get('threadId')) or not _text(w.get('hostId', 'local')) for w in workers):
        return gap('invalid_registry_workers')
    role_names = [r['role'] for r in roles]
    if len(set(role_names)) != len(role_names):
        return gap('duplicate_canonical_role')
    known = set(role_names)
    known.add('Chief_of_Staff')
    role = observation['ownerRole']
    if role not in known:
        return gap('unknown_owner_role')
    key = _identity(observation)
    chief = registry.get('chief')
    if chief is not None and (not isinstance(chief, dict) or not _text(chief.get('threadId')) or not _text(chief.get('hostId', 'local'))):
        return gap('invalid_chief_identity')
    role_rows = roles + ([chief] if isinstance(chief, dict) else [])
    role_identities = [_identity(r) for r in role_rows]
    if len(set(role_identities)) != len(role_identities):
        return gap('duplicate_role_chat_identity')
    if key in {_identity(r) for r in role_rows}:
        return gap('role_chat_is_not_worker')
    if observation.get('archived') is True or observation.get('doNotRestore') is True:
        return gap('archived_worker_must_not_restore')
    if key in _archived_ids(archive_manifest):
        return gap('archived_worker_must_not_restore')
    seen = set()
    existing = None
    for worker in workers:
        identity = _identity(worker)
        if identity in seen:
            return gap('duplicate_worker_identity')
        seen.add(identity)
        if identity == key:
            existing = worker
            if worker.get('archived') is True or worker.get('doNotRestore') is True:
                return gap('archived_worker_must_not_restore')
            if any(worker.get(k) != observation[k] for k in ('ownerRole', 'taskId')):
                return gap('worker_owner_or_task_conflict')
        elif worker.get('taskId') == observation['taskId'] and worker.get('archived') is not True:
            return gap('task_already_has_worker')
    cwd = _path(observation['cwd'])
    roots = approved_roots.get(role)
    if cwd is None or not isinstance(roots, list) or not roots:
        return gap('approved_project_root_missing')
    matches = []
    for value in roots:
        root = _path(value)
        if root is None or len(root.parts) < 4 or root.parts[1] in ('tmp', 'var', 'private'):
            return gap('invalid_approved_project_root')
        if cwd == root or root in cwd.parents:
            matches.append(root)
    if not matches:
        return gap('cwd_outside_approved_project')
    root = max(matches, key=lambda p: len(p.parts))
    if existing and existing.get('cwd') not in (None, observation['cwd']):
        return gap('worker_cwd_conflict')
    result = copy.deepcopy(registry)
    record = copy.deepcopy(existing or {})
    for field in required:
        record[field] = observation[field]
    record['approvedCWD'] = str(cwd)
    record['projectRoot'] = str(root)
    if existing:
        index = next(i for i, row in enumerate(workers) if _identity(row) == key)
        result['workers'][index] = record
    else:
        result.setdefault('workers', []).append(record)
    return {'ok': True, 'registry': result, 'worker': copy.deepcopy(record), 'gaps': []}
