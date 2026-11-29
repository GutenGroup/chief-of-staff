"""Owner pauses target a local standing role, not a provider's unrelated work."""
import json
from pathlib import Path
import subprocess
import sys,io,contextlib
from types import SimpleNamespace
from unittest import mock
import copy
import unittest
from datetime import datetime,timezone
from test_cli_host import HostCase
import cos_activation as activation
import cos_cli_host as host
import cos_runtime as runtime
import cos_adapters as adapters


class PausePlanTests(unittest.TestCase):
    def test_reserved_chief_pause_holds_schedule_outside_requested_subset(self):
        from test_activation import SyntheticHost
        acme={'role':'Acme','title':'Acme COO','task_class':'coo_routine',
              'workspace':{'name':'Acme','projectRoot':'/fixture/acme'}}
        for roles in ([],[acme]):
            fixture=SyntheticHost('claude')
            result=activation.plan(roles,fixture.inventory(),{}, {},
                                   pauses={'Chief of Staff':{'surface':'claude','reason':'pause'}})
            self.assertIn('Chief_of_Staff',result['owner_paused'])
            self.assertFalse(any(a['kind'] in ('ensure_schedule','verify_scheduled_run') for a in result['actions']))
            self.assertFalse(any(a.get('role')=='Chief_of_Staff' for a in result['actions']))
            if roles:self.assertTrue(any(a.get('role')=='Acme' for a in result['actions']))

    def test_falsey_malformed_pause_input_cannot_authorize_native_actions(self):
        from test_activation import SyntheticHost
        roles=[{'role':'Chief_of_Staff','title':'Chief of Staff','task_class':'chief',
                'workspace':{'name':'Chief','projectRoot':'/fixture/chief'}}]
        for invalid in ([],False,0,''):
            with self.subTest(invalid=invalid):
                fixture=SyntheticHost('claude')
                result=activation.plan(roles,fixture.inventory(),{}, {},pauses=invalid)
                self.assertFalse(result['actions'])
                self.assertEqual(result['gaps'][0]['reason'],'pause_state_unreadable')
                driven=activation.drive(roles,fixture,pauses=invalid)
                self.assertFalse(driven['activated'])
                self.assertFalse(fixture.calls)
        for partial_roles in ([],[dict(roles[0],role='Acme',title='Acme COO',task_class='coo_routine')]):
            fixture=SyntheticHost('claude')
            result=activation.plan(partial_roles,fixture.inventory(),{}, {},pauses=[])
            self.assertFalse(result['actions'])

    def test_driver_continues_unpaused_roles_without_selecting_paused_chief(self):
        from test_activation import SyntheticHost
        fixture=SyntheticHost('claude');fixture.registry={'chief':{'threadId':'original-chief'},'roles':[]}
        roles=[{'role':'Chief_of_Staff','title':'Chief of Staff','task_class':'chief','workspace':{'name':'Chief','projectRoot':'/fixture/chief'}},
               {'role':'Acme','title':'Acme COO','task_class':'coo_routine','workspace':{'name':'Acme','projectRoot':'/fixture/acme'}}]
        seen=[];original=fixture.selections
        def selections(requested):
            seen.extend(r['role'] for r in requested)
            return original(requested)
        fixture.selections=selections
        result=activation.drive(roles,fixture,pauses={'Chief of Staff':{'surface':'claude','reason':'pause'}})
        self.assertFalse(result['activated'])
        self.assertEqual(fixture.registry['chief']['threadId'],'original-chief')
        self.assertEqual([r['role'] for r in fixture.registry['roles']],['Acme'])
        self.assertNotIn('Chief_of_Staff',seen)
        self.assertNotIn('ensure_schedule',fixture.calls)
    def test_paused_native_chief_preserves_identity_without_replacement_or_schedule(self):
        roles=[{'role':'Chief_of_Staff','title':'Chief of Staff','task_class':'chief',
                'workspace':{'name':'Chief','projectRoot':'/fixture/chief'}}]
        snapshot={'surface':'claude','complete':True,'capturedAt':datetime.now(timezone.utc).isoformat(),
                  'capabilities':dict.fromkeys(('createRole','dispatch','schedule','openWorkspace'),True),
                  'projects':[],'threads':[],'schedules':[]}
        pauses={'Chief of Staff':{'surface':'claude','reason':'Owner pause'}}
        result=activation.plan(roles,snapshot,{'chief':{'threadId':'original-chief'}},{},pauses=pauses)
        self.assertFalse(result['activated'])
        self.assertFalse(result['actions'])
        self.assertEqual(result['owner_paused']['Chief_of_Staff']['threadId'],'original-chief')
        self.assertEqual(result['gaps'][0]['reason'],'owner_paused')
        snapshot['surface']='codex'
        other=activation.plan(roles,snapshot,{}, {},pauses=pauses)
        self.assertTrue(any(a['kind']=='ensure_role' for a in other['actions']))

    def test_aliases_and_target_surface_are_resolved(self):
        roles=[('Chief of Staff','Chief_of_Staff','owner'),('Acme COO','Acme','vp')]
        for alias in ('Chief of Staff','Chief_of_Staff','CoS','⭐ 𝐂𝐇𝐈𝐄𝐅 𝐎𝐅 𝐒𝐓𝐀𝐅𝐅 ⭐'):
            resolved=activation.resolve_role_pauses(roles,{alias:{'surface':'claude','reason':'pause'}},surface='claude')
            self.assertIn('Chief_of_Staff',resolved)
            self.assertFalse(activation.resolve_role_pauses(roles,{alias:{'surface':'claude'}},surface='codex'))


class PauseHostTests(HostCase):
    def test_paused_claude_chief_gets_no_calls_or_new_id_but_codex_and_workers_continue(self):
        ctx=self.make(surfaces=('codex','claude'))
        host.write_json(Path(ctx.state_base('claude'))/'cos-state.json',
                        {'pauses':{'Chief of Staff':{'surface':'claude','reason':'Owner pause'}}})
        inbox=ctx.fleet/'inbox'/ctx.machine;inbox.mkdir(parents=True)
        job=inbox/'worker.md';job.write_text('class: code\nsurface: claude\nexecution_profile: native-user-config\ntask_id: allowed-worker\n')
        original=ctx.runner;attempts=[]
        def runner(argv,**kwargs):
            if 'run-jobs' in argv:
                surface=argv[argv.index('--surface')+1];attempts.append(surface)
                if surface=='claude':job.unlink()
                return subprocess.CompletedProcess(argv,0,'worker attempted','')
            return original(argv,**kwargs)
        ctx.runner=runner
        result=host.tick(ctx)
        self.assertTrue(result['surfaces']['codex']['maintenance']['ran'])
        self.assertIn('claude',attempts)
        self.assertIn('Chief_of_Staff',result['surfaces']['claude']['owner_paused'])
        _,registry=host.load_registry(ctx,'claude')
        self.assertIsNone(registry['chief'])
        claude_calls=[c for c in self.adapters.calls if c['surface']=='claude']
        self.assertFalse(any('Chief of Staff on the claude surface' in c['prompt'] for c in claude_calls))
        self.assertFalse(any('You are the Chief of Staff session' in c['prompt'] for c in claude_calls))
        direct=host.run_provider(ctx,'claude',{},'bypass-task','work',self.t,str(self.t/'answer'),role='Chief_of_Staff')
        self.assertEqual(direct['pending']['reason'],'owner_paused')

    def test_shared_state_directory_does_not_spread_surface_scoped_pause(self):
        ctx=self.make(surfaces=('codex','claude'),shared_state=True)
        host.write_json(Path(ctx.state_base('claude'))/'cos-state.json',
                        {'pauses':{'Chief of Staff':{'surface':'claude','reason':'Owner pause'}}})
        self.assertIn('Chief_of_Staff',host.owner_pauses(ctx,'claude'))
        self.assertFalse(host.owner_pauses(ctx,'codex'))
        other=copy.copy(ctx);other.state_base=lambda surface:self.t/'other-host-state'/surface
        self.assertFalse(host.owner_pauses(other,'claude'))

    def test_existing_paused_identity_is_not_replaced_or_resumed_and_old_proof_is_not_green(self):
        ctx=self.make(surfaces=('claude',))
        host.install(ctx,'claude');host.tick(ctx)
        _,before=host.load_registry(ctx,'claude');original=before['chief']['threadId']
        host.write_json(Path(ctx.state_base('claude'))/'cos-state.json',{'pauses':{'CoS':{'surface':'claude','reason':'pause'}}})
        count=len(self.adapters.calls)
        host.provision_roles(ctx,'claude',{}, {})
        run=host.run_provider(ctx,'claude',{},'new-task','work',self.t,str(self.t/'answer'),
                              role='Chief_of_Staff',session_id=original)
        self.assertEqual(run['pending']['reason'],'owner_paused')
        self.assertFalse(host.maintenance(ctx,'claude',{}, {},host.fixed_slot(ctx.clock(),1800),1800)['ran'])
        self.assertEqual(len(self.adapters.calls),count)
        self.assertEqual(host.load_registry(ctx,'claude')[1]['chief']['threadId'],original)
        self.assertFalse(host.status(ctx)['operational'])

    def test_generic_claude_worker_is_not_the_paused_standing_chief(self):
        ctx=self.make(surfaces=('codex','claude'))
        host.write_json(Path(ctx.state_base('claude'))/'cos-state.json',{'pauses':{'Chief of Staff':{'surface':'claude','reason':'pause'}}})
        config=dict(ctx.cfg,coordination_dir=str(self.t/'coord'))
        runtime.write(self.t/'config.json',config)
        runtime.write(self.t/'selection.json',{'surface':'claude','task_class':'coding','task_id':'permitted-worker',
            'selected_at':datetime.now(timezone.utc).isoformat(),
            'decision':{'status':'selected','model':'fixture','effort':'low','catalog_version':'actual'}})
        (self.t/'prompt').write_text('Explicit separate worker task')
        execution={'returncode':0,'stdout':json.dumps({'session_id':'separate-worker','result':'worker output'}),
                   'stderr':'','event_source':'actual.events','cli_accepted':True}
        cfg=SimpleNamespace(surface_state_dir=ctx.state_base)
        with mock.patch.dict(sys.modules,{'cosconfig':cfg}),mock.patch.object(adapters,'execute',return_value=execution) as execute,mock.patch.object(adapters,'observe',return_value=None),contextlib.redirect_stdout(io.StringIO()):
            runtime.main(['run','--selection',str(self.t/'selection.json'),'--coordination-config',str(self.t/'config.json'),
                '--task-id','permitted-worker','--owner-id','worker','--owner-role','Acme','--executable','fixture',
                '--prompt-file',str(self.t/'prompt'),'--cwd',str(self.t),'--output',str(self.t/'worker.json')])
        execute.assert_called_once()
        self.assertEqual(execute.call_args.args[0],'claude')
        self.assertTrue(runtime.read(self.t/'worker.json')['dispatched'])


if __name__=='__main__':unittest.main()
