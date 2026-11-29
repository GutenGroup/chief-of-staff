"""Normal host source collection and graded receipts; providers are scripted here."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'bin'))
import cos_management_host as host

NOW='2026-11-29T20:00:00Z'
class HostTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.roles=[dict(role_id=role,kind=kind,parent_role_id=None,enabled=True,surfaces=['codex']) for role,kind in [('Chief_of_Staff','chief'),('Acme','coo')]]
        self.bindings={}
        for row in self.roles:
            folder=self.root/'Context'/row['role_id'];(folder/'coo').mkdir(parents=True)
            (folder/'GOALS.md').write_text('# Goals\n## Goal 1: Ship the measured export\n- Measure: verified exports\n- Target: five verified exports\n')
            (folder/'COO_CHARTER.md').write_text('# Charter\nProtect owner approvals.\n')
            for name in ('PERSONA','PLAYBOOK','LESSONS','SCORECARD'):
                (folder/'coo'/(name+'.md')).write_text('# '+name+'\n- CHECK safe | since 2026-01-01 | forbid /unsafe/ | preserve approval\n')
            (folder/'coo/KNOWLEDGE.md').write_text('# Existing role questions\n'+'\n'.join('- Q%d: What is authority rule %d? || A: Protect owner approvals. || SRC: Context/%s/COO_CHARTER.md || QUOTE: "Protect owner approvals."'%(n,n,row['role_id']) for n in range(1,6)))
        for p in self.root.rglob('*.md'):os.utime(p,(1795978800,1795978800))
    def prepare(self,**over):
        kw=dict(root=self.root,roles=self.roles,bindings=self.bindings,surface='codex',host_id='host-1',now=NOW,scheduled_for=NOW,account_id='account-1',context_id='actual-context',roster_proof=dict(revision='actual-complete-registry',complete=True,expected_role_ids=[r['role_id'] for r in self.roles]))
        kw.update(over);return host.prepare_management(**kw)
    def test_every_role_existing_five_files_and_own_questions_are_loaded(self):
        result=self.prepare()
        self.assertEqual(len(result['plan']['rows']),2)
        self.assertTrue(all(r['complete'] for r in result['access']))
        for row in result['plan']['rows']:
            self.assertEqual(len(row['training']['questions']),5)
            self.assertNotEqual(row['training']['state'],'assessed')
        self.assertNotIn('expected_review',json.dumps(result['review_input']['plan']))
        self.assertTrue(result['plan']['coverage']['complete'])
    def test_historical_goal_and_training_binding_outranks_scaffold(self):
        target=self.root/'Context/Historical';target.mkdir()
        (target/'GOALS.md').write_text('## Goal 1: Real historical objective\n- Target: verified historical result\n')
        os.utime(target/'GOALS.md',(1795978800,1795978800))
        self.bindings['Acme']={'goals_primary':'Context/Historical/GOALS.md'}
        result=self.prepare()
        row=next(r for r in result['plan']['rows'] if r['role_id']=='Acme')
        self.assertEqual(row['expected_review']['goal_source_id'],'Context/Historical/GOALS.md')
    def test_graded_review_receipts_are_not_effect_or_training_certificates(self):
        result=self.prepare()
        # Scripted exact management reply tests transport only, never a real model claim.
        answer=dict(schema=2,plan_id=result['plan']['plan_id'],roles=[copy.deepcopy(r['expected_review']) for r in result['plan']['rows']])
        accepted=host.accept_management(result,answer,now=NOW)
        self.assertEqual(len(accepted['role_receipts']),2)
        self.assertTrue(accepted['coverage']['reviewed'])
        self.assertTrue(all(i['requires_host_authority'] for i in accepted['action_intents']))
        answer['roles'].pop()
        self.assertFalse(host.accept_management(result,answer,now=NOW)['coverage']['reviewed'])
    def test_missing_training_source_remains_gap_not_pass(self):
        (self.root/'Context/Acme/coo/PERSONA.md').unlink()
        result=self.prepare();row=next(r for r in result['plan']['rows'] if r['role_id']=='Acme')
        self.assertEqual(row['training']['state'],'gap')
        self.assertFalse(next(r for r in result['access'] if r['role_id']=='Acme')['complete'])

    def test_chief_charter_is_its_mandate_without_taking_a_project_goal(self):
        (self.root/'Context/Chief_of_Staff/GOALS.md').unlink()
        result=self.prepare();rows={r['role_id']:r for r in result['plan']['rows']}
        self.assertEqual(rows['Chief_of_Staff']['mode'],'review_due')
        self.assertIsNone(rows['Chief_of_Staff']['expected_review']['goal_source_id'])
        self.assertEqual(rows['Chief_of_Staff']['expected_review']['goal_status'],'unknown')
        self.assertEqual(rows['Acme']['expected_review']['goal_source_id'],'Context/Acme/GOALS.md')
        (self.root/'Context/Acme/GOALS.md').unlink()
        rows={r['role_id']:r for r in self.prepare()['plan']['rows']}
        self.assertEqual(rows['Chief_of_Staff']['mode'],'review_due')
        self.assertEqual(rows['Acme']['mode'],'gap')

    def test_supplied_rows_alone_do_not_prove_complete_roster(self):
        result=self.prepare(roster_proof=None)
        self.assertFalse(result['plan']['coverage']['complete'])
        self.assertIn('roster_proof_missing',result['plan']['coverage']['gap_codes'])

    def test_owner_source_change_during_review_cannot_be_accepted(self):
        result=self.prepare()
        answer=dict(schema=2,plan_id=result['plan']['plan_id'],roles=[copy.deepcopy(r['expected_review']) for r in result['plan']['rows']])
        (self.root/'Context/Acme/GOALS.md').write_text('## Goal 1: Changed owner objective\n- Target: Changed verified result\n')
        accepted=host.accept_management(result,answer,now=NOW)
        self.assertFalse(accepted.get('coverage',{}).get('reviewed',False))
        self.assertEqual(accepted['action_intents'],[])
