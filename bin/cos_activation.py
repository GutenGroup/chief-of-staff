"""Native-host activation state machine. Execute intents with the host's supported tools.

The existing role registry owns identity. This module never creates a parallel registry,
claims a configured schedule ran, or treats a candidate probe as a normal approved task.
"""
from datetime import datetime, timezone
import uuid


def _fresh(stamp, now, seconds=300):
    try:
        value=datetime.fromisoformat(stamp.replace('Z','+00:00'))
        return value.tzinfo is not None and 0 <= (now-value).total_seconds() <= seconds
    except (ValueError,TypeError,AttributeError):
        return False


def plan(roles, snapshot, registry, selections, now=None):
    now=now or datetime.now(timezone.utc)
    result={'planId':str(uuid.uuid4()),'generatedAt':now.isoformat(),'activated':False,
            'actions':[],'gaps':[],'registryIsAuthority':True}
    if snapshot.get('complete') is not True or not _fresh(snapshot.get('capturedAt'),now):
        result['gaps'].append({'reason':'fresh_complete_host_inventory_required'})
        return result
    caps=snapshot.get('capabilities',{})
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
    actions=result['actions']
    needed=set()
    for role in roles:
        task_class=role['task_class']
        selection=selections.get(task_class,{})
        decision=selection.get('decision',{})
        selected_valid=(decision.get('status')=='selected' and selection.get('surface')==snapshot.get('surface')
                        and selection.get('task_class')==task_class and decision.get('model') and decision.get('effort')
                        and decision.get('catalog_version') and _fresh(selection.get('selected_at'),now))
        if not selected_valid and task_class not in needed:
            needed.add(task_class)
            if caps.get('dispatch'):
                actions.append({'kind':'validate_class','taskClass':task_class,
                                'taskId':'chief-of-staff:initial-validation:'+task_class,
                                'requiresActualQualityChecks':True,'normalDispatchAllowed':False,
                                'instruction':'Derive supported candidates; dispatch useful class-specific work, independently check its output, persist passing or failing source receipts, reconcile. Never approve from completion alone.'})
            else:
                result['gaps'].append({'reason':'supported_validation_dispatch_required','taskClass':task_class})
        entry=by_role.get(role['role'],{})
        thread=active.get(str(entry.get('threadId')))
        if thread is None:
            if caps.get('createRole'):
                actions.append({'kind':'ensure_role','role':role['role'],'title':role.get('title',role['role']),
                                'taskClass':task_class,'requiresValidatedSelection':True,
                                'requiresClaim':True,'requiresVerifiedWorkspace':True,'taskId':'chief-of-staff:activate:'+role['role'],
                                'instruction':'Reuse a canonical registered live role or create one persistent native role, run onboarding, verify actual turn/report, then update the existing registry with its native identity.'})
            else:
                result['gaps'].append({'reason':'supported_persistent_role_creation_required','role':role['role']})
        elif not (entry.get('onboardingReportExists') and entry.get('nativeVerification')):
            actions.append({'kind':'verify_role','role':role['role'],'threadId':entry['threadId'],
                            'requiresActualTurn':True,'requiresCanonicalReport':True})
    schedules=[s for s in snapshot.get('schedules',[]) if s.get('taskId')=='chief-of-staff:maintenance' and s.get('enabled')]
    if len(schedules)>1:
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
                and run.get('modelObserved') and run.get('effortObserved') and run.get('source')
                and run.get('sharedClaimReceipt')
                and _fresh(run.get('observedAt'),now,2*int(schedules[0].get('recurringSeconds',1800)))):
            actions.append({'kind':'verify_scheduled_run','scheduleId':schedules[0].get('id'),
                            'taskId':'chief-of-staff:maintenance','requiresActualTurn':True})
    result['activated']=not actions and not result['gaps']
    return result
