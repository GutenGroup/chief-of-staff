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


if __name__ == '__main__': unittest.main()
