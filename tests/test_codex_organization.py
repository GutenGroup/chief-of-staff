"""Native organization uses actual inventory and never changes role/work ownership."""
import copy
import datetime
import os
import sys
import unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), 'bin'))
import cos_organization as O


class OrganizationTest(unittest.TestCase):
    def setUp(self):
        self.layout = {'workspaces': [
            {'name': 'Chief of Staff', 'projectId': 'lead', 'roles': ['Chief_of_Staff', 'Production_VP', 'Communication_VP']},
            {'name': 'Acme', 'projectId': 'acme', 'roles': ['Acme', 'Acme_Growth']} ]}
        self.registry = {'chief': {'threadId': 'chief', 'hostId': 'local'},
            'roles': [{'role': 'Production_VP', 'threadId': 'vp'}, {'role': 'Acme', 'threadId': 'coo'},
                      {'role': 'Acme_Growth', 'threadId': 'growth'}],
            'workers': [{'threadId': 'worker', 'ownerRole': 'Acme'}]}
        self.snapshot = {'capturedAt': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'complete': True, 'capabilities': {'moveThread': True},
            'projects': [{'id': 'lead', 'name': 'Chief of Staff'}, {'id': 'acme', 'name': 'Acme'}],
            'threads': [{'id': 'chief', 'projectId': 'lead'}, {'id': 'vp', 'projectId': 'lead'},
                        {'id': 'coo', 'projectId': 'acme'}, {'id': 'growth', 'projectId': 'acme'},
                        {'id': 'worker', 'projectId': 'lead'}, {'id': 'unrelated', 'projectId': None}]}

    def test_misfiled_owned_worker_repair_and_second_pass_idempotent(self):
        before = copy.deepcopy(self.registry)
        p = O.plan(self.layout, self.snapshot, self.registry)
        self.assertEqual(len(p['operations']), 1)
        op = p['operations'][0]
        self.assertEqual(op['tool'], 'move_thread_to_project')
        self.assertEqual(op['arguments'], {'threadId': 'worker', 'hostId': 'local', 'projectId': 'acme'})
        self.assertEqual(self.registry, before)
        self.snapshot['threads'][4]['projectId'] = 'acme'
        self.assertEqual(O.plan(self.layout, self.snapshot, self.registry)['operations'], [])

    def test_archived_workers_stay_archived_and_raw_native_project_shape_works(self):
        self.snapshot['projects'] = [{'projectId': p['id'], 'label': p['name']} for p in self.snapshot['projects']]
        self.snapshot['threads'][4]['archived'] = True
        p = O.plan(self.layout, self.snapshot, self.registry)
        self.assertEqual(p['operations'], [])

    def test_stale_native_inventory_never_generates_actions(self):
        self.snapshot['capturedAt'] = '2000-01-01T00:00:00Z'
        with self.assertRaises(ValueError): O.plan(self.layout, self.snapshot, self.registry)

    def test_missing_project_and_name_change_are_honest_capability_gaps(self):
        self.snapshot['projects'][0]['name'] = 'old leadership'
        self.snapshot['projects'].pop()
        p = O.plan(self.layout, self.snapshot, self.registry)
        self.assertTrue(any(g['kind'] == 'rename-project' for g in p['gaps']))
        self.assertTrue(any(g['kind'] == 'missing-project' for g in p['gaps']))
        self.assertEqual(p['operations'], [])

    def test_ambiguous_alias_and_incomplete_inventory_fail_closed(self):
        self.layout['workspaces'][1].pop('projectId')
        self.snapshot['projects'].append({'id': 'second', 'name': 'Acme'})
        p = O.plan(self.layout, self.snapshot, self.registry)
        self.assertTrue(any(g['kind'] == 'ambiguous-project' for g in p['gaps']))
        self.snapshot['complete'] = False
        with self.assertRaises(ValueError): O.plan(self.layout, self.snapshot, self.registry)

    def test_native_source_project_guard_is_preserved_without_retry_bypass(self):
        self.snapshot['threads'][4]['moveError'] = "The task's source project could not be safely determined."
        p = O.plan(self.layout, self.snapshot, self.registry)
        self.assertEqual(p['operations'], [])
        self.assertTrue(any(g['kind'] == 'native-move-guard' for g in p['gaps']))

    def test_receipt_requires_success_and_native_readback(self):
        p = O.plan(self.layout, self.snapshot, self.registry)
        receipts = [{'planId': p['planId'], 'observedAt': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'tool': 'move_thread_to_project', 'arguments': p['operations'][0]['arguments'], 'ok': True}]
        self.assertFalse(O.verify(p, receipts, self.snapshot)['verified'])
        self.snapshot['threads'][4]['projectId'] = 'acme'
        self.snapshot['capturedAt'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.assertTrue(O.verify(p, receipts, self.snapshot)['verified'])
        receipts[0]['planId'] = 'an-older-plan'
        self.assertFalse(O.verify(p, receipts, self.snapshot)['verified'])
        receipts[0]['planId'] = p['planId']
        receipts[0]['observedAt'] = '2000-01-01T00:00:00Z'
        self.assertFalse(O.verify(p, receipts, self.snapshot)['verified'])
        receipts[0]['ok'] = False
        self.assertFalse(O.verify(p, receipts, self.snapshot)['verified'])



class WorkspaceOpenTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(os.path.join(self.tmp.name, 'Acme'))
        os.mkdir(self.root)
        self.layout = {'workspaces': [{'name': 'Acme', 'projectRoot': self.root, 'roles': ['Acme']}]}
        self.registry = {'roles': [{'role': 'Acme', 'threadId': 'coo'}]}
        self.snapshot = {'capturedAt': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'complete': True,
            'projects': [], 'threads': [{'id': 'coo', 'projectId': None}],
            'capabilities': {'moveThread': True, 'openWorkspace': True,
                             'workspaceOpenCommand': ['/installed/codex', 'app']}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_delayed_native_catalog_then_role_move_and_idempotency(self):
        p = O.plan(self.layout, self.snapshot, self.registry)
        self.assertEqual(len(p['operations']), 1)
        op = p['operations'][0]
        self.assertEqual(op['tool'], 'codex_app')
        self.assertEqual(op['argv'], ['/installed/codex', 'app', self.root])
        receipt = {'planId': p['planId'], 'observedAt': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   'tool': op['tool'], 'arguments': op['arguments'], 'ok': True}
        self.snapshot['capturedAt'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        result = O.verify(p, [receipt], self.snapshot)
        self.assertFalse(result['verified'])
        self.assertEqual(result['pendingWorkspaceRoots'], [self.root])
        self.registry['organizationReceipts'] = [receipt]
        pending = O.plan(self.layout, self.snapshot, self.registry)
        self.assertEqual(pending['operations'], [])  # never reopen from an early unchanged catalog
        self.assertTrue(any(g['kind'] == 'pending-workspace-open' for g in pending['gaps']))
        self.snapshot['projects'] = [{'projectId': 'native-acme', 'label': 'Acme', 'path': self.root}]
        self.snapshot['capturedAt'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.assertTrue(O.verify(p, [receipt], self.snapshot)['verified'])
        next_plan = O.plan(self.layout, self.snapshot, self.registry)
        self.assertEqual(next_plan['operations'][0]['tool'], 'move_thread_to_project')
        self.assertEqual(next_plan['operations'][0]['arguments']['projectId'], 'native-acme')
        self.snapshot['threads'][0]['projectId'] = 'native-acme'
        final = O.plan(self.layout, self.snapshot, self.registry)
        self.assertEqual(final['operations'], [])
        self.assertTrue(final['inSync'])

    def test_existing_canonical_root_is_reused_even_when_label_drifted(self):
        self.snapshot['projects'] = [{'id': 'existing', 'name': 'Old label', 'roots': [{'path': self.root}]}]
        p = O.plan(self.layout, self.snapshot, self.registry)
        self.assertFalse(any(op['tool'] == 'codex_app' for op in p['operations']))
        self.assertEqual(p['operations'][0]['arguments']['projectId'], 'existing')
        self.assertTrue(any(g['kind'] == 'rename-project' for g in p['gaps']))

    def test_existing_name_at_different_root_and_ambiguous_roots_do_not_duplicate(self):
        self.snapshot['projects'] = [{'id': 'other', 'name': 'Acme', 'roots': [{'path': self.tmp.name}]}]
        p = O.plan(self.layout, self.snapshot, self.registry)
        self.assertEqual(p['operations'], [])
        self.assertEqual(p['gaps'][0]['kind'], 'project-root-mismatch')
        self.snapshot['projects'] = [{'id': 'one', 'name': 'Acme', 'path': self.root},
                                     {'id': 'two', 'name': 'Acme copy', 'path': self.root}]
        p = O.plan(self.layout, self.snapshot, self.registry)
        self.assertEqual(p['operations'], [])
        self.assertEqual(p['gaps'][0]['kind'], 'ambiguous-project')

    def test_explicit_native_id_cannot_override_approved_root(self):
        self.layout['workspaces'][0]['projectId'] = 'wrong'
        self.snapshot['projects'] = [{'id': 'wrong', 'name': 'Acme', 'path': self.tmp.name}]
        p = O.plan(self.layout, self.snapshot, self.registry)
        self.assertEqual(p['operations'], [])
        self.assertEqual(p['gaps'][0]['kind'], 'project-id-root-conflict')

    def test_stale_pending_requires_explicit_capped_retry(self):
        old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=900)).isoformat()
        first = {'tool': 'codex_app', 'arguments': {'path': self.root}, 'planId': 'first', 'ok': True, 'observedAt': old}
        self.registry['organizationReceipts'] = [first]
        p = O.plan(self.layout, self.snapshot, self.registry)
        self.assertEqual(p['operations'], [])
        self.assertEqual(p['gaps'][0]['kind'], 'workspace-open-timeout')
        self.registry['workspaceOpenRetries'] = [{'path': self.root, 'afterPlanId': 'first', 'approved': True}]
        self.assertEqual(O.plan(self.layout, self.snapshot, self.registry)['operations'][0]['tool'], 'codex_app')
        self.registry['organizationReceipts'].append(dict(first, planId='second'))
        self.registry['workspaceOpenRetries'].append({'path': self.root, 'afterPlanId': 'second', 'approved': True})
        p = O.plan(self.layout, self.snapshot, self.registry)
        self.assertEqual(p['operations'], [])
        self.assertEqual(p['gaps'][0]['kind'], 'workspace-open-attempt-limit')

    def test_duplicate_approved_roots_do_not_emit_two_open_requests(self):
        self.layout['workspaces'].append({'name': 'Acme Growth', 'projectRoot': self.root, 'roles': ['Acme_Growth']})
        with self.assertRaises(ValueError): O.plan(self.layout, self.snapshot, self.registry)

    def test_unobserved_capability_or_unapproved_root_never_opens_workspace(self):
        self.snapshot['capabilities'].pop('openWorkspace')
        self.assertEqual(O.plan(self.layout, self.snapshot, self.registry)['operations'], [])
        self.snapshot['capabilities']['openWorkspace'] = True
        self.layout['workspaces'][0].pop('projectRoot')
        self.assertEqual(O.plan(self.layout, self.snapshot, self.registry)['operations'], [])


if __name__ == '__main__': unittest.main()
