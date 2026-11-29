import sys
import subprocess
import os
import json
from unittest.mock import patch
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import cos_runtime as runtime
import cos_adapters as adapters

class RuntimeTests(unittest.TestCase):
    def test_execution_selection_requires_fresh_task_catalog_and_class(self):
        from datetime import datetime,timezone,timedelta
        current=datetime.now(timezone.utc)
        receipt={'task_id':'task','surface':'codex','task_class':'chief','selected_at':current.isoformat(),
                 'decision':{'status':'selected','model':'known','catalog_version':'catalog'}}
        self.assertEqual(runtime.validate_execution_selection(receipt,'task')['model'],'known')
        for selected_at in ((current-timedelta(seconds=301)).isoformat(),current.replace(tzinfo=None).isoformat(),'invalid'):
            with self.assertRaises(ValueError):runtime.validate_execution_selection(dict(receipt,selected_at=selected_at),'task',now=current)
        with self.assertRaises(ValueError):runtime.validate_execution_selection(receipt,'other')
        with self.assertRaises(ValueError):runtime.validate_execution_selection(dict(receipt,task_class=None),'task')
    def test_cli_host_forwards_supported_host_arguments(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        host=SimpleNamespace(main=Mock(return_value=2))
        arguments=['install','--surface','claude','--output','receipt.json']
        with patch.dict(sys.modules,{'cos_cli_host':host}):
            self.assertEqual(runtime.main(['cli-host']+arguments),2)
        host.main.assert_called_once_with(arguments)

    def test_missing_approval_stops_dispatch(self):
        result = runtime.selection('chief', 'codex', {}, {}, None)
        self.assertEqual(result['decision']['status'], 'gap')
        self.assertNotIn('native_dispatch', result)

    def test_nonquality_failures_cannot_escalate(self):
        result = runtime.selection('chief', 'codex', {}, {}, None, failures=[
            {'kind': 'transport', 'passed': False, 'source': 'api', 'evidence': '401'}])
        self.assertEqual(result['quality_failures'], 0)

    def test_duplicate_failure_is_one_check(self):
        failure = {'kind': 'quality_verification', 'passed': False, 'source': 'ci',
                   'evidence': 'run/123', 'task_id': 'task', 'run_id': '123'}
        result = runtime.selection('chief', 'codex', {}, {}, None, failures=[failure, dict(failure, evidence="different detail")], task_id="task")
        self.assertEqual(result['quality_failures'], 1)

    def test_other_task_cannot_escalate(self):
        failure = {'kind':'quality_verification','passed':False,'source':'ci','evidence':'log',
                   'task_id':'other','run_id':'123'}
        result = runtime.selection('chief','codex',{}, {},None,failures=[failure],task_id='current')
        self.assertEqual(result['quality_failures'],0)

    def test_one_attempt_with_multiple_checks_and_runs_is_one_failure(self):
        failure = {'kind':'quality_verification','passed':False,'source':'ci','evidence':'log',
                   'task_id':'task','attempt_id':'implementation-a','run_id':'verify-1'}
        result = runtime.selection('chief','codex',{}, {},None,
            failures=[failure,dict(failure,run_id='verify-2',check_id='another-check')],task_id='task')
        self.assertEqual(result['quality_failures'],1)
        infra = runtime.selection('chief','codex',{}, {},None,
            failures=[dict(failure,failure_class='infrastructure')],task_id='task')
        self.assertEqual(infra['quality_failures'],0)

    def test_actual_contract_routes_selection_instead_of_requested_label(self):
        policy = runtime.policy_core.load_policy()
        contract = {'schema':'assignment-contract/1','source':{'source':'job:actual','record_id':'task'},
                    'intent':'lookup','evidence_breadth':'known','judgment':'none'}
        with patch.object(runtime.policy_core,'select_task',return_value={'status':'gap','model':None}) as choose:
            result = runtime.selection('chief','codex',{},policy,{},task_id='task',assignment_contract=contract)
        self.assertEqual(result['task_class'],'simple_search')
        self.assertEqual(result['requested_class'],'chief')
        self.assertEqual(choose.call_args.args[0],'simple_search')
        self.assertEqual(result['assignment_classification']['contract_digest'],
                         runtime.policy_core.contract_digest(contract))

    def test_deterministic_replay_is_a_plan_not_model_dispatch_or_permission(self):
        policy = runtime.policy_core.load_policy()
        contract = {'schema':'assignment-contract/1','source':{'source':'job:actual','record_id':'task'},
                    'intent':'replay','replay':{'kind':'script','ref':'scripts/check.py','model_judgment':False}}
        with patch.object(runtime.policy_core,'select_task') as choose:
            result = runtime.selection(None,'codex',{},policy,None,task_id='task',assignment_contract=contract)
        choose.assert_not_called()
        self.assertEqual(result['decision']['status'],'deterministic_plan')
        self.assertFalse(result['decision']['execution_authorized'])
        self.assertNotIn('native_dispatch',result)
        with self.assertRaises(ValueError):
            runtime.validate_execution_selection(result,'task')

    def test_incomplete_contract_cannot_fall_back_to_a_title_default(self):
        with patch.object(runtime.policy_core,'select_task') as choose:
            result = runtime.selection('chief','codex',{},runtime.policy_core.load_policy(),{},
                                       task_id='task',assignment_contract={'intent':'implement'})
        choose.assert_not_called()
        self.assertEqual(result['decision']['status'],'gap')
        self.assertIsNone(result['decision']['model'])

    def test_cloud_capabilities_stay_separate(self):
        for surface in ('chatgpt', 'perplexity', 'botreeve'):
            self.assertFalse(adapters.CAPABILITIES[surface]['execute'])
            with self.assertRaises(ValueError):
                adapters.command(surface, 'unused', {'status':'selected','model':'m','effort':'low'}, 'out')

    def test_commands_preserve_user_controls(self):
        decision = {'status':'selected', 'model':'known', 'effort':'medium'}
        codex = adapters.command('codex','codex',decision,'out')
        claude = adapters.command('claude','claude',decision,'out')
        self.assertIn('model_reasoning_effort="medium"', codex)
        self.assertEqual(claude[claude.index('--effort')+1], 'medium')
        for args in (codex, claude):
            self.assertFalse(any('bypass' in a or 'ignore-user' in a or 'ephemeral' in a for a in args))

    def test_codex_prefix_selects_surface_before_config(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = home/'config.yaml'
            config.write_text('primary_surface: claude\nenabled_surfaces:\n  - claude\n  - codex\ndata_root: '+str(home/'data')+'\n')
            env = dict(os.environ, HOME=directory, COS_CONFIG=str(config))
            env.pop('COS_SURFACE', None)
            script = "import sys;sys.argv=['cos.py','codex-roster'];import cos;print(cos.C.SURFACE)"
            proc = subprocess.run([sys.executable,'-c',script], env=env,
                        cwd=str(Path(runtime.__file__).parent), capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), 'codex')

    def test_lost_claim_never_spawns(self):
        with patch.object(adapters.subprocess, 'Popen') as spawn:
            with self.assertRaises(RuntimeError):
                adapters.execute('codex','unused',{'status':'selected','model':'m','effort':'low'},
                                 'prompt','.', 'out',lease_check=lambda:False)
            spawn.assert_not_called()

    def test_absent_tier_is_not_observed_null(self):
        with tempfile.TemporaryDirectory() as directory:
            session = Path(directory)/'sessions'/'rollout-thread.jsonl'
            session.parent.mkdir()
            session.write_text(json.dumps({'type':'turn_context','timestamp':'2026-11-29T11:00:01Z',
                                'payload':{'model':'m','effort':'low'}})+'\n')
            with patch.dict(os.environ, {'CODEX_HOME':directory}):
                result = adapters.observe('codex', {'stdout':json.dumps({'type':'thread.started','thread_id':'thread'})},
                                          '2026-11-29T11:00:00Z')
            self.assertNotIn('service_tier', result)
            self.assertEqual(result['model'], 'm')

    def test_local_claim_rejects_symlink_into_synced_folder(self):
        from cos_coordination import Coordinator
        with tempfile.TemporaryDirectory() as directory:
            synced = Path(directory)/'Dropbox'/'claims'
            synced.mkdir(parents=True)
            link = Path(directory)/'local-claims'
            link.symlink_to(synced)
            coordinator = Coordinator({'primary_surface':'codex','enabled_surfaces':['codex'],
                                       'coordination_dir':str(link)})
            self.assertFalse(coordinator.status()['ok'])

    def test_selection_for_other_task_cannot_acquire(self):
        with tempfile.TemporaryDirectory() as directory:
            selected = Path(directory)/'selection.json'
            runtime.write(selected, {'task_id':'A','surface':'codex','selected_at':runtime.stamp(),
                                     'decision':{'status':'selected'}})
            with patch('cos_coordination.Coordinator.acquire') as acquire:
                with self.assertRaises(SystemExit):
                    runtime.main(['run','--selection',str(selected),'--task-id','B',
                                  '--coordination-config','unused','--owner-id','owner',
                                  '--executable','unused','--prompt-file','unused','--cwd','.',
                                  '--output',str(Path(directory)/'out')])
                acquire.assert_not_called()

    def test_legacy_compatibility_path_is_claude_with_codex_primary(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = home/'config.yaml'
            config.write_text('primary_surface: codex\nenabled_surfaces:\n  - claude\n  - codex\ndata_root: '+str(home/'data')+'\n')
            link = home/'.claude'/'chief-of-staff'
            link.parent.mkdir()
            link.symlink_to(Path(runtime.__file__).parent.parent)
            env = dict(os.environ, HOME=directory, COS_CONFIG=str(config), COS_NO_OPEN='1')
            env.pop('COS_SURFACE',None)
            process = subprocess.run([sys.executable,str(link/'bin'/'cos.py'),'sidebar'],
                                     env=env,capture_output=True,text=True)
            self.assertEqual(process.returncode,0,process.stderr)
            self.assertTrue((home/'.config'/'chief-of-staff'/'state'/'claude'/'sidebar.json').exists())
            self.assertFalse((home/'.config'/'chief-of-staff'/'state'/'codex'/'sidebar.json').exists())

    def test_new_catalog_model_is_probe_candidate_without_adoption(self):
        with tempfile.TemporaryDirectory() as directory:
            catalog=runtime.policy_core.normalize_catalog('codex',[{'id':'new-supported-model',
                                  'supported_efforts':['low']}],runtime.stamp(),'test-provider')
            path=Path(directory)/'catalog.json';output=Path(directory)/'candidates.json'
            runtime.write(path,catalog)
            runtime.main(['candidate','--surface','codex','--task-class','coding',
                          '--catalog',str(path),'--output',str(output)])
            result=runtime.read(output)
            self.assertEqual(result['candidates'][0]['model'],'new-supported-model')
            self.assertFalse(result['automatic_dispatch_allowed'])

    def test_candidate_skips_approved_preferences_and_pages_new_models(self):
        with tempfile.TemporaryDirectory() as directory:
            catalog=runtime.policy_core.normalize_catalog('codex',[{'id':m,'supported_efforts':['low']}
                         for m in ('gpt-6.1-sol','new-a','new-b')],runtime.stamp(),'fixture')
            state={'approval_schema':3,'surface':'codex','catalog_version':catalog['version'],
                   'observed_at':catalog['observed_at'],'active':[{'model':'gpt-6.1-sol','efforts':['low'],'task_class':'coding'}]}
            path=Path(directory)/'catalog.json';active=Path(directory)/'active.json';output=Path(directory)/'out.json'
            runtime.write(path,catalog);runtime.write(active,state)
            base=['candidate','--surface','codex','--task-class','coding','--catalog',str(path),
                  '--reconciliation',str(active),'--limit','1','--output',str(output)]
            runtime.main(base)
            first=runtime.read(output)
            self.assertEqual(first['candidates'][0]['model'],'new-a')
            self.assertEqual(first['next_cursor'],1)
            runtime.main(base+['--cursor','1'])
            self.assertEqual(runtime.read(output)['candidates'][0]['model'],'new-b')

    def test_explicit_model_only_pick_does_not_invent_effort(self):
        decision={'status':'selected','model':'known','effort':None,'owner_pick':True}
        codex=adapters.command('codex','codex',decision,'out')
        claude=adapters.command('claude','claude',decision,'out')
        self.assertFalse(any('model_reasoning_effort' in arg for arg in codex))
        self.assertNotIn('--effort',claude)
        self.assertNotIn(None,claude)

    def test_defect_cli_never_promotes_a_local_model_proof_file(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            config=SimpleNamespace(CONFIG={'primary_surface':'codex','enabled_surfaces':['codex']},COORDINATION=directory)
            proof=Path(directory)/'event.json';output=Path(directory)/'result.json'
            proof.write_text(json.dumps({'verified':True,'trusted_receipts':[{'passed':True}]}))
            with patch.dict(sys.modules,{'cosconfig':config}),patch.dict(os.environ,{}):
                code=runtime.main(['defects','--surface','codex','--task-id','scope','--owner-id','owner',
                                   '--claim-receipt','receipt','--event',str(proof),'--output',str(output)])
            self.assertEqual(code,2)
            result=runtime.read(output)
            self.assertFalse(result['accepted']);self.assertFalse(result['execute'])
            self.assertTrue(result['claim_retained'])
            self.assertIn('defect_readback_capability_unavailable',result['gaps'])

    def test_receipt_atomic_write(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'receipt.json'
            runtime.write(path, {'dispatched':False})
            self.assertEqual(runtime.read(path), {'dispatched':False})

if __name__ == '__main__':
    unittest.main()
