"""Default full-roster review boundary over existing canonical role sources.

Source access, semantic assessment and practical application are separate. The
host never converts a read or an old answer key into independent knowledge. Any
external fact/evaluation producers are explicit trusted tool adapters; model
review JSON cannot populate those channels.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import time
from datetime import datetime, timezone

import cos_management as management
from cos_learning import event_digest
from cos_role_sources import collect_sources, resolve_role_sources, FIVE


def _sid(root,path):
    try:return str(Path(path).relative_to(root))
    except ValueError:return str(path)


def _goal_facts(source):
    """Read the shipped Goal/Measure/Target grammar, without guessing free prose.

    Filesystem modification time is a source revision observation, not an owner
    decision timestamp. Unsupported/ambiguous prose remains an explicit gap.
    """
    if source['read_state']!='read':return []
    lines=source['body'].splitlines(); facts=[]
    for index,line in enumerate(lines):
        match=re.match(r'^##\s+(Goal\s+\d+):\s*(.+)$',line)
        if not match:continue
        end=next((n for n in range(index+1,len(lines)) if lines[n].startswith('## ')),len(lines))
        targets=[(n,text) for n,text in enumerate(lines[index+1:end],index+1) if re.match(r'^-\s+Target:\s*\S',text)]
        if len(targets)!=1:continue
        target_index,target=targets[0]
        objective=match.group(2);done=re.sub(r'^-\s+Target:\s*','',target)
        subject=source['source_id']+'#'+match.group(1).replace(' ','-')
        citations=[dict(source_id=source['source_id'],revision=source['revision'],line=n+1,quote=lines[n]) for n in (index,target_index)]
        facts.append(dict(fact_id='goal:'+event_digest([subject,source['revision']]),kind='goal',subject_id=subject,
                          value=dict(objective=objective,done_check=done,scope_id=subject),
                          as_of=source.get('source_modified_at'),citations=citations))
    return facts


def prepare_management(*,root,roles,bindings,surface,host_id,now,scheduled_for,
                       prior_receipts=(),lesson_inputs=None,training_inputs=None,roster_proof=None,
                       verified_training_evaluations=(),learning_read_aliases=None,
                       account_id=None,context_id=None,role_consumers=None,trusted_source_facts=None,timeout=30,collector=collect_sources,
                       recheck_seconds=3600,goal_selection=None):
    """Build bounded source-backed input for every explicitly registered role.

    roles contains exact {role_id,kind,parent_role_id,enabled,surfaces}. It comes
    from the current authoritative registry/roster, never titles or worker counts.
    The collector has one total budget; missing optional files remain visible.
    """
    if type(roles) is not list or len(roles)>200 or type(bindings) is not dict:
        raise ValueError('explicit bounded roster and source bindings required')
    if type(timeout) not in (int,float) or not 0<timeout<=60:raise ValueError('bounded management deadline required')
    root=Path(root); deadline=time.monotonic()+timeout
    roster=[]; snapshots={}; access=[]; source_gaps=[]; excerpts={}; source_paths={}
    for role in roles:
        rid=role['role_id']; paths=resolve_role_sources(root,rid,bindings.get(rid))
        remaining=deadline-time.monotonic()
        result=(collector(paths,timeout=min(remaining,60),required=[n.lower() for n in FIVE])
                if remaining>0 else {'snapshots':{},'required_complete':False,'gaps':['management_source_deadline']})
        smap={}; source_rows=result['snapshots']
        # The existing KNOWLEDGE entries name their own canonical authority.
        extra={}
        knowledge=source_rows.get('knowledge',{})
        if knowledge.get('read_state')=='read':
            for index,line in enumerate(knowledge['body'].splitlines()):
                match=management.LINE.match(line)
                if not match or len(extra)>=5:continue
                path=os.path.abspath(os.path.join(str(root),match['src']))
                if os.path.commonpath([os.path.abspath(str(root)),path])==os.path.abspath(str(root)):
                    extra['cited_'+str(index)]=path
        remaining=deadline-time.monotonic()
        if extra and remaining>0:
            cited=collector(extra,timeout=min(remaining,60),required=[])
            source_rows=dict(source_rows,**cited['snapshots'])
            paths=dict(paths,**extra)
        for purpose,path in paths.items():
            raw=source_rows.get(purpose,{})
            sid=_sid(root,path)
            source_paths[sid]=path
            state=raw.get('read_state','unavailable')
            if state=='changed':state='unavailable'
            if state=='partial':
                excerpts[sid]=copy.deepcopy(raw.get('excerpts',[]))
                # Exact excerpts remain visible, never asserted as a full read.
                body='\n'.join(e['body'] for e in raw.get('excerpts',[]))
                revision='partial:'+event_digest([raw.get('file_observation_id'),raw.get('excerpts',[])]); digest=None
            else:
                body=raw.get('body') if state=='read' else None
                revision=raw.get('revision') if state=='read' else None
                digest=hashlib.sha256(body.encode()).hexdigest() if body is not None else None
            source=dict(source_id=sid,locator=sid,revision=revision,read_state=state,observed_at=now,
                        body=body,body_sha256=digest,authority='canonical_record',facts=[])
            if purpose in ('goals_primary','goals_alias'):
                source['facts']=_goal_facts(dict(source,source_modified_at=raw.get('source_modified_at')))
            # Already-read trusted host facts, never a model self-certification.
            # Their historical dates/revisions remain unchanged on each read.
            supplied=(trusted_source_facts or {}).get(sid,[])
            if type(supplied) is not list:raise ValueError('trusted source facts must be a list')
            source['facts'].extend(copy.deepcopy(supplied))
            # Shared historical authority is one source, not conflicting copies.
            if sid in snapshots and {k:v for k,v in snapshots[sid].items() if k!='facts'}!={k:v for k,v in source.items() if k!='facts'}:
                raise ValueError('canonical source changed during full-roster pass')
            if sid in snapshots:
                known={f['fact_id'] for f in snapshots[sid]['facts']}
                snapshots[sid]['facts'].extend(f for f in source['facts'] if f['fact_id'] not in known)
            else:snapshots[sid]=source
            mapped=purpose if purpose in management.PURPOSES else 'evidence'
            if purpose=='lesson_log':mapped='evidence'
            smap.setdefault(mapped,[])
            if sid not in smap[mapped]:smap[mapped].append(sid)
        roster.append(dict(role,source_map=smap))
        source_gaps.extend(rid+':'+g for g in result.get('gaps',[]))
        access.append(dict(role_id=rid,complete=result.get('required_complete') is True,
                           source_revisions={_sid(root,paths[n.lower()]):source_rows.get(n.lower(),{}).get('revision') for n in FIVE},
                           observed_at=now))
    config=dict(schema=management.SCHEMA,surface_id=surface,host_id=host_id,scheduled_for=scheduled_for,
                required_purposes_by_kind={kind:(['charter'] if kind in ('chief','vp') else ['goals_primary','charter'])
                                           for kind in management.ROLE_KINDS},
                freshness_seconds_by_kind={},recheck_seconds=recheck_seconds,lesson_inputs=lesson_inputs or {},
                training_inputs=training_inputs or {},learning_read_aliases=learning_read_aliases or {},
                goal_selection=goal_selection or {},role_consumers=copy.deepcopy(role_consumers or {}),roster_proof=copy.deepcopy(roster_proof))
    if account_id is not None:config['account_id']=account_id
    if context_id is not None:config['context_id']=context_id
    plan=management.plan_management(roster=roster,snapshots=list(snapshots.values()),prior_receipts=list(prior_receipts),
                                  now=now,config=config,verified_training_evaluations=verified_training_evaluations)
    # Never put computed expected answers or historical A keys in a role exam.
    # This payload is management review input; knowledge answers run separately.
    public_plan=copy.deepcopy(plan)
    for row in public_plan['rows']:row.pop('expected_review',None)
    return dict(plan=plan,role_roster=roster,source_paths=source_paths,review_input=dict(plan=public_plan,sources=list(snapshots.values()),source_excerpts=excerpts),
                access=access,source_gaps=source_gaps)


def accept_management(prepared,review,*,now=None,timeout=10,collector=collect_sources):
    """Re-read source revisions before admitting durable receipts or intentions.

    A late model response cannot erase a newer owner correction. Failed reads or
    expired passes retain pending proof; they never become paid quality failures.
    """
    def pending(code):
        return dict(schema=management.SCHEMA,plan_id=prepared['plan']['plan_id'],
                    coverage=dict(prepared['plan']['coverage'],reviewed=False),accepted_review=None,
                    role_receipts=[],action_intents=[],gaps=[code],
                    grade=dict(passed=False,quality_measured=False,failure_kind='infrastructure'))
    gaps=management_source_gaps(prepared,now=now,timeout=timeout,collector=collector)
    if gaps:return pending(gaps[0])
    return management.management_payload(prepared['plan'],review)


def management_source_gaps(prepared,*,now=None,timeout=10,collector=collect_sources):
    """Fresh source readback only, without manufacturing a management review."""
    now=now or datetime.now(timezone.utc).isoformat()
    age=(management._at(now)-management._at(prepared['plan']['as_of'])).total_seconds()
    if age<0 or age>300:return ['management_pass_expired_or_future']
    if type(timeout) not in (int,float) or not 0<timeout<=60:return ['management_readback_deadline_invalid']
    deadline=time.monotonic()+timeout
    paths=list(prepared['source_paths'].items()); expected={s['source_id']:s for s in prepared['review_input']['sources']}
    for offset in range(0,len(paths),64):
        remaining=deadline-time.monotonic()
        if remaining<=0:return ['management_source_readback_deadline']
        actual=collector(dict(paths[offset:offset+64]),timeout=min(remaining,60),required=[])['snapshots']
        for sid,path in paths[offset:offset+64]:
            row=actual.get(sid,{})
            state=row.get('read_state','unavailable')
            if state=='changed':state='unavailable'
            revision=('partial:'+event_digest([row.get('file_observation_id'),row.get('excerpts',[])]) if state=='partial' else row.get('revision'))
            if state!=expected[sid]['read_state'] or revision!=expected[sid]['revision']:
                return ['management_source_changed_or_unavailable:'+sid]
    return []
