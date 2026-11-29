import sys
import unittest
import tempfile
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'bin'))
import cos_activation as activation

class ActivationTests(unittest.TestCase):
    def snapshot(self):
        return {'capturedAt':datetime.now(timezone.utc).isoformat(),'complete':True,
                'surface':'codex','projects':[], 'threads':[], 'schedules':[], 'capabilities':{'createRole':True,'schedule':True,'dispatch':True,'openWorkspace':True}}

    def test_cold_start_orders_validation_before_roles_and_schedule(self):
        result = activation.plan([{'role':'Chief_of_Staff','task_class':'chief','workspace':{'name':'Chief','projectRoot':'/fixture/chief'}}], self.snapshot(), {}, {})
        self.assertEqual([a['kind'] for a in result['actions']],['ensure_workspace','validate_class','ensure_role','ensure_schedule'])
        self.assertFalse(result['activated'])
        self.assertTrue(result['actions'][2]['requiresValidatedSelection'])
        self.assertEqual(result['actions'][-1]['taskId'],'chief-of-staff:maintenance')

    def test_existing_registry_reused_no_duplicate_role(self):
        snapshot=self.snapshot(); snapshot['threads']=[{'id':'existing','archived':False,'projectId':'chief-project'}];snapshot['projects']=[{'id':'chief-project','path':'/fixture/chief'}]
        registry={'chief':{'threadId':'existing'}}
        result=activation.plan([{'role':'Chief_of_Staff','task_class':'chief','workspace':{'name':'Chief','projectRoot':'/fixture/chief'}}],snapshot,registry,{'chief':{'surface':'codex','task_class':'chief','selected_at':datetime.now(timezone.utc).isoformat(),'decision':{'status':'selected','model':'m','effort':'medium','catalog_version':'cat-test'}}})
        self.assertFalse(any(a['kind']=='ensure_role' for a in result['actions']))

    def test_duplicate_roles_fail_closed(self):
        registry={'roles':[{'role':'Acme','threadId':'a'},{'role':'Acme','threadId':'b'}]}
        result=activation.plan([{'role':'Acme','task_class':'coo_routine','workspace':{'name':'Acme','projectRoot':'/fixture/acme'}}],self.snapshot(),registry,{})
        self.assertFalse(result['actions'])
        self.assertEqual(result['gaps'][0]['reason'],'duplicate_registered_role')

    def test_status_only_selection_does_not_skip_validation(self):
        result=activation.plan([{'role':'Acme','task_class':'coo_routine','workspace':{'name':'Acme','projectRoot':'/fixture/acme'}}],self.snapshot(),{},
                               {'coo_routine':{'status':'selected'}})
        self.assertTrue(any(a['kind']=='validate_class' for a in result['actions']))

    def test_protected_model_only_choice_does_not_repeat_validation(self):
        selection={'surface':'codex','task_class':'chief','selected_at':datetime.now(timezone.utc).isoformat(),
                   'decision':{'status':'selected','model':'owner-model','effort':None,'catalog_version':'cat',
                               'owner_pick':True,'source':'owner_pick'}}
        result=activation.plan([{'role':'Chief_of_Staff','task_class':'chief','workspace':{'name':'Chief','projectRoot':'/fixture/chief'}}],
                               self.snapshot(),{}, {'chief':selection})
        self.assertFalse(any(a['kind']=='validate_class' for a in result['actions']))

    def test_missing_capability_never_claims_started(self):
        snapshot=self.snapshot();snapshot['capabilities']={}
        result=activation.plan([{'role':'Acme','task_class':'coo_routine','workspace':{'name':'Acme','projectRoot':'/fixture/acme'}}],snapshot,{}, {})
        self.assertTrue(result['gaps'])
        self.assertFalse(result['activated'])

    def test_configured_schedule_not_actual_run(self):
        snapshot=self.snapshot();snapshot['threads']=[{'id':'existing','archived':False,'projectId':'chief-project'}];snapshot['projects']=[{'id':'chief-project','path':'/fixture/chief'}]
        snapshot['schedules']=[{'taskId':'chief-of-staff:maintenance','enabled':True}]
        registry={'chief':{'threadId':'existing'}}
        result=activation.plan([{'role':'Chief_of_Staff','task_class':'chief','workspace':{'name':'Chief','projectRoot':'/fixture/chief'}}],snapshot,registry,{'chief':{'surface':'codex','task_class':'chief','selected_at':datetime.now(timezone.utc).isoformat(),'decision':{'status':'selected','model':'m','effort':'medium','catalog_version':'cat-test'}}})
        self.assertFalse(result['activated'])
        self.assertTrue(any(a['kind']=='verify_scheduled_run' for a in result['actions']))

class WorkspacePreparationTests(unittest.TestCase):
    def test_arbitrary_group_includes_all_roles_and_preserves_owner_text(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)/'Operations'
            roles=[{'role':name,'workspace':{'name':'Operations','projectRoot':str(root)}}
                   for name in ('Acme','Acme_Growth')]
            activation.prepare_workspaces(roles,'/runtime')
            target=root/'AGENTS.md'
            self.assertIn('Acme, Acme_Growth',target.read_text())
            target.write_text(target.read_text()+'\nOwner note stays.\n')
            roles.append({'role':'Admin','workspace':roles[0]['workspace']})
            activation.prepare_workspaces(roles,'/runtime')
            self.assertIn('Acme, Acme_Growth, Admin',target.read_text())
            self.assertIn('Owner note stays.',target.read_text())

    def test_existing_user_agents_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);target=root/'AGENTS.md';target.write_text('Owner instructions.\n')
            activation.prepare_workspaces([{'role':'Acme','workspace':{'name':'Acme','projectRoot':directory}}],'/runtime')
            self.assertEqual(target.read_text(),'Owner instructions.\n')

class SyntheticHost:
    """Deterministic native callback fixture, not live provider evidence."""
    def __init__(self,surface):
        self.surface=surface;self.registry={};self.threads=[];self.projects=[];self.schedules=[];self.approved=set();self.calls=[]
    def inventory(self):
        return {'surface':self.surface,'complete':True,'capturedAt':datetime.now(timezone.utc).isoformat(),
                'threads':self.threads,'projects':self.projects,'schedules':self.schedules,
                'capabilities':{'createRole':True,'dispatch':True,'schedule':True,'openWorkspace':True}}
    def read_registry(self):return self.registry
    def selections(self,roles):
        return {c:{'surface':self.surface,'task_class':c,'selected_at':datetime.now(timezone.utc).isoformat(),
                   'decision':{'status':'selected','model':'fixture-model','effort':'medium','catalog_version':'fixture'}}
                for c in self.approved}
    def execute(self,action,plan_id):
        self.calls.append(action['kind'])
        if action['kind']=='ensure_workspace':
            self.projects.append({'id':'project-'+action['name'],'path':action['projectRoot']})
        elif action['kind']=='validate_class':self.approved.add(action['taskClass'])
        elif action['kind']=='ensure_role':
            role=action['role'];identity='native-'+role
            self.threads.append({'id':identity,'archived':False,'projectId':'project-'+('Chief' if role=='Chief_of_Staff' else 'Acme')})
            value={'threadId':identity,'onboardingReportExists':True,'nativeVerification':{'source':'fixture-turn'}}
            if role=='Chief_of_Staff':self.registry['chief']=value
            else:self.registry.setdefault('roles',[]).append(dict(value,role=role))
        elif action['kind']=='ensure_schedule':
            self.schedules.append({'id':'schedule','taskId':action['taskId'],'enabled':True,'recurringSeconds':1800})
        elif action['kind']=='verify_scheduled_run':
            self.schedules[0]['lastRun']={'status':'complete','actualTurnId':'fixture-turn','selectionReceipt':'fixture-selection',
                  'modelObserved':True,'effortObserved':True,'source':'fixture-run','sharedClaimReceipt':'fixture-claim',
                  'observedAt':datetime.now(timezone.utc).isoformat()}
        return {'ok':True,'status':'complete','planId':plan_id,'source':'synthetic-host-fixture',
                'observedAt':datetime.now(timezone.utc).isoformat()}

class ActivationDriverTests(unittest.TestCase):
    def test_four_modes_callbacks_converge_without_duplicate_sessions(self):
        modes=[('claude',['claude']),('codex',['codex']),('codex',['codex','claude']),('claude',['claude','codex'])]
        roles=[{'role':'Chief_of_Staff','task_class':'chief','workspace':{'name':'Chief','projectRoot':'/fixture/chief'}},{'role':'Acme','task_class':'coo_routine','workspace':{'name':'Acme','projectRoot':'/fixture/acme'}}]
        for primary,enabled in modes:
            with self.subTest(primary=primary,enabled=enabled):
                host=SyntheticHost(primary)
                result=activation.drive(roles,host)
                self.assertTrue(result['activated'],result)
                self.assertEqual(host.calls.count('ensure_role'),2)
                self.assertEqual(host.calls.count('ensure_schedule'),1)
                before=list(host.calls)
                self.assertTrue(activation.drive(roles,host)['activated'])
                self.assertEqual(host.calls,before)

    def test_claude_operational_activation_preserves_partial_settings_audit(self):
        host=SyntheticHost('claude')
        roles=[{'role':'Chief_of_Staff','task_class':'chief','workspace':{'name':'Chief','projectRoot':'/fixture/chief'}}]
        self.assertTrue(activation.drive(roles,host)['activated'])
        run=host.schedules[0]['lastRun'];run['effortObserved']=False
        run['settingsAudit']='unverified';run['qualityVerified']=True
        result=activation.drive(roles,host)
        self.assertTrue(result['activated'])
        self.assertEqual(result['settingsAudit']['status'],'unverified')
        run['qualityVerified']=False
        self.assertFalse(activation.plan(roles,host.inventory(),host.read_registry(),host.selections(roles))['activated'])

    def test_command_success_without_readback_never_activates(self):
        host=SyntheticHost('codex')
        def no_change(action,plan_id):
            return {'ok':True,'status':'complete','planId':plan_id,'source':'fixture',
                    'observedAt':datetime.now(timezone.utc).isoformat()}
        host.execute=no_change
        result=activation.drive([{'role':'Chief_of_Staff','task_class':'chief','workspace':{'name':'Chief','projectRoot':'/fixture/chief'}}],host)
        self.assertFalse(result['activated'])
        self.assertEqual(result['gaps'][-1]['reason'],'host_action_not_verified_by_readback')

if __name__=='__main__':unittest.main()
