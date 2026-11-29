"""Defects extend the existing fenced task ledger, never a second database."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
from cos_coordination import Coordinator
import test_defects as fixtures
NOW, ROSTER = fixtures.NOW, fixtures.ROSTER

class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.c = Coordinator(dict(primary_surface='codex', enabled_surfaces=['codex','claude'], coordination_dir=self.tmp.name), clock=lambda:1795982400.)
        fixture = fixtures.DefectTests(); fixture.setUp()
        self.receipt = fixture.discover()
        from cos_defect_host import defect_task_id
        self.task_id=defect_task_id(self.receipt['resource'],self.receipt['cases'])
        self.claim = self.c.acquire(self.task_id,'codex','chief')
        self.event = dict(event_id='found-1',kind='discovery',defect_id='defect-1',receipt_ids=['found'])
    def apply(self, **kw):
        args = dict(event=self.event, roster=ROSTER, trusted_receipts=[self.receipt])
        args.update(kw)
        return self.c.defect_transition(self.task_id,'codex','chief',self.claim['receipt_id'], **args)
    def test_existing_ledger_persists_transition_and_replay(self):
        result = self.apply()
        self.assertTrue(result['accepted'],result)
        self.assertFalse(result['execute'])
        self.assertEqual(result['workflow']['phase'],'open')
        stored = json.loads(next(Path(self.tmp.name,'tasks').glob('*.json')).read_text())
        self.assertEqual(stored['claim']['receipt_id'],self.claim['receipt_id'])
        self.assertEqual(stored['defect_workflow'],result['workflow'])
        self.assertEqual(self.apply()['workflow'],result['workflow'])
    def test_wrong_holder_and_expiry_cannot_mutate(self):
        self.claim['receipt_id']='foreign'
        self.assertFalse(self.apply()['accepted'])
        self.c.clock=lambda:1795983400.
        self.assertFalse(self.apply()['accepted'])
        self.assertNotIn('defect_workflow',json.loads(next(Path(self.tmp.name,'tasks').glob('*.json')).read_text()))
    def test_invalid_proof_preserves_state_and_claim(self):
        self.assertTrue(self.apply()['accepted'])
        before=next(Path(self.tmp.name,'tasks').glob('*.json')).read_bytes()
        self.assertFalse(self.apply(trusted_receipts=[])['accepted'])
        self.assertEqual(before,next(Path(self.tmp.name,'tasks').glob('*.json')).read_bytes())
    def test_cross_host_has_no_local_fallback(self):
        self.c=Coordinator(dict(primary_surface='codex',enabled_surfaces=['codex'],coordination_backend='command',coordination_command=['false'],coordination_scope='cross-host'))
        self.assertEqual(self.apply()['status'],'unsupported')

class HostTests(LedgerTests):
    def test_resolver_gets_only_ids_and_admits_actual_proof(self):
        from cos_defect_host import DefectHost
        seen=[]
        def read(ids):
            seen.append(ids); return [self.receipt]
        host=DefectHost(self.c,surface='codex',owner_id='chief',roster_reader=lambda:ROSTER,receipt_reader=read)
        self.assertTrue(host.advance(self.task_id,self.claim,self.event)['accepted'])
        self.assertEqual(seen,[('found',)])
        self.assertEqual(host.snapshot(self.task_id,self.claim)['workflow']['phase'],'open')
    def test_no_resolver_or_failed_read_retains_claim(self):
        from cos_defect_host import DefectHost
        for read in (None,lambda ids:[]):
            host=DefectHost(self.c,surface='codex',owner_id='chief',roster_reader=lambda:ROSTER,receipt_reader=read)
            result=host.advance(self.task_id,self.claim,self.event)
            self.assertFalse(result['accepted']); self.assertTrue(result['claim_retained'])
        self.assertFalse(self.c.acquire(self.task_id,'claude','other')['execute'])
    def test_resource_and_original_case_identity_are_stable(self):
        from cos_defect_host import defect_task_id
        one=defect_task_id(self.receipt['resource'],self.receipt['cases'])
        self.assertEqual(one,defect_task_id(self.receipt['resource'],list(reversed(self.receipt['cases']))))
        self.assertNotEqual(one,defect_task_id(dict(self.receipt['resource'],origin='other-origin'),self.receipt['cases']))

class AuthorityTests(LedgerTests):
    def request(self):
        return dict(op='defect_transition',task_id=self.task_id,surface='codex',owner_id='chief',
                    receipt_id=self.claim['receipt_id'],event=self.event)
    def test_pure_authority_needs_nonserialized_actual_context(self):
        state=dict(task_id=self.task_id,counter=self.claim['fencing_token'],claim=dict(surface='codex',owner_id='chief',
                  receipt_id=self.claim['receipt_id'],fencing_token=self.claim['fencing_token'],acquired_at=1795982400.,expires_at=1795983300.,recurring_seconds=None))
        before=json.loads(json.dumps(state))
        req=self.request()
        result,changed=self.c.transition('defect_transition',state,req)
        self.assertFalse(result['accepted']);self.assertFalse(changed);self.assertEqual(state,before)
        result,changed=self.c.transition('defect_transition',state,req,trusted_context=dict(roster=ROSTER,trusted_receipts=[self.receipt]))
        self.assertTrue(result['accepted'],result);self.assertTrue(changed);self.assertFalse(result['execute'])
        self.assertEqual(state['defect_workflow']['phase'],'open')
    def test_serialized_trust_fields_are_rejected_even_with_real_context(self):
        for key in ('roster','trusted_receipts','trusted_context','policy'):
            state={};request=dict(self.request(),**{key:[]})
            result,changed=self.c.transition('defect_transition',state,request,trusted_context=dict(roster=ROSTER,trusted_receipts=[self.receipt]))
            self.assertFalse(result['accepted']);self.assertFalse(changed);self.assertEqual(state,{})

class CommandContractTests(LedgerTests):
    def command(self,response):
        script=Path(self.tmp.name)/'authority.py'
        capture=Path(self.tmp.name)/'request.json'
        script.write_text('import json,sys\nr=json.load(sys.stdin)\nopen('+repr(str(capture))+',"w").write(json.dumps(r))\nprint('+repr(json.dumps(response))+')\n')
        return Coordinator(dict(primary_surface='codex',enabled_surfaces=['codex'],coordination_backend='command',
            coordination_scope='cross-host',coordination_defect_authority=True,coordination_command=[sys.executable,str(script)]),clock=self.c.clock),capture
    def test_command_serializes_only_ids_and_checks_exact_atomic_event(self):
        actual=self.apply();actual['atomic']=True
        command,capture=self.command(actual)
        result=command.defect_transition(self.task_id,'codex','chief',self.claim['receipt_id'],event=self.event,
                                       roster=ROSTER,trusted_receipts=[self.receipt],policy={'receipt_max_age_seconds':86400})
        self.assertTrue(result['accepted'],result);self.assertFalse(result['execute'])
        sent=json.loads(capture.read_text())
        self.assertFalse({'roster','trusted_receipts','trusted_context','policy'}&set(sent))
        self.assertEqual(sent['event'],self.event)
    def test_wrong_event_or_untyped_history_is_never_admitted(self):
        import copy
        actual=self.apply();actual['atomic']=True
        for events in (False,[],[dict(event_id='different',digest='wrong')]):
            response=copy.deepcopy(actual);response['workflow']['events']=events
            command,_capture=self.command(response)
            result=command.defect_transition(self.task_id,'codex','chief',self.claim['receipt_id'],event=self.event,roster=ROSTER,trusted_receipts=[self.receipt])
            self.assertFalse(result['accepted']);self.assertFalse(result['execute'])

    def test_acceptance_edit_does_not_fork_the_same_issue_barrier(self):
        from cos_defect_host import defect_task_id
        cases=[dict(self.receipt['cases'][0],expected_digest='new-owner-check')]
        self.assertEqual(self.task_id,defect_task_id(self.receipt['resource'],cases))

    def test_an_alternate_task_id_cannot_bypass_original_defect_scope(self):
        alternate=self.c.acquire('different-attempt-id','codex','chief')
        result=self.c.defect_transition('different-attempt-id','codex','chief',alternate['receipt_id'],
                                       event=self.event,roster=ROSTER,trusted_receipts=[self.receipt])
        self.assertFalse(result['accepted'])
        self.assertEqual(result['status'],'identity_mismatch')
        self.assertTrue(self.apply()['accepted'])
        self.assertFalse(self.c.acquire(self.task_id,'claude','other-owner')['execute'])
