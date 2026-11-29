"""Execution boundary for the existing role questions; no new quiz or lesson store.

The caller supplies authenticated provider executions and an actual role consumer.
Stored historical assessment evidence never certifies practical lesson application.
"""
import cos_role_training as training
from cos_learning import event_digest
from cos_management_host import management_source_gaps


def _observation(run,surface):
    observed=run.get('observed') or {}
    if (run.get('identity_observed') is False or not run.get('identity')
        or run.get('audit',{}).get('fields',{}).get('model')!='match'
        or observed.get('evidence_kind')!='runtime_observation'):return None
    return dict(surface=surface,model=observed.get('model'),execution_id=run['identity'],
                observed_at=observed.get('observed_at'),source=observed.get('source'),
                evidence_kind='runtime_observation')


def prepare_assessment(prepared,role_id):
    rows=[r for r in prepared['plan']['rows'] if r['role_id']==role_id]
    roster=[r for r in prepared['role_roster'] if r['role_id']==role_id]
    if len(rows)!=1 or len(roster)!=1:return {'prompt':None,'metadata':None,'gaps':['role_binding_unresolved']}
    return training.prepare_role_assessment(role_id=role_id,consumer=rows[0]['training'].get('consumer'),
        training=rows[0]['training'],source_map=roster[0]['source_map'],snapshots=prepared['review_input']['sources'])


def execute_assessment(prepared,role_id,*,surface,select,execute,persist,now,source_check=management_source_gaps):
    """Run one actual role answer and a distinct approved checker, then admit evidence.

    select(class,task) returns a normal validated decision; execute receives only
    those decisions. persist(raw) must durably write raw evidence and return its
    actual {source_id,revision}; no model response supplies that authority.
    The installed host owns task/role claims, renewals and uncertainty handling.
    """
    out={'role_id':role_id,'status':'pending','gaps':[],'training_input':None,'evaluation':None}
    case=prepare_assessment(prepared,role_id)
    if not case['metadata']:
        return dict(out,gaps=case['gaps'])
    meta=case['metadata'];consumer=meta['consumer']
    if consumer['surface_id']!=surface:return dict(out,gaps=['role_surface_mismatch'])
    gaps=source_check(prepared,now=now())
    if gaps:return dict(out,gaps=gaps)
    key=event_digest([role_id,consumer,meta['assessment_id']])
    task='chief-of-staff:role-assessment:'+key
    answer_selection=select('simple_search',task+':answer')
    checker_selection=select('verification',task+':check')
    if (not answer_selection or not checker_selection
        or answer_selection.get('status')!='selected' or checker_selection.get('status')!='selected'):
        return dict(out,gaps=['assessment_class_not_validated'])
    # Actual observations are checked again after execution; this avoids paying
    # for a checker already known to be the same canonical selected model.
    if answer_selection.get('model')==checker_selection.get('model'):
        return dict(out,gaps=['independent_checker_model_unavailable'])
    read=dict(receipt_id='derived-read:'+event_digest([consumer,meta['read_revisions'],now()]),role_id=role_id,
              consumer=consumer,read_at=now(),source_revisions=dict(meta['source_revisions']))
    read['source_revisions'][meta['scorecard_source_id']]=meta['read_revisions'][meta['scorecard_source_id']]
    answer=execute(answer_selection,task+':answer',case['prompt'],consumer['context_id'],role_id,
                   lambda text:dict(passed=training.grade_role_answers(meta,text)['ready_for_independent_check'],
                                    quality_measured=False,scope='answer_structure_only'))
    out['answer_run']=answer
    if answer.get('status') not in ('complete','executed-unverified'):
        return dict(out,gaps=['assessment_answer_execution_pending'])
    if answer.get('identity')!=consumer['context_id']:
        return dict(out,gaps=['assessment_role_session_mismatch'])
    graded=training.grade_role_answers(meta,answer.get('answer'))
    if not graded['ready_for_independent_check']:return dict(out,gaps=graded['gaps'])
    gaps=source_check(prepared,now=now())
    if gaps:return dict(out,gaps=gaps)
    check=training.prepare_role_check(meta,graded['answers'])
    if not check['prompt']:return dict(out,gaps=check['gaps'])
    def check_format(text):
        errors=set()
        try:valid=training._checker_verdicts(meta,text,errors) is not None
        except training.INPUT_ERRORS:valid=False
        return dict(passed=valid,quality_measured=False,scope='checker_structure_only')
    checked=execute(checker_selection,task+':check',check['prompt'],None,None,check_format)
    out['checker_run']=checked
    if checked.get('status') not in ('complete','executed-unverified'):
        return dict(out,gaps=['assessment_checker_execution_pending'])
    gaps=source_check(prepared,now=now())
    if gaps:return dict(out,gaps=gaps)
    observed_answer=_observation(answer,surface);observed_checker=_observation(checked,surface)
    if not observed_answer or not observed_checker:return dict(out,gaps=['actual_assessment_observation_missing'])
    raw=dict(role_id=role_id,consumer=consumer,metadata=meta,answers=graded['answers'],read_receipt=read,
             answer_run=answer,checker_run=checked,observed_answer=observed_answer,observed_checker=observed_checker,
             admitted_at=now())
    try:source=persist(raw)
    except Exception:return dict(out,gaps=['assessment_evidence_publication_pending'])
    admitted=training.admit_role_evaluation(meta,graded['answers'],checked['answer'],
        answerer_observation=observed_answer,checker_observation=observed_checker,
        receipt_source=source,read_receipt=read,now=raw['admitted_at'])
    if not admitted['receipt']:return dict(out,gaps=admitted['gaps'],raw_source=source)
    evaluation=admitted['receipt']
    # A genuine wrong semantic verdict is durable failure evidence, not a retry
    # request or a structural pass promoted into knowledge.
    state='assessed' if all(v=='correct' for v in evaluation['verdicts'].values()) else 'assessment_failed'
    return dict(out,status=state,evaluation=evaluation,raw_source=source,
                training_input=dict(assessment_id=meta['assessment_id'],read_receipt=read,answers=graded['answers'],
                                    evaluation=evaluation['receipt_id']))
