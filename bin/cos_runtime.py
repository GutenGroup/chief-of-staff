#!/usr/bin/env python3
"""Policy decisions for native and CLI dispatch, with durable pre-dispatch receipts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime, timezone
import cos_task_policy as policy_core


def stamp():
    return datetime.now(timezone.utc).isoformat()


def read(path, default=None):
    return json.loads(Path(path).read_text()) if path else default


def write(path, value):
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + target.name, dir=target.parent)
    try:
        with os.fdopen(fd, 'w') as handle:
            json.dump(value, handle, indent=2)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def selection(task_class, surface, catalog, policy, reconciliation, owner_pick=None,
              failures=None, task_id=None):
    # Only actual quality checks count; provider transport/auth failures cannot buy escalation.
    unique_failures = set()
    for item in failures or []:
        if (item.get('kind') == 'quality_verification' and item.get('passed') is False
                and item.get('source') and item.get('evidence') and task_id
                and item.get('task_id') == task_id and (item.get('check_id') or item.get('run_id'))):
            check = item.get('check_id') or item.get('run_id')
            identity = json.dumps({'task': item.get('task_id'), 'check':check,
                                   'source': item['source'],
                                   'evidence':None}, sort_keys=True)
            unique_failures.add(hashlib.sha256(identity.encode()).hexdigest())
    quality_failures = len(unique_failures)
    if reconciliation is None and not owner_pick:
        decision = {'status': 'gap', 'model': None, 'gap': {'code': 'missing_reconciliation'}}
    else:
        decision = policy_core.select_task(task_class, surface, catalog, policy,
                    owner_pick=owner_pick, verification_failures=quality_failures,
                    reconciliation=reconciliation)
    result = {'schema': 1, 'selected_at': stamp(), 'surface': surface,
              'task_class': task_class, 'task_id':task_id, 'decision': decision, 'dispatched': False,
              'observed': None, 'quality_failures': quality_failures}
    if decision.get('status') == 'selected':
        result['native_dispatch'] = ({'model': decision['model'], 'thinking': decision['effort']}
                                     if surface == 'codex' else None)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    select = commands.add_parser('select')
    select.add_argument('--surface', required=True, choices=['codex', 'claude'])
    select.add_argument('--task-class', required=True)
    select.add_argument('--catalog', required=True)
    select.add_argument('--policy')
    select.add_argument('--reconciliation')
    select.add_argument('--owner-pick')
    select.add_argument('--failures')
    select.add_argument('--task-id')
    select.add_argument('--output', required=True, help='Durable decision written before dispatch')
    pending = commands.add_parser('pending-verification')
    pending.add_argument('--state-dir', required=True)
    pending.add_argument('--output', required=True)
    coordinate = commands.add_parser('coordinate')
    coordinate.add_argument('--config', required=True)
    coordinate.add_argument('--request', required=True, help='JSON file with op and exact Coordinator request fields')
    coordinate.add_argument('--output', required=True)
    candidate = commands.add_parser('candidate')
    candidate.add_argument('--surface', required=True, choices=['codex','claude'])
    candidate.add_argument('--task-class', required=True)
    candidate.add_argument('--catalog', required=True)
    candidate.add_argument('--policy')
    candidate.add_argument('--output', required=True)
    candidate.add_argument('--limit',type=int,default=3)
    refresh = commands.add_parser('refresh-catalog')
    refresh.add_argument('--surface', required=True, choices=['codex', 'claude'])
    refresh.add_argument('--previous')
    refresh.add_argument('--validations', required=True)
    refresh.add_argument('--policy')
    refresh.add_argument('--output', required=True)
    refresh.add_argument('--catalog-command', help='JSON argv for a supported catalog adapter; never shell text')
    normalize = commands.add_parser('normalize')
    normalize.add_argument('--surface', required=True, choices=['codex', 'claude'])
    normalize.add_argument('--input', required=True)
    normalize.add_argument('--source')
    normalize.add_argument('--observed-at')
    normalize.add_argument('--output', required=True)
    reconcile = commands.add_parser('reconcile')
    reconcile.add_argument('--catalog', required=True)
    reconcile.add_argument('--previous')
    reconcile.add_argument('--validations', required=True)
    reconcile.add_argument('--policy')
    reconcile.add_argument('--output', required=True)
    audit = commands.add_parser('audit')
    audit.add_argument('--selection', required=True)
    audit.add_argument('--effective', required=True)
    audit.add_argument('--capabilities', required=True)
    audit.add_argument('--output', required=True)
    run = commands.add_parser('run')
    run.add_argument('--selection', required=True)
    run.add_argument('--coordination-config', required=True)
    run.add_argument('--task-id', required=True)
    run.add_argument('--owner-id', required=True)
    run.add_argument('--executable', required=True)
    run.add_argument('--prompt-file', required=True)
    run.add_argument('--cwd', required=True)
    run.add_argument('--output', required=True)
    run.add_argument('--session-id')
    run.add_argument('--tool-policy')
    run.add_argument('--execution-profile',choices=['user-config','workspace-write','read-only'])
    run.add_argument('--verification-command',help='JSON argv, supplied by trusted task owner')
    run.add_argument('--required-artifact',action='append',default=[])
    run.add_argument('--recurring-seconds', type=int)
    args = parser.parse_args(argv)
    if args.command == 'pending-verification':
        pending = []
        for path in sorted(Path(args.state_dir).expanduser().glob('runtime-jobs/*.result.json')):
            receipt = read(path)
            if (receipt.get('execution',{}).get('returncode') == 0
                    and receipt.get('quality',{}).get('status') != 'failed'
                    and receipt.get('release',{}).get('outcome') == 'complete'
                    and receipt.get('audit',{}).get('status') != 'verified'):
                pending.append({'task_id':receipt.get('task_id'), 'receipt':str(path),
                                'verification_task_id':str(receipt.get('task_id'))+':settings-audit',
                                'audit':receipt.get('audit'), 'repeat_execution':False})
        result = {'pending':pending}
        write(args.output,result)
        print(json.dumps(result,indent=2))
        return 0
    if args.command == 'coordinate':
        from cos_coordination import Coordinator
        coordinator = Coordinator(read(args.config))
        request = read(args.request)
        operation = request.pop('op')
        if operation not in ('status','acquire','renew','release','assign'):
            parser.error('Unsupported coordination operation')
        result = getattr(coordinator,operation)(**request)
        write(args.output,result)
        print(json.dumps(result,indent=2))
        return 0 if result.get('accepted',result.get('ok',False)) else 2
    if args.command == 'candidate':
        catalog = read(args.catalog)
        policy = policy_core.load_policy(args.policy)
        # This describes a bounded validation probe, never an approved normal task.
        now = datetime.now(timezone.utc)
        observed = datetime.fromisoformat(catalog['observed_at'].replace('Z','+00:00'))
        age = (now-observed).total_seconds()
        if catalog.get('surface') != args.surface or age < -30 or age > policy['max_catalog_age_hours']*3600:
            parser.error('A fresh matching catalog is required')
        preferences = policy['classes'][args.task_class]['preferences'].get(args.surface, [])
        candidates = []
        for preference in preferences:
            if policy_core._unusable(catalog, preference['model'], preference['effort'], now):
                continue
            if preference['effort'] in policy.get('never_automatic_efforts', ['ultra']):
                continue
            if preference['effort'] in policy['never_default_efforts'] and args.task_class not in policy['max_effort_classes']:
                continue
            model = policy_core._find(catalog, preference['model'])
            candidates.append({'model':model['id'], 'effort':preference['effort'],
                               'native_dispatch':{'model':model['id'], 'thinking':preference['effort']}
                               if args.surface == 'codex' else None})
        known={(entry['model'],entry['effort']) for entry in candidates}
        intended_efforts=list(dict.fromkeys(p['effort'] for p in preferences))
        for model in catalog['models']:
            for effort in intended_efforts + ['low','medium','high']:
                if (model['id'],effort) in known or policy_core._unusable(catalog,model['id'],effort,now):
                    continue
                if effort in policy.get('never_automatic_efforts',['ultra']):
                    continue
                if effort in policy['never_default_efforts'] and args.task_class not in policy['max_effort_classes']:
                    continue
                candidates.append({'model':model['id'],'effort':effort,'reason':'observed_catalog_probe_only',
                                   'native_dispatch':{'model':model['id'],'thinking':effort} if args.surface=='codex' else None})
                known.add((model['id'],effort))
                break
        if not 1 <= args.limit <= 10:
            parser.error('Candidate limit must be between1and10')
        candidates=candidates[:args.limit]
        result = {'status':'validation_candidates', 'surface':args.surface, 'task_class':args.task_class,
                  'catalog_version':catalog['version'], 'observed_at':stamp(),
                  'automatic_dispatch_allowed':False, 'candidates':candidates}
        write(args.output, result)
        print(json.dumps(result, indent=2))
        return 0 if candidates else 2
    if args.command == 'run':
        import cos_adapters
        from cos_coordination import Coordinator
        selected = read(args.selection)
        if not selected.get('task_id') or selected['task_id'] != args.task_id:
            parser.error('Selection task identity must match the execution task before acquiring a claim')
        surface = selected['surface']
        decision = selected['decision']
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(selected['selected_at'].replace('Z','+00:00'))).total_seconds()
        if decision.get('status') != 'selected' or age < -30 or age > 300:
            parser.error('A fresh successful policy decision is required')
        coordinator = Coordinator(read(args.coordination_config))
        claim = coordinator.acquire(args.task_id, surface, args.owner_id,
                                     recurring_seconds=args.recurring_seconds)
        result = dict(selected, claim=claim, task_id=args.task_id)
        write(args.output, result)
        if not claim.get('execute'):
            print(json.dumps(result, indent=2))
            return 2
        def renew():
            receipt = coordinator.renew(args.task_id, surface, args.owner_id, claim['receipt_id'])
            return receipt.get('accepted') is True and receipt.get('receipt_id') == claim['receipt_id']
        outcome = 'failed'
        try:
            execution = cos_adapters.execute(surface, args.executable, decision,
                         Path(args.prompt_file).read_text(), args.cwd, args.output+'.answer',
                         args.session_id, lease_check=renew, tool_policy=read(args.tool_policy),
                         execution_profile=args.execution_profile)
            if not renew():
                raise RuntimeError('Execution claim lost before accepting completed result')
            result['dispatched'] = True
            result['execution'] = execution
            outcome = 'complete' if execution['returncode'] == 0 else 'failed'
            quality = {'required_artifacts':{}, 'status':'not_checked'}
            root = Path(args.cwd).resolve()
            for artifact in args.required_artifact:
                target = (root/artifact).resolve()
                if target != root and root not in target.parents:
                    raise ValueError('Required artifact must stay inside the task working directory')
                quality['required_artifacts'][artifact] = target.is_file()
            if args.verification_command:
                import subprocess
                verify_command = json.loads(args.verification_command)
                if not isinstance(verify_command,list) or not verify_command or not all(isinstance(x,str) for x in verify_command):
                    raise ValueError('Verification command must be a nonempty argv list')
                checked = subprocess.run(verify_command,cwd=args.cwd,capture_output=True,text=True,timeout=300)
                quality.update(returncode=checked.returncode,stdout=checked.stdout,stderr=checked.stderr)
            if args.required_artifact or args.verification_command:
                quality['status'] = 'passed' if all(quality['required_artifacts'].values()) and quality.get('returncode',0)==0 else 'failed'
                if quality['status'] == 'failed':
                    outcome = 'failed'
            result['quality'] = quality
            if not renew():
                raise RuntimeError('Execution lease lost during verification')
            try:
                result['observed'] = cos_adapters.observe(surface, execution, selected['selected_at'])
            except Exception as error:
                result['observed'] = None
                result['audit_error'] = str(error)
            if result['observed']:
                caps = cos_adapters.CAPABILITIES[surface]
                audit_caps = {kind:{field:caps.get(kind+'_'+field, False)
                              for field in ('model','effort','service_tier')} for kind in ('select','observe')}
                result['audit'] = policy_core.audit_effective(dict(decision, selected_at=selected['selected_at']),
                                     result['observed'], audit_caps, not_before=selected['selected_at'])
            else:
                result['audit'] = {'status':'unverified', 'reason':'No actual runtime settings observation'}
        except Exception as error:
            if outcome == 'complete':
                result['audit'] = {'status':'unverified','reason':'Audit failed after successful execution'}
                result['audit_error'] = str(error)
            else:
                result['error'] = str(error)
        finally:
            result['release'] = coordinator.release(args.task_id, surface, args.owner_id,
                                                     claim['receipt_id'], outcome=outcome)
            write(args.output, result)
        print(json.dumps(result, indent=2))
        return 0 if outcome == 'complete' and result.get('audit',{}).get('status') == 'verified' else 2
    if args.command == 'refresh-catalog':
        if args.catalog_command:
            import subprocess
            command = json.loads(args.catalog_command)
            if not isinstance(command, list) or not command or not all(isinstance(x,str) for x in command):
                parser.error('catalog-command must be a nonempty argv list')
            response = subprocess.run(command, capture_output=True, text=True, timeout=120,
                                      env=dict(os.environ, COS_SURFACE=args.surface))
            response.check_returncode()
            raw = json.loads(response.stdout)
            if not raw.get('source') or not raw.get('observed_at') or raw.get('surface') != args.surface:
                parser.error('Catalog adapter must return surface, source, observed_at and actual models')
            catalog = policy_core.normalize_catalog(args.surface, raw['models'], raw['observed_at'], raw['source'])
        elif args.surface == 'codex':
            from cos_codex import AppServer
            rows, cursor, seen = [], None, set()
            with AppServer() as server:
                while True:
                    response = server.call('model/list', {'cursor':cursor, 'limit':100})
                    rows += response['data']
                    cursor = response.get('nextCursor')
                    if not cursor:
                        break
                    if cursor in seen:
                        raise RuntimeError('Catalog pagination repeated cursor')
                    seen.add(cursor)
            catalog = policy_core.normalize_catalog('codex', rows, stamp(), 'codex-app-server:model/list')
        else:
            parser.error('Claude needs an observed canonical-model catalog adapter; help aliases do not prove availability')
        prior_path = args.previous or str(Path(args.output).parent/(args.surface+'.active.json'))
        previous = read(prior_path) if Path(prior_path).exists() else None
        state = policy_core.reconcile_catalog(previous, catalog, read(args.validations), policy_core.load_policy(args.policy))
        import cosconfig as C
        review_path = Path(C.FLEET)/'catalog-reviews'/(args.surface+'-'+catalog['version']+'.json')
        if state.get('candidates') and not review_path.exists():
            write(review_path, {'type':'catalog-review','task_id':'plugin:catalog-review:'+args.surface+':'+catalog['version'],
                               'surface':args.surface,'catalog_version':catalog['version'],'status':'pending',
                               'ownerRole':C.CONFIG.get('plugin_maintenance_role','Chief_of_Staff'),
                               'source':catalog['source'],'observed_at':catalog['observed_at'],
                               'catalog':catalog,'changes':state.get('changes',[]),
                               'candidates':state['candidates'],'requires_shared_claim':True,
                               'instructions':'Evaluate new canonical models and efforts including IDs not in current preferences. Use bounded relevant class probes, verify actual quality/settings, preserve approved fallback and explicit owner picks. Adopt only evidenced policy changes; submit generic improvements through the plugin COO upstream PR/release workflow.'})
        result = {'catalog':catalog, 'reconciliation':state,
                  'catalog_review_task':str(review_path) if review_path.exists() else None}
        write(args.output, result)
        write(str(Path(args.output).parent / (args.surface+'.json')), catalog)
        write(str(Path(args.output).parent / (args.surface+'.active.json')), state)
        print(json.dumps(result, indent=2))
        return 0
    if args.command == 'normalize':
        raw = read(args.input)
        source = args.source or raw.get('source')
        observed = args.observed_at or raw.get('observedAt') or raw.get('observed_at')
        if not source or not observed:
            parser.error('Actual catalog source and observed timestamp are required')
        result = policy_core.normalize_catalog(args.surface, raw.get('raw', raw), observed, source)
        write(args.output, result)
        print(json.dumps(result, indent=2))
        return 0
    if args.command == 'reconcile':
        result = policy_core.reconcile_catalog(read(args.previous), read(args.catalog),
                         read(args.validations), policy_core.load_policy(args.policy))
        write(args.output, result)
        print(json.dumps(result, indent=2))
        return 0
    if args.command == 'audit':
        selected = read(args.selection)
        expected = dict(selected['decision'], selected_at=selected['selected_at'])
        result = policy_core.audit_effective(expected, read(args.effective), read(args.capabilities),
                                             not_before=selected['selected_at'])
        write(args.output, result)
        print(json.dumps(result, indent=2))
        return 0 if result.get('status') == 'verified' else 2
    result = selection(args.task_class, args.surface, read(args.catalog),
                       policy_core.load_policy(args.policy), read(args.reconciliation),
                       read(args.owner_pick), read(args.failures, []), args.task_id)
    write(args.output, result)
    print(json.dumps(result, indent=2))
    return 0 if result['decision'].get('status') == 'selected' else 2


if __name__ == '__main__':
    raise SystemExit(main())
