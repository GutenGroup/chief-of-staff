"""Scripted execution boundary checks, not actual provider assessment evidence."""
import copy
import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'bin'))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import cos_training_host as host
import test_role_training as fixtures
import test_management as management


class ExecutionTest(unittest.TestCase):
    def setUp(self):
        world=fixtures.custom_world()
        self.prepared=dict(plan=management.plan_of(world),role_roster=world['roster'],
                           review_input=dict(sources=list(world['snaps'].values())))
        self.meta=fixtures.prepared(world)['metadata'];self.calls=[];self.raw=[]
        self.verdicts=None;self.checkpoint=None
    def select(self,task_class,task_id):
        return dict(status='selected',model='source-model' if task_class=='simple_search' else 'checker-model',task_class=task_class)
    def execute(self,decision,task,prompt,session,role,check):
        self.calls.append((task,session,role))
        answer=(fixtures.answers_text(self.meta) if role else fixtures.checker_text(self.meta,self.verdicts))
        self.assertTrue(check(answer)['passed'])
        return dict(status='complete',identity=session or 'actual-check-session',answer=answer,
                    identity_observed=True,audit=dict(fields=dict(model='match')),
                    observed=fixtures.obs(model=decision['model'],at=fixtures.NOW))
    def persist(self,raw):
        self.raw.append(copy.deepcopy(raw))
        return dict(source_id='actual-raw-proof',revision='proof-content-digest')
    def run_assessment(self,**over):
        args=dict(surface='s1',select=self.select,execute=self.execute,persist=self.persist,
                  now=lambda:fixtures.NOW,source_check=lambda *a,**k:[],
                  load_checkpoint=lambda task:copy.deepcopy(self.checkpoint),save_checkpoint=self.save_checkpoint)
        args.update(over)
        return host.execute_assessment(self.prepared,fixtures.RID,**args)
    def save_checkpoint(self,task,value):
        self.checkpoint=copy.deepcopy(value);return True
    def test_actual_role_session_and_distinct_checker_bind_existing_questions(self):
        result=self.run_assessment()
        self.assertEqual(result['status'],'assessed',result)
        self.assertEqual(self.calls[0][1],management.CONSUMER['context_id'])
        self.assertEqual(self.calls[0][2],fixtures.RID)
        self.assertIsNone(self.calls[1][1]);self.assertIsNone(self.calls[1][2])
        self.assertEqual(result['evaluation']['consumer'],management.CONSUMER)
        self.assertEqual(len(self.raw),1)
        self.assertNotIn('application_evidence_id',result['evaluation'])
    def test_unbound_role_does_not_select_or_execute(self):
        next(r for r in self.prepared['plan']['rows'] if r['role_id']==fixtures.RID)['training']['consumer']=None
        result=self.run_assessment(select=lambda *a:self.fail('must not select'))
        self.assertEqual(result['status'],'pending');self.assertEqual(self.calls,[])
    def test_changed_authority_after_answer_stops_before_checker(self):
        count=[0]
        def current(*a,**k):
            count[0]+=1
            return ['source_changed'] if count[0]>1 else []
        result=self.run_assessment(source_check=current)
        self.assertEqual(result['gaps'],['source_changed'])
        self.assertEqual(len(self.calls),1);self.assertEqual(self.raw,[])
    def test_semantic_failure_is_durable_failure_not_a_structural_pass(self):
        self.verdicts={q['question_id']:'wrong' for q in self.meta['questions']}
        result=self.run_assessment()
        self.assertEqual(result['status'],'assessment_failed')
        self.assertTrue(all(v=='wrong' for v in result['evaluation']['verdicts'].values()))
    def test_same_selected_model_refuses_before_paid_execution(self):
        result=self.run_assessment(select=lambda *a:dict(status='selected',model='same'))
        self.assertIn('independent_checker_model_unavailable',result['gaps'])
        self.assertEqual(self.calls,[])

    def test_missing_or_malformed_identity_observation_never_admits(self):
        real=self.execute
        for flag in (None,False,'requested',1,'missing'):
            with self.subTest(flag=flag):
                self.checkpoint=None
                def weak(*args):
                    result=real(*args)
                    if flag=='missing':result.pop('identity_observed')
                    else:result['identity_observed']=flag
                    return result
                result=self.run_assessment(execute=weak)
                self.assertEqual(result['status'],'pending')
                self.assertIn('actual_assessment_observation_missing',result['gaps'])

    def test_checker_preflight_retry_reuses_actual_completed_answer(self):
        real=self.execute
        def refused(decision,task,prompt,session,role,check):
            return real(decision,task,prompt,session,role,check) if role else dict(status='not_executed',pending='binary unavailable')
        first=self.run_assessment(execute=refused)
        self.assertEqual(first['status'],'pending')
        self.assertEqual(self.checkpoint['phase'],'answer_complete')
        second=self.run_assessment()
        self.assertEqual(second['status'],'assessed',second)
        self.assertEqual(sum(role is not None for task,session,role in self.calls),1)

    def test_unknown_checker_phase_never_replays_under_a_new_attempt(self):
        real=self.execute
        def uncertain(decision,task,prompt,session,role,check):
            return real(decision,task,prompt,session,role,check) if role else dict(status='outcome-unknown',claim_retained=True)
        self.run_assessment(execute=uncertain)
        count=len(self.calls)
        result=self.run_assessment(execute=lambda *a:self.fail('unknown execution must not replay'))
        self.assertIn('assessment_started_phase_requires_readback',result['gaps'])
        self.assertEqual(len(self.calls),count)

    def test_admitted_history_rechecks_without_provider_or_new_observed_time(self):
        first=self.run_assessment();count=len(self.calls)
        second=self.run_assessment(execute=lambda *a:self.fail('no provider replay'),select=lambda *a:self.fail('no idle class probe'))
        self.assertEqual(second['status'],'assessed',second)
        self.assertEqual(second['evaluation'],first['evaluation'])
        self.assertEqual(len(self.calls),count)

    def test_missing_or_unknown_checkpoint_ack_prevents_spawn(self):
        result=self.run_assessment(save_checkpoint=lambda *a:'true',execute=lambda *a:self.fail('must not spawn'))
        self.assertIn('assessment_checkpoint_commit_unknown',result['gaps'])
        result=self.run_assessment(load_checkpoint=None,execute=lambda *a:self.fail('must not spawn'))
        self.assertIn('assessment_checkpoint_adapter_unavailable',result['gaps'])

    def test_lost_start_ack_preserves_started_record_and_never_spawns(self):
        def lost(task,value):
            self.save_checkpoint(task,value)
            return False
        first=self.run_assessment(save_checkpoint=lost,execute=lambda *a:self.fail('unknown start ack'))
        self.assertIn('assessment_checkpoint_commit_unknown',first['gaps'])
        self.assertEqual(self.checkpoint['phase'],'answer_started')
        second=self.run_assessment(execute=lambda *a:self.fail('must not replay started record'))
        self.assertIn('assessment_started_phase_requires_readback',second['gaps'])

    def test_publication_retry_reuses_identical_raw_proof_and_historical_times(self):
        attempted=[]
        def uncertain(raw):
            attempted.append(copy.deepcopy(raw))
            raise OSError('ack lost after write')
        first=self.run_assessment(persist=uncertain)
        self.assertIn('assessment_evidence_publication_pending',first['gaps'])
        self.assertEqual(self.checkpoint['phase'],'checker_complete')
        second=self.run_assessment(now=lambda:'2026-03-10T09:33:00Z',
            execute=lambda *a:self.fail('no provider replay'),select=lambda *a:self.fail('no new selection'))
        self.assertEqual(second['status'],'assessed',second)
        self.assertEqual(self.raw[-1],attempted[0])
        self.assertEqual(second['evaluation']['checker']['observed_at'],fixtures.NOW)

    def test_crash_after_checker_start_is_held_even_without_a_result(self):
        real=self.execute
        def crashed(decision,task,prompt,session,role,check):
            if role:return real(decision,task,prompt,session,role,check)
            raise RuntimeError('post-spawn interruption')
        first=self.run_assessment(execute=crashed)
        self.assertIn('assessment_checker_execution_unknown',first['gaps'])
        self.assertEqual(self.checkpoint['phase'],'checker_started')
        second=self.run_assessment(execute=lambda *a:self.fail('must not replay'))
        self.assertIn('assessment_started_phase_requires_readback',second['gaps'])


if __name__=='__main__':unittest.main()
