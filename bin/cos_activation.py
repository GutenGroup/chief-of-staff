"""Native-host activation state machine. Execute intents with the host's supported tools.

The existing role registry owns identity. This module never creates a parallel registry,
claims a configured schedule ran, or treats a candidate probe as a normal approved task.
"""
from datetime import datetime, timezone
import uuid


def resolve_role_pauses(roles, pauses, surface=None):
    """Resolve local owner records; explicit surface scope survives shared state_dir."""
    import html,re,unicodedata
    def norm(value):
        value=unicodedata.normalize('NFKC',html.unescape(str(value or '')))
        value=re.sub(r'^\s*cos\s*[·:|]\s*','',value,flags=re.I)
        return ' '.join(re.findall(r'[a-z0-9]+',value.casefold().replace('&',' and ')))
    rows=[row if isinstance(row,dict) else {'title':row[0],'role':row[1]} for row in roles]
    if not any(r['role']=='Chief_of_Staff' for r in rows):
        rows.append({'role':'Chief_of_Staff','title':'Chief of Staff'})  # schedule authority, never a create intent
    if not isinstance(pauses,dict):
        return {r['role']:{'reason':'Local pause state unreadable','state_unreadable':True} for r in rows}
    resolved={}
    for alias,entry in pauses.items():
        record=dict(entry) if isinstance(entry,dict) else {'reason':str(entry)}
        if record.get('surface') not in (None,surface):continue
        for row in rows:
            names={norm(row['role']),norm(row.get('title',row['role']))}
            if row['role']=='Chief_of_Staff':names.update(('cos','chief','chief of staff'))
            if norm(alias) in names:resolved[row['role']]=dict(record,alias=alias)
    return resolved


def load_role_pauses(state_dir,roles,surface):
    import json
    from pathlib import Path
    path=Path(state_dir)/'cos-state.json'
    if not path.exists():return {}
    try:
        state=json.loads(path.read_text())
        pauses=state.get('pauses',{}) if isinstance(state,dict) else None
    except (OSError,ValueError):pauses=None
    return resolve_role_pauses(roles,pauses,surface)


def _fresh(stamp, now, seconds=300):
    try:
        value=datetime.fromisoformat(stamp.replace('Z','+00:00'))
        return value.tzinfo is not None and 0 <= (now-value).total_seconds() <= seconds
    except (ValueError,TypeError,AttributeError):
        return False


def plan(roles, snapshot, registry, selections, now=None,pauses=None):
    now=now or datetime.now(timezone.utc)
    result={'planId':str(uuid.uuid4()),'generatedAt':now.isoformat(),'activated':False,
            'actions':[],'gaps':[],'registryIsAuthority':True}
    if snapshot.get('complete') is not True or not _fresh(snapshot.get('capturedAt'),now):
        result['gaps'].append({'reason':'fresh_complete_host_inventory_required'})
        return result
    if snapshot.get('surface') not in ('claude','codex'):
        result['gaps'].append({'reason':'observed_host_surface_required'})
        return result
    caps=snapshot.get('capabilities',{})
    paused=resolve_role_pauses(roles,{} if pauses is None else pauses,snapshot['surface'])
    result['owner_paused']=paused
    if (pauses is not None and not isinstance(pauses,dict)) or any(v.get('state_unreadable') for v in paused.values()):
        result['gaps'].append({'reason':'pause_state_unreadable'})
        return result
    active={str(t.get('threadId') or t.get('id')):t for t in snapshot.get('threads',[])
            if not t.get('archived')}
    registered=list(registry.get('roles',[]))
    if registry.get('chief'):
        registered.append(dict(registry['chief'],role='Chief_of_Staff'))
    by_role={}
    for entry in registered:
        role=entry.get('role')
        if role in by_role:
            result['gaps'].append({'reason':'duplicate_registered_role','role':role})
        by_role[role]=entry
    if result['gaps']:
        return result
    for name,record in paused.items():
        record['threadId']=by_role.get(name,{}).get('threadId')
    actions=result['actions']
    needed=set()
    workspaces={}
    for role in roles:
        if role['role'] in paused:continue
        workspace=role.get('workspace')
        if not isinstance(workspace,dict) or not workspace.get('projectRoot'):
            result['gaps'].append({'reason':'approved_workspace_binding_required','role':role['role']})
            continue
        workspaces.setdefault(workspace['projectRoot'],workspace)
    if result['gaps']:
        return result
    import os
    from cos_organization import native_projects,project_roots
    native=native_projects(snapshot)
    for root,workspace in workspaces.items():
        canonical=os.path.realpath(root)
        matches=[p for p in native if canonical in project_roots(p)]
        if workspace.get('projectId'):
            matches=[p for p in matches if p['id']==workspace['projectId']]
        if len(matches)!=1:
            if caps.get('openWorkspace') or caps.get('createWorkspace'):
                actions.append({'kind':'ensure_workspace','name':workspace['name'],'projectRoot':canonical,
                                'existingProjectId':workspace.get('projectId'),'requiresNativeReadback':True,
                                'instruction':'Reuse canonical-root native identity or invoke documented supported workspace open, then poll fresh native catalog. Never create a duplicate app-server registry.'})
            else:
                result['gaps'].append({'reason':'supported_workspace_provisioning_required','workspace':workspace['name']})
    for role in roles:
        if role['role'] in paused:continue
        task_class=role['task_class']
        selection=selections.get(task_class,{})
        decision=selection.get('decision',{})
        selected_valid=(decision.get('status')=='selected' and selection.get('surface')==snapshot.get('surface')
                        and selection.get('task_class')==task_class and decision.get('model')
                        and (decision.get('effort') is not None or decision.get('owner_pick') is True and decision.get('source')=='owner_pick')
                        and decision.get('catalog_version') and _fresh(selection.get('selected_at'),now))
        if not selected_valid and task_class not in needed:
            needed.add(task_class)
            if caps.get('dispatch'):
                actions.append({'kind':'validate_class','taskClass':task_class,
                                'taskId':'chief-of-staff:initial-validation:'+task_class+':'+str(decision.get('catalog_version') or selection.get('catalog_version') or snapshot.get('catalogVersion') or 'catalog-required'),
                                'requiresActualQualityChecks':True,'requiresClaim':True,'normalDispatchAllowed':False,
                                'instruction':'Derive supported candidates; dispatch useful class-specific work, independently check its output, persist passing or failing source receipts, reconcile. Never approve from completion alone.'})
            else:
                result['gaps'].append({'reason':'supported_validation_dispatch_required','taskClass':task_class})
        entry=by_role.get(role['role'],{})
        thread=active.get(str(entry.get('threadId')))
        if thread is None and entry.get('threadId'):
            actions.append({'kind':'verify_role_registration','role':role['role'],'threadId':entry['threadId'],
                            'instruction':'Poll fresh native inventory for the already accepted identity. Do not create a duplicate or restore archived history.'})
        elif thread is None:
            if caps.get('createRole'):
                actions.append({'kind':'ensure_role','role':role['role'],'title':role.get('title',role['role']),
                                'taskClass':task_class,'requiresValidatedSelection':True,
                                'requiresClaim':True,'requiresVerifiedWorkspace':True,'taskId':'chief-of-staff:activate:'+role['role'],
                                'instruction':'Reuse a canonical registered live role or create one persistent native role, run onboarding, verify actual turn/report, then update the existing registry with its native identity.'})
            else:
                result['gaps'].append({'reason':'supported_persistent_role_creation_required','role':role['role']})
        elif thread.get('projectId') not in {p['id'] for p in native if os.path.realpath(role['workspace']['projectRoot']) in project_roots(p)}:
            actions.append({'kind':'file_role','role':role['role'],'threadId':entry['threadId'],
                            'projectRoot':role['workspace']['projectRoot'],'requiresNativeReadback':True,
                            'instruction':'Move with supported native project membership API and verify fresh native readback; preserve source-project consent guards.'})
        elif not (entry.get('onboardingReportExists') and entry.get('nativeVerification')):
            actions.append({'kind':'verify_role','role':role['role'],'threadId':entry['threadId'],
                            'requiresActualTurn':True,'requiresCanonicalReport':True})
    schedules=[s for s in snapshot.get('schedules',[]) if s.get('taskId')=='chief-of-staff:maintenance' and s.get('enabled')]
    if 'Chief_of_Staff' in paused:
        pass  # Preserve the existing schedule/identity; never start a replacement Chief.
    elif len(schedules)>1:
        result['gaps'].append({'reason':'duplicate_maintenance_schedules','ids':[s.get('id') for s in schedules]})
    elif not schedules:
        if caps.get('schedule'):
            actions.append({'kind':'ensure_schedule','taskId':'chief-of-staff:maintenance',
                            'recurringSeconds':1800,'requiresSharedLease':True,
                            'instruction':'Use one standing native maintenance schedule. Each run refreshes stale catalogs, validates new candidates, selects task settings, claims the same shared recurring job ID, dispatches due roles, checks organization and audits actual outcomes. Verify a real run.'})
        else:
            result['gaps'].append({'reason':'supported_standing_scheduler_required'})
    else:
        run=schedules[0].get('lastRun',{})
        if not (run.get('status')=='complete' and run.get('actualTurnId') and run.get('selectionReceipt')
                and run.get('modelObserved') and (run.get('effortObserved') or
                     run.get('settingsAudit')=='unverified' and run.get('qualityVerified') is True) and run.get('source')
                and run.get('sharedClaimReceipt')
                and _fresh(run.get('observedAt'),now,2*int(schedules[0].get('recurringSeconds',1800)))):
            actions.append({'kind':'verify_scheduled_run','scheduleId':schedules[0].get('id'),
                            'taskId':'chief-of-staff:maintenance','requiresActualTurn':True})
    if 'Chief_of_Staff' not in paused and schedules and schedules[0].get('lastRun',{}).get('settingsAudit')=='unverified':
        result['settingsAudit']={'status':'unverified','source':schedules[0]['lastRun'].get('source'),
                                 'gaps':['runtime_effort_observation_unavailable']}
    result['gaps'] += [{'reason':'pause_state_unreadable' if value.get('state_unreadable') else 'owner_paused',
                       'role':name,'pause':value} for name,value in paused.items()]
    result['activated']=not actions and not result['gaps']
    return result


def drive(roles, host, max_actions=100,pauses=None):
    """Run supported host callbacks to verified convergence, or yield asynchronous work.

    The host owns the one canonical registry and actual native APIs. A command
    success is never completion: every step is followed by fresh inventory.
    """
    completed=set()
    receipts=[]
    for _ in range(max_actions):
        snapshot=host.inventory()
        current=pauses() if callable(pauses) else pauses
        if current is None:current={}
        resolved=resolve_role_pauses(roles,current,snapshot.get('surface'))
        active=[r for r in roles if r['role'] not in resolved]
        result=plan(roles,snapshot,host.read_registry(),host.selections(active),pauses=current)
        result['receipts']=receipts
        if result['activated'] or not result['actions'] or any(g['reason']!='owner_paused' for g in result['gaps']):
            return result
        if callable(pauses):
            updated=pauses()
            if ({} if updated is None else updated)!=current:continue
        action=result['actions'][0]
        key=(action['kind'],action.get('role'),action.get('taskClass'),action.get('taskId'),action.get('projectRoot'))
        if key in completed:
            result['gaps'].append({'reason':'host_action_not_verified_by_readback','action':action})
            return result
        receipt=host.execute(action,result['planId'])
        receipts.append(receipt)
        if not (receipt.get('ok') is True and receipt.get('planId')==result['planId']
                and receipt.get('source') and _fresh(receipt.get('observedAt'),datetime.now(timezone.utc))):
            result['gaps'].append({'reason':'host_action_receipt_invalid','action':action})
            return result
        if receipt.get('status')=='pending':
            result['awaitingNativeReadback']=True
            return result
        if receipt.get('status')!='complete':
            result['gaps'].append({'reason':'host_action_failed','action':action})
            return result
        completed.add(key)
    return {'activated':False,'receipts':receipts,'gaps':[{'reason':'activation_action_budget_reached'}]}


class CommandHost:
    """Configured supported native bridge; no shell, app database or GUI bypass."""
    def __init__(self,command,surface,timeout=120,registry_path=None):
        if not isinstance(command,list) or not command or not all(isinstance(x,str) for x in command):
            raise ValueError('activation_host_command must be an argv list')
        self.command,self.surface,self.timeout=command,surface,timeout
        self.registry_path=registry_path

    def _call(self,operation,**arguments):
        import subprocess,json,os
        if self.registry_path:arguments['registryPath']=self.registry_path
        response=subprocess.run(self.command,input=json.dumps(dict(arguments,operation=operation,surface=self.surface)),
                                capture_output=True,text=True,timeout=self.timeout,
                                env=dict(os.environ,COS_SURFACE=self.surface))
        response.check_returncode()
        value=json.loads(response.stdout)
        if not isinstance(value,dict):
            raise ValueError('Native activation host returned a non-object')
        return value

    def inventory(self):return self._call('inventory')
    def read_registry(self):return self._call('read_registry')
    def selections(self,roles):return self._call('selections',roles=roles)
    def execute(self,action,plan_id):return self._call('execute',action=action,planId=plan_id)


def prepare_workspaces(roles,runtime):
    """Prepare approved roots and one conditional role index per canonical root.

    Existing user AGENTS files are untouched. Future updates replace only this
    helper's marked region, preserving any owner text outside it.
    """
    from pathlib import Path
    begin='<!-- CHIEF-OF-STAFF:WORKSPACE:BEGIN -->'
    end='<!-- CHIEF-OF-STAFF:WORKSPACE:END -->'
    grouped={}
    for role in roles:
        root=Path(role['workspace']['projectRoot']).expanduser()
        if not root.is_absolute():raise ValueError('Approved workspace roots must be absolute')
        grouped.setdefault(root.resolve(),[]).append(role)
    prepared=[]
    for root,peers in grouped.items():
        root.mkdir(parents=True,exist_ok=True)
        body=(begin+'\n# Managed workspace: '+peers[0]['workspace']['name']+'\n\n'
              'A workspace is a container. Select exactly one canonical role from the chat assignment; do not infer role from its project name.\n'
              'Read only that role charter, goals, decisions and skill under '+str(runtime)+'/skills/.\n'
              'Use shared execution claims and task-class model/effort selection. The preferred primary is a front desk, never rank.\n'
              'Canonical roles: '+', '.join(sorted(r['role'] for r in peers))+'\n'+end+'\n')
        target=root/'AGENTS.md'
        if target.exists():
            old=target.read_text()
            if begin in old and end in old and old.count(begin)==1 and old.count(end)==1:
                start=old.index(begin);stop=old.index(end)+len(end)
                target.write_text(old[:start]+body.rstrip('\n')+old[stop:])
        else:
            try:
                with target.open('x') as handle:handle.write(body)
            except FileExistsError:pass
        prepared.append(str(target))
    return prepared
