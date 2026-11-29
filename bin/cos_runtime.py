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
    return json.loads(Path(path).expanduser().read_text()) if path else default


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
              failures=None, task_id=None, assignment_contract=None,
              comparable_observations=None, ranking_context=None):
    # Use the same attempt-level counter as the policy, including legacy verified-run receipts.
    observations = []
    for item in failures or []:
        if not isinstance(item, dict):
            continue
        if item.get('kind') == 'quality_verification':
            item = dict(item, kind='independent_verification',
                        outcome='failed' if item.get('passed') is False else 'unknown',
                        failure_class=item.get('failure_class', 'quality' if item.get('evidence') else 'unknown'),
                        check=item.get('check_id') or item.get('evidence'))
        observations.append(item)
    counted = policy_core.count_quality_failures(observations if task_id else [], task_id)
    quality_failures = counted['count'] if task_id else 0
    classification = (policy_core.classify_assignment(assignment_contract, policy)
                      if assignment_contract is not None else None)
    requested_class = task_class
    if classification is not None:
        task_class = classification['task_class']
    if classification is not None and classification['gaps']:
        decision = {'status': 'gap', 'model': None, 'gap': {'code': 'assignment_contract_incomplete'}}
    elif classification is not None and classification['executor'] == 'deterministic':
        decision = {'status': 'deterministic_plan', 'model': None, 'effort': None,
                    'gap': None, 'execution_authorized': False}
    elif reconciliation is None and not owner_pick:
        decision = {'status': 'gap', 'model': None, 'gap': {'code': 'missing_reconciliation'}}
    else:
        decision = policy_core.select_task(task_class, surface, catalog, policy,
                    owner_pick=owner_pick, verification_failures=quality_failures,
                    reconciliation=reconciliation, comparable_observations=comparable_observations,
                    ranking_context=ranking_context)
    result = {'schema': 1, 'selected_at': stamp(), 'surface': surface,
              'task_class': task_class, 'task_id':task_id, 'decision': decision, 'dispatched': False,
              'observed': None, 'quality_failures': quality_failures,'owner_pick_record':owner_pick,
              'quality_failure_evidence': counted, 'assignment_classification': classification,
              'requested_class': requested_class}
    if decision.get('status') == 'selected':
        result['native_dispatch'] = (dict({'model':decision['model']}, **({'thinking':decision['effort']} if decision.get('effort') is not None else {}))
                                     if surface == 'codex' else None)
    return result


def validate_execution_selection(selected, task_id, now=None):
    """Check the durable task binding immediately before any normal execution."""
    if not selected.get('task_id') or selected['task_id'] != task_id:
        raise ValueError('Selection task identity must match the execution task before acquiring a claim')
    decision=selected.get('decision',{})
    if (selected.get('surface') not in ('claude','codex') or decision.get('status') != 'selected'
            or not decision.get('model') or not decision.get('catalog_version') or not selected.get('task_class')):
        raise ValueError('A successful supported policy selection is required')
    try:
        observed=datetime.fromisoformat(selected['selected_at'].replace('Z','+00:00'))
        if observed.tzinfo is None:raise ValueError('Selection timestamp must include timezone')
        age=((now or datetime.now(timezone.utc))-observed).total_seconds()
    except (KeyError,TypeError,AttributeError) as error:
        raise ValueError('A valid selection timestamp is required') from error
    if age < -30 or age > 300:
        raise ValueError('A fresh successful policy decision is required')
    return decision


def registry_reference(state_dir, surface):
    """Provider-specific references also work with an explicitly shared legacy state_dir."""
    base=Path(state_dir)
    for filename in ('role-registry-reference.'+surface+'.json','role-registry-reference.json'):
        path=base/filename
        if not path.exists():continue
        value=read(path)
        if not isinstance(value,dict):raise ValueError('Invalid role registry reference')
        if value.get('surface') not in (None,surface):continue
        return value
    return {}


def role_execution_task(role):
    return 'chief-of-staff:role-execution:' + role


def role_uncertainty_path(state_dir, surface, role, task_id=None):
    import hashlib
    path = Path(state_dir) / 'uncertain-executions' / surface / hashlib.sha256(role.encode()).hexdigest()
    return path / (hashlib.sha256(task_id.encode()).hexdigest() + '.json') if task_id else path


def pending_role_uncertainty(state_dir, surface, role):
    pending = []
    for path in role_uncertainty_path(state_dir, surface, role).glob('*.json'):
        try:
            record = read(path)
            if not isinstance(record, dict):
                raise ValueError('Invalid uncertainty record')
        except (OSError, ValueError):
            record = {'status': 'outcome-unknown', 'reason': 'uncertainty_record_unreadable'}
        if record.get('execution_kind')=='worker':
            continue
        pending.append({'source': str(path), 'receipt': record})
    return pending


def record_role_uncertainty(state_dir, surface, role, result):
    result = dict(result, ownerRole=role, surface=surface, execution_kind='role',observed_at=stamp())
    path = role_uncertainty_path(state_dir, surface, role, result['task_id'])
    write(path, result)
    return str(path)


def worker_uncertainty_path(state_dir,surface,task_id):
    import hashlib
    return Path(state_dir)/'uncertain-workers'/surface/(hashlib.sha256(task_id.encode()).hexdigest()+'.json')


def pending_worker_uncertainty(state_dir,surface,task_id):
    path=worker_uncertainty_path(state_dir,surface,task_id)
    if not path.exists():return None
    try:
        record=read(path)
        if not isinstance(record,dict):raise ValueError('Invalid worker uncertainty record')
    except (OSError,ValueError):
        record={'status':'outcome-unknown','reason':'uncertainty_record_unreadable'}
    return {'source':str(path),'receipt':record}


def record_worker_uncertainty(state_dir,surface,result):
    path=worker_uncertainty_path(state_dir,surface,result['task_id'])
    write(path,dict(result,surface=surface,execution_kind='worker',observed_at=stamp()))
    return str(path)


def reconcile_execution(config, state_dir, surface, role, evidence, now=None, receipt_path=None,execution_kind='role'):
    """Explicit independently verified readback, never a timeout-based no-effect guess."""
    from cos_coordination import Coordinator
    task_id = evidence.get('task_id')
    if not isinstance(task_id, str) or not task_id:
        raise ValueError('Matching execution task identity required')
    if execution_kind not in ('role','worker','probe'):
        raise ValueError('Unsupported execution kind')
    if role is None and not receipt_path and execution_kind!='worker':
        raise ValueError('An explicit uncertain execution receipt is required')
    path = (worker_uncertainty_path(state_dir,surface,task_id) if execution_kind=='worker'
            else role_uncertainty_path(state_dir,surface,role,task_id) if role and execution_kind=='role'
            else Path(receipt_path))
    if execution_kind=='worker' and receipt_path and not path.exists() and not Path(str(path)+'.reconciled').exists():
        path=Path(receipt_path)
    import fcntl
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        completed=read(str(path)+'.reconciled') if Path(str(path)+'.reconciled').exists() else None
        original = path.read_bytes() if path.exists() else None
        record = json.loads(original) if original is not None else completed
        if not isinstance(record,dict):
            raise ValueError('Existing uncertain execution evidence required')
        claim = record.get('claim', {})
        observed = now or datetime.now(timezone.utc)
        if (evidence.get('evidence_kind') != 'execution_effects_readback' or evidence.get('verified') is not True
                or evidence.get('execution_stopped') is not True
                or evidence.get('surface') != surface or evidence.get('role') != role
                or record.get('surface') != surface or record.get('ownerRole') != role
                or record.get('task_id')!=task_id or claim.get('task_id')!=task_id or claim.get('surface')!=surface
                or record.get('status')!='outcome-unknown' or record.get('claim_retained') is not True
                or evidence.get('receipt_id') != claim.get('receipt_id')
                or not evidence.get('source') or not evidence.get('check_id')
                or evidence.get('resolution') not in ('complete', 'no_effects')
                or not policy_core._fresh(evidence.get('observed_at'), observed, 300)):
            raise ValueError('Fresh source-backed matching execution effects readback required')
        gate = record.get('role_claim')
        if record.get('execution_kind','role')!=execution_kind:
            raise ValueError('Execution kind does not match the uncertain record')
        if gate and (not role or execution_kind!='role' or gate.get('task_id')!=role_execution_task(role)
                     or gate.get('surface')!=surface or gate.get('owner_id')!=claim.get('owner_id')
                     or gate.get('accepted') is not True or gate.get('execute') is not True):
            raise ValueError('Role execution gate does not match the uncertain execution')
        if policy_core._stamp(evidence['observed_at']) < policy_core._stamp(record['observed_at']):
            raise ValueError('Readback must follow the uncertain execution')
        if completed and completed.get('claim',{}).get('receipt_id')==claim.get('receipt_id'):
            if completed['reconciliation']['evidence']['resolution']!=evidence['resolution']:
                raise ValueError('Completed reconciliation cannot change resolution')
            return dict(completed['reconciliation'],status='already-reconciled')
        coordinator = Coordinator(config)
        outcome = 'complete' if evidence['resolution'] == 'complete' else 'failed'
        import hashlib
        receipt_key=hashlib.sha256(claim['receipt_id'].encode()).hexdigest()
        journal_path=str(path)+'.task-release-'+receipt_key
        journal=read(journal_path) if Path(journal_path).exists() else None
        if journal and (journal.get('receipt_id')!=claim['receipt_id'] or journal.get('outcome')!=outcome):
            raise ValueError('Existing reconciliation release belongs to another resolution')
        released=journal['release'] if journal else coordinator.release(task_id,surface,claim['owner_id'],claim['receipt_id'],outcome=outcome)
        result = {'status': 'reconciliation-held', 'task_id': task_id, 'release': released, 'evidence': evidence}
        if released.get('accepted') is not True:
            return result
        if not journal:
            write(journal_path,{'receipt_id':claim['receipt_id'],'outcome':outcome,'release':released})
        if gate:
            result['role_release'] = coordinator.release(gate['task_id'], surface, gate['owner_id'],
                                                         gate['receipt_id'], outcome='released')
            if result['role_release'].get('accepted') is not True:
                return result
        if path.read_bytes() != original:
            return dict(result, reason='uncertainty_record_changed')
        result.update(status='reconciled',retry_authorized=evidence['resolution']=='no_effects')
        archive=str(path)+'.reconciled-'+receipt_key
        if not Path(archive).exists():
            write(archive,dict(record,reconciliation=result))
        write(str(path) + '.reconciled', dict(record, reconciliation=result))
        if execution_kind in ('role','worker'):path.unlink()
        return result


def public_receipt(result,path):
    """Compact control-plane report; full event evidence remains in the durable receipt."""
    decision=result.get('decision',{})
    execution=result.get('execution',{})
    quality=dict(result.get('quality',{}))
    for key in ('stdout','stderr'):
        if quality.get(key):quality[key]=quality[key][-4000:]
    registration=dict(result.get('worker_registration',{}));registration.pop('registry',None)
    answer=''
    try:
        if result.get('surface')=='claude':
            parsed=json.loads(execution.get('stdout',''))
            answer=parsed.get('result','') if isinstance(parsed,dict) else ''
        else:
            for line in execution.get('stdout','').splitlines():
                try:event=json.loads(line)
                except ValueError:continue
                if event.get('type')=='item.completed' and event.get('item',{}).get('type')=='agent_message':
                    answer=event['item'].get('text','')
    except ValueError:answer=execution.get('stdout','')[-8000:]
    return {'task_id':result.get('task_id'),'surface':result.get('surface'),'task_class':result.get('task_class'),
            'status':result.get('status'),'effect_outcome':result.get('effect_outcome'),
            'claim_retained':result.get('claim_retained',False),'pending':result.get('pending'),
            'role_claim':result.get('role_claim'),'uncertainty_source':result.get('uncertainty_source'),
            'dispatched':result.get('dispatched',False),'selected':{key:decision.get(key) for key in ('model','effort','service_tier','source','catalog_version')},
            'runtime_identity':result.get('runtime_identity'),'claim':result.get('claim'),'release':result.get('release'),
            'execution_returncode':execution.get('returncode'),'answer':str(answer)[-8000:],'quality':quality,'settings_audit':result.get('audit'),
            'worker_registration':registration or None,'error':result.get('error'),'audit_error':result.get('audit_error'),
            'full_evidence':str(path)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    ensure = commands.add_parser('ensure-class',help='Validate only the requested task class before selection')
    ensure.add_argument('--surface',required=True,choices=['claude','codex'])
    ensure.add_argument('--task-class',required=True)
    ensure.add_argument('--task-id',required=True)
    ensure.add_argument('--output',required=True)
    reconcile = commands.add_parser('reconcile-execution', help='Resolve an uncertain effect from independent readback')
    reconcile.add_argument('--surface', required=True, choices=['claude','codex'])
    reconcile.add_argument('--role')
    reconcile.add_argument('--execution-kind',choices=['role','worker','probe'],default='role')
    reconcile.add_argument('--receipt',help='Explicit receipt for an execution without a canonical owner role')
    reconcile.add_argument('--evidence', required=True)
    reconcile.add_argument('--coordination-config', required=True)
    reconcile.add_argument('--output', required=True)
    cli_host = commands.add_parser('cli-host', help='Supported persistent CLI session and OS scheduler fallback')
    cli_host.add_argument('arguments', nargs=argparse.REMAINDER)
    select = commands.add_parser('select')
    select.add_argument('--surface', required=True, choices=['codex', 'claude'])
    select.add_argument('--task-class')
    select.add_argument('--assignment-contract', help='Source-backed actual assignment contract JSON')
    select.add_argument('--cost-observations')
    select.add_argument('--ranking-context')
    select.add_argument('--catalog', required=True)
    select.add_argument('--policy')
    select.add_argument('--reconciliation')
    select.add_argument('--owner-pick')
    select.add_argument('--failures')
    select.add_argument('--task-id')
    select.add_argument('--output', required=True, help='Durable decision written before dispatch')
    classify = commands.add_parser('classify-assignment')
    classify.add_argument('--contract', required=True)
    classify.add_argument('--policy')
    classify.add_argument('--output', required=True)
    register = commands.add_parser('register-worker')
    register.add_argument('--surface',required=True,choices=['claude','codex'])
    register.add_argument('--registry',required=True)
    register.add_argument('--observation',required=True)
    register.add_argument('--approved-roots',required=True)
    register.add_argument('--archive-manifest')
    register.add_argument('--output',required=True)
    prefer = commands.add_parser('prefer')
    prefer.add_argument('--surface',required=True,choices=['claude','codex'])
    prefer.add_argument('--basis',required=True,help='Verified owner direction or canonical routing decision source')
    prefer.add_argument('--output',required=True)
    maintain = commands.add_parser('maintain')
    maintain.add_argument('--surface',required=True,choices=['claude','codex'])
    maintain.add_argument('--snapshot')
    maintain.add_argument('--registry')
    maintain.add_argument('--output',required=True)
    maintain.add_argument('--refresh',action='store_true')
    activate = commands.add_parser('activate')
    activate.add_argument('--surface',required=True,choices=['claude','codex'])
    activate.add_argument('--snapshot')
    activate.add_argument('--registry')
    activate.add_argument('--host-command',help='Configured supported native-host argv as JSON')
    activate.add_argument('--output',required=True)
    pending = commands.add_parser('pending-verification')
    pending.add_argument('--state-dir', required=True)
    pending.add_argument('--output', required=True)
    defects = commands.add_parser('defects',help='Read or admit an IDs-only defect event through the configured trusted authority')
    defects.add_argument('--surface',required=True,choices=['codex','claude'])
    defects.add_argument('--task-id',required=True)
    defects.add_argument('--owner-id',required=True)
    defects.add_argument('--claim-receipt',required=True)
    defects.add_argument('--event',help='IDs-only event JSON; omitted reads the held workflow')
    defects.add_argument('--output',required=True)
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
    candidate.add_argument('--cursor',type=int,default=0)
    candidate.add_argument('--reconciliation')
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
    run.add_argument('--executable')
    run.add_argument('--prompt-file', required=True)
    run.add_argument('--cwd', required=True)
    run.add_argument('--output', required=True)
    run.add_argument('--session-id')
    run.add_argument('--tool-policy')
    run.add_argument('--execution-profile',choices=['user-config','workspace-write','read-only'])
    run.add_argument('--verification-command',help='JSON argv, supplied by trusted task owner')
    run.add_argument('--required-artifact',action='append',default=[])
    run.add_argument('--add-dir',action='append',default=[])
    run.add_argument('--owner-role')
    run.add_argument('--worker-registry')
    run.add_argument('--approved-roots')
    run.add_argument('--archive-manifest')
    run.add_argument('--runtime-host-id',default='local')
    run.add_argument('--recurring-seconds', type=int)
    run.add_argument('--scheduled-for', type=float,help='Due occurrence epoch for opt-in fixed scheduling')
    args = parser.parse_args(argv)
    if args.command == 'classify-assignment':
        result = policy_core.classify_assignment(read(args.contract), policy_core.load_policy(args.policy))
        write(args.output, result)
        print(json.dumps(result, indent=2))
        return 0 if not result['gaps'] else 2
    if args.command == 'ensure-class':
        os.environ['COS_SURFACE']=args.surface
        import cos_cli_host
        result=cos_cli_host.ensure_validated_class(cos_cli_host.Ctx.from_cosconfig(),args.surface,args.task_class,args.task_id)
        write(args.output,result)
        print(json.dumps(result,indent=2))
        return 0 if result['status']=='selected' else 2
    if args.command == 'reconcile-execution':
        os.environ['COS_SURFACE'] = args.surface
        import cosconfig as C
        result = reconcile_execution(read(args.coordination_config), C.surface_state_dir(args.surface),
                                     args.surface, args.role, read(args.evidence),receipt_path=args.receipt,
                                     execution_kind=args.execution_kind)
        write(args.output, result)
        print(json.dumps(result, indent=2))
        return 0 if result['status'] in ('reconciled','already-reconciled') else 2
    if args.command == 'cli-host':
        import cos_cli_host
        return cos_cli_host.main(args.arguments)
    if args.command == 'register-worker':
        os.environ['COS_SURFACE']=args.surface
        import cosconfig as C
        from cos_worker_runtime import persist
        result=persist(C.CONFIG,args.registry,read(args.observation),read(args.approved_roots),read(args.archive_manifest),surface=args.surface)
        write(args.output,result)
        print(json.dumps(result,indent=2))
        return 0 if result.get('ok') else 2
    if args.command == 'prefer':
        import cosconfig as C
        import cos_install
        import shutil,uuid
        if args.surface not in C.ENABLED_SURFACES:
            parser.error('Preferred front desk must already be enabled')
        target=Path(C.config_path()).expanduser()
        if not target.is_file():parser.error('Install shared configuration first')
        import fcntl
        lock_path=Path(C.neutral_dir())/'install.lock'
        lock_path.parent.mkdir(parents=True,exist_ok=True)
        with lock_path.open('a') as config_lock:
            fcntl.flock(config_lock,fcntl.LOCK_EX)
            previous_config=C.load(str(target))
            previous=target.read_text()
            updated=cos_install.replace_setting(previous,'primary_surface',args.surface)
            backup=target.with_name(target.name+'.bak-primary-'+uuid.uuid4().hex[:12])
            shutil.copy2(target,backup)
            fd,temporary=tempfile.mkstemp(prefix='.primary-',dir=target.parent)
            try:
                with os.fdopen(fd,'w') as handle:handle.write(updated)
                validated=C.load(temporary)
                if validated['primary_surface']!=args.surface:raise ValueError('Preferred primary readback mismatch')
                if target.read_text()!=previous:raise RuntimeError('Configuration changed concurrently; preference not written')
                os.replace(temporary,target)
            finally:
                if os.path.exists(temporary):os.unlink(temporary)
            result={'type':'runtime-routing-preference','entity':'Chief of Staff','timestamp':stamp(),
                    'preferred_surface':args.surface,'previous_surface':previous_config['primary_surface'],'basis':args.basis,
                    'execution_claims_changed':False,'enabled_delegates_changed':False,'config':str(target),'backup':str(backup)}
            write(args.output,result)
            print(json.dumps(result,indent=2))
            return 0
    if args.command == 'maintain':
        os.environ['COS_SURFACE']=args.surface
        import cosconfig as C
        if args.surface not in C.ENABLED_SURFACES:
            parser.error('Maintenance surface is not enabled')
        directory=Path(C.CATALOG_DIR);directory.mkdir(parents=True,exist_ok=True)
        catalog_path=directory/(args.surface+'.json')
        policy=policy_core.load_policy(C.TASK_POLICY_FILE if Path(C.TASK_POLICY_FILE).exists() else None)
        existing=read(catalog_path) if catalog_path.exists() else {}
        fresh=policy_core._fresh(existing.get('observed_at'),datetime.now(timezone.utc),policy['max_catalog_age_hours']*3600)
        result={'surface':args.surface,'observed_at':stamp(),'catalog_refreshed':False,'gaps':[],
                'stable_recurring_task_id':'chief-of-staff:maintenance','requiresSharedClaim':True}
        if args.refresh or not fresh:
            validations=Path(C.CONFIG.get(args.surface+'_validation_receipts') or str(directory/(args.surface+'.validations.json'))).expanduser()
            if not validations.exists():write(validations,[])
            refresh_args=['refresh-catalog','--surface',args.surface,'--validations',str(validations),
                          '--output',str(directory/(args.surface+'.refresh.json'))]
            command=C.CONFIG.get(args.surface+'_catalog_command')
            if command:refresh_args+=['--catalog-command',json.dumps(command)]
            try:
                import contextlib,io
                with contextlib.redirect_stdout(io.StringIO()):main(refresh_args)
                result['catalog_refreshed']=True
            except (Exception,SystemExit) as error:
                result['gaps'].append({'reason':'supported_catalog_refresh_required','surface':args.surface,'detail':str(error)})
        result['catalog_reviews']=[str(p) for p in sorted((Path(C.FLEET)/'catalog-reviews').glob('*.json'))
                                   if read(p).get('status')=='pending']
        result['assessments']=[str(p) for p in sorted((Path(C.FLEET)/'assessment-tasks').glob('*.json'))
                              if read(p).get('status')=='pending']
        if args.snapshot:
            activation_path=str(Path(args.output).with_suffix('.activation.json'))
            activation_args=['activate','--surface',args.surface,'--snapshot',args.snapshot,'--output',activation_path]
            if args.registry:activation_args+=['--registry',args.registry]
            import contextlib,io
            with contextlib.redirect_stdout(io.StringIO()):main(activation_args)
            result['activation']=read(activation_path)
        result['instruction']='Current Chief executes due work under the accepted shared maintenance lease: route pending catalog reviews to Plugin COO, native assessments to Production VP, apply task-selected native settings/ownership and verify actual outcomes. No extra per-model or idle per-role schedules.'
        write(args.output,result)
        print(json.dumps(result,indent=2))
        return 0 if not result['gaps'] else 2
    if args.command == 'activate':
        os.environ['COS_SURFACE']=args.surface
        import cosconfig as C
        import cos as core
        import cos_activation
        if args.surface not in C.ENABLED_SURFACES:
            parser.error('Activation surface is not enabled')
        roles=[{'role':folder,'title':title,'task_class':('chief' if folder==core.COS_FOLDER else
                  'verification' if folder==core.VP_FOLDER else 'judgment' if folder==core.COMMS_FOLDER else 'coo_routine')}
               for title,folder,_upstream in core.role_rows()]
        layout_path=C.CONFIG.get(args.surface+'_organization_layout') or C.CONFIG.get('workspace_layout')
        layout=read(layout_path) if layout_path and Path(layout_path).expanduser().exists() else {}
        mapping={role:workspace for workspace in layout.get('workspaces',[]) for role in workspace.get('roles',[])}
        groups=read(C.CONFIG.get('workspace_groups_file'),{})
        if not isinstance(groups,dict):
            raise ValueError('workspace_groups_file must contain a role-to-workspace JSON object')
        project_names={core.project_folder(p):p for p in C.PROJECTS}
        workspace_base=Path(C.CONFIG.get('workspace_root') or str(Path(C.RUNTIME).parent/'workspaces')).expanduser()
        for role in roles:
            workspace=mapping.get(role['role'])
            if not workspace:
                default_name=project_names.get(role['role'].removesuffix('_Growth')) if role['role'].endswith('_Growth') else None
                name=groups.get(role['role']) or default_name or ('Chief of Staff' if role['role'] in (core.COS_FOLDER,core.VP_FOLDER,core.COMMS_FOLDER) else role['title'].removesuffix(' COO'))
                if name in ('.','..') or '/' in name or '\\' in name:
                    raise ValueError('Workspace names must be single approved path components')
                workspace={'name':name,'projectRoot':str(workspace_base/name)}
            if not workspace.get('projectRoot') and workspace.get('projectId') and args.snapshot:
                from cos_organization import native_projects,project_roots
                observed=[p for p in native_projects(read(args.snapshot)) if p['id']==workspace['projectId']]
                roots=project_roots(observed[0]) if len(observed)==1 else []
                if len(roots)==1:workspace=dict(workspace,projectRoot=roots[0])
            if not workspace.get('projectRoot'):
                raise ValueError('Approved workspace needs an unambiguous canonical root')
            role['workspace']=workspace
        pauses=lambda:cos_activation.load_role_pauses(C.surface_state_dir(args.surface),roles,args.surface)
        paused=pauses()
        active_roles=[r for r in roles if r['role'] not in paused]
        cos_activation.prepare_workspaces(active_roles,C.RUNTIME)
        host_command=json.loads(args.host_command) if args.host_command else C.CONFIG.get('activation_host_command')
        if host_command:
            result=cos_activation.drive(roles,cos_activation.CommandHost(host_command,args.surface,registry_path=args.registry or C.CONFIG.get(args.surface+'_role_registry') or C.CONFIG.get('role_registry')),pauses=pauses)
        else:
            if not args.snapshot:
                parser.error('Invoked Chief must capture actual native inventory or use a configured supported host adapter')
            snapshot=read(args.snapshot)
            if snapshot.get('surface') != args.surface:
                parser.error('Observed native snapshot surface must match activation surface')
            registry_path=args.registry or C.CONFIG.get(args.surface+'_role_registry') or C.CONFIG.get('role_registry')
            if not registry_path:
                common=Path(C.FLEET)/'state'/(args.surface+'-role-threads.json')
                known=read(common,{}) if common.exists() else {}
                entries=list(known.get('roles',[]))+([known['chief']] if known.get('chief') else [])
                observed_ids={t.get('threadId') or t.get('id') for t in snapshot.get('threads',[])}
                shares_identity=any(r.get('threadId') in observed_ids for r in entries)
                registry_path=str(common if shares_identity else Path(C.surface_state_dir(args.surface))/'role-registry.json')
            reference=Path(C.surface_state_dir(args.surface))/('role-registry-reference.'+args.surface+'.json')
            write(reference,{'registryPath':str(Path(registry_path).expanduser()),'surface':args.surface,'machine':C.MACHINE})
            registry=read(registry_path) if Path(registry_path).expanduser().exists() else {}
            catalog_path=Path(C.CATALOG_DIR)/(args.surface+'.json')
            active_path=Path(C.CATALOG_DIR)/(args.surface+'.active.json')
            selections={}
            if catalog_path.exists() and active_path.exists():
                catalog,active=read(catalog_path),read(active_path)
                policy=policy_core.load_policy(C.TASK_POLICY_FILE if Path(C.TASK_POLICY_FILE).exists() else None)
                for role in active_roles:
                    task_class=role['task_class']
                    selections[task_class]=selection(task_class,args.surface,catalog,policy,active,
                                                       task_id='chief-of-staff:activate:'+role['role'])
            if catalog_path.exists(): snapshot['catalogVersion']=read(catalog_path).get('version')
            result=cos_activation.plan(roles,snapshot,registry,selections,pauses=paused)
            result['registryPath']=str(Path(registry_path).expanduser())
            result['executor']='invoked-chief-of-staff-native-tools'
            if active_roles and not catalog_path.exists():
                result['actions'].insert(0,{'kind':'refresh_catalog','surface':args.surface,
                     'catalogDirectory':C.CATALOG_DIR,'requiresActualProviderEvidence':True,
                     'instruction':'Use supported provider catalog API or bounded canonical-alias resolution probe; preserve user auth/config. Persist source/timestamp and supported efforts. Do not approve candidates from catalog support.'})
            result['continueAutomatically']=bool(result['actions'])
        write(args.output,result)
        print(json.dumps(result,indent=2))
        return 0 if result.get('activated') else 2
    if args.command == 'pending-verification':
        pending = []
        for path in sorted(Path(args.state_dir).expanduser().glob('runtime-jobs/*.result.json')):
            receipt = read(path)
            if (receipt.get('execution',{}).get('returncode') == 0
                    and receipt.get('quality',{}).get('status') != 'failed'
                    and receipt.get('release',{}).get('outcome') == 'complete'
                    and (receipt.get('audit',{}).get('status') != 'verified'
                         or receipt.get('quality',{}).get('status') != 'passed'
                         or receipt.get('worker_registration',{}).get('pending'))):
                pending.append({'task_id':receipt.get('task_id'), 'receipt':str(path),
                                'verification_task_id':str(receipt.get('task_id'))+':settings-audit',
                                'audit':receipt.get('audit'), 'repeat_execution':False})
        result = {'pending':pending}
        write(args.output,result)
        print(json.dumps(result,indent=2))
        return 0
    if args.command == 'defects':
        os.environ['COS_SURFACE']=args.surface
        import cosconfig as C
        from cos_coordination import Coordinator
        from cos_role_sources import collect_sources
        from cos_learning import LearningCommand
        coordinator=Coordinator(dict(C.CONFIG,coordination_dir=C.COORDINATION))
        if not args.event:
            result=coordinator.defect_snapshot(args.task_id,args.surface,args.owner_id,args.claim_receipt)
        elif coordinator.backend!='command' or not coordinator.defect_authority:
            result=dict(accepted=False,execute=False,status='pending',claim_retained=True,
                        gaps=['defect_readback_capability_unavailable'],task_id=args.task_id)
        else:
            snapshot=collect_sources({'event':str(Path(args.event).expanduser())},timeout=3)['snapshots'].get('event',{})
            try:
                if snapshot.get('read_state')!='read':raise ValueError('event unavailable or partial')
                event=LearningCommand._json(snapshot['body'])
                if type(event) is not dict or set(event)!={'event_id','kind','defect_id','receipt_ids'}:
                    raise ValueError('only exact event and proof IDs are allowed')
                result=coordinator.defect_transition(args.task_id,args.surface,args.owner_id,args.claim_receipt,
                                                    event=event,roster=None,trusted_receipts=None)
            except (ValueError,TypeError):
                result=dict(accepted=False,execute=False,status='pending',claim_retained=True,
                            gaps=['defect_event_invalid_or_unavailable'],task_id=args.task_id)
        write(args.output,result)
        print(json.dumps(result,indent=2))
        return 0 if result.get('accepted') is True else 2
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
        approved=set()
        reconciled=read(args.reconciliation,{})
        if (reconciled.get('approval_schema')==3 and reconciled.get('surface')==args.surface
                and reconciled.get('catalog_version')==catalog['version']
                and policy_core._fresh(reconciled.get('observed_at'),now,policy['max_catalog_age_hours']*3600)):
            approved={(row['model'],effort) for row in reconciled.get('active',[])
                      if row.get('task_class')==args.task_class for effort in row['efforts']}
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
            if (model['id'],preference['effort']) in approved:
                continue
            candidates.append({'model':model['id'], 'effort':preference['effort'],
                               'native_dispatch':{'model':model['id'], 'thinking':preference['effort']}
                               if args.surface == 'codex' else None})
        known={(entry['model'],entry['effort']) for entry in candidates}
        intended_efforts=list(dict.fromkeys(p['effort'] for p in preferences))
        for model in catalog['models']:
            for effort in intended_efforts + ['low','medium','high']:
                if (model['id'],effort) in known or (model['id'],effort) in approved or policy_core._unusable(catalog,model['id'],effort,now):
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
            parser.error('Candidate limit must be between 1 and 10')
        total=len(candidates)
        if args.cursor < 0 or args.cursor > total:
            parser.error('Candidate cursor is outside the current catalog review')
        next_cursor=args.cursor+args.limit if args.cursor+args.limit < total else None
        candidates=candidates[args.cursor:args.cursor+args.limit]
        result = {'status':'validation_candidates', 'surface':args.surface, 'task_class':args.task_class,
                  'catalog_version':catalog['version'], 'observed_at':stamp(),
                  'automatic_dispatch_allowed':False, 'cursor':args.cursor,'next_cursor':next_cursor,
                  'total_candidates':total,'candidates':candidates}
        write(args.output, result)
        print(json.dumps(result, indent=2))
        return 0 if candidates else 2
    if args.command == 'run':
        import cos_adapters
        from cos_coordination import Coordinator
        selected = read(args.selection)
        try:
            validate_execution_selection(selected,args.task_id)
        except ValueError as error:
            parser.error(str(error))
        surface = selected['surface']
        decision = selected['decision']
        coordinator = Coordinator(read(args.coordination_config))
        import cosconfig as C
        worker_state=C.surface_state_dir(surface)
        pending=pending_worker_uncertainty(worker_state,surface,args.task_id)
        if pending:
            result=dict(selected,status='not_executed',execution_kind='worker',
                        pending={'reason':'task_outcome_requires_reconciliation','execution':pending})
            write(args.output,result)
            print(json.dumps(public_receipt(result,args.output),indent=2))
            return 2
        claim = coordinator.acquire(args.task_id, surface, args.owner_id,
                                     recurring_seconds=args.recurring_seconds,scheduled_for=args.scheduled_for)
        result = dict(selected,claim=claim,task_id=args.task_id,ownerRole=args.owner_role,execution_kind='worker')
        write(args.output, result)
        if not claim.get('execute'):
            result.update(status='not_executed',pending={'reason':'task_claim_not_acquired',
                                                        'claim_status':claim.get('status')})
            write(args.output,result)
            print(json.dumps(result, indent=2))
            return 2
        def renew():
            receipt = coordinator.renew(args.task_id, surface, args.owner_id, claim['receipt_id'])
            return receipt.get('accepted') is True and receipt.get('receipt_id') == claim['receipt_id']
        outcome = 'failed'
        try:
            executable=args.executable
            if not executable:
                import cosconfig as C
                if surface=='codex':
                    from cos_codex import codex_bin
                    executable=C.CONFIG.get('codex_binary') or codex_bin()
                else:executable=C.CONFIG.get('claude_binary') or C.CLAUDE_BIN
            execution = cos_adapters.execute(surface, executable, decision,
                         Path(args.prompt_file).read_text(), args.cwd, args.output+'.answer',
                         args.session_id, lease_check=renew, tool_policy=read(args.tool_policy),
                         execution_profile=args.execution_profile,additional_directories=args.add_dir)
            if execution.get('returncode') != 0:
                raise cos_adapters.ExecutionUncertain('provider_nonzero_exit',execution)
            if not renew():
                raise cos_adapters.ExecutionUncertain('lease_lost_before_result_acceptance',execution)
            result['dispatched'] = True
            result['execution'] = execution
            outcome = 'complete' if execution['returncode'] == 0 else 'failed'
            result['ownerRole']=args.owner_role
            actual_id=cos_adapters.identity(surface,execution)
            result['runtime_identity']={'threadId':actual_id,'hostId':args.runtime_host_id,
                                        'source':execution.get('event_source'),'kind':surface+'-cli'}
            try:
                if args.owner_role:
                    if actual_id and args.worker_registry and args.approved_roots:
                        from cos_worker_runtime import persist
                        import cosconfig as C
                        observation={'threadId':actual_id,'hostId':args.runtime_host_id,'ownerRole':args.owner_role,
                                     'taskId':args.task_id,'cwd':str(Path(args.cwd).resolve())}
                        worker_config=dict(C.CONFIG)
                        local_state=Path(C.surface_state_dir(surface)).resolve()
                        registry_target=Path(args.worker_registry).expanduser().resolve()
                        if local_state==registry_target or local_state in registry_target.parents:
                            worker_config['worker_registry_scope']='local'
                        result['worker_registration']=persist(worker_config,args.worker_registry,observation,
                                               read(args.approved_roots),read(args.archive_manifest),surface=surface)
                        result['worker_registration']['native_filing_verified']=False
                    else:
                        result['worker_registration']={'ok':False,'pending':True,
                                  'gaps':['observed_identity_and_approved_registry_binding_required'],
                                  'ownerRole':args.owner_role,'taskId':args.task_id,'threadId':actual_id,
                                  'native_filing_verified':False}
            except Exception as error:
                result['worker_registration']={'ok':False,'pending':True,'gaps':['registration_unverified'],'detail':str(error)}
            outcome = 'complete' if execution['returncode'] == 0 else 'failed'
            quality = {'required_artifacts':{}, 'status':'not_checked'}
            try:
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
            except Exception as error:
                quality.update(status='unverified',error=str(error))
            result['quality'] = quality
            if not renew():
                raise cos_adapters.ExecutionUncertain('lease_lost_during_verification',execution)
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
                                     result['observed'], audit_caps, owner_pick=selected.get('owner_pick_record'),not_before=selected['selected_at'])
            else:
                result['audit'] = {'status':'unverified', 'reason':'No actual runtime settings observation'}
        except cos_adapters.ExecutionUncertain as error:
            outcome = 'unknown'
            result.update(status='outcome-unknown',effect_outcome='unknown',claim_retained=True,
                          dispatched=True,execution=error.execution,error=str(error),
                          observed_at=stamp(),
                          pending={'reason':'execution_effects_readback_required','receipt':args.output,
                                   'task_id':args.task_id,'execution_kind':'worker'})
            observed_id=cos_adapters.identity(surface,error.execution)
            result['runtime_identity']={'threadId':observed_id or args.session_id,'identity_observed':bool(observed_id),
                                       'known_resume_id':args.session_id,
                                       'hostId':args.runtime_host_id,'source':error.execution.get('event_source') if observed_id else None,
                                       'kind':surface+'-cli'}
            result['audit']={'status':'unverified','reason':'Interrupted execution is not accepted evidence of completion'}
            result['uncertainty_source']=record_worker_uncertainty(worker_state,surface,result)
        except Exception as error:
            if outcome == 'complete':
                result['audit'] = {'status':'unverified','reason':'Audit failed after successful execution'}
                result['audit_error'] = str(error)
            else:
                result['error'] = str(error)
        finally:
            if outcome != 'unknown':
                result['release'] = coordinator.release(args.task_id, surface, args.owner_id,
                                                         claim['receipt_id'], outcome=outcome)
            write(args.output, result)
        print(json.dumps(public_receipt(result,args.output), indent=2))
        return 0 if (outcome == 'complete' and result.get('audit',{}).get('status') == 'verified'
                     and result.get('quality',{}).get('status') != 'unverified'
                     and (not args.owner_role or result.get('quality',{}).get('status')=='passed')
                     and result.get('release',{}).get('accepted') is True) else 2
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
        metadata_keys={'id','model','name','alias','aliases','canonical_id','canonicalId','displayName','description',
                       'supportedReasoningEfforts','supported_efforts','defaultReasoningEffort','serviceTiers',
                       'upgradeInfo','hidden','available','capabilities'}
        raw_models=rows if args.surface=='codex' and not args.catalog_command else raw['models']
        metadata=[{key:value for key,value in model.items() if key in metadata_keys} for model in raw_models]
        write(str(Path(args.output).parent/(args.surface+'.metadata.json')),
              {'surface':args.surface,'source':catalog['source'],'observed_at':catalog['observed_at'],'models':metadata})
        review_path = Path(C.FLEET)/'catalog-reviews'/(args.surface+'-'+catalog['version']+'.json')
        if state.get('candidates') and not review_path.exists():
            write(review_path, {'type':'catalog-review','task_id':'plugin:catalog-review:'+args.surface+':'+catalog['version'],
                               'surface':args.surface,'catalog_version':catalog['version'],'status':'pending',
                               'entity':'Chief of Staff Plugin','timestamp':stamp(),
                               'ownerRole':C.CONFIG.get('plugin_maintenance_role') or ('Chief_of_Staff_Plugin' if any(''.join(p.split()).replace('_','').casefold()=='chiefofstaffplugin' for p in C.PROJECTS) else 'Chief_of_Staff'),
                               'source':catalog['source'],'observed_at':catalog['observed_at'],
                               'catalog':catalog,'provider_metadata':metadata,'changes':state.get('changes',[]),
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
                                             owner_pick=selected.get('owner_pick_record'),not_before=selected['selected_at'])
        write(args.output, result)
        print(json.dumps(result, indent=2))
        return 0 if result.get('status') == 'verified' else 2
    if not args.task_class and not args.assignment_contract:
        parser.error('select requires an actual assignment contract or an explicit task class')
    result = selection(args.task_class, args.surface, read(args.catalog),
                       policy_core.load_policy(args.policy), read(args.reconciliation),
                       read(args.owner_pick), read(args.failures, []), args.task_id,
                       assignment_contract=read(args.assignment_contract),
                       comparable_observations=read(args.cost_observations), ranking_context=read(args.ranking_context))
    write(args.output, result)
    print(json.dumps(result, indent=2))
    return 0 if result['decision'].get('status') == 'selected' else 2


if __name__ == '__main__':
    raise SystemExit(main())
