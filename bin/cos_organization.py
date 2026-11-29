"""Native project organization: pure plans and verified receipts; no app database or UI access."""
import json
import datetime
import uuid
import os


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


def native_projects(snapshot):
    projects = snapshot.get('projects', [])
    if not isinstance(projects, list):
        raise ValueError('Native projects must be a list')
    return [dict(p, id=p.get('id') or p.get('projectId'), name=p.get('name') or p.get('label')) for p in projects]


def project_roots(project):
    return [os.path.realpath(p) for p in ([project['path']] if project.get('path') else [])
            + [r['path'] for r in project.get('roots', [])]]


def workspace_open(workspace, snapshot, registry, operations, gaps):
    value = workspace.get('projectRoot') or workspace.get('folder')
    root = os.path.realpath(value) if isinstance(value, str) and os.path.isabs(value) else None
    caps = snapshot.get('capabilities', {})
    if not root or not os.path.isdir(root) or caps.get('openWorkspace') is not True or workspace.get('hostId', 'local') != 'local':
        return False
    # A successful launch is an asynchronous request, never proof of project registration.
    attempts = [r for r in registry.get('organizationReceipts', []) if r.get('tool') == 'codex_app'
                and r.get('arguments', {}).get('path') and os.path.realpath(r['arguments']['path']) == root]
    # A completed catalog lifecycle resets the attempt counter for later genuine deletion/recreation.
    completed = [i for i, r in enumerate(attempts) if r.get('catalogVerified') is True]
    attempts = attempts[completed[-1] + 1:] if completed else attempts
    if attempts:
        previous = attempts[-1]
        try:
            if not isinstance(previous.get('planId'), str) or not previous['planId']:
                raise ValueError('missing prior plan identity')
            observed = datetime.datetime.fromisoformat(previous['observedAt'].replace('Z', '+00:00'))
            if observed.tzinfo is None:
                raise ValueError('timestamp needs timezone')
            age = (datetime.datetime.now(datetime.timezone.utc) - observed).total_seconds()
            if age < -60:
                raise ValueError('future receipt')
        except (KeyError, TypeError, ValueError):
            gaps.append({'kind': 'invalid-workspace-open-receipt', 'workspace': workspace['name'], 'projectRoot': root})
            return True
        timeout = int(workspace.get('workspaceOpenTimeoutSeconds', 300))
        limit = int(workspace.get('maxWorkspaceOpenAttempts', 2))
        if not 10 <= timeout <= 3600 or not 1 <= limit <= 3:
            raise ValueError('Workspace open timeout must be 10..3600 seconds and attempt limit 1..3')
        if previous.get('ok') is True and age <= timeout:
            gaps.append({'kind': 'pending-workspace-open', 'workspace': workspace['name'], 'projectRoot': root,
                         'since': previous['observedAt'],
                         'message': 'Workspace open accepted; poll fresh native catalog. Do not reopen or infer failure from an early unchanged readback.'})
            return True
        approved = any(r.get('approved') is True and r.get('afterPlanId') == previous.get('planId')
                       and r.get('path') and os.path.realpath(r['path']) == root
                       for r in registry.get('workspaceOpenRetries', []))
        count = len({r.get('planId') for r in attempts})
        if not approved or count >= limit:
            kind = 'workspace-open-attempt-limit' if count >= limit else 'workspace-open-timeout' if previous.get('ok') is True else 'workspace-open-failed'
            gaps.append({'kind': kind, 'workspace': workspace['name'], 'projectRoot': root, 'attempts': count,
                         'message': 'Refresh the native catalog and inspect the prior CLI result; record an explicit bounded retry decision before any new open.'})
            return True
    command = caps.get('workspaceOpenCommand')
    if not (isinstance(command, list) and len(command) == 2 and all(isinstance(v, str) for v in command)
            and os.path.isabs(command[0]) and os.path.basename(command[0]) == 'codex' and command[1] == 'app'):
        gaps.append({'kind': 'unverified-workspace-open-command', 'workspace': workspace['name']})
        return True
    operations.append({'tool': 'codex_app', 'executor': 'official-cli', 'arguments': {'path': root},
                       'argv': command + [root], 'workspace': workspace['name'],
                       'requiresNativeCatalogVerification': True})
    return True


def plan(layout, snapshot, registry):
    validate_snapshot(snapshot)
    projects, threads = native_projects(snapshot), snapshot.get('threads', [])
    if not isinstance(projects, list) or not isinstance(threads, list):
        raise ValueError('Native projects and threads must be lists')
    gaps, operations, targets = [], [], {}
    workspaces = layout.get('workspaces', [])
    assigned, assigned_roots = set(), set()
    for workspace in workspaces:
        roles = workspace['roles']
        if assigned.intersection(roles):
            raise ValueError('Each role must map to exactly one workspace')
        assigned.update(roles)
        wanted_id = workspace.get('projectId')
        value = workspace.get('projectRoot') or workspace.get('folder')
        root = os.path.realpath(value) if isinstance(value, str) and os.path.isabs(value) else None
        if root and root in assigned_roots:
            raise ValueError('Each canonical workspace root must appear once; group its roles in one workspace')
        if root:
            assigned_roots.add(root)
        found = [p for p in projects if wanted_id and p['id'] == wanted_id]
        if found and root and any(root not in project_roots(p) for p in found):
            gaps.append({'kind': 'project-id-root-conflict', 'workspace': workspace['name'],
                         'projectId': wanted_id, 'projectRoot': root})
            continue
        if not found and root:
            found = [p for p in projects if root in project_roots(p)]
        if not found and not root and not wanted_id:
            names = {workspace['name']} | set(workspace.get('aliases', []))
            found = [p for p in projects if p.get('name') in names]
        if not found and root and any(p.get('name') == workspace['name'] for p in projects):
            gaps.append({'kind': 'project-root-mismatch', 'workspace': workspace['name'], 'projectRoot': root})
            continue
        if len(found) != 1:
            if not found and workspace_open(workspace, snapshot, registry, operations, gaps):
                continue
            gaps.append({'kind': 'ambiguous-project' if found else 'missing-project', 'workspace': workspace['name'],
                         'message': 'Reuse a verified native project or use an observed official workspace-open capability with an approved existing root; separate app-server registration is not proof of native visibility.'})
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
    verified, failed, opened, pending, failed_roots, opened_projects = [], [], [], [], [], []
    projects = native_projects(readback)
    for operation in proposed['operations']:
        args = operation['arguments']
        matching = [r for r in receipts if r.get('tool') == operation['tool'] and r.get('arguments') == args
                    and r.get('planId') == proposed['planId']]
        correlated = False
        if matching:
            receipt = matching[-1]
            try:
                receipt_time = datetime.datetime.fromisoformat(receipt['observedAt'].replace('Z', '+00:00'))
                correlated = receipt_time.tzinfo is not None and generated <= receipt_time <= observed and receipt.get('ok') is True
            except (KeyError, ValueError, TypeError):
                pass
        if operation['tool'] == 'codex_app':
            root = os.path.realpath(args['path'])
            matches = [p for p in projects if root in project_roots(p)]
            if correlated and len(matches) == 1 and matches[0].get('name') == operation['workspace']:
                opened.append(root)
                opened_projects.append({'path': root, 'projectId': matches[0]['id'], 'name': matches[0]['name']})
            elif correlated:
                pending.append(root)
            else:
                failed_roots.append(root)
        elif operation['tool'] == 'move_thread_to_project':
            row = threads.get((args.get('hostId', 'local'), args['threadId']))
            if correlated and row and row.get('projectId') == args['projectId']:
                verified.append(args['threadId'])
            else:
                failed.append(args['threadId'])
        else:
            raise ValueError('Unrecognized organization operation')
    return {'schemaVersion': 1, 'planId': proposed['planId'],
            'verified': not failed and not pending and not failed_roots and not proposed['gaps'],
            'verifiedThreadIds': verified, 'failedThreadIds': failed, 'verifiedWorkspaceRoots': opened,
            'pendingWorkspaceRoots': pending, 'failedWorkspaceRoots': failed_roots, 'verifiedWorkspaceProjects': opened_projects, 'gaps': proposed['gaps']}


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
