"""Tests for bin/cos_role_training.py. Run: /usr/bin/python3 -m unittest tests.test_role_training  (from the repo root)
or python3 -m unittest discover -s tests -p 'test_role_training.py'

Pure unit cases over generic synthetic fixtures, built on the actual cos_management / cos_learning modules and the
management test world. They are not runtime model approvals: the observations below are synthetic host-supplied
inputs, never evidence of a real provider call or a model class.
"""
import copy
import json
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, 'bin'))
sys.path.insert(0, os.path.join(HERE, 'tests'))
import cos_management as cm  # noqa: E402
import cos_role_training as rt  # noqa: E402
import test_management as tm  # noqa: E402

RID = 'coo-a'
NOW = '2026-03-10T09:32:00Z'
READ_AT = '2026-03-10T09:00:00Z'
ANSWERED = '2026-03-10T09:28:00Z'
CHECKED = '2026-03-10T09:30:00Z'
CHARTER = tm.CHARTER


def knowledge_lines(charter, keys=None, count=5):
    keys = keys or charter
    return ['# Knowledge'] + ['- Q%d: What is rule %d? || A: %s || SRC: %s/charter || QUOTE: "%s"' % (n, n, keys[n], RID, charter[n])
                              for n in range(1, count + 1)]


def custom_world(charter=None, keys=None, count=5):
    w = tm.idworld()
    charter = charter or CHARTER
    w['snaps'][RID + '/charter'] = tm.snap(RID + '/charter', charter)
    w['snaps'][RID + '/KNOWLEDGE'] = tm.snap(RID + '/KNOWLEDGE', knowledge_lines(charter, keys, count))
    return w


def training_of(w, plan=None):
    return tm.row(plan or tm.plan_of(w), RID)['training']


def prepared(w=None, **over):
    w = w or custom_world()
    args = dict(role_id=RID, consumer=dict(tm.CONSUMER), training=training_of(w), source_map=tm.role(w, RID)['source_map'],
                snapshots=list(w['snaps'].values()))
    args.update(over)
    return rt.prepare_role_assessment(**args)


def answers_text(meta, texts=None, **tweak):
    rows = []
    for i, q in enumerate(sorted(meta['questions'], key=lambda q: q['question_id'])):
        row = {'question_id': q['question_id'], 'answer': (texts or {}).get(q['question_id'], CHARTER[i + 1]), 'source_id': q['source_id'],
               'revision': q['revision'], 'quote': CHARTER[i + 1]}
        row.update(tweak.get(q['question_id'], {}))
        rows.append(row)
    return json.dumps({'answers': rows})


def checker_text(meta, verdicts=None, evidence_tweak=None):
    qs = sorted(meta['questions'], key=lambda q: q['question_id'])
    ev = {q['question_id']: {'source_id': q['source_id'], 'revision': q['revision'], 'quote': CHARTER[i + 1]} for i, q in enumerate(qs)}
    for qid, t in (evidence_tweak or {}).items():
        ev[qid].update(t)
    return json.dumps({'verdicts': verdicts or {q['question_id']: 'correct' for q in qs}, 'evidence': ev})


def obs(model='model-a', execution='run-a', at=ANSWERED, **over):
    o = {'surface': 's1', 'model': model, 'execution_id': execution, 'observed_at': at, 'source': 'host-tool-1',
         'evidence_kind': 'runtime_observation'}
    o.update(over)
    return o


def historical_revisions(meta):
    revs = dict(meta['source_revisions'])
    revs[meta['scorecard_source_id']] = meta['read_revisions'][meta['scorecard_source_id']]
    return revs


def read_receipt(meta, **over):
    revs = historical_revisions(meta)
    r = {'receipt_id': 'hist-rr', 'role_id': RID, 'consumer': dict(tm.CONSUMER), 'read_at': READ_AT, 'source_revisions': revs}
    r.update(over)
    return r


SOURCE = {'source_id': 'host/eval-artifact', 'revision': 'e1'}


def admit(meta, rows, checker, **over):
    args = dict(answerer_observation=obs(), checker_observation=obs('model-b', 'run-b', CHECKED), receipt_source=dict(SOURCE),
                read_receipt=read_receipt(meta), now=NOW)
    args.update(over)
    return rt.admit_role_evaluation(meta, rows, checker, **args)


def full(w=None, verdicts=None, texts=None):
    p = prepared(w)
    meta = p['metadata']
    g = rt.grade_role_answers(meta, answers_text(meta, texts))
    a = admit(meta, g['answers'], checker_text(meta, verdicts))
    return p, g, a


class Base(unittest.TestCase):
    def assertPending(self, p, code):
        self.assertIsNone(p['prompt'])
        self.assertIsNone(p['metadata'])
        self.assertTrue(any(g.startswith(code) for g in p['gaps']), p['gaps'])


class PrepareTests(Base):
    def test_valid_binds_actual_role_consumer_assessment_and_five_questions(self):
        w = custom_world()
        plan = tm.plan_of(w)
        p = prepared(w)
        self.assertEqual(p['gaps'], [])
        m = p['metadata']
        t = training_of(w, plan)
        self.assertEqual((m['role_id'], m['consumer'], m['assessment_id'], m['access_id']), (RID, tm.CONSUMER, t['assessment_id'], t['access_id']))
        self.assertEqual([(q['question_id'], q['text'], q['source_id']) for q in m['questions']],
                         [(q['question_id'], q['text'], q['source_id']) for q in t['questions']])
        self.assertEqual(len(m['questions']), 5)
        self.assertNotIn(RID + '/SCORECARD', m['source_revisions'])
        self.assertIn(RID + '/SCORECARD', m['read_revisions'])
        self.assertEqual(set(m['read_revisions']), {RID + '/' + n for n in cm.FIVE})
        for q in m['questions']:
            self.assertIn(q['quote'], p['prompt'])
        self.assertNotIn('A:', p['prompt'])
        self.assertNotIn('verdict', p['prompt'].split('Reply with')[0].lower())

    def test_no_historical_answer_key_in_prompt_or_metadata(self):
        keys = list(CHARTER)
        keys[1] = 'legacy-key-text-absent-from-source'
        w = custom_world(keys=keys)
        p = prepared(w)
        self.assertEqual(p['gaps'], ['training_key_unsupported:Q1'])      # diagnostic only, not blocking
        self.assertIsNotNone(p['metadata'])
        self.assertNotIn('legacy-key-text-absent-from-source', p['prompt'])
        self.assertNotIn('legacy-key-text-absent-from-source', json.dumps(p['metadata']))
        for line in w['snaps'][RID + '/KNOWLEDGE']['body'].split('\n'):
            self.assertNotIn(line, p['prompt'])

    def test_consumer_unresolved_and_mismatch_are_pending(self):
        w = custom_world()
        self.assertPending(prepared(w, consumer=None), 'role_consumer_unresolved')
        t = copy.deepcopy(training_of(w))
        t['consumer'] = None
        self.assertPending(prepared(w, training=t), 'role_consumer_unresolved')
        for key in ('surface_id', 'host_id', 'account_id', 'context_id'):
            c = dict(tm.CONSUMER)
            c[key] = 'other'
            self.assertPending(prepared(w, consumer=c), 'role_consumer_mismatch')
        c = dict(tm.CONSUMER)
        del c['context_id']
        self.assertPending(prepared(w, consumer=c), 'training_input_malformed')

    def test_role_consumers_binding_is_authoritative_and_missing_is_pending(self):
        w = tm.idworld()
        w['config']['role_consumers'] = {RID: dict(tm.CONSUMER, context_id='ctx-role')}
        w['snaps'][RID + '/KNOWLEDGE'] = tm.snap(RID + '/KNOWLEDGE', tm.knowledge(RID))
        plan = tm.plan_of(w)
        t = tm.row(plan, RID)['training']
        self.assertEqual(t['consumer']['context_id'], 'ctx-role')
        ok = prepared(w, training=t, consumer=dict(tm.CONSUMER, context_id='ctx-role'))
        self.assertEqual(ok['gaps'], [])
        self.assertPending(prepared(w, training=t, consumer=dict(tm.CONSUMER)), 'role_consumer_mismatch')
        other = tm.row(plan, 'vp-1')['training']
        self.assertIsNone(other['consumer'])
        self.assertPending(prepared(w, training=other, consumer=dict(tm.CONSUMER)), 'role_consumer_unresolved')

    def test_stale_or_mismatched_source_revision_is_pending(self):
        w = custom_world()
        t = training_of(w)
        for sid in (RID + '/charter', RID + '/PERSONA', RID + '/KNOWLEDGE', RID + '/LESSONS', RID + '/PLAYBOOK'):
            w2 = custom_world()
            s = copy.deepcopy(w2['snaps'][sid])
            s['revision'] = 'r2'
            w2['snaps'][sid] = s
            self.assertPending(prepared(w2, training=t), 'training_plan_mismatch')

    def test_wrong_material_for_the_questions_is_pending(self):
        w = custom_world()
        t = training_of(w)
        w2 = custom_world(charter=['# Charter', 'Own the gadget line'] + CHARTER[2:])
        self.assertPending(prepared(w2, training=t), 'training_plan_mismatch')

    def test_missing_malformed_or_inaccessible_inputs_are_pending(self):
        w = custom_world(count=4)
        self.assertPending(prepared(w), 'training_questions_insufficient')
        w = custom_world()
        w['snaps'][RID + '/LESSONS'] = tm.snap(RID + '/LESSONS', ['# L', '- CHECK broken | since 2026-01-01 | forbid /(redo/ | no'])
        self.assertPending(prepared(w), 'lesson_check_unsupported')
        w = custom_world()
        w['snaps'][RID + '/LESSONS'] = tm.snap(RID + '/LESSONS', ['# L', 'nothing'])
        self.assertPending(prepared(w), 'lesson_check_missing')
        for state in ('partial', 'unavailable', 'missing'):
            w = custom_world()
            w['snaps'][RID + '/PLAYBOOK'] = tm.snap(RID + '/PLAYBOOK', ['x'], state=state)
            self.assertPending(prepared(w, training=training_of(custom_world())), 'training_file_inaccessible:PLAYBOOK')
        w = custom_world()
        w['snaps'][RID + '/PERSONA'] = tm.snap(RID + '/PERSONA', ['x'], authority='unknown')
        self.assertPending(prepared(w), 'training_file_authority:PERSONA')
        w = custom_world()
        sm = copy.deepcopy(tm.role(w, RID)['source_map'])
        sm['scorecard'].append('extra')
        self.assertPending(prepared(w, source_map=sm), 'training_file_ambiguous:SCORECARD')
        sm = copy.deepcopy(tm.role(w, RID)['source_map'])
        del sm['persona']
        self.assertPending(prepared(w, source_map=sm), 'training_file_missing:PERSONA')
        w = custom_world()
        s = w['snaps'][RID + '/charter']
        w['snaps'][RID + '/charter'] = tm.snap(RID + '/charter', CHARTER, authority='unknown')
        self.assertPending(prepared(w, training=training_of(custom_world())), 'training_source_authority')

    def test_knowledge_or_scorecard_cannot_be_the_cited_authority(self):
        w = custom_world()
        lines = knowledge_lines(CHARTER)
        lines[1] = lines[1].replace('SRC: %s/charter' % RID, 'SRC: %s/KNOWLEDGE' % RID).replace('QUOTE: "%s"' % CHARTER[1], 'QUOTE: "# Knowledge"')
        w['snaps'][RID + '/KNOWLEDGE'] = tm.snap(RID + '/KNOWLEDGE', lines)
        self.assertPending(prepared(w, training=training_of(w)), 'training_question_cites_knowledge_index')

    def test_malformed_inputs_never_raise(self):
        w = custom_world()
        good = dict(role_id=RID, consumer=dict(tm.CONSUMER), training=training_of(w), source_map=tm.role(w, RID)['source_map'],
                    snapshots=list(w['snaps'].values()))
        for key, bad in (('role_id', None), ('role_id', ''), ('consumer', 'x'), ('consumer', {}), ('training', None), ('training', []),
                         ('source_map', None), ('source_map', {'nope': []}), ('source_map', {'persona': 'a'}),
                         ('snapshots', None), ('snapshots', [1]), ('snapshots', [{}]), ('snapshots', 'x' * 10 ** 6)):
            args = dict(good)
            args[key] = bad
            p = rt.prepare_role_assessment(**args)
            self.assertIsNone(p['metadata'], key)
            self.assertTrue(p['gaps'], key)


class GradeTests(Base):
    def setUp(self):
        self.meta = prepared()['metadata']

    def grade(self, text):
        g = rt.grade_role_answers(self.meta, text)
        self.assertNotIn('assessed', json.dumps(g))
        return g

    def rejects(self, text, code=None):
        g = self.grade(text)
        self.assertFalse(g['ready_for_independent_check'])
        self.assertEqual((g['answers'], g['answers_digest']), ([], None))
        self.assertTrue(g['gaps'])
        if code:
            self.assertTrue(any(x.startswith(code) for x in g['gaps']), g['gaps'])
        return g

    def test_valid_answers_are_structurally_ready_with_the_canonical_digest(self):
        g = self.grade(answers_text(self.meta))
        self.assertTrue(g['ready_for_independent_check'])
        self.assertEqual(g['gaps'], [])
        self.assertEqual(g['answers_digest'], cm._digest(sorted([a['question_id'], a['answer'], a['source_id'], a['revision'], a['quote']]
                                                                  for a in g['answers'])))
        self.assertEqual([a['question_id'] for a in g['answers']], ['Q1', 'Q2', 'Q3', 'Q4', 'Q5'])
        self.assertEqual(set(g), {'ready_for_independent_check', 'answers', 'answers_digest', 'gaps'})

    def test_prohibition_substring_is_only_structurally_ready(self):
        w = custom_world(charter=['# Charter', 'Never ship the widget without review'] + CHARTER[2:])
        meta = prepared(w, training=training_of(w))['metadata']
        text = answers_text(meta, {'Q1': 'ship the widget without review'}, Q1={'quote': 'ship the widget without review'})
        g = rt.grade_role_answers(meta, text)
        self.assertTrue(g['ready_for_independent_check'])       # structural only; semantics belong to the checker
        self.assertNotIn('assessed', json.dumps(g).lower().replace('ready_for_independent_check', ''))

    def test_surrounding_prose_fences_and_whitespace_variants(self):
        good = answers_text(self.meta)
        for text in ('Here you go: ' + good, good + ' thanks', '```json\n' + good + '\n```', '', '   ', 'null', '[]', '{}'):
            self.rejects(text)
        self.assertTrue(self.grade('\n' + good + '\n')['ready_for_independent_check'])

    def test_duplicate_keys_recursive_and_nonfinite(self):
        good = answers_text(self.meta)
        self.rejects('{"answers":[], "answers":[]}')
        self.rejects(good.replace('"question_id": "Q1"', '"question_id": "Q1", "question_id": "Q1"', 1))
        self.rejects(good.replace('"answer": "', '"answer": NaN, "x": "', 1))
        self.rejects(good.replace('"Q1"', 'Infinity', 1))
        self.rejects('{"answers":' + '[' * 5000 + ']' * 5000 + '}')
        self.rejects('{"answers":["\\ud800"]}')

    def test_exact_five_unique_ids_and_closed_fields(self):
        rows = json.loads(answers_text(self.meta))['answers']

        def rej(new, code=None, extra=None):
            body = {'answers': new}
            body.update(extra or {})
            return self.rejects(json.dumps(body), code)

        rej(rows[:4], 'answers_not_five')
        rej(rows + [rows[0]], 'answers_not_five')
        dup = copy.deepcopy(rows)
        dup[4]['question_id'] = 'Q1'
        rej(dup, 'answer_duplicate')
        unk = copy.deepcopy(rows)
        unk[4]['question_id'] = 'Q9'
        rej(unk, 'answer_unknown_question')
        extra = copy.deepcopy(rows)
        extra[0]['confidence'] = 'high'
        rej(extra, 'answer_fields_invalid')
        rej(rows, None, {'extra': 1})
        blank = copy.deepcopy(rows)
        blank[2]['answer'] = '   '
        rej(blank, 'answer_blank_or_oversize:Q3')
        typed = copy.deepcopy(rows)
        typed[2]['answer'] = 7
        rej(typed, 'answer_fields_invalid')

    def test_wrong_source_revision_and_absent_quote(self):
        rows = json.loads(answers_text(self.meta))['answers']
        for key, value, code in (('source_id', RID + '/persona', 'answer_source_mismatch:Q2'),
                                 ('source_id', '', 'answer_source_mismatch:Q2'),
                                 ('revision', 'r2', 'answer_revision_mismatch:Q2'),
                                 ('quote', 'a sentence the authority never says', 'answer_quote_absent:Q2'),
                                 ('quote', '', 'answer_quote_absent:Q2'),
                                 ('quote', CHARTER[2].upper(), 'answer_quote_absent:Q2')):
            r = copy.deepcopy(rows)
            r[1][key] = value
            self.rejects(json.dumps({'answers': r}), code)

    def test_tampered_or_foreign_metadata_is_rejected_without_raising(self):
        for bad in (None, {}, 'x', [], dict(self.meta, role_id='other'), dict(self.meta, schema=2)):
            g = rt.grade_role_answers(bad, answers_text(self.meta))
            self.assertFalse(g['ready_for_independent_check'])
            self.assertEqual(g['gaps'], ['answers_response_malformed'])
        m = copy.deepcopy(self.meta)
        m['authority'][RID + '/charter']['body'] += ' extra'
        self.assertFalse(rt.grade_role_answers(m, answers_text(self.meta))['ready_for_independent_check'])
        self.assertFalse(rt.grade_role_answers(self.meta, None)['ready_for_independent_check'])
        self.assertFalse(rt.grade_role_answers(self.meta, 'x' * (rt.MAX_RESPONSE + 1))['ready_for_independent_check'])


class CheckPromptTests(Base):
    def test_prompt_has_questions_answers_authority_and_no_key(self):
        keys = list(CHARTER)
        keys[3] = 'legacy-key-text-absent-from-source'
        w = custom_world(keys=keys)
        meta = prepared(w, training=training_of(w))['metadata']
        g = rt.grade_role_answers(meta, answers_text(meta))
        c = rt.prepare_role_check(meta, g['answers'])
        self.assertEqual(c['gaps'], [])
        p = c['prompt']
        for q in meta['questions']:
            self.assertIn(q['text'], p)
        for a in g['answers']:
            self.assertIn(a['answer'], p)
        self.assertIn(CHARTER[1], p)
        self.assertNotIn('legacy-key-text-absent-from-source', p)
        for word in ('prohibition', 'negation', 'latest owner authority', 'costs', 'scope', 'semantic truth', 'no answer key'):
            self.assertIn(word, p)
        self.assertNotIn(' A: ', p)

    def test_unready_answers_or_metadata_yield_no_prompt(self):
        meta = prepared()['metadata']
        rows = rt.grade_role_answers(meta, answers_text(meta))['answers']
        for bad in (None, [], rows[:4], 'x', [dict(rows[0], source_id='z')] + rows[1:]):
            self.assertIsNone(rt.prepare_role_check(meta, bad)['prompt'])
            self.assertTrue(rt.prepare_role_check(meta, bad)['gaps'])
        self.assertIsNone(rt.prepare_role_check({}, rows)['prompt'])


class AdmitTests(Base):
    def setUp(self):
        self.p = prepared()
        self.meta = self.p['metadata']
        self.g = rt.grade_role_answers(self.meta, answers_text(self.meta))
        self.rows = self.g['answers']
        self.checker = checker_text(self.meta)

    def ok(self, **over):
        return admit(self.meta, self.rows, over.pop('checker', self.checker), **over)

    def rejected(self, code, **over):
        a = self.ok(**over)
        self.assertIsNone(a['receipt'])
        self.assertTrue(any(g.startswith(code) for g in a['gaps']), a['gaps'])
        return a

    def test_independent_receipt_has_exact_management_dto_shape(self):
        a = self.ok()
        self.assertEqual(a['gaps'], [])
        r = a['receipt']
        self.assertEqual(list(r), ['receipt_id', 'receipt_source', 'role_id', 'consumer', 'assessment_id', 'read_receipt_id', 'read_at',
                                   'answers_digest', 'source_revisions', 'answerer', 'checker', 'verdicts'])
        self.assertEqual((r['role_id'], r['consumer'], r['assessment_id']), (RID, tm.CONSUMER, self.meta['assessment_id']))
        self.assertEqual((r['read_receipt_id'], r['read_at']), ('hist-rr', READ_AT))
        self.assertEqual(r['answers_digest'], self.g['answers_digest'])
        self.assertEqual(r['source_revisions'], self.meta['source_revisions'])
        self.assertNotIn(RID + '/SCORECARD', r['source_revisions'])
        self.assertEqual(r['answerer'], {'principal_id': 'observed:s1+model-a', 'execution_id': 'run-a', 'observed_at': ANSWERED})
        self.assertEqual(r['checker'], {'principal_id': 'observed:s1+model-b', 'execution_id': 'run-b', 'observed_at': CHECKED})
        self.assertEqual(r['verdicts'], {'Q%d' % n: 'correct' for n in range(1, 6)})
        self.assertTrue(r['receipt_id'].startswith('derived-evaluation:'))
        self.assertEqual(r, self.ok()['receipt'])                                  # deterministic
        self.assertNotEqual(r['receipt_id'], self.ok(checker_observation=obs('model-b', 'run-b2', CHECKED))['receipt']['receipt_id'])

    def test_offset_timestamps_are_normalized_to_utc(self):
        a = self.ok(answerer_observation=obs(at='2026-03-10T10:28:00+01:00'), checker_observation=obs('model-b', 'run-b', '2026-03-10T09:30:00.5Z'))
        self.assertEqual(a['gaps'], [])
        self.assertEqual(a['receipt']['answerer']['observed_at'], ANSWERED)
        self.assertEqual(a['receipt']['checker']['observed_at'], '2026-03-10T09:30:00.500000Z')

    def test_same_model_even_with_other_effort_or_case_cannot_certify(self):
        self.rejected('models_not_independent', checker_observation=obs('model-a', 'run-b', CHECKED))
        self.rejected('models_not_independent', checker_observation=obs('MODEL-A', 'run-b', CHECKED))
        self.rejected('evaluation_input_malformed', checker_observation=obs('model-a', 'run-b', CHECKED, effort='high'))
        self.rejected('executions_not_distinct', checker_observation=obs('model-b', 'run-a', CHECKED))
        self.rejected('models_not_independent', checker_observation=obs('model-a', 'run-a', CHECKED))

    def test_missing_actual_model_or_non_observation_stays_pending(self):
        for model in ('', '  ', 'unknown', 'Default', None, 5):
            self.rejected('answerer_model_missing', answerer_observation=obs(model=model))
            self.rejected('checker_model_missing', checker_observation=obs(model=model, execution='run-b', at=CHECKED))
        self.rejected('answerer_observation_missing', answerer_observation=None)
        self.rejected('checker_observation_missing', checker_observation=None)
        self.rejected('answerer_not_runtime_observation', answerer_observation=obs(evidence_kind='requested_setting'))
        self.rejected('checker_not_runtime_observation', checker_observation=obs('model-b', 'run-b', CHECKED, evidence_kind='model_json_claim'))
        for key in ('execution_id', 'source', 'surface'):
            self.rejected('evaluation_input_malformed', answerer_observation=obs(**{key: ''}))
        self.rejected('evaluation_input_malformed', answerer_observation=obs(at='2026-03-10T09:10:00'))
        self.rejected('evaluation_input_malformed', answerer_observation=obs(at='yesterday'))
        short = obs()
        del short['source']
        self.rejected('evaluation_input_malformed', answerer_observation=short)
        self.rejected('answerer_surface_mismatch', answerer_observation=obs(surface='s2'))
        self.rejected('evaluation_input_malformed', answerer_observation='a model')

    def test_stale_future_and_out_of_order_observations(self):
        self.rejected('observation_stale', now='2026-03-10T09:40:00Z')
        early = obs(at='2026-03-10T09:10:00Z')
        self.rejected('observation_stale', now='2026-03-10T09:15:01Z', answerer_observation=early,
                      checker_observation=obs('model-b', 'run-b', '2026-03-10T09:15:00Z'))
        self.assertEqual(self.ok(now='2026-03-10T09:15:00Z', answerer_observation=early,
                                 checker_observation=obs('model-b', 'run-b', '2026-03-10T09:14:00Z'))['gaps'], [])
        self.rejected('evaluation_chronology_invalid', now='2026-03-10T09:29:00Z')
        self.rejected('evaluation_chronology_invalid', answerer_observation=obs(at=CHECKED), checker_observation=obs('model-b', 'run-b', ANSWERED))
        self.rejected('evaluation_chronology_invalid', answerer_observation=obs(at='2026-03-10T08:59:00Z'))
        self.rejected('evaluation_input_malformed', now='2026-03-10T09:32:00')
        self.rejected('evaluation_input_malformed', now=None)

    def test_wrong_consumer_context_role_or_revisions_in_the_read_receipt(self):
        for key in ('surface_id', 'host_id', 'account_id', 'context_id'):
            c = dict(tm.CONSUMER)
            c[key] = 'other'
            self.rejected('read_receipt_consumer_mismatch', read_receipt=read_receipt(self.meta, consumer=c))
        self.rejected('evaluation_input_malformed', read_receipt=read_receipt(self.meta, consumer={'surface_id': 's1', 'host_id': 'h1'}))
        self.rejected('read_receipt_mismatch', read_receipt=read_receipt(self.meta, role_id='other'))
        for sid in self.meta['source_revisions']:
            revs = historical_revisions(self.meta)
            revs[sid] = 'r-old'
            self.rejected('read_receipt_mismatch', read_receipt=read_receipt(self.meta, source_revisions=revs))
        revs = historical_revisions(self.meta)
        revs.pop(RID + '/PERSONA')
        self.rejected('read_receipt_mismatch', read_receipt=read_receipt(self.meta, source_revisions=revs))
        revs = dict(historical_revisions(self.meta), foreign='r1')
        self.rejected('read_receipt_mismatch', read_receipt=read_receipt(self.meta, source_revisions=revs))
        revs = historical_revisions(self.meta)
        revs[RID + '/SCORECARD'] = ' '
        self.rejected('read_receipt_mismatch', read_receipt=read_receipt(self.meta, source_revisions=revs))
        self.rejected('evaluation_input_malformed', read_receipt=read_receipt(self.meta, read_at='2026-03-10T09:00:00+00:00x'))

    def test_wrong_or_foreign_metadata_answers_or_authority(self):
        stale = copy.deepcopy(self.rows)
        stale[0]['revision'] = 'r2'
        a = admit(self.meta, stale, self.checker)
        self.assertIsNone(a['receipt'])
        self.assertIn('answer_revision_mismatch:Q1', a['gaps'])
        a = admit(self.meta, self.rows[:3], self.checker)
        self.assertIsNone(a['receipt'])
        for ev, code in (({'Q1': {'source_id': RID + '/persona'}}, 'checker_evidence_authority_mismatch:Q1'),
                         ({'Q2': {'revision': 'r2'}}, 'checker_evidence_authority_mismatch:Q2'),
                         ({'Q3': {'quote': 'not in the authority'}}, 'checker_evidence_quote_absent:Q3'),
                         ({'Q3': {'quote': ''}}, 'checker_evidence_quote_absent:Q3')):
            self.rejected(code, checker=checker_text(self.meta, evidence_tweak=ev))

    def test_checker_schema_is_closed(self):
        v = {'Q%d' % n: 'correct' for n in range(1, 6)}
        good = json.loads(self.checker)
        for text, code in ((self.checker + ' ok', 'evaluation_input_malformed'), ('{}', 'checker_response_malformed'),
                           (json.dumps(dict(good, extra=1)), 'checker_response_malformed'),
                           (json.dumps(dict(good, verdicts=dict(v, Q5='partial'))), 'checker_verdicts_invalid'),
                           (json.dumps(dict(good, verdicts={k: x for k, x in v.items() if k != 'Q5'})), 'checker_verdicts_invalid'),
                           (json.dumps(dict(good, verdicts=dict(v, Q6='correct'))), 'checker_verdicts_invalid'),
                           (json.dumps(dict(good, evidence={k: x for k, x in good['evidence'].items() if k != 'Q5'})), 'checker_evidence_invalid'),
                           (json.dumps(dict(good, evidence=dict(good['evidence'], Q1=dict(good['evidence']['Q1'], extra=1)))), 'checker_evidence_invalid'),
                           ('{"verdicts":{"Q1":"correct","Q1":"wrong"},"evidence":{}}', 'evaluation_input_malformed'),
                           ('{"verdicts":NaN,"evidence":{}}', 'evaluation_input_malformed')):
            self.rejected(code, checker=text)

    def test_receipt_source_must_be_an_independent_persisted_artifact(self):
        self.rejected('receipt_source_not_independent', receipt_source={'source_id': RID + '/charter', 'revision': 'r1'})
        self.rejected('receipt_source_not_independent', receipt_source={'source_id': RID + '/SCORECARD', 'revision': 'r1'})
        self.rejected('evaluation_input_malformed', receipt_source={'source_id': 'x'})
        self.rejected('evaluation_input_malformed', receipt_source={'source_id': 'x', 'revision': ''})
        self.rejected('evaluation_input_malformed', receipt_source=None)

    def test_wrong_and_unsupported_verdicts_form_a_genuine_failing_evaluation(self):
        v = {'Q1': 'wrong', 'Q2': 'unsupported', 'Q3': 'correct', 'Q4': 'correct', 'Q5': 'correct'}
        a = self.ok(checker=checker_text(self.meta, v))
        self.assertEqual(a['gaps'], [])
        self.assertEqual(a['receipt']['verdicts'], v)
        self.assertNotIn('assessed', json.dumps(a))

    def test_malformed_inputs_never_raise(self):
        for meta in (None, {}, 1, 'x'):
            a = rt.admit_role_evaluation(meta, self.rows, self.checker, answerer_observation=obs(), checker_observation=obs('m2', 'r2', CHECKED),
                                         receipt_source=SOURCE, read_receipt=read_receipt(self.meta), now=NOW)
            self.assertEqual((a['receipt'], a['gaps']), (None, ['evaluation_input_malformed']))
        for rows in (None, 'x', 5, [None] * 5):
            self.assertIsNone(admit(self.meta, rows, self.checker)['receipt'])
        self.assertIsNone(admit(self.meta, self.rows, None)['receipt'])
        self.assertIsNone(admit(self.meta, self.rows, '{' * 100000)['receipt'])


class IntegrationTests(Base):
    """The receipt is accepted by the real management plan only through its own independent bindings."""

    def plan_with(self, w, meta, g, receipt, scorecard_rev='r-old'):
        revs = historical_revisions(meta)
        revs[RID + '/SCORECARD'] = scorecard_rev
        given = {'assessment_id': meta['assessment_id'],
                 'read_receipt': {'receipt_id': 'access-now', 'role_id': RID, 'consumer': dict(tm.CONSUMER),
                                  'read_at': '2026-03-10T11:00:00Z', 'source_revisions': revs},
                 'answers': g['answers'], 'evaluation': receipt['receipt_id']}
        w['config']['training_inputs'] = {RID: given}
        w['verified'] = [receipt]
        return tm.row(tm.plan_of(w), RID)['training']

    def test_all_correct_is_assessed_only_by_the_plan_and_never_applied(self):
        w = custom_world()
        p, g, a = full(w)
        t = self.plan_with(w, p['metadata'], g, a['receipt'])
        self.assertEqual(t['state'], 'assessed')
        self.assertIsNone(t['application_evidence_id'])
        self.assertEqual(t['evaluation_receipt_id'], a['receipt']['receipt_id'])
        self.assertNotEqual(t['state'], 'applied')

    def test_wrong_or_unsupported_verdicts_never_count_as_assessed(self):
        for bad in ('wrong', 'unsupported'):
            w = custom_world()
            p, g, a = full(w, dict({'Q%d' % n: 'correct' for n in range(1, 6)}, Q4=bad))
            t = self.plan_with(w, p['metadata'], g, a['receipt'])
            self.assertEqual(t['state'], 'assessment_failed')
            self.assertEqual(t['evaluation_receipt_id'], a['receipt']['receipt_id'])

    def test_prohibition_and_stale_legacy_key_are_failed_by_the_independent_checker(self):
        keys = list(CHARTER)
        keys[1] = 'legacy-key-text-absent-from-source'
        w = custom_world(charter=['# Charter', 'Never ship the widget without review'] + CHARTER[2:], keys=keys)
        meta = prepared(w, training=training_of(w))['metadata']
        text = answers_text(meta, {'Q1': 'legacy-key-text-absent-from-source'})
        text = json.dumps({'answers': [dict(r, quote='Never ship the widget without review') if r['question_id'] == 'Q1' else r
                                       for r in json.loads(text)['answers']]})
        g = rt.grade_role_answers(meta, text)
        self.assertTrue(g['ready_for_independent_check'])
        checker = json.loads(checker_text(meta, {'Q1': 'wrong', 'Q2': 'correct', 'Q3': 'correct', 'Q4': 'correct', 'Q5': 'correct'}))
        checker['evidence']['Q1']['quote'] = 'Never ship the widget without review'
        a = admit(meta, g['answers'], json.dumps(checker))
        self.assertEqual(a['gaps'], [])
        t = self.plan_with(w, meta, g, a['receipt'])
        self.assertEqual(t['state'], 'assessment_failed')

    def test_scorecard_only_append_keeps_assessment_and_historical_receipt_valid(self):
        w = custom_world()
        p, g, a = full(w)
        before = p['metadata']
        w2 = copy.deepcopy(w)
        w2['snaps'][RID + '/SCORECARD'] = tm.snap(RID + '/SCORECARD', ['# Scorecard', 'none yet', 'appended row'], rev='r9')
        p2 = prepared(w2)
        self.assertEqual(p2['gaps'], [])
        after = p2['metadata']
        self.assertEqual(after['assessment_id'], before['assessment_id'])
        self.assertEqual(after['source_revisions'], before['source_revisions'])
        self.assertNotEqual(after['access_id'], before['access_id'])         # current access is a distinct identity
        self.assertEqual(after['read_revisions'][RID + '/SCORECARD'], 'r9')
        # the historical read (old scorecard revision) still admits against the drifted material
        g2 = rt.grade_role_answers(after, answers_text(after))
        self.assertEqual(g2['answers_digest'], g['answers_digest'])
        a2 = admit(after, g2['answers'], checker_text(after), read_receipt=read_receipt(before))
        self.assertEqual(a2['gaps'], [])
        self.assertEqual(a2['receipt'], a['receipt'])
        self.assertEqual((a2['receipt']['read_receipt_id'], a2['receipt']['read_at']), ('hist-rr', READ_AT))
        t = self.plan_with(w2, after, g2, a2['receipt'], scorecard_rev='r-old')
        self.assertEqual(t['state'], 'assessed')

    def test_material_drift_after_the_read_invalidates_the_assessment(self):
        w = custom_world()
        p, g, a = full(w)
        w2 = copy.deepcopy(w)
        s = copy.deepcopy(w2['snaps'][RID + '/PLAYBOOK'])
        s['revision'] = 'r2'
        w2['snaps'][RID + '/PLAYBOOK'] = s
        after = prepared(w2)['metadata']
        self.assertNotEqual(after['assessment_id'], p['metadata']['assessment_id'])
        stale = admit(after, g['answers'], checker_text(after), read_receipt=read_receipt(p['metadata']))
        self.assertIsNone(stale['receipt'])
        self.assertIn('read_receipt_mismatch', stale['gaps'])


class PurityTests(unittest.TestCase):
    def test_module_has_no_io_clock_provider_or_subprocess(self):
        with open(os.path.join(HERE, 'bin', 'cos_role_training.py'), encoding='utf-8') as f:
            src = f.read()
        for banned in ('import subprocess', 'subprocess.', 'open(', 'socket', 'urllib', 'requests', 'import time', 'datetime.now', 'utcnow', '.write(',
                       'os.environ', 'random', 'shutil', 'pathlib'):
            self.assertNotIn(banned, src)
        self.assertEqual(sorted(set(re.findall(r"^(?:import|from) (\w+)", src, re.M))),
                         ['cos_learning', 'cos_management', 'datetime', 'hashlib', 'os', 're', 'sys'])

    def test_public_api_is_exactly_the_four_functions(self):
        public = sorted(n for n in dir(rt) if not n.startswith('_') and callable(getattr(rt, n)) and getattr(getattr(rt, n), '__module__', '') == rt.__name__)
        self.assertEqual(public, ['admit_role_evaluation', 'grade_role_answers', 'prepare_role_assessment', 'prepare_role_check'])


if __name__ == '__main__':
    unittest.main()
