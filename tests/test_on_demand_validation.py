"""Requested-only validation; no unrequested model calls or implicit dispatch."""
import sys
import importlib.util
from unittest import mock
import unittest
from pathlib import Path
from test_cli_host import HostCase
import cos_cli_host as host

HAS_PROBES=bool(importlib.util.find_spec('cos_class_probes') and importlib.util.find_spec('test_class_probes'))


class OnDemandValidationTests(HostCase):
    def downgrade_startup_receipts(self,ctx,surface):
        paths=[host.catalog_paths(ctx,surface)[2]]
        paths.extend((ctx.fleet/'model-validations'/surface).glob('*.json'))
        for path in paths:
            data=host.read_json(path)
            rows=data if isinstance(data,list) else [data]
            for row in rows:row.pop('startup_contract',None)
            host.write_json(path,rows if isinstance(data,list) else rows[0])

    def test_obsolete_generated_startup_approval_really_reruns(self):
        ctx=self.make(surfaces=('codex',))
        with mock.patch.object(host,'STARTUP_CONTRACT','startup-legacy'):
            first=host.ensure_validated_class(ctx,'codex','verification','first')
        self.assertEqual(first['status'],'selected')
        self.downgrade_startup_receipts(ctx,'codex')
        before=len(self.adapters.calls)
        again=host.ensure_validated_class(ctx,'codex','verification','after-upgrade')
        self.assertEqual(again['status'],'selected',again)
        self.assertEqual(len(self.adapters.calls),before+1)
        self.assertEqual(again['validation']['startup_contract'],host.STARTUP_CONTRACT)
        self.assertNotEqual(first['validation']['task_id'],again['validation']['task_id'])

    def test_current_external_quality_evidence_survives_startup_migration(self):
        ctx=self.make(surfaces=('codex',))
        first=host.ensure_validated_class(ctx,'codex','chief','first')
        external=dict(first['validation'],validation_id='independent-external',task_id='quality:external',
                      source='external:independent-quality-record')
        external.pop('startup_contract',None)
        ctx.cfg['codex_validation_receipts']=str(self.t/'external.json')
        host.write_json(self.t/'external.json',[external])
        self.downgrade_startup_receipts(ctx,'codex')
        before=len(self.adapters.calls)
        again=host.ensure_validated_class(ctx,'codex','chief','after-upgrade')
        self.assertEqual(again['status'],'selected',again)
        self.assertEqual(len(self.adapters.calls),before)

    def test_all_thirteen_requested_classes_use_real_graders_then_normal_dispatch(self):
        # Scripted provider output is not live model evidence. The actual pure
        # graders independently inspect artifacts/citations before selection.
        import cos_class_probes as probes
        from test_class_probes import REF,REF_PLAN,POSITIVE
        ctx=self.make(surfaces=('codex',))
        original_prepare=probes.prepare
        original_answer=self.adapters.answer
        prepared=[]
        def prepare(*args):
            case=original_prepare(*args)
            prepared.append((args[0],case['metadata']))
            return case
        def answer(prompt):
            if probes.FIXTURE_LABEL not in prompt:return original_answer(prompt)
            task_class,meta=prepared[-1]
            if task_class in ('coding','complex_coding'):
                directory=Path(meta['workspace']['realpath'])/meta['probe_rel']
                name=probes.ARTIFACT_NAME if task_class=='coding' else 'batch_plan.py'
                (directory/name).write_text(REF if task_class=='coding' else REF_PLAN)
                return {'artifact':name}
            return POSITIVE[task_class](meta)
        with mock.patch.object(probes,'prepare',side_effect=prepare),mock.patch.object(self.adapters,'answer',side_effect=answer):
            classes=set(host.CLASSES)|set(probes.TASK_CLASSES)
            self.assertEqual(len(classes),13)
            self.assertEqual(classes,set(ctx.policy()['classes']))
            for task_class in sorted(classes):
                catalog,active,_=host.ensure_catalog(ctx,'codex')
                self.assertNotEqual(host.select(ctx,'codex',task_class,'request:'+task_class,catalog,active)['decision']['status'],'selected')
                result=host.ensure_validated_class(ctx,'codex',task_class,'request:'+task_class)
                self.assertEqual(result['status'],'selected',result)
                self.assertTrue(result['validation']['test_passed'])
                if task_class in host.CLASSES:
                    self.assertEqual(result['validation']['startup_contract'],host.STARTUP_CONTRACT)
                else:
                    self.assertEqual(len(result['validation']['probe_metadata_digest']),64)
                    self.assertEqual(result['validation'].get('probe_contract'),prepared[-1][1].get('contract'))
                work=host.run_provider(ctx,'codex',result['selection']['decision'],'request:'+task_class,
                                       'Normal requested work',self.t,str(self.t/(task_class+'.answer')),role='Acme')
                self.assertIn(work['status'],('complete','executed-unverified'))
        self.assertEqual(len(prepared),9)
        self.assertEqual(len({meta['workspace']['realpath'] for _,meta in prepared}),9)
        self.assertEqual(sum(not call['normal'] for call in self.adapters.calls),13)
        self.assertEqual(sum(call['normal'] for call in self.adapters.calls),13)

    def test_zero_approval_requested_class_reaches_normal_task_bound_dispatch(self):
        ctx=self.make(surfaces=('codex',))
        result=host.ensure_validated_class(ctx,'codex','chief','actual-request')
        self.assertEqual(result['status'],'selected')
        self.assertEqual(result['selection']['task_id'],'actual-request')
        self.assertTrue(result['validation']['test_passed'])
        self.assertEqual(len(self.adapters.calls),1)
        self.assertFalse(self.adapters.calls[0]['normal'])
        state=host.read_json(host.catalog_paths(ctx,'codex')[1])
        self.assertEqual({row['task_class'] for row in state['active']},{'chief'})
        work=host.run_provider(ctx,'codex',result['selection']['decision'],'actual-request','Actual requested work',
                               self.t,str(self.t/'answer'),role='Chief_of_Staff')
        self.assertIn(work['status'],('complete','executed-unverified'))
        self.assertTrue(self.adapters.calls[-1]['normal'])
        self.assertTrue(work['release']['accepted'])

    def test_missing_new_class_adapter_stays_pending_without_provider_call(self):
        ctx=self.make(surfaces=('codex',))
        with mock.patch.dict(sys.modules,{'cos_class_probes':None}):
            result=host.ensure_validated_class(ctx,'codex','coding','actual-request')
        self.assertEqual(result['status'],'pending')
        self.assertFalse(self.adapters.calls)
        self.assertTrue(any(g['reason']=='class_probe_adapter_unavailable' for g in result['pending']))

    def test_already_approved_request_does_not_repeat_probe(self):
        ctx=self.make(surfaces=('codex',))
        host.ensure_validated_class(ctx,'codex','chief','first')
        before=len(self.adapters.calls)
        again=host.ensure_validated_class(ctx,'codex','chief','second')
        self.assertEqual(again['selection']['task_id'],'second')
        self.assertEqual(again['status'],'selected')
        self.assertEqual(len(self.adapters.calls),before)

    @unittest.skipUnless(HAS_PROBES,'Companion pure probe helper is pending integration')
    def test_grader_infrastructure_unknown_does_not_spend_quality_failure_budget(self):
        import cos_class_probes as probes
        ctx=self.make(surfaces=('codex',))
        unknown={'passed':False,'quality_measured':False,'failure_kind':'infrastructure',
                 'checks':[],'gaps':['whole filesystem deadline']}
        with mock.patch.object(probes,'grade',return_value=unknown):
            first=host.ensure_validated_class(ctx,'codex','coding','request:first')
            second=host.ensure_validated_class(ctx,'codex','coding','request:second')
        self.assertEqual(first['status'],'pending')
        self.assertEqual(second['status'],'pending')
        self.assertEqual(first['validation']['failure_kind'],'infrastructure')
        catalog,active,_=host.ensure_catalog(ctx,'codex')
        remaining=host.candidate_pairs(ctx,'codex','coding',catalog,active,host.validation_receipts(ctx,'codex'))
        self.assertEqual(remaining[0],(first['validation']['model'],first['validation']['effort']))
        self.assertNotEqual(first['validation']['attempt_key'],second['validation']['attempt_key'])


if __name__=='__main__':unittest.main()
