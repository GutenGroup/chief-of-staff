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
        self.verdicts=None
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
                  now=lambda:fixtures.NOW,source_check=lambda *a,**k:[])
        args.update(over)
        return host.execute_assessment(self.prepared,fixtures.RID,**args)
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


if __name__=='__main__':unittest.main()
