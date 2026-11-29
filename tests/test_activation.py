import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'bin'))
import cos_activation as activation

class ActivationTests(unittest.TestCase):
    def snapshot(self):
        return {'capturedAt':datetime.now(timezone.utc).isoformat(),'complete':True,
                'surface':'codex','threads':[], 'schedules':[], 'capabilities':{'createRole':True,'schedule':True,'dispatch':True}}

    def test_cold_start_orders_validation_before_roles_and_schedule(self):
        result = activation.plan([{'role':'Chief_of_Staff','task_class':'chief'}], self.snapshot(), {}, {})
        self.assertEqual([a['kind'] for a in result['actions']],['validate_class','ensure_role','ensure_schedule'])
        self.assertFalse(result['activated'])
        self.assertTrue(result['actions'][1]['requiresValidatedSelection'])
        self.assertEqual(result['actions'][-1]['taskId'],'chief-of-staff:maintenance')

    def test_existing_registry_reused_no_duplicate_role(self):
        snapshot=self.snapshot(); snapshot['threads']=[{'id':'existing','archived':False}]
        registry={'chief':{'threadId':'existing'}}
        result=activation.plan([{'role':'Chief_of_Staff','task_class':'chief'}],snapshot,registry,{'chief':{'surface':'codex','task_class':'chief','selected_at':datetime.now(timezone.utc).isoformat(),'decision':{'status':'selected','model':'m','effort':'medium','catalog_version':'cat-test'}}})
        self.assertFalse(any(a['kind']=='ensure_role' for a in result['actions']))

    def test_duplicate_roles_fail_closed(self):
        registry={'roles':[{'role':'Acme','threadId':'a'},{'role':'Acme','threadId':'b'}]}
        result=activation.plan([{'role':'Acme','task_class':'coo_routine'}],self.snapshot(),registry,{})
        self.assertFalse(result['actions'])
        self.assertEqual(result['gaps'][0]['reason'],'duplicate_registered_role')

    def test_status_only_selection_does_not_skip_validation(self):
        result=activation.plan([{'role':'Acme','task_class':'coo_routine'}],self.snapshot(),{},
                               {'coo_routine':{'status':'selected'}})
        self.assertTrue(any(a['kind']=='validate_class' for a in result['actions']))

    def test_missing_capability_never_claims_started(self):
        snapshot=self.snapshot();snapshot['capabilities']={}
        result=activation.plan([{'role':'Acme','task_class':'coo_routine'}],snapshot,{}, {})
        self.assertTrue(result['gaps'])
        self.assertFalse(result['activated'])

    def test_configured_schedule_not_actual_run(self):
        snapshot=self.snapshot();snapshot['threads']=[{'id':'existing','archived':False}]
        snapshot['schedules']=[{'taskId':'chief-of-staff:maintenance','enabled':True}]
        registry={'chief':{'threadId':'existing'}}
        result=activation.plan([{'role':'Chief_of_Staff','task_class':'chief'}],snapshot,registry,{'chief':{'surface':'codex','task_class':'chief','selected_at':datetime.now(timezone.utc).isoformat(),'decision':{'status':'selected','model':'m','effort':'medium','catalog_version':'cat-test'}}})
        self.assertFalse(result['activated'])
        self.assertTrue(any(a['kind']=='verify_scheduled_run' for a in result['actions']))

if __name__=='__main__':unittest.main()
