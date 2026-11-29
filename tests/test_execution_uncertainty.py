"""Ambiguous subprocess effects retain evidence and ownership instead of replaying."""
import contextlib
from datetime import datetime, timezone
import io
import json
import subprocess
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import cos_adapters as adapters
import cos_runtime as runtime
from cos_coordination import Coordinator
from test_cli_host import HostCase
import cos_cli_host as host


def interrupted():
    return adapters.ExecutionUncertain('timeout', {
        'returncode': -15, 'stdout': '{"type":"thread.started","thread_id":"actual-session"}\n',
        'stderr': '', 'event_source': 'actual.events', 'argv': ['provider'],
        'spawned': True, 'cli_accepted': False,'parent_exited':False})


class AdapterUncertaintyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.exe = self.root / 'provider'
        self.decision = {'status': 'selected', 'model': 'fixture', 'effort': 'low'}

    def script(self, body):
        self.exe.write_text('#!' + sys.executable + '\n' + body)
        self.exe.chmod(0o755)

    def test_real_child_writes_effect_and_identity_then_times_out(self):
        self.script('import pathlib,time\npathlib.Path("effect.txt").write_text("actual effect")\n'
                    'print(\'{"type":"thread.started","thread_id":"actual-session"}\',flush=True)\ntime.sleep(10)\n')
        with self.assertRaises(adapters.ExecutionUncertain) as caught:
            adapters.execute('codex', str(self.exe), self.decision, 'fixture', str(self.root),
                             str(self.root / 'answer'), timeout_seconds=0.3)
        result = caught.exception.execution
        self.assertTrue((self.root / 'effect.txt').is_file())
        self.assertEqual(adapters.identity('codex', result), 'actual-session')
        self.assertIn('actual-session', Path(result['event_source']).read_text())
        self.assertTrue(result['spawned'])
        self.assertTrue(result['parent_exited'])

    def test_post_exit_lease_loss_preserves_completed_output_without_acceptance(self):
        self.script('print(\'{"type":"thread.started","thread_id":"actual-session"}\',flush=True)\n')
        checks = iter([True, False])
        with self.assertRaises(adapters.ExecutionUncertain) as caught:
            adapters.execute('codex', str(self.exe), self.decision, 'fixture', str(self.root),
                             str(self.root / 'answer'), lease_check=lambda: next(checks))
        self.assertEqual(caught.exception.execution['returncode'], 0)
        self.assertEqual(adapters.identity('codex', caught.exception.execution), 'actual-session')

    def test_pre_spawn_guard_never_starts_a_child(self):
        with mock.patch.object(adapters.subprocess, 'Popen') as spawn:
            with self.assertRaises(RuntimeError) as caught:
                adapters.execute('codex', 'fixture', self.decision, '', str(self.root),
                                 str(self.root / 'answer'), lease_check=lambda: False)
        self.assertNotIsInstance(caught.exception, adapters.ExecutionUncertain)
        spawn.assert_not_called()

    def test_nonzero_exit_after_effect_is_not_proof_of_no_effects(self):
        self.script('import pathlib,sys\npathlib.Path("effect.txt").write_text("actual effect")\n'
                    'print(\'{"type":"thread.started","thread_id":"actual-session"}\',flush=True)\nsys.exit(1)\n')
        with self.assertRaises(adapters.ExecutionUncertain) as caught:
            adapters.execute('codex',str(self.exe),self.decision,'fixture',str(self.root),str(self.root/'answer'))
        self.assertTrue((self.root/'effect.txt').exists())
        self.assertEqual(caught.exception.reason,'provider_nonzero_exit')

    def test_reaped_parent_pid_is_not_signaled_again(self):
        class Reaped:
            pid=424242
            returncode=None
            def communicate(self,**_kw):
                self.returncode=0
                raise subprocess.TimeoutExpired(['fixture'],1,output=b'{"type":"thread.started","thread_id":"actual-session"}\n')
            def poll(self):return self.returncode
        with mock.patch.object(adapters.subprocess,'Popen',return_value=Reaped()),mock.patch.object(adapters.os,'killpg') as signal:
            with self.assertRaises(adapters.ExecutionUncertain) as caught:
                adapters.execute('codex','fixture',self.decision,'',str(self.root),str(self.root/'answer'),timeout_seconds=0)
        signal.assert_not_called()
        self.assertEqual(adapters.identity('codex',caught.exception.execution),'actual-session')


class RuntimeUncertaintyTests(unittest.TestCase):
    def test_pre_spawn_worker_refusal_releases_task_without_touching_standing_role(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            config={'enabled_surfaces':['codex'],'primary_surface':'codex','coordination_dir':str(root/'coord')}
            runtime.write(root/'config.json',config)
            runtime.write(root/'selection.json',{'surface':'codex','task_class':'coding','task_id':'task',
                'selected_at':datetime.now(timezone.utc).isoformat(),
                'decision':{'status':'selected','model':'fixture','effort':'low','catalog_version':'actual'}})
            (root/'prompt').write_text('fixture')
            cfg=SimpleNamespace(surface_state_dir=lambda _:str(root/'state'))
            standing=Coordinator(config).acquire(runtime.role_execution_task('Acme'),'codex','standing-coo')
            with mock.patch.dict(sys.modules,{'cosconfig':cfg}),mock.patch.object(adapters,'execute',side_effect=ValueError('pre-spawn unsupported profile')),contextlib.redirect_stdout(io.StringIO()):
                runtime.main(['run','--selection',str(root/'selection.json'),'--coordination-config',str(root/'config.json'),
                    '--task-id','task','--owner-id','owner','--owner-role','Acme','--executable','fixture',
                    '--prompt-file',str(root/'prompt'),'--cwd',folder,'--output',str(root/'result.json')])
            result=runtime.read(root/'result.json')
            self.assertFalse(result.get('claim_retained',False))
            self.assertTrue(result['release']['accepted'])
            self.assertNotIn('role_claim',result)
            self.assertTrue(Coordinator(config).acquire('task','codex','new')['execute'])
            self.assertTrue(Coordinator(config).renew(standing['task_id'],'codex','standing-coo',standing['receipt_id'])['accepted'])

    def test_runtime_retains_claim_and_returns_unknown_not_failed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = {'enabled_surfaces': ['codex'], 'primary_surface': 'codex',
                      'coordination_dir': str(root / 'coord')}
            runtime.write(root / 'config.json', config)
            runtime.write(root / 'selection.json', {'surface': 'codex', 'task_class': 'coding', 'task_id': 'task',
                'selected_at': datetime.now(timezone.utc).isoformat(),
                'decision': {'status': 'selected', 'model': 'fixture', 'effort': 'low', 'catalog_version': 'actual'}})
            (root / 'prompt').write_text('fixture')
            cfg=SimpleNamespace(surface_state_dir=lambda _:str(root/'state'))
            with mock.patch.dict(sys.modules,{'cosconfig':cfg}),mock.patch.object(adapters, 'execute', side_effect=interrupted()), contextlib.redirect_stdout(io.StringIO()):
                code = runtime.main(['run', '--selection', str(root / 'selection.json'),
                    '--coordination-config', str(root / 'config.json'), '--task-id', 'task', '--owner-id', 'owner',
                    '--executable', 'fixture', '--prompt-file', str(root / 'prompt'), '--cwd', folder,
                    '--output', str(root / 'result.json')])
            result = runtime.read(root / 'result.json')
            self.assertEqual(code, 2)
            self.assertEqual(result['status'], 'outcome-unknown')
            self.assertEqual(result['effect_outcome'], 'unknown')
            self.assertTrue(result['claim_retained'])
            self.assertEqual(result['runtime_identity']['threadId'], 'actual-session')
            self.assertNotIn('release', result)
            self.assertFalse(Coordinator(config).acquire('task', 'codex', 'another')['execute'])

    def test_unknown_worker_blocks_only_same_task_not_other_workers_or_standing_coo(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            config={'enabled_surfaces':['codex','claude'],'primary_surface':'codex','coordination_dir':str(root/'coord')}
            coordinator=Coordinator(config)
            standing=coordinator.acquire(runtime.role_execution_task('Acme'),'codex','standing-coo')
            runtime.write(root/'config.json',config);(root/'prompt').write_text('fixture')
            def run(task,error=None):
                runtime.write(root/'selection.json',{'surface':'codex','task_class':'coding','task_id':task,
                    'selected_at':datetime.now(timezone.utc).isoformat(),
                    'decision':{'status':'selected','model':'fixture','effort':'low','catalog_version':'actual'}})
                execution={'returncode':0,'stdout':'{"type":"thread.started","thread_id":"actual-B"}\n',
                           'stderr':'','event_source':'actual.events','cli_accepted':True}
                cfg=SimpleNamespace(surface_state_dir=lambda _:str(root/'state'))
                with mock.patch.dict(sys.modules,{'cosconfig':cfg}),mock.patch.object(adapters,'execute',side_effect=error,return_value=execution) as spawn,mock.patch.object(adapters,'observe',return_value=None),contextlib.redirect_stdout(io.StringIO()):
                    runtime.main(['run','--selection',str(root/'selection.json'),'--coordination-config',str(root/'config.json'),
                        '--task-id',task,'--owner-id','worker:'+task,'--owner-role','Acme','--executable','fixture',
                        '--prompt-file',str(root/'prompt'),'--cwd',folder,'--output',str(root/(task+'.json'))])
                return runtime.read(root/(task+'.json')),spawn.call_count
            unknown,calls=run('A',interrupted());self.assertEqual(calls,1)
            healthy,calls=run('B');self.assertEqual(calls,1);self.assertTrue(healthy['dispatched'])
            blocked,calls=run('A');self.assertEqual(calls,0);self.assertEqual(blocked['status'],'not_executed')
            self.assertFalse(coordinator.acquire('A','claude','other-host')['execute'])
            self.assertFalse(runtime.pending_role_uncertainty(root/'state','codex','Acme'))
            self.assertTrue(runtime.pending_worker_uncertainty(root/'state','codex','A'))
            self.assertTrue(coordinator.renew(standing['task_id'],'codex','standing-coo',standing['receipt_id'])['accepted'])
            proof={'task_id':'A','surface':'codex','role':'Acme','receipt_id':unknown['claim']['receipt_id'],
                   'evidence_kind':'execution_effects_readback','verified':True,'execution_stopped':True,
                   'source':'fixture:independent-readback','check_id':'actual-check',
                   'observed_at':datetime.now(timezone.utc).isoformat(),'resolution':'no_effects'}
            reconciled=runtime.reconcile_execution(config,root/'state','codex','Acme',proof,execution_kind='worker')
            self.assertEqual(reconciled['status'],'reconciled')
            self.assertFalse(runtime.pending_worker_uncertainty(root/'state','codex','A'))
            self.assertTrue(coordinator.renew(standing['task_id'],'codex','standing-coo',standing['receipt_id'])['accepted'])


class HostUncertaintyTests(HostCase):
    def test_unavailable_quality_checker_after_execution_cannot_release_as_complete(self):
        ctx=self.make(surfaces=('codex',));host.tick(ctx)
        catalog,active,_=host.ensure_catalog(ctx,'codex')
        selected=host.select(ctx,'codex','coo_routine','checker-gap',catalog,active)
        def unavailable(answer):raise OSError('readback unavailable')
        result=host.run_provider(ctx,'codex',selected['decision'],'checker-gap','work',self.t,str(self.t/'answer'),
                                 role='Acme',check=unavailable)
        self.assertEqual(result['status'],'outcome-unknown')
        self.assertTrue(result['claim_retained'])
        self.assertFalse(ctx.coordinator.acquire('checker-gap','claude','another')['execute'])

    def test_failed_quality_after_a_normal_role_effect_holds_claims_and_blocks_replay(self):
        ctx=self.make(surfaces=('codex',));host.tick(ctx)
        catalog,active,_=host.ensure_catalog(ctx,'codex')
        selected=host.select(ctx,'codex','coo_routine','quality-effect',catalog,active)
        original=ctx.adapters.execute;effect=self.t/'actual-effect'
        calls=[]
        def execute(*args,**kwargs):
            calls.append(True);effect.write_text('effect happened')
            return original(*args,**kwargs)
        with mock.patch.object(ctx.adapters,'execute',side_effect=execute):
            first=host.run_provider(ctx,'codex',selected['decision'],'quality-effect','work',self.t,str(self.t/'answer'),
                                    role='Acme',check=lambda answer:{'passed':False,'checks':{'result_wrong':False}})
            second=host.run_provider(ctx,'codex',selected['decision'],'new-attempt','work',self.t,str(self.t/'answer2'),role='Acme')
        self.assertEqual(effect.read_text(),'effect happened')
        self.assertEqual(first['status'],'outcome-unknown')
        self.assertFalse(first['quality']['passed']);self.assertTrue(first['claim_retained'])
        self.assertEqual(second['status'],'not_executed');self.assertEqual(len(calls),1)
        self.assertFalse(ctx.coordinator.acquire('quality-effect','claude','another')['execute'])

    def test_prior_resume_identity_is_preserved_but_not_fabricated_as_observed(self):
        ctx=self.make(surfaces=('codex',));host.tick(ctx)
        catalog,active,_=host.ensure_catalog(ctx,'codex')
        chosen=host.select(ctx,'codex','coo_routine','wake-old',catalog,active)
        error=interrupted();error.execution['stdout']=''
        with mock.patch.object(ctx.adapters,'execute',side_effect=error):
            result=host.run_provider(ctx,'codex',chosen['decision'],'wake-old','work',self.t,
                                     str(self.t/'answer'),role='Acme',session_id='prior-registered-session')
        self.assertEqual(result['identity'],'prior-registered-session')
        self.assertFalse(result['identity_observed'])
        self.assertEqual(result['known_resume_id'],'prior-registered-session')

    def test_changed_task_and_fingerprint_cannot_bypass_pending_role(self):
        ctx = self.make(surfaces=('codex',))
        host.tick(ctx)
        catalog, active, _ = host.ensure_catalog(ctx, 'codex')
        selected = host.select(ctx, 'codex', 'coo_routine', 'wake-old', catalog, active)
        with mock.patch.object(ctx.adapters, 'execute', side_effect=interrupted()) as execute:
            first = host.run_provider(ctx, 'codex', selected['decision'], 'wake-old', 'work', self.t,
                                      str(self.t / 'answer'), role='Acme')
            second = host.run_provider(ctx, 'codex', selected['decision'], 'wake-new', 'changed work', self.t,
                                       str(self.t / 'answer-new'), role='Acme')
        self.assertEqual(first['status'], 'outcome-unknown')
        self.assertTrue(first['claim_retained'])
        self.assertEqual(second['status'], 'not_executed')
        self.assertTrue(runtime.pending_role_uncertainty(ctx.state_base('codex'), 'codex', 'Acme'))
        self.assertEqual(execute.call_count, 1)
        self.assertFalse(ctx.coordinator.acquire('wake-old', 'codex', 'another')['execute'])

    def test_shared_role_gate_blocks_other_surface_even_without_local_marker(self):
        ctx = self.make(surfaces=('codex','claude'))
        host.tick(ctx)
        catalog, active, _ = host.ensure_catalog(ctx, 'codex')
        chosen = host.select(ctx,'codex','coo_routine','wake-old',catalog,active)
        with mock.patch.object(ctx.adapters,'execute',side_effect=interrupted()):
            first=host.run_provider(ctx,'codex',chosen['decision'],'wake-old','work',self.t,
                                    str(self.t/'answer'),role='Acme')
        Path(first['uncertainty_source']).unlink()  # another host has no local marker
        other=ctx.coordinator.acquire(runtime.role_execution_task('Acme'),'claude','different-host')
        self.assertFalse(other['execute'])

    def test_only_matching_fresh_readback_can_release_task_and_role_gate(self):
        ctx=self.make(surfaces=('codex',))
        host.tick(ctx)
        catalog,active,_=host.ensure_catalog(ctx,'codex')
        chosen=host.select(ctx,'codex','coo_routine','wake-old',catalog,active)
        with mock.patch.object(ctx.adapters,'execute',side_effect=interrupted()):
            first=host.run_provider(ctx,'codex',chosen['decision'],'wake-old','work',self.t,
                                    str(self.t/'answer'),role='Acme')
        proof={'task_id':'wake-old','surface':'codex','role':'Acme','receipt_id':first['claim']['receipt_id'],
               'evidence_kind':'execution_effects_readback','verified':True,'execution_stopped':True,'source':'fixture:independent-readback',
               'check_id':'actual-check','observed_at':datetime.now(timezone.utc).isoformat(),'resolution':'no_effects'}
        for patch in ({'verified':False},{'execution_stopped':False},{'execution_stopped':None},
                      {'receipt_id':'different'},{'surface':'claude'},
                      {'observed_at':'2000-01-01T00:00:00Z'},{'source':''}):
            with self.assertRaises(ValueError):
                runtime.reconcile_execution(ctx.cfg,ctx.state_base('codex'),'codex','Acme',dict(proof,**patch))
        config=dict(ctx.cfg,coordination_dir=str(self.t/'coord'))
        result=runtime.reconcile_execution(config,ctx.state_base('codex'),'codex','Acme',proof)
        self.assertEqual(result['status'],'reconciled')
        self.assertFalse(runtime.pending_role_uncertainty(ctx.state_base('codex'),'codex','Acme'))
        new_gate=ctx.coordinator.acquire(runtime.role_execution_task('Acme'),'codex','new')
        self.assertTrue(new_gate['execute'])
        new_task=ctx.coordinator.acquire('wake-old','codex','new')
        self.assertTrue(new_task['execute'])
        again=runtime.reconcile_execution(config,ctx.state_base('codex'),'codex','Acme',proof)
        self.assertEqual(again['status'],'already-reconciled')
        self.assertTrue(ctx.coordinator.renew(new_gate['task_id'],'codex','new',new_gate['receipt_id'])['accepted'])
        with self.assertRaises(ValueError):
            runtime.reconcile_execution(config,ctx.state_base('codex'),'codex','Acme',dict(proof,surface='claude'))
        ctx.coordinator.release(new_task['task_id'],'codex','new',new_task['receipt_id'],outcome='failed')
        ctx.coordinator.release(new_gate['task_id'],'codex','new',new_gate['receipt_id'],outcome='released')
        with mock.patch.object(ctx.adapters,'execute',side_effect=interrupted()):
            newer=host.run_provider(ctx,'codex',chosen['decision'],'wake-old','explicitly reconciled retry',self.t,
                                    str(self.t/'answer-retry'),role='Acme')
        next_proof=dict(proof,receipt_id=newer['claim']['receipt_id'],observed_at=datetime.now(timezone.utc).isoformat())
        self.assertEqual(runtime.reconcile_execution(config,ctx.state_base('codex'),'codex','Acme',next_proof)['status'],'reconciled')
        archives=list(runtime.role_uncertainty_path(ctx.state_base('codex'),'codex','Acme').glob('*.reconciled-*'))
        self.assertEqual(len(archives),2)


if __name__ == '__main__':
    unittest.main()
