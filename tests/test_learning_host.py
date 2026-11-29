"""Isolated host wiring fixtures; no provider, live brain or application certification."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import cos_learning as learning
from cos_learning_host import LearningHost

NOW = '2026-11-29T20:00:00Z'


class HostTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / 'brain'
        self.paths = {'Acme': 'Context/Acme/historical/COO_LESSONS.md',
                      'Production_VP': 'Context/Production/COO_LESSONS.md'}
        for path in self.paths.values():
            target = self.root / path
            target.parent.mkdir(parents=True)
            target.write_text('# Existing canonical role lessons\n')
        self.consumer = dict(surface_id='codex', account_id='actual-profile-a', host_id='actual-host-a', context_id='actual-session:task-1')

    def make(self, config=None, **kwargs):
        options = dict(data_root=self.root, fleet_dir=self.root / 'fleet', identity_dir=self.base / 'neutral-control',
                       role_paths=self.paths, consumer=self.consumer, caller_role_id='Acme', clock=lambda: NOW)
        options.update(kwargs)
        return LearningHost(config or {}, **options)

    def event(self, host, origin='source-1', role='Acme'):
        event = dict(schema=1, owner_scope=host.owner, brain_scope=host.brain, role_id=role, origin_id=origin,
                     origin_surface=host.consumer['surface_id'], origin_account=host.consumer['account_id'],
                     origin_host=host.consumer['host_id'], recorded_at='2026-11-29T19:00:00Z', scope='quotes',
                     kind='lesson', origin_kind='machine', lesson_ref=dict(source_id='fixture:source', revision='r1',
                     quote='  Check actual quote units.\t'), evidence_refs=['check:source-1'], supersedes=None)
        event['event_id'] = learning.event_id_for(**{k:event[k] for k in ('owner_scope','brain_scope','role_id','origin_id')})
        return event

    def test_default_local_namespace_stable_across_surface_and_account(self):
        first = self.make()
        second = self.make(consumer=dict(self.consumer, surface_id='claude', account_id='actual-profile-b'))
        self.assertEqual(first.status, 'ready', first.gaps)
        self.assertEqual((first.owner, first.brain), (second.owner, second.brain))
        identity = ''.join(p.read_text() for p in (self.base / 'neutral-control').glob('*.json'))
        self.assertNotIn(str(self.root), identity)
        self.assertNotIn('actual-profile', identity)
        event = self.event(first)
        self.assertEqual(first.publish(event)['status'], 'recorded')
        self.assertEqual(second.reload('Acme', 'quotes')['events'], [event])

    def test_context_reload_target_revalidation_and_distinct_proof_stage(self):
        host = self.make()
        event = self.event(host)
        self.assertEqual(host.publish(event)['status'], 'recorded')
        initial = host.reload('Acme', 'quotes')
        self.assertEqual(len(initial['source_receipts']), 2)  # snapshot and exact target proof
        self.assertEqual(host.record_access('Acme', 'quotes', event, '2026-11-29T19:10:00Z')['status'], 'access_recorded')
        self.assertEqual(host.reload('Acme', 'quotes')['events'], [])
        application = host.record_application('Acme', 'quotes', event, 'independent:case-1', '2026-11-29T19:11:00Z')
        self.assertEqual(application['status'], 'application_pointer_recorded_unverified')
        resumed = self.make(consumer=dict(self.consumer, context_id='actual-session:task-2'))
        self.assertEqual(resumed.reload('Acme', 'quotes')['events'], [event])
        # Even already-accessed frontiers are target-read before affected work.
        (self.root / self.paths['Acme']).write_text('Owner removed the managed projection.\n')
        self.assertEqual(host.reload('Acme', 'quotes')['status'], 'pending')

    def test_correction_frontier_and_ancestors_are_target_read(self):
        host = self.make()
        original = self.event(host)
        self.assertEqual(host.publish(original)['status'], 'recorded')
        correction = self.event(host, 'source-2')
        correction.update(kind='correction', supersedes=original['event_id'])
        self.assertEqual(host.publish(correction)['status'], 'recorded')
        result = host.reload('Acme', 'quotes')
        self.assertEqual(result['events'], [correction])
        self.assertEqual(len(result['source_receipts']), 3)

    def test_explicit_read_alias_preserves_runtime_identity_but_cannot_publish(self):
        host = self.make(caller_role_id='Production_VP')
        event = self.event(host, role='Production_VP')
        self.assertEqual(host.publish(event)['status'], 'recorded')
        alias_paths = dict(self.paths, Production=self.paths['Production_VP'])
        alias = self.make(role_paths=alias_paths, read_aliases={'Production':'Production_VP'},
                          caller_role_id='Production', publish_roles=['Production_VP'])
        result = alias.reload('Production', 'quotes')
        self.assertEqual(result['requested_role_id'], 'Production')
        self.assertEqual(result['canonical_role_id'], 'Production_VP')
        self.assertEqual(result['events'], [event])
        self.assertEqual(alias.publish(event)['gaps'], ['learning_publish_not_granted'])
        access = alias.record_access('Production','quotes',event,'2026-11-29T19:15:00Z')
        self.assertEqual(access['consumption']['receipt']['consumed'][0]['role_id'], 'Production_VP')

    def test_unexplained_projection_collision_and_foreign_publish_hold(self):
        collision = dict(self.paths, Other=self.paths['Acme'])
        self.assertEqual(self.make(role_paths=collision).status, 'pending')
        host = self.make()
        event = self.event(host, role='Production_VP')
        self.assertEqual(host.publish(event)['gaps'], ['learning_publish_not_granted'])
        self.assertFalse((self.root / 'fleet' / 'lessons.log').exists())

    def test_invalid_role_or_work_scope_is_pending_before_any_backend_operation(self):
        host = self.make()
        event = self.event(host)
        with mock.patch.object(host.backend, 'read', side_effect=AssertionError('backend must not run')) as read:
            for role, work in (('Acme',''), ('Acme',None), (None,'quotes'), ([], 'quotes')):
                self.assertEqual(host.reload(role,work)['status'], 'pending')
                self.assertEqual(host.record_access(role,work,event,NOW)['status'], 'pending')
                self.assertEqual(host.record_application(role,work,event,'independent:case',NOW)['status'], 'pending')
            read.assert_not_called()

    def test_crosshost_explicit_only_and_never_initializes_local_fallback(self):
        control = self.base / 'must-not-create'
        for config in ({'coordination_scope':'cross-host'}, {'learning_backend':'command'},
                       {'learning_backend':'command','learning_owner_scope':'explicit-owner'}):
            host = self.make(config, identity_dir=control)
            self.assertEqual(host.status, 'pending')
        config = dict(learning_backend='command',learning_scope='cross-host',learning_owner_scope='canonical-owner',
                      learning_brain_scope='canonical-brain',learning_command=['configured-authority'])
        host = self.make(config, identity_dir=control)
        self.assertEqual(host.status, 'ready')
        self.assertIsInstance(host.backend, learning.LearningCommand)
        self.assertNotIsInstance(host.backend, learning.LearningLocal)
        self.assertFalse(control.exists())

    def test_invalid_or_changed_namespace_and_missing_actual_context_fail_closed(self):
        first = self.make()
        self.assertEqual(first.status, 'ready')
        owner = self.base / 'neutral-control' / 'owner.json'
        owner.write_text('{malformed')
        self.assertEqual(self.make().status, 'pending')
        self.assertEqual(owner.read_text(), '{malformed')
        missing = dict(self.consumer);missing.pop('context_id')
        self.assertEqual(self.make(consumer=missing).status, 'pending')

    def test_parallel_namespace_initialization_and_distinct_brains(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as pool:
            hosts = list(pool.map(lambda _: self.make(), range(2)))
        self.assertTrue(all(host.status == 'ready' for host in hosts))
        self.assertEqual((hosts[0].owner, hosts[0].brain), (hosts[1].owner, hosts[1].brain))
        other = self.base / 'another-brain'
        for path in self.paths.values():
            target = other / path;target.parent.mkdir(parents=True);target.write_text('# Existing lessons\n')
        separate = self.make(data_root=other, fleet_dir=other/'fleet')
        self.assertEqual(separate.owner, hosts[0].owner)
        self.assertNotEqual(separate.brain, hosts[0].brain)
        owner = self.base/'neutral-control'/'owner.json'
        owner.write_text(json.dumps(dict(schema=1,owner_scope='owner-'+'0'*32)))
        self.assertEqual(self.make().status, 'pending')

    def test_blocked_namespace_read_has_one_total_deadline(self):
        import os,time
        control = self.base/'blocked-control';control.mkdir()
        os.mkfifo(control/'owner.json')
        start = time.monotonic()
        host = self.make(identity_dir=control)
        self.assertEqual(host.status, 'pending')
        self.assertLess(time.monotonic()-start, 7)

    def test_identity_symlink_and_missing_role_parent_do_not_create_sources(self):
        target = self.base / 'control-target';target.mkdir()
        alias = self.base / 'control-link';alias.symlink_to(target, target_is_directory=True)
        self.assertEqual(self.make(identity_dir=alias).status, 'pending')
        absent = dict(self.paths, Absent='Context/Absent/COO_LESSONS.md')
        self.assertEqual(self.make(role_paths=absent).status, 'pending')
        self.assertFalse((self.root/'Context'/'Absent').exists())

    def test_unknown_publication_retains_original_event_without_new_identity(self):
        host = self.make()
        event = self.event(host)
        append = host.backend._append
        def lost_ack(path, wire):
            append(path, wire)
            raise OSError('synthetic lost write response')
        host.backend._append = lost_ack
        pending = host.publish(event)
        self.assertEqual(pending['status'], 'pending')
        self.assertEqual(pending['event_id'], event['event_id'])
        host.backend._append = append
        recovered = host.publish(event)
        self.assertEqual(recovered['status'], 'recorded')
        self.assertEqual(recovered['event_id'], event['event_id'])
        self.assertEqual(host.backend.bus_file.read_text().count('"event_id":'), 1)


if __name__ == '__main__':
    unittest.main()
