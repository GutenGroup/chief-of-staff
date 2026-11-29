"""Controlled lifecycle records only; live execution belongs to installed host acceptance."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
from cos_defects import transition_defect, eligible_checks
from cos_learning import event_digest

NOW = '2026-11-29T20:00:00Z'
ROSTER = [{'role_id':'Acme','kind':'coo','state':'active'},
          {'role_id':'Chief_of_Staff','kind':'chief','state':'active'}]
CASES = [dict(case_id=c, input_digest=event_digest([c, 'input']), expected_digest=event_digest([c, 'expected']))
         for c in ('summary', 'comparison')]


def proof(kind, rid, **fields):
    return dict(receipt_id=rid, kind=kind, defect_id='defect-1', source='fixture:actual-tool:'+rid,
                observed_at=NOW, verified=True, evidence_kind='execution_readback',
                resource={'origin':'local-git','repository':'Acme/reports','record_id':'layout-1'}, **fields)


class DefectTests(unittest.TestCase):
    def setUp(self):
        self.state, self.serial = None, 0

    def apply(self, kind, *receipts, eid=None, **kwargs):
        self.serial += 1
        event = dict(event_id=eid or 'event-'+str(self.serial), kind=kind, defect_id='defect-1',
                     receipt_ids=[p['receipt_id'] for p in receipts])
        result = transition_defect(self.state, event, roster=ROSTER, trusted_receipts=list(receipts), now=NOW, **kwargs)
        if result['ok']:
            self.state = result['state']
        return result

    def discover(self, rid='found'):
        return proof('discovery', rid, owner_role='Acme', project_id='project-acme',
                     environment='test', target_id='local-reports', checker_id='qa-original',
                     cases=copy.deepcopy(CASES), failed_case_ids=['comparison'])

    def open(self):
        self.assertTrue(self.apply('discovery', self.discover())['ok'])

    def repair(self, rev='revision-a', claim='claim-a'):
        p = proof('repair_claim', claim, claim_id=claim, task_id='repair:'+rev, owner_identity='author',
                  owner_role='Acme', accepted=True, fencing_token=self.serial+1)
        self.assertTrue(self.apply('repair_claim', p)['ok'])
        repaired = proof('repair', 'repair:'+rev, claim_id=claim, author_id='author', source_revision=rev,
                         checks_passed=True, check_receipt_ids=['tests:'+rev], claim_released=True)
        self.assertTrue(self.apply('repair', repaired)['ok'])
        deployed = self.deployment(rev)
        self.assertTrue(self.apply('deployment', deployed)['ok'])

    def deployment(self, rev='revision-a', rid=None):
        return proof('deployment', rid or 'deploy:'+rev, source_revision=rev,
                     revision='build:'+rev, environment='test', target_id='local-reports')

    def replay(self, passed=True, rev='revision-a', **changes):
        deployment = self.deployment(rev, 'readback:'+str(self.serial))
        replay = proof('replay', 'replay:'+str(self.serial), deployment_receipt_id=deployment['receipt_id'],
                       deployment_revision=deployment['revision'], source_revision=rev, checker_id='qa-independent',
                       environment='test', target_id='local-reports',
                       results=[dict(c, passed=passed if c['case_id']=='comparison' else True,
                                     evidence_refs=['browser:'+c['case_id']]) for c in CASES])
        replay.update(changes)
        return self.apply('replay', replay, deployment)

    def test_full_chain_requires_actual_deployment_and_all_independent_cases(self):
        self.open(); self.repair()
        result = self.replay()
        self.assertTrue(result['ok'], result['gaps'])
        self.assertEqual(self.state['phase'], 'closed')
        self.assertTrue(all(not a['authorizes'] and not a['executes'] for a in result['actions']))

    def test_partial_repair_of_one_report_reopens_same_defect(self):
        self.open(); self.repair()
        result = self.replay(False)
        self.assertTrue(result['ok'])
        self.assertEqual((self.state['defect_id'], self.state['phase']), ('defect-1', 'open'))
        self.assertEqual(self.state['failed_revisions'], ['revision-a'])
        self.assertEqual(result['actions'][0]['target_role'], 'Acme')

    def test_repeated_finding_preserves_live_repair_and_original_claim(self):
        self.open()
        self.assertTrue(self.apply('repair_claim', proof('repair_claim','claim-a',claim_id='claim-a',
            task_id='repair:a',owner_identity='author',owner_role='Acme',accepted=True,fencing_token=1))['ok'])
        self.assertTrue(self.apply('discovery', self.discover('found-again'))['ok'])
        self.assertEqual(self.state['phase'], 'repairing')
        second = self.apply('repair_claim', proof('repair_claim','claim-b',claim_id='claim-b',
            task_id='repair:b',owner_identity='other',owner_role='Acme',accepted=True,fencing_token=2))
        self.assertFalse(second['ok'])
        self.assertEqual(self.state['claim']['claim_id'], 'claim-a')

    def test_revision_target_author_and_case_mismatch_never_close(self):
        self.open(); self.repair()
        for fields in ({'checker_id':'author'}, {'deployment_revision':'old-build'},
                       {'environment':'other'}, {'results':[]}, {'source_revision':'wrong-source'}):
            with self.subTest(fields=fields):
                result = self.replay(**fields)
                self.assertFalse(result['ok'])
                self.assertEqual(self.state['phase'], 'awaiting_replay')

    def test_ticket_closed_or_exit_zero_are_not_lifecycle_proofs(self):
        self.open()
        result = self.apply('repair', proof('repair','bare',returncode=0,ticket_closed=True))
        self.assertFalse(result['ok'])
        self.assertEqual(self.state['phase'],'open')

    def test_replay_cannot_close_a_superseded_build_of_the_same_source(self):
        self.open();self.repair()
        latest=dict(self.deployment(rid='second-build'),revision='new-build')
        self.assertTrue(self.apply('deployment',latest)['ok'])
        self.assertFalse(self.replay()['ok'])
        self.assertEqual(self.state['phase'],'awaiting_replay')
        renewed=dict(latest,receipt_id='renewed-same-build')
        replay=proof('replay','latest-replay',deployment_receipt_id=renewed['receipt_id'],
                     deployment_revision='new-build',source_revision='revision-a',checker_id='qa-independent',
                     environment='test',target_id='local-reports',
                     results=[dict(c,passed=True,evidence_refs=['live:'+c['case_id']]) for c in CASES])
        self.assertTrue(self.apply('replay',replay,renewed)['ok'])
        self.assertEqual(self.state['phase'],'closed')

    def test_two_distinct_failed_revisions_escalate_without_counting_assertions(self):
        self.open(); self.repair('revision-a','claim-a'); self.replay(False,'revision-a')
        self.repair('revision-a','claim-a-repeat'); self.replay(False,'revision-a')
        self.assertEqual(self.state['failed_revisions'], ['revision-a'])
        self.repair('revision-b','claim-b'); result=self.replay(False,'revision-b')
        self.assertEqual(self.state['failed_revisions'], ['revision-a','revision-b'])
        self.assertIn('escalate_chief',[a['kind'] for a in result['actions']])

    def test_event_replay_is_idempotent_even_after_its_original_freshness_window(self):
        found=self.discover()
        self.apply('discovery',found,eid='once')
        event=dict(event_id='once',kind='discovery',defect_id='defect-1',receipt_ids=[found['receipt_id']])
        replay=transition_defect(self.state,event,roster=ROSTER,trusted_receipts=[found],now='2026-11-30T20:00:00Z')
        self.assertTrue(replay['ok'],replay['gaps'])
        self.assertTrue(replay['replay'])
        changed=dict(found,checker_id='forged')
        self.assertFalse(transition_defect(self.state,event,roster=ROSTER,trusted_receipts=[changed],now=NOW)['ok'])

    def test_uncertainty_holds_only_its_defect_and_complete_never_reissues_repair(self):
        self.open()
        self.apply('repair_claim', proof('repair_claim','claim-a',claim_id='claim-a',task_id='repair:a',
            owner_identity='author',owner_role='Acme',accepted=True,fencing_token=1))
        unknown=proof('uncertainty','unknown-a',claim_id='claim-a',claim_retained=True,
                      phase='repairing',owner_role='Acme',task_id='repair:a')
        self.assertTrue(self.apply('uncertainty',unknown)['ok'])
        self.assertFalse(self.apply('discovery',self.discover('try-bypass'))['ok'])
        checks=[dict(check_id='check-a',defect_id='defect-1',task_id='qa:a',due_at=NOW,paused=False),
                dict(check_id='check-b',task_id='qa:b',due_at=NOW,paused=False)]
        self.assertEqual(eligible_checks(checks,[self.state],[],now=NOW)['eligible'],['check-b'])
        done=proof('reconciliation','resolved',original_receipt_id='unknown-a',claim_id='claim-a',
                   task_id='repair:a',execution_stopped=True,claim_reconciled=True,resolution='verified_complete')
        self.assertTrue(self.apply('reconciliation',done)['ok'])
        self.assertEqual(self.state['phase'],'repairing')  # wait for actual artifact; never issue another attempt
        self.assertFalse(self.apply('repair_claim',proof('repair_claim','claim-new',claim_id='claim-new',
            task_id='new',owner_identity='other',owner_role='Acme',accepted=True,fencing_token=2))['ok'])

    def test_stale_or_self_declared_proof_never_enters_ledger(self):
        for fields in ({'observed_at':'2000-01-01T00:00:00Z'}, {'verified':'true'},
                       {'evidence_kind':'model_report'}, {'observed_at':'2026-11-29T20:01:00Z'}):
            record=dict(self.discover(),**fields)
            self.assertFalse(self.apply('discovery',record)['ok'])
            self.assertIsNone(self.state)

    def test_existing_owner_pause_routes_to_chief_not_a_replacement(self):
        found=self.discover()
        event=dict(event_id='found',kind='discovery',defect_id='defect-1',receipt_ids=[found['receipt_id']])
        roles=copy.deepcopy(ROSTER);roles[0]['state']='paused'
        result=transition_defect(None,event,roster=roles,trusted_receipts=[found],now=NOW)
        self.assertTrue(result['ok'])
        self.assertEqual(result['actions'][0]['target_role'],'Chief_of_Staff')
        self.assertEqual(result['state']['owner_role'],'Acme')

    def test_same_record_number_on_different_origin_or_repo_cannot_merge(self):
        self.open();self.repair()
        for fields in ({'origin':'other-origin'}, {'repository':'Other/reports'}):
            record=self.discover('foreign')
            record['resource'].update(fields)
            result=self.apply('discovery',record)
            self.assertFalse(result['ok'])
            self.assertEqual(self.state['phase'],'awaiting_replay')

    def test_only_verified_no_effects_authorizes_another_repair_claim(self):
        self.open()
        self.apply('repair_claim',proof('repair_claim','c1',claim_id='c1',task_id='repair:a',
            owner_role='Acme',owner_identity='author',accepted=True,fencing_token=1))
        self.apply('uncertainty',proof('uncertainty','u1',claim_id='c1',task_id='repair:a',
            owner_role='Acme',phase='repairing',claim_retained=True))
        record=proof('reconciliation','r1',original_receipt_id='u1',claim_id='c1',task_id='repair:a',
                     execution_stopped=True,claim_reconciled=True,resolution='verified_no_effects')
        wrong=dict(record,execution_stopped=False)
        self.assertFalse(self.apply('reconciliation',wrong)['ok'])
        self.assertEqual(self.state['phase'],'held_unknown')
        self.assertTrue(self.apply('reconciliation',record)['ok'])
        self.assertEqual(self.state['phase'],'open')
        self.assertTrue(self.apply('repair_claim',proof('repair_claim','c2',claim_id='c2',task_id='repair:a',
            owner_role='Acme',owner_identity='author',accepted=True,fencing_token=2))['ok'])

    def test_deployment_uncertainty_preserves_its_own_phase_claim(self):
        self.open();self.repair()
        record=proof('uncertainty','deploy-unknown',claim_id='deploy-claim',task_id='deploy:a',
                     owner_role='Acme',phase='awaiting_replay',claim_retained=True)
        self.assertTrue(self.apply('uncertainty',record)['ok'])
        self.assertEqual(self.state['uncertainty']['claim_id'],'deploy-claim')
        self.assertFalse(self.replay()['ok'])

    def test_active_claim_release_and_expiry_are_not_invented(self):
        self.open()
        for fields in ({'accepted':'true'}, {'expires_at':'2026-11-29T19:59:00Z'}, {'owner_role':'Other'}):
            claim=proof('repair_claim','bad',claim_id='c',task_id='repair:a',owner_identity='author',
                        owner_role='Acme',accepted=True,fencing_token=1)
            claim.update(fields)
            self.assertFalse(self.apply('repair_claim',claim)['ok'])
        self.apply('repair_claim',proof('repair_claim','good',claim_id='c',task_id='repair:a',owner_identity='author',
                                      owner_role='Acme',accepted=True,fencing_token=1))
        incomplete=proof('repair','repair',claim_id='c',author_id='author',source_revision='a',
                         checks_passed=True,check_receipt_ids=['check'])
        self.assertFalse(self.apply('repair',incomplete)['ok'])
        self.assertEqual(self.state['phase'],'repairing')

    def test_other_claim_is_preserved_but_qa_may_continue_its_own_batch(self):
        checks=[dict(check_id='next',task_id='qa:batch',due_at=NOW,paused=False)]
        claims=[dict(task_id='qa:batch',owner_identity='qa-worker',accepted=True,state='executing')]
        self.assertEqual(eligible_checks(checks,[],claims,now=NOW)['eligible'],[])
        self.assertEqual(eligible_checks(checks,[],claims,now=NOW,worker_id='qa-worker')['eligible'],['next'])
        claims[0]['state']='unknown'
        self.assertEqual(eligible_checks(checks,[],claims,now=NOW,worker_id='qa-worker')['eligible'],[])


if __name__ == '__main__':
    unittest.main()
