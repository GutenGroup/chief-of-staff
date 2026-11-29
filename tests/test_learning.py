"""Pure records only: these tests are not cross-host CAS or live application proof."""
import copy
import sys
import unittest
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


if __name__ == '__main__':
    unittest.main()
