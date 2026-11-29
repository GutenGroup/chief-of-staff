"""Native project organization: pure plans and verified receipts; no app database or UI access."""
import json
import datetime
import uuid


def validate_snapshot(snapshot):
    if snapshot.get('complete') is not True:
        raise ValueError('A complete paginated native project/thread inventory is required')
    stamp = snapshot.get('capturedAt')
    if not isinstance(stamp, str):
        raise ValueError('Native inventory requires its capturedAt timestamp')
    try:
        observed = datetime.datetime.fromisoformat(stamp.replace('Z', '+00:00'))
        if observed.tzinfo is None:
            raise ValueError('timestamp needs timezone')
        age = (datetime.datetime.now(datetime.timezone.utc) - observed).total_seconds()
    except (ValueError, TypeError):
        raise ValueError('Invalid native inventory capturedAt timestamp')
    if age < -60 or age > 3600:
        raise ValueError('Native inventory is stale or future-dated; refresh through native tools')


def plan(layout, snapshot, registry):
    validate_snapshot(snapshot)
    projects, threads = snapshot.get('projects', []), snapshot.get('threads', [])
    projects = [dict(p, id=p.get('id') or p.get('projectId'), name=p.get('name') or p.get('label')) for p in projects]
    if not isinstance(projects, list) or not isinstance(threads, list):
        raise ValueError('Native projects and threads must be lists')
    gaps, operations, targets = [], [], {}
    workspaces = layout.get('workspaces', [])
    assigned = set()
    for workspace in workspaces:
        roles = workspace['roles']
        if assigned.intersection(roles):
            raise ValueError('Each role must map to exactly one workspace')
        assigned.update(roles)
        wanted_id = workspace.get('projectId')
        if wanted_id:
            found = [p for p in projects if p['id'] == wanted_id]
        else:
            names = {workspace['name']} | set(workspace.get('aliases', []))
            found = [p for p in projects if p.get('name') in names]
        if len(found) != 1:
            gaps.append({'kind': 'ambiguous-project' if found else 'missing-project', 'workspace': workspace['name'],
                         'message': 'Use supported native project creation/selection; separate app-server registration is not proof of native visibility.'})
            continue
        project = found[0]
        if project.get('name') != workspace['name']:
            gaps.append({'kind': 'rename-project', 'projectId': project['id'], 'name': workspace['name'],
                         'message': 'Native rename capability must be available; project identity and threads are preserved.'})
        for role in roles:
            targets[role] = project['id']
    owned = []
    chief = registry.get('chief')
    if chief:
        owned.append(dict(chief, role='Chief_of_Staff'))
    owned += registry.get('roles', [])
    owned += [dict(w, role=w['ownerRole']) for w in registry.get('workers', [])]
    by_id = {(t.get('hostId', 'local'), t['id']): t for t in threads}
    seen = set()
    for row in owned:
        if row.get("archived") is True:
            continue
        host, thread_id, role = row.get('hostId', 'local'), row['threadId'], row['role']
        key = (host, thread_id)
        if key in seen:
            raise ValueError('A thread has more than one recorded organization owner')
        seen.add(key)
        target = targets.get(role)
        if target is None:
            if role not in assigned:
                gaps.append({'kind': 'unmapped-role', 'role': role, 'threadId': thread_id})
            continue
        thread = by_id.get(key)
        if thread is None:
            gaps.append({'kind': 'missing-thread', 'threadId': thread_id, 'hostId': host})
            continue
        if thread.get('archived') is True:
            continue
        if thread.get('projectId') == target:
            continue
        if thread.get('moveError'):
            gaps.append({'kind': 'native-move-guard', 'threadId': thread_id, 'message': thread['moveError']})
            continue
        if snapshot.get('capabilities', {}).get('moveThread') is not True:
            gaps.append({'kind': 'missing-native-move-capability', 'threadId': thread_id})
            continue
        operations.append({'tool': 'move_thread_to_project', 'arguments': {'threadId': thread_id, 'hostId': host, 'projectId': target},
                           'previousProjectId': thread.get('projectId'), 'role': role})
    return {'schemaVersion': 1, 'planId': str(uuid.uuid4()), 'generatedAt': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'source': 'native-inventory', 'snapshotCapturedAt': snapshot['capturedAt'], 'operations': operations, 'gaps': gaps,
            'inSync': not operations and not gaps,
            'ownership': 'Project placement only; role, task claims, worker ownership and source folders are unchanged.'}


def verify(proposed, receipts, readback):
    validate_snapshot(readback)
    if not proposed.get('planId') or not proposed.get('generatedAt'):
        raise ValueError('Receipt verification requires the saved planId and generatedAt')
    generated = datetime.datetime.fromisoformat(proposed['generatedAt'].replace('Z', '+00:00'))
    observed = datetime.datetime.fromisoformat(readback['capturedAt'].replace('Z', '+00:00'))
    if generated.tzinfo is None:
        raise ValueError('Plan generatedAt needs timezone')
    threads = {(t.get('hostId', 'local'), t['id']): t for t in readback['threads']}
    verified, failed = [], []
    for operation in proposed['operations']:
        args = operation['arguments']
        matching = [r for r in receipts if r.get('tool') == operation['tool'] and r.get('arguments') == args
                    and r.get('planId') == proposed['planId']]
        row = threads.get((args.get('hostId', 'local'), args['threadId']))
        correlated = False
        if matching:
            receipt = matching[-1]
            try:
                receipt_time = datetime.datetime.fromisoformat(receipt['observedAt'].replace('Z', '+00:00'))
                correlated = receipt_time.tzinfo is not None and generated <= receipt_time <= observed
            except (KeyError, ValueError, TypeError):
                pass
        if correlated and matching[-1].get('ok') is True and row and row.get('projectId') == args['projectId']:
            verified.append(args['threadId'])
        else:
            failed.append(args['threadId'])
    return {'schemaVersion': 1, 'planId': proposed['planId'], 'verified': not failed and not proposed['gaps'],
            'verifiedThreadIds': verified, 'failedThreadIds': failed, 'gaps': proposed['gaps']}


def cmd(rest):
    usage = 'usage: cos.py codex-organize --layout FILE --snapshot FILE --registry FILE [--check] [--plan FILE --receipts FILE]'
    if rest in (['--help'], ['-h']):
        print(usage)
        return 0
    try:
        values, check, i = {}, False, 0
        while i < len(rest):
            flag = rest[i]
            if flag == '--check':
                check, i = True, i + 1
                continue
            if flag not in ('--layout', '--snapshot', '--registry', '--plan', '--receipts') or i + 1 >= len(rest):
                raise ValueError(usage)
            if flag in values:
                raise ValueError('Duplicate option: ' + flag)
            with open(rest[i + 1], encoding='utf-8') as f:
                values[flag] = json.load(f)
            i += 2
        if '--plan' in values or '--receipts' in values:
            if not all(k in values for k in ('--plan', '--receipts', '--snapshot')):
                raise ValueError(usage)
            result = verify(values['--plan'], values['--receipts'], values['--snapshot'])
            ok = result['verified']
        else:
            if not all(k in values for k in ('--layout', '--snapshot', '--registry')):
                raise ValueError(usage)
            result = plan(values['--layout'], values['--snapshot'], values['--registry'])
            ok = result['inSync']
        print(json.dumps(result, indent=2))
        return 0 if ok or not check else 1
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(json.dumps({'error': str(e), 'mutated': False}))
        return 2
