"""Pure records only: these tests are not cross-host CAS or live application proof."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
import cos_learning as learning

NOW = '2026-11-29T18:00:00Z'
SCOPE = dict(owner_scope='owner-a', brain_scope='brain-a', work_scope='quotes',
             surface_id='codex', account_id='account-b', host_id='host-b')


def lesson(origin='original', **changes):
    event = dict(schema=1, owner_scope='owner-a', brain_scope='brain-a', role_id='Acme',
                 origin_id=origin, origin_surface='claude', origin_account='account-a', origin_host='host-a',
                 recorded_at='2026-11-29T16:00:00Z', scope='quotes', kind='lesson', origin_kind='machine',
                 lesson_ref=dict(source_id='Context/Acme/COO_LESSONS.md', revision='rev-a',
                                 quote='Check the original quote before choosing the unit.'),
                 evidence_refs=['check:quote-unit'], supersedes=None)
    event.update(changes)
    event['event_id'] = learning.event_id_for(**{k: event[k] for k in ('owner_scope', 'brain_scope', 'role_id', 'origin_id')})
    return event


def read(event, **changes):
    record = dict(owner_scope='owner-a', brain_scope='brain-a', role_id='Acme', surface_id='codex',
                  account_id='account-b', host_id='host-b', event_id=event['event_id'],
                  event_digest=learning.event_digest(event), consumed_at='2026-11-29T17:00:00Z',
                  application_evidence_id=None)
    record.update(changes)
    return record


def delta(events, consumed=None, **changes):
    scope = dict(SCOPE, **changes)
    return learning.lesson_delta(role_id='Acme', events=events, consumed=consumed or [], now=NOW, scope=scope)


class LearningTest(unittest.TestCase):
    def test_exact_one_line_quote_keeps_spaces_tabs_and_rejects_controls(self):
        event = lesson()
        event['lesson_ref']['quote'] = '\t  Preserve these exact owner words.  \t'
        self.assertEqual(delta([event])['reload_ids'], [event['event_id']])
        self.assertEqual(event['lesson_ref']['quote'], '\t  Preserve these exact owner words.  \t')
        for quote in ('', ' \t', 'a\nb', 'a\rb', 'a\x00b', 'a\x1bb', 'a\x7fb'):
            event['lesson_ref']['quote'] = quote
            with self.subTest(quote=quote), self.assertRaises(ValueError):
                delta([event])
    def test_exact_replay_dedup_and_immutable_input(self):
        event = lesson()
        original = copy.deepcopy(event)
        a, b = delta([event]), delta([event, event])
        self.assertEqual(a, b)
        self.assertEqual(a['reload_ids'], [event['event_id']])
        self.assertEqual(set(a), {'event_digest', 'reload_ids', 'already_consumed_ids', 'conflicts', 'gaps'})
        self.assertEqual(event, original)

    def test_same_identity_different_payload_is_not_last_write_wins(self):
        event = lesson()
        changed = copy.deepcopy(event)
        changed['lesson_ref']['quote'] = 'Use the opposite unit.'
        a, b = delta([event, changed]), delta([changed, event])
        self.assertEqual(a, b)
        self.assertFalse(a['reload_ids'])
        self.assertTrue(a['conflicts'])

    def test_same_role_other_owner_brain_or_work_is_isolated(self):
        event = lesson()
        foreign = [lesson(owner_scope='owner-z'), lesson(brain_scope='brain-z'), lesson(role_id='Other'),
                   lesson(scope='other-work')]
        self.assertEqual(delta([event] + foreign)['reload_ids'], [event['event_id']])
        self.assertEqual(delta([event] + foreign)['event_digest'], delta([event])['event_digest'])
        self.assertNotEqual(event['event_id'], foreign[0]['event_id'])

    def test_bidirectional_two_accounts_hosts_read_once_not_application(self):
        a = lesson()
        self.assertEqual(delta([a])['reload_ids'], [a['event_id']])
        b_read = read(a)
        self.assertEqual(delta([a], [b_read])['already_consumed_ids'], [a['event_id']])
        self.assertFalse(delta([a], [b_read])['reload_ids'])
        b = lesson('correction-b', kind='correction', supersedes=a['event_id'], origin_surface='codex',
                   origin_account='account-b', origin_host='host-b', recorded_at='2026-11-29T17:10:00Z')
        view_a = dict(surface_id='claude', account_id='account-a', host_id='host-a')
        self.assertEqual(delta([a, b], [b_read], **view_a)['reload_ids'], [b['event_id']])
        a_read = read(b, **view_a, consumed_at='2026-11-29T17:20:00Z')
        out = delta([a, b], [b_read, a_read], **view_a)
        self.assertFalse(out['reload_ids'])
        self.assertEqual(out['already_consumed_ids'], [b['event_id']])
        self.assertNotIn('applied', out)
        self.assertIsNone(a_read['application_evidence_id'])
        # An evidence ID is merely a pointer; this pure helper never certifies it.
        self.assertEqual(out, delta([a, b], [b_read, dict(a_read, application_evidence_id='unchecked:pointer')], **view_a))

    def test_each_consumer_dimension_is_separate(self):
        event = lesson()
        for key in ('owner_scope', 'brain_scope', 'role_id', 'surface_id', 'account_id', 'host_id'):
            record = read(event, **{key: 'different'})
            self.assertEqual(delta([event], [record])['reload_ids'], [event['event_id']], key)

    def test_new_activation_or_worker_context_reloads_without_rewriting_history(self):
        event = lesson()
        old = read(event, context_id='actual-session-a:resume-1')
        legacy = read(event)
        scope = dict(context_id='actual-session-b:task-2')
        self.assertEqual(delta([event], [old, legacy], **scope)['reload_ids'], [event['event_id']])
        current = read(event, **scope)
        result = delta([event], [old, legacy, current], **scope)
        self.assertFalse(result['reload_ids'])
        self.assertEqual(result['already_consumed_ids'], [event['event_id']])
        self.assertEqual(delta([event], [current], context_id='actual-session-b:task-3')['reload_ids'], [event['event_id']])
        self.assertEqual(delta([event], [old])['already_consumed_ids'], [event['event_id']])

    def test_stale_digest_and_future_or_old_reads_cannot_suppress(self):
        event = lesson()
        for changes in ({'event_digest': '0' * 64}, {'consumed_at': '2026-11-29T19:00:00Z'},
                        {'consumed_at': '2026-11-29T15:00:00Z'}):
            result = delta([event], [read(event, **changes)])
            self.assertEqual(result['reload_ids'], [event['event_id']])
            self.assertTrue(result['gaps'])

    def test_machine_chief_unknown_cannot_replace_owner_or_unknown(self):
        for authority in ('owner', 'unknown'):
            event = lesson(origin_kind=authority)
            for actor in ('machine', 'chief', 'unknown'):
                correction = lesson('correction', origin_kind=actor, kind='correction', supersedes=event['event_id'])
                result = delta([event, correction])
                self.assertEqual(result['reload_ids'], [event['event_id']])
                self.assertTrue(result['conflicts'])
                self.assertEqual(event['origin_kind'], authority)

    def test_explicit_owner_correction_preserves_history_and_wording(self):
        event = lesson(origin_kind='owner')
        before = copy.deepcopy(event)
        correction = lesson('owner-correction', kind='correction', origin_kind='owner', supersedes=event['event_id'])
        result = delta([event, correction])
        self.assertEqual(result['reload_ids'], [correction['event_id']])
        self.assertFalse(result['conflicts'])
        self.assertEqual(event, before)
        self.assertNotEqual(result['event_digest'], delta([correction])['event_digest'])

    def test_competing_corrections_hold_the_entire_branch(self):
        event = lesson()
        b = lesson('b', kind='correction', supersedes=event['event_id'])
        c = lesson('c', kind='correction', supersedes=event['event_id'], recorded_at='2026-11-29T17:59:00Z')
        d = lesson('d', kind='correction', supersedes=b['event_id'])
        result = delta([d, c, event, b])
        self.assertFalse(result['reload_ids'])
        self.assertTrue(any(x.startswith('competing_corrections:') for x in result['conflicts']))
        self.assertEqual(result, delta([b, event, c, d]))

    def test_correction_target_must_be_present_same_scope_and_not_cyclic(self):
        missing = lesson('missing', kind='correction', supersedes='0' * 64)
        self.assertFalse(delta([missing])['reload_ids'])
        parent = lesson(scope='different')
        child = lesson('child', kind='correction', supersedes=parent['event_id'])
        self.assertFalse(delta([parent, child])['reload_ids'])
        a, b = lesson('cycle-a'), lesson('cycle-b')
        a.update(kind='correction', supersedes=b['event_id'])
        b.update(kind='correction', supersedes=a['event_id'])
        self.assertFalse(delta([a, b])['reload_ids'])
        self.assertTrue(any(x.startswith('correction_cycle:') for x in delta([a, b])['conflicts']))

    def test_future_event_is_not_an_instruction(self):
        event = lesson(recorded_at='2026-11-30T00:00:00Z')
        self.assertFalse(delta([event])['reload_ids'])
        self.assertTrue(delta([event])['gaps'])

    def test_correction_cannot_predate_the_original_source(self):
        event = lesson(recorded_at='2026-11-29T17:00:00Z')
        correction = lesson('backdated', kind='correction', supersedes=event['event_id'])
        result = delta([event, correction])
        self.assertEqual(result['reload_ids'], [event['event_id']])
        self.assertTrue(any(x.startswith('correction_time_conflict:') for x in result['conflicts']))

    def test_invalid_trusted_contract_fails_closed(self):
        event = lesson()
        bad = [dict(event, schema=True), dict(event, event_id='0' * 64), dict(event, origin_kind='human-guessed'),
               dict(event, recorded_at='2026-11-29T16:00:00'), dict(event, recorded_at='2026-11-29T16:00:00-05:00'),
               dict(event, evidence_refs=[float('nan')]), dict(event, supersedes='0' * 64), dict(event, extra='instruction')]
        for row in bad:
            with self.subTest(row=row), self.assertRaises(ValueError):
                delta([row])
        with self.assertRaises(ValueError):
            delta([event], [dict(read(event), extra=True)])
        with self.assertRaises(ValueError):
            learning.canonical_json({'x': [[[[[[[[[[[[[[[[[1]]]]]]]]]]]]]]]]]})


class CommandTest(unittest.TestCase):
    """Scripted authority receipts, not a claim of real CAS or application proof."""
    def setUp(self):
        self.event = lesson()
        self.calls = []
        self.path = 'Context/Acme/historical/COO_LESSONS.md'
        self.mutate = lambda response: response
        self.failure = None
        self.client = learning.LearningCommand(['python3', '/trusted/learning-authority.py'],
            {'Acme': self.path}, 'owner-a', 'brain-a', runner=self.run_command, clock=lambda: NOW)
        self.scope = dict(SCOPE, context_id='actual-thread:resume-1:task-7')

    def run_command(self, argv, **kwargs):
        self.assertEqual(argv, ['python3', '/trusted/learning-authority.py'])
        self.assertIs(kwargs['shell'], False)
        self.assertEqual(kwargs['timeout'], 30)
        request = json.loads(kwargs['input'])
        self.calls.append(request)
        if self.failure:
            raise self.failure
        response = {k: request[k] for k in ('protocol', 'op', 'nonce', 'role_id', 'scope', 'event_id', 'event_digest')}
        response.update(ok=True, atomic=True, status='committed', events=[self.event],
                        consumed=[request['consumption']] if 'consumption' in request else [],
                        source='fixture:authoritative-cas', observed_at=NOW)
        response['projection_readback'] = {
            name: dict(path=path, revision='revision-' + name, content_sha256='a' * 64,
                       present=request['event_id'] is not None, event_id=request['event_id'],
                       event_digest=request['event_digest'])
            for name, path in (('role_md', self.path), ('bus', 'fleet/lessons.log'))}
        response = self.mutate(response)
        return SimpleNamespace(returncode=0, stdout=json.dumps(response))

    def publish(self):
        return self.client.publish(self.event, self.scope, {'role_md': 'prior-role', 'bus': 'prior-bus'})

    def test_explicit_command_and_existing_alias_projection_complete(self):
        result = self.publish()
        self.assertTrue(result['ok'])
        request = self.calls[0]
        self.assertEqual(request['op'], 'lesson_publish')
        self.assertEqual(request['event'], self.event)
        self.assertEqual(request['expected_revisions'], {'role_md': 'prior-role', 'bus': 'prior-bus'})
        self.assertNotIn('path', request)
        self.assertEqual(result['receipt']['projection_readback']['role_md']['path'], self.path)

    def test_timeout_retains_identity_and_only_explicit_same_event_read_recovers(self):
        self.failure = subprocess.TimeoutExpired('configured authority', 30)
        uncertain = self.publish()
        self.assertFalse(uncertain['ok'])
        self.assertEqual(uncertain['effect_outcome'], 'unknown')
        self.assertEqual(uncertain['next_action'], 'lesson_read_same_event')
        self.assertEqual(uncertain['event_id'], self.event['event_id'])
        self.assertEqual(len(self.calls), 1)  # no automatic retry, file fallback, or replacement event
        self.failure = None
        recovered = self.client.read('Acme', self.scope, event=self.event)
        self.assertTrue(recovered['ok'])
        self.assertEqual([r['op'] for r in self.calls], ['lesson_publish', 'lesson_read'])
        self.assertEqual(self.calls[0]['event_id'], self.calls[1]['event_id'])
        self.assertNotEqual(self.calls[0]['nonce'], self.calls[1]['nonce'])

    def test_both_projections_and_exact_observed_event_required(self):
        for name in ('role_md', 'bus'):
            def missing(response):
                response['projection_readback'][name]['present'] = False
                return response
            self.mutate = missing
            result = self.publish()
            self.assertFalse(result['ok'])
            self.assertEqual(result['gap'], 'learning_projection_incomplete')
        def wrong_event(response):
            response['events'][0] = lesson('different')
            return response
        self.mutate = wrong_event
        self.assertFalse(self.publish()['ok'])

    def test_strict_echo_atomicity_freshness_and_canonical_paths(self):
        for key, value in (('nonce', 'wrong'), ('op', 'lesson_consume'), ('role_id', 'Other'),
                           ('protocol', True), ('atomic', 1), ('atomic', False),
                           ('observed_at', '2026-11-29T17:58:00Z'), ('observed_at', '2026-11-29T19:00:00Z')):
            self.mutate = lambda r: dict(r, **{key: value})
            self.assertFalse(self.publish()['ok'], key)
        self.mutate = lambda r: dict(r, scope=dict(r['scope'], owner_scope='other'))
        self.assertFalse(self.publish()['ok'])
        def wrong_path(r):
            r['projection_readback']['role_md']['path'] = 'Context/New/COO_LESSONS.md'
            return r
        self.mutate = wrong_path
        self.assertFalse(self.publish()['ok'])

    def test_unavailable_or_unsupported_is_not_fake_atomic_success(self):
        for status in ('unsupported', 'pending', 'conflict'):
            self.mutate = lambda r: dict(r, ok=False, atomic=False, status=status, events=['untrusted'])
            result = self.publish()
            self.assertFalse(result['ok'])
            self.assertIs(result['atomic'], False)
            self.assertEqual(result['status'], status)
            self.assertIsNone(result['receipt'])  # no unvalidated error payload is forwarded
        self.mutate = lambda r: dict(r, ok=True, atomic=False, status='pending')
        self.assertEqual(self.publish()['gap'], 'learning_command_invalid_or_unavailable')

    def test_real_stdout_and_stderr_floods_are_bounded_before_capture(self):
        for fd in (1, 2):
            code = 'import os\nwhile True: os.write(%d,b"x"*65536)\n' % fd
            client = learning.LearningCommand([sys.executable, '-I', '-c', code], {'Acme': self.path},
                'owner-a', 'brain-a', timeout_seconds=2, clock=lambda: NOW)
            with mock.patch.object(learning, 'MAX_COMMAND_OUTPUT', 32768):
                result = client.publish(self.event, self.scope, {'role_md': None, 'bus': None})
            self.assertEqual(result['gap'], 'learning_command_output_limit')
            self.assertEqual(result['effect_outcome'], 'unknown')
            self.assertEqual(result['event_id'], self.event['event_id'])

    def test_real_timeout_after_effect_retains_the_same_event_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = str(Path(directory) / 'effect')
            code = ('import json,pathlib,sys,time\nr=json.load(sys.stdin)\n'
                    'pathlib.Path(sys.argv[1]).write_text(r["event_id"])\ntime.sleep(10)\n')
            client = learning.LearningCommand([sys.executable, '-I', '-c', code, marker], {'Acme': self.path},
                'owner-a', 'brain-a', timeout_seconds=0.2, clock=lambda: NOW)
            result = client.publish(self.event, self.scope, {'role_md': None, 'bus': None})
            self.assertEqual(result['gap'], 'learning_command_timeout')
            self.assertEqual(Path(marker).read_text(), self.event['event_id'])
            self.assertEqual(result['effect_outcome'], 'unknown')

    def test_real_owned_group_is_signalled_only_before_our_leader_is_reaped(self):
        original_popen, original_kill = subprocess.Popen, learning.os.killpg
        owned, signals = [], []
        def spawn(*args, **kwargs):
            proc = original_popen(*args, **kwargs)
            owned.append(proc)
            return proc
        def kill(pid, sig):
            self.assertIsNone(owned[0].returncode)
            signals.append(pid)
            return original_kill(pid, sig)
        with mock.patch.object(learning.subprocess, 'Popen', side_effect=spawn), mock.patch.object(learning.os, 'killpg', side_effect=kill):
            with mock.patch.object(learning, 'MAX_COMMAND_OUTPUT', 1024):
                with self.assertRaises(learning.CommandOutputLimit):
                    learning._bounded_command([sys.executable, '-I', '-c', 'print("x"*10000)'], input='{}', timeout=2)
        self.assertEqual(signals, [owned[0].pid])
        self.assertIsNotNone(owned[0].returncode)
        with mock.patch.object(learning.os, 'killpg', side_effect=AssertionError('signal after normal reap')):
            self.assertEqual(learning._bounded_command([sys.executable, '-I', '-c', 'print("ok")'], input='{}', timeout=2).returncode, 0)

    def test_read_is_not_consumption_and_consumption_needs_actual_context(self):
        snapshot = self.client.read('Acme', self.scope)
        self.assertTrue(snapshot['ok'])
        self.assertEqual(snapshot['receipt']['consumed'], [])
        record = read(self.event, context_id=self.scope['context_id'])
        result = self.client.consume('Acme', self.scope, record)
        self.assertTrue(result['ok'])
        self.assertNotIn('applied', result)
        self.assertEqual(self.calls[-1]['op'], 'lesson_consume')
        with self.assertRaises(ValueError):
            self.client.consume('Acme', SCOPE, read(self.event))
        with self.assertRaises(ValueError):
            self.client.consume('Acme', self.scope, dict(record, context_id='other-session'))

    def test_foreign_requests_and_bad_config_do_not_spawn(self):
        with self.assertRaises(ValueError):
            self.client.read('Acme', dict(self.scope, owner_scope='other'))
        with self.assertRaises(ValueError):
            self.client.read('Other', self.scope)
        with self.assertRaises(ValueError):
            self.client.publish(lesson(scope='other'), self.scope, {'role_md': None, 'bus': None})
        self.assertFalse(self.calls)
        for command, paths in (('shell command', {'Acme': self.path}), (['driver'], {'Acme': '../other'}),
                               (['driver'], {'Acme': self.path, 'Other': self.path})):
            with self.assertRaises(ValueError):
                learning.LearningCommand(command, paths, 'owner-a', 'brain-a')

    def test_duplicate_deep_or_nonobject_response_is_a_gap(self):
        for raw in ('[]', '{"atomic":true,"atomic":false}', '[' * 2000 + '0' + ']' * 2000):
            self.client.runner = lambda *a, **k: SimpleNamespace(returncode=0, stdout=raw)
            self.assertFalse(self.publish()['ok'])


class LocalTest(unittest.TestCase):
    """Actual isolated files/locks; no provider, production brain, or cross-host proof."""
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.logical = 'Context/Acme/historical/COO_LESSONS.md'
        self.role = self.root / self.logical
        self.role.parent.mkdir(parents=True)
        self.owner_bytes = b'# Lessons\n- 2026-11-20: Preserve this exact owner wording.\n'
        self.role.write_bytes(self.owner_bytes)
        (self.root / 'fleet').mkdir()
        self.scope = dict(SCOPE, context_id='actual-session:task-a')
        self.client = self.make()

    def make(self, **changes):
        return learning.LearningLocal(self.root, {'Acme': self.logical}, 'owner-a', 'brain-a', clock=lambda: NOW, **changes)

    def revisions(self, client=None):
        result = (client or self.client).read('Acme', self.scope)
        self.assertTrue(result['ok'], result)
        return {key: row['revision'] for key, row in result['receipt']['projection_readback'].items()}

    def publish(self, event=None, client=None):
        client = client or self.client
        return client.publish(event or lesson(), self.scope, self.revisions(client))

    def test_real_local_publication_replay_readback_and_no_second_fact_store(self):
        event = lesson()
        revisions = self.revisions()
        result = self.client.publish(event, self.scope, revisions)
        self.assertTrue(result['ok'], result)
        self.assertTrue(self.client.publish(event, self.scope, revisions)['ok'])
        bus = self.client.bus_file.read_text()
        self.assertEqual(bus.count('"event_id":'), 1)
        self.assertTrue(self.role.read_bytes().startswith(self.owner_bytes))
        self.assertEqual(self.role.read_text().count('cos-learning:' + event['event_id']), 1)
        metadata = self.client.metadata.read_text()
        self.assertNotIn(event['lesson_ref']['quote'], metadata)
        self.assertNotIn('lesson_ref', metadata)
        self.assertEqual(result['receipt']['projection_readback']['role_md']['path'], self.logical)
        self.assertIn('legacy_lesson_provenance_unknown', result['receipt']['gaps'])

    def test_interrupted_between_files_repairs_only_same_immutable_event(self):
        event = lesson()
        append = self.client._append
        def fail_role(path, wire):
            if path == self.role:
                raise OSError('injected interruption before role projection')
            append(path, wire)
        self.client._append = fail_role
        result = self.publish(event)
        self.assertFalse(result['ok'])
        self.assertEqual(result['effect_outcome'], 'unknown')
        self.assertEqual(self.client.bus_file.read_text().count('"event_id":'), 1)
        self.assertEqual(self.role.read_bytes(), self.owner_bytes)
        self.client._append = append
        changed = copy.deepcopy(event)
        changed['lesson_ref']['quote'] = 'Different payload cannot repair the old event.'
        self.assertEqual(self.publish(changed)['status'], 'conflict')
        recovered = self.client.read('Acme', self.scope, event=event)
        self.assertTrue(recovered['ok'], recovered)
        self.assertEqual(self.client.bus_file.read_text().count('"event_id":'), 1)

    def test_completed_projection_removed_or_edited_by_owner_is_not_recreated(self):
        event = lesson()
        self.assertTrue(self.publish(event)['ok'])
        self.role.write_bytes(self.owner_bytes + b'Owner deliberately removed the managed projection.\n')
        before = self.role.read_bytes()
        result = self.client.read('Acme', self.scope, event=event)
        self.assertFalse(result['ok'])
        self.assertEqual(self.role.read_bytes(), before)

    def test_completed_bus_event_deleted_by_owner_is_not_republished(self):
        event = lesson()
        self.assertTrue(self.publish(event)['ok'])
        self.client.bus_file.write_text('Owner deliberately removed the event.\n')
        before = self.client.bus_file.read_bytes()
        self.assertFalse(self.client.read('Acme', self.scope, event=event)['ok'])
        self.assertEqual(self.client.bus_file.read_bytes(), before)

    def test_pending_projection_replaced_by_owner_stays_unknown(self):
        event = lesson()
        append = self.client._append
        def fail_role(path, wire):
            if path == self.role:
                raise OSError('injected interruption')
            append(path, wire)
        self.client._append = fail_role
        self.assertFalse(self.publish(event)['ok'])
        replacement = self.role.with_name('replacement.md')
        replacement.write_text('Owner replaced the whole source.\n')
        replacement.replace(self.role)
        self.client._append = append
        self.assertFalse(self.client.read('Acme', self.scope, event=event)['ok'])
        self.assertEqual(self.role.read_text(), 'Owner replaced the whole source.\n')

    def test_torn_canonical_record_is_unknown_and_never_overwritten(self):
        self.client.bus_file.write_text('{"brain_scope":"brain-a","event_id":')
        before = self.client.bus_file.read_bytes()
        self.assertFalse(self.client.read('Acme', self.scope)['ok'])
        self.assertEqual(self.client.bus_file.read_bytes(), before)

    def test_external_owner_append_is_preserved(self):
        append = self.client._append
        extra = b'\nOwner added another sentence concurrently.\n'
        def concurrent(path, wire):
            if path == self.role:
                with open(path, 'ab') as handle:
                    handle.write(extra)
            append(path, wire)
        self.client._append = concurrent
        self.assertTrue(self.publish()['ok'])
        self.assertIn(extra, self.role.read_bytes())
        self.assertTrue(self.role.read_bytes().startswith(self.owner_bytes))

    def test_same_physical_bus_is_bound_to_one_owner_and_brain(self):
        self.assertTrue(self.publish()['ok'])
        for owner, brain in (('other-owner', 'brain-a'), ('owner-a', 'other-brain')):
            client = learning.LearningLocal(self.root, {'Acme': self.logical}, owner, brain, clock=lambda: NOW)
            result = client.read('Acme', dict(self.scope, owner_scope=owner, brain_scope=brain))
            self.assertFalse(result['ok'])
            self.assertIsNone(result['receipt'])
        result = self.client.read('Acme', dict(self.scope, host_id='another-physical-host'))
        self.assertFalse(result['ok'])
        self.assertIsNone(result['receipt'])

    def test_context_specific_consumption_replays_once_and_is_not_application(self):
        event = lesson()
        self.assertTrue(self.publish(event)['ok'])
        record = read(event, context_id=self.scope['context_id'])
        self.assertTrue(self.client.consume('Acme', self.scope, record)['ok'])
        self.assertTrue(self.client.consume('Acme', self.scope, record)['ok'])
        snapshot = self.client.read('Acme', self.scope)['receipt']
        self.assertEqual(len(snapshot['consumed']), 1)
        old = learning.lesson_delta(role_id='Acme', events=snapshot['events'], consumed=snapshot['consumed'], now=NOW, scope=self.scope)
        new = learning.lesson_delta(role_id='Acme', events=snapshot['events'], consumed=snapshot['consumed'], now=NOW,
                                    scope=dict(self.scope, context_id='actual-session:task-b'))
        self.assertFalse(old['reload_ids'])
        self.assertEqual(new['reload_ids'], [event['event_id']])
        self.assertIsNone(snapshot['consumed'][0]['application_evidence_id'])

    def test_access_and_each_application_proof_are_distinct_immutable_stages(self):
        event = lesson()
        self.assertTrue(self.publish(event)['ok'])
        access = read(event, context_id=self.scope['context_id'])
        first = dict(access, consumed_at='2026-11-29T17:01:00Z', application_evidence_id='independent-check:case-1')
        second = dict(access, consumed_at='2026-11-29T17:02:00Z', application_evidence_id='independent-check:case-2')
        for record in (access, first, first, second, second):
            self.assertTrue(self.client.consume('Acme', self.scope, record)['ok'])
        changed = dict(first, consumed_at='2026-11-29T17:03:00Z')
        self.assertEqual(self.client.consume('Acme', self.scope, changed)['status'], 'conflict')
        snapshot = self.client.read('Acme', self.scope)['receipt']
        self.assertEqual(snapshot['consumed'], [access, first, second])
        self.assertNotIn('verified_applied', snapshot)

    def test_local_exact_quote_projection_preserves_whitespace(self):
        event = lesson()
        event['lesson_ref']['quote'] = '\t Exact lesson with surrounding whitespace.  \t'
        self.assertTrue(self.publish(event)['ok'])
        self.assertIn(event['lesson_ref']['quote'].encode(), self.role.read_bytes())
        snapshot = self.client.read('Acme', self.scope)['receipt']
        self.assertEqual(snapshot['events'][0]['lesson_ref']['quote'], event['lesson_ref']['quote'])

    def test_provenance_verifier_exception_is_pending_and_publishes_nothing(self):
        def unavailable(event):
            raise RuntimeError('sensitive verifier diagnostic must not escape')
        client = self.make(owner_origin_validator=unavailable)
        event = lesson(origin_kind='owner')
        result = self.publish(event, client)
        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], 'pending')
        self.assertEqual(result['event_id'], event['event_id'])
        self.assertEqual(result['gap'], 'learning_origin_verification_unavailable')
        self.assertNotIn('sensitive', str(result))
        self.assertFalse(client.bus_file.exists())
        self.assertEqual(self.role.read_bytes(), self.owner_bytes)

    def test_origin_protection_and_immutable_payload_conflict(self):
        owner = lesson(origin_kind='owner')
        self.assertEqual(self.publish(owner)['status'], 'unsupported')
        trusted = self.make(owner_origin_validator=lambda event: event['lesson_ref']['revision'] == 'rev-a')
        self.assertTrue(self.publish(owner, trusted)['ok'])
        correction = lesson('machine-correction', kind='correction', supersedes=owner['event_id'])
        self.assertEqual(self.publish(correction)['status'], 'conflict')
        altered = copy.deepcopy(owner)
        altered['lesson_ref']['quote'] = 'Altered original owner text.'
        self.assertEqual(self.publish(altered)['status'], 'conflict')
        self.assertIn(owner['lesson_ref']['quote'], self.role.read_text())

    def test_crosshost_cloud_symlink_hardlink_and_alias_collisions_refused(self):
        with self.assertRaises(ValueError):
            self.make(storage_scope='cross-host')
        cloud = self.root / 'cloudstorage'
        cloud.mkdir()
        with self.assertRaises(ValueError):
            learning.LearningLocal(cloud, {'Acme': 'COO_LESSONS.md'}, 'owner-a', 'brain-a')
        link = self.root / 'linked.md'
        link.symlink_to(self.role)
        with self.assertRaises(ValueError):
            learning.LearningLocal(self.root, {'Acme': 'linked.md'}, 'owner-a', 'brain-a')
        with self.assertRaises(ValueError):
            learning.LearningLocal(self.root, {'Acme': self.logical, 'Other': self.logical}, 'owner-a', 'brain-a')
        link.unlink()
        learning.os.link(self.role, link)
        with self.assertRaises(ValueError):
            self.make()

    def test_fifo_and_corrupt_metadata_fail_without_blocking_or_replacement(self):
        self.client.read('Acme', self.scope)
        self.client.metadata.write_text('{"schema":true}')
        self.assertFalse(self.client.read('Acme', self.scope)['ok'])
        self.assertEqual(self.client.metadata.read_text(), '{"schema":true}')
        self.client.metadata.unlink()
        self.role.unlink()
        learning.os.mkfifo(self.role)
        with self.assertRaises(ValueError):
            self.make()

    def test_two_actual_publishers_serialize_and_retry_revision_conflict(self):
        from concurrent.futures import ThreadPoolExecutor
        def worker(index):
            client = self.make()
            event = lesson('parallel-' + str(index))
            for _ in range(5):
                result = client.publish(event, self.scope, self.revisions(client))
                if result['ok']:
                    return event
                self.assertEqual(result['gap'], 'learning_revision_conflict')
            self.fail('bounded concurrent publication did not converge')
        with ThreadPoolExecutor(max_workers=2) as pool:
            events = list(pool.map(worker, range(2)))
        snapshot = self.client.read('Acme', self.scope)['receipt']
        self.assertEqual({row['event_id'] for row in snapshot['events']}, {row['event_id'] for row in events})
        self.assertEqual(self.client.bus_file.read_text().count('"event_id":'), 2)

    def test_storage_is_provider_neutral_for_four_install_modes(self):
        for mode, providers in (('claude-only', ('claude',)), ('codex-only', ('codex',)),
                                ('claude-primary', ('claude', 'codex')), ('codex-primary', ('codex', 'claude'))):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                target = root / self.logical
                target.parent.mkdir(parents=True)
                target.write_text('# Canonical lessons\n')
                with mock.patch.dict(learning.os.environ, {'HOME': str(root / 'no-provider-home')}):
                    client = learning.LearningLocal(root, {'Acme': self.logical}, 'owner-a', 'brain-a', clock=lambda: NOW)
                    event = lesson('mode-' + mode)
                    snapshot = client.read('Acme', self.scope)
                    self.assertEqual(snapshot['receipt']['events'], [])
                    revisions = {key: row['revision'] for key, row in snapshot['receipt']['projection_readback'].items()}
                    self.assertTrue(client.publish(event, self.scope, revisions)['ok'])
                    for provider in providers:
                        scope = dict(self.scope, surface_id=provider, context_id=mode + ':' + provider)
                        record = read(event, surface_id=provider, context_id=scope['context_id'])
                        self.assertTrue(client.consume('Acme', scope, record)['ok'])
                self.assertFalse((root / 'no-provider-home').exists())


if __name__ == '__main__':
    unittest.main()
