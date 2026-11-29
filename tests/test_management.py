"""Tests for bin/cos_management.py. Run: python3 -m unittest discover -s tests

Pure unit cases over generic synthetic fixtures. They are not runtime model approvals and not proof of any
real business state; cross-host persistence, hosted readback and scheduling stay integration acceptance.
"""
import copy
import hashlib
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, 'bin'))
import cos_learning  # noqa: E402
import cos_management as cm  # noqa: E402

NOW = '2026-03-10T12:00:00Z'
EARLY = '2026-03-10T09:00:00Z'
OBSERVED = '2026-03-10T11:00:00Z'
ROLES = (('chief-1', 'chief'), ('coo-a', 'coo'), ('vp-1', 'vp'))
CONSUMER = {'surface_id': 's1', 'host_id': 'h1', 'account_id': 'acct1', 'context_id': 'ctx1'}
IDENTITY = ('surface_id', 'host_id', 'account_id', 'context_id')
CHARTER = ['# Charter', 'Own the widget line', 'Report weekly', 'Escalate blockers', 'Protect margin', 'Keep owners informed']


def read(name):
    with open(os.path.join(HERE, 'bin', name), encoding='utf-8') as f:
        return f.read()


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def mk_fact(sid, rev, lines, id, kind, subject, value=None, as_of=EARLY, line=1, cites=None):
    full = {k: None for k in cm.VALUE_SPEC[kind]}
    full.update(value or {})
    cites = cites if cites is not None else [{'source_id': sid, 'revision': rev, 'line': line, 'quote': lines[line - 1]}]
    return {'fact_id': id, 'kind': kind, 'subject_id': subject, 'value': full, 'as_of': as_of, 'citations': cites}


def snap(sid, lines, facts=(), authority='canonical_record', state='read', rev='r1', observed=OBSERVED):
    body = '\n'.join(lines)
    live = state in ('read', 'partial')
    return {'source_id': sid, 'locator': 'loc/' + sid, 'revision': rev if live else None, 'read_state': state,
            'observed_at': observed, 'body': body if live else None, 'body_sha256': sha(body) if state == 'read' else None,
            'authority': authority, 'facts': [mk_fact(sid, rev, lines, **f) for f in facts] if state != 'missing' else []}


def knowledge(r):
    # each recorded answer is stated by the very source line it cites
    return ['# Knowledge'] + ['- Q%d: What is rule %d? || A: %s || SRC: %s/charter || QUOTE: "%s"' % (n, n, CHARTER[n], r, CHARTER[n])
                              for n in range(1, 6)]


def goal_snap(r, sid=None, authority='canonical_record', objective='ship the widget', done='widget live'):
    sid = sid or r + '/goal'
    return snap(sid, ['# Goal', 'Objective: ' + objective, 'Done: ' + done],
                [dict(id=sid + ':f', kind='goal', subject=r + ':g', line=2,
                      value=dict(objective=objective, done_check=done, scope_id='scope-w'))], authority)


def world():
    roster, snaps = [], {}
    for r, kind in ROLES:
        smap = {'goals_primary': [r + '/goal'], 'charter': [r + '/charter']}
        for name in cm.FIVE:
            smap[name.lower()] = [r + '/' + name]
        roster.append({'role_id': r, 'kind': kind, 'parent_role_id': None, 'enabled': True, 'surfaces': ['s1'], 'source_map': smap})
        snaps[r + '/goal'] = goal_snap(r)
        snaps[r + '/charter'] = snap(r + '/charter', CHARTER)
        snaps[r + '/PERSONA'] = snap(r + '/PERSONA', ['# Persona', 'Calm operator'])
        snaps[r + '/PLAYBOOK'] = snap(r + '/PLAYBOOK', ['# Playbook', 'Check then act'])
        snaps[r + '/KNOWLEDGE'] = snap(r + '/KNOWLEDGE', knowledge(r))
        snaps[r + '/LESSONS'] = snap(r + '/LESSONS', ['# Lessons', '- CHECK no-rework | since 2026-01-01 | forbid /redo/ | avoid rework'])
        snaps[r + '/SCORECARD'] = snap(r + '/SCORECARD', ['# Scorecard', 'none yet'])
    config = {'schema': cm.SCHEMA, 'surface_id': 's1', 'host_id': 'h1', 'scheduled_for': NOW,
              'required_purposes_by_kind': {'chief': ['goals_primary', 'charter'], 'coo': ['goals_primary', 'charter'],
                                            'vp': ['goals_primary']},
              'freshness_seconds_by_kind': {}, 'recheck_seconds': 3600, 'lesson_inputs': {},
              'roster_proof': {'revision': 'reg-1', 'complete': True, 'expected_role_ids': [r for r, _ in ROLES]}}
    return {'roster': roster, 'snaps': snaps, 'config': config, 'prior': [], 'now': NOW}


def plan_of(w, **over):
    args = dict(roster=w['roster'], snapshots=list(w['snaps'].values()), prior_receipts=w['prior'], now=w['now'], config=w['config'],
                verified_training_evaluations=w.get('verified', ()))
    args.update(over)
    return cm.plan_management(**args)


def row(plan, rid):
    return next(r for r in plan['rows'] if r['role_id'] == rid)


def er(plan, rid):
    return row(plan, rid)['expected_review']


def review(plan):
    return {'schema': cm.SCHEMA, 'plan_id': plan['plan_id'], 'roles': [copy.deepcopy(r['expected_review']) for r in plan['rows']]}


def role(w, rid):
    return next(r for r in w['roster'] if r['role_id'] == rid)


def add_source(w, rid, purpose, sid, s):
    w['snaps'][sid] = s
    ids = role(w, rid)['source_map'].setdefault(purpose, [])
    if sid not in ids:
        ids.append(sid)


def identify(w, consumer=None):
    """Give the pass a real account/context so an independent assessment can bind to it."""
    c = consumer or CONSUMER
    w['config'].update({k: c[k] for k in IDENTITY})
    return w


def idworld():
    return identify(world())


def consumer_of(w):
    return {k: w['config'][k] for k in IDENTITY}


def training_inputs(plan, rid, **tweak):
    row_ = row(plan, rid)
    n = {q['question_id']: int(q['question_id'][1:]) for q in row_['training']['questions']}
    answers = [{'question_id': q, 'answer': CHARTER[i], 'source_id': rid + '/charter', 'revision': 'r1', 'quote': CHARTER[i]}
               for q, i in sorted(n.items())]
    revs = {rid + '/' + f: 'r1' for f in cm.FIVE}
    revs[rid + '/charter'] = 'r1'
    given = {'assessment_id': row_['training']['assessment_id'],
             'read_receipt': {'receipt_id': 'rr1', 'role_id': rid, 'consumer': dict(CONSUMER), 'read_at': EARLY,
                              'source_revisions': revs}, 'answers': answers, 'evaluation': None}
    given.update(tweak)
    return given


def verified(given, rid, consumer=None, verdicts=None, **tweak):
    """An explicit synthetic TRUSTED-HOST receipt (not a provider call): bound to the exact historical read, answers,
    questions, sources, consumer and two distinct observed executions. The module only validates these bindings."""
    revs = dict(given['read_receipt']['source_revisions'])
    revs.pop(rid + '/SCORECARD')
    r = {'receipt_id': 'ev1', 'receipt_source': {'source_id': 'host/verified-ev1', 'revision': 'e1'}, 'role_id': rid,
         'consumer': dict(consumer or CONSUMER), 'assessment_id': given['assessment_id'], 'read_receipt_id': 'hist-rr',
         'read_at': EARLY,
         'answers_digest': cm._digest(sorted([a['question_id'], a['answer'], a['source_id'], a['revision'], a['quote']]
                                             for a in given['answers'])),
         'source_revisions': revs,
         'answerer': {'principal_id': 'answerer-1', 'execution_id': 'run-a1', 'observed_at': '2026-03-10T09:10:00Z'},
         'checker': {'principal_id': 'judge-1', 'execution_id': 'run-c1', 'observed_at': '2026-03-10T09:30:00Z'},
         'verdicts': verdicts or {q: 'correct' for q in sorted({a['question_id'] for a in given['answers']})}}
    r.update(tweak)
    return r


def attach(w, rid, given, **kw):
    """Install the role's own answers plus (separately, host side) the verified receipt that grades them."""
    r = verified(given, rid, kw.pop('consumer', None) or consumer_of(w), **kw)
    given['evaluation'] = r['receipt_id']
    w['config'].setdefault('training_inputs', {})[rid] = given
    w['verified'] = [r]
    return r


def trained_world(rid='coo-a'):
    w = idworld()
    attach(w, rid, training_inputs(plan_of(w), rid))
    return w


def lesson_event(rid, origin, at, kind='lesson', supersedes=None, origin_kind='owner', scope='scope-w', evidence=()):
    ids = dict(owner_scope='own', brain_scope='brain', role_id=rid, origin_id=origin)
    return {'schema': 1, 'owner_scope': 'own', 'brain_scope': 'brain', 'role_id': rid,
            'event_id': cos_learning.event_id_for(**ids), 'origin_id': origin, 'origin_surface': 's1',
            'origin_account': 'acct1', 'origin_host': 'h1', 'recorded_at': at, 'scope': scope, 'kind': kind,
            'origin_kind': origin_kind, 'lesson_ref': {'source_id': rid + '/LESSONS', 'revision': 'r1', 'quote': 'q'},
            'evidence_refs': list(evidence), 'supersedes': supersedes}


def lscope(host='h1', account='acct1', work='scope-w', context=None):
    out = {'owner_scope': 'own', 'brain_scope': 'brain', 'work_scope': work, 'surface_id': 's1', 'account_id': account, 'host_id': host}
    if context:
        out['context_id'] = context
    return out


def consumed(ev, host='h1', account='acct1', at='2026-03-10T10:00:00Z', digest=None, context=None):
    out = {'owner_scope': 'own', 'brain_scope': 'brain', 'role_id': ev['role_id'], 'surface_id': 's1', 'account_id': account,
           'host_id': host, 'event_id': ev['event_id'], 'event_digest': digest or cos_learning.event_digest(ev),
           'consumed_at': at, 'application_evidence_id': None}
    if context:
        out['context_id'] = context
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.w = world()


# --------------------------------------------------------------- roster, coverage, fingerprint
class RosterTests(Base):
    def test_every_kind_gets_a_row_including_disabled_and_paused(self):
        w = self.w
        w['roster'].append({'role_id': 'coo-off', 'kind': 'coo', 'parent_role_id': None, 'enabled': False, 'surfaces': [], 'source_map': {}})
        w['config']['roster_proof']['expected_role_ids'].append('coo-off')
        add_source(w, 'vp-1', 'state', 'vp-1/pause', snap('vp-1/pause', ['# State', 'Paused by owner'], [
            dict(id='p1', kind='pause', subject='vp-1', value=dict(scope_id='role', authority_receipt_id='rcpt-1'), line=2)],
            authority='owner_record'))
        plan = plan_of(w)
        self.assertEqual([r['role_id'] for r in plan['rows']], ['chief-1', 'coo-a', 'coo-off', 'vp-1'])
        self.assertEqual(row(plan, 'coo-off')['mode'], 'disabled')
        self.assertEqual(row(plan, 'coo-off')['control']['execution_state'], 'disabled')
        self.assertEqual(row(plan, 'vp-1')['mode'], 'paused')
        self.assertTrue(plan['coverage']['complete'])
        json.dumps(plan)
        self.assertEqual(plan, plan_of(w))

    def test_duplicate_canonical_role_ids_rejected(self):
        self.w['roster'].append(copy.deepcopy(self.w['roster'][0]))
        with self.assertRaises(ValueError):
            plan_of(self.w)

    def test_absent_or_incomplete_roster_cannot_certify_coverage(self):
        cases = {}
        w = world(); w['config']['roster_proof'] = None; cases['roster_proof_missing'] = w
        w = world(); w['config']['roster_proof']['complete'] = False; cases['roster_proof_incomplete'] = w
        w = world(); w['config']['roster_proof']['expected_role_ids'].append('coo-ghost'); cases['roster_missing_ids'] = w
        w = world(); w['config']['roster_proof']['expected_role_ids'].remove('vp-1'); cases['roster_foreign_ids'] = w
        for code, world_ in cases.items():
            plan = plan_of(world_)
            self.assertFalse(plan['coverage']['complete'], code)
            self.assertIn(code, plan['coverage']['gap_codes'])
            self.assertEqual(len(plan['rows']), 3)
            grade = cm.grade_management(plan, review(plan))
            self.assertFalse(grade['passed'])
            self.assertFalse(grade['quality_measured'])
            self.assertEqual(grade['failure_kind'], 'coverage_incomplete')
            pay = cm.management_payload(plan, review(plan))
            self.assertEqual(pay['action_intents'], [])
            self.assertIsNone(pay['accepted_review'])
            self.assertEqual(len(pay['role_receipts']), 3)
        w = world(); w['roster'] = []; w['config']['roster_proof']['expected_role_ids'] = []
        plan = plan_of(w)
        self.assertIn('roster_empty', plan['coverage']['gap_codes'])
        self.assertFalse(cm.grade_management(plan, review(plan))['passed'])
        w = world(); w['config']['roster_proof']['expected_role_ids'].append('vp-1')
        with self.assertRaises(ValueError):
            plan_of(w)

    def test_review_rows_missing_duplicate_and_foreign(self):
        plan = plan_of(self.w)
        base = review(plan)
        g = cm.grade_management(plan, base)
        self.assertTrue(g['passed'], g)
        miss = copy.deepcopy(base); miss['roles'].pop()
        g = cm.grade_management(plan, miss)
        self.assertFalse(g['passed'])
        self.assertFalse(g['checks']['vp-1:present'])
        self.assertFalse(g['checks']['plan:row_count'])
        dup = copy.deepcopy(base); dup['roles'].append(copy.deepcopy(dup['roles'][0]))
        self.assertFalse(cm.grade_management(plan, dup)['checks']['plan:no_duplicate_roles'])
        foreign = copy.deepcopy(base); foreign['roles'][0]['role_id'] = 'coo-ghost'
        g = cm.grade_management(plan, foreign)
        self.assertFalse(g['checks']['plan:no_foreign_roles'])
        self.assertFalse(g['checks']['chief-1:present'])
        stale = copy.deepcopy(base); stale['plan_id'] = '0' * 64
        self.assertFalse(cm.grade_management(plan, stale)['checks']['plan:plan_id'])
        wrong_row = copy.deepcopy(base); wrong_row['roles'][1]['role_fingerprint'] = '1' * 64
        self.assertFalse(cm.grade_management(plan, wrong_row)['checks']['coo-a:fingerprint'])


class FingerprintTests(Base):
    def fp(self, w, rid='coo-a'):
        return row(plan_of(w), rid)['role_fingerprint']

    def test_semantic_changes_alter_fingerprint_and_reordering_does_not(self):
        base = self.fp(self.w)
        w = world(); w['snaps']['coo-a/goal'] = goal_snap('coo-a', objective='ship the gadget')
        self.assertNotEqual(self.fp(w), base)                                   # changed body
        w = world(); w['snaps']['coo-a/goal'] = goal_snap('coo-a', authority='owner_record')
        self.assertNotEqual(self.fp(w), base)                                   # authority
        w = world(); add_source(w, 'coo-a', 'goals_alias', 'coo-a/alias', goal_snap('coo-a', 'coo-a/alias', objective='ship the widget'))
        self.assertNotEqual(self.fp(w), base)                                   # alias binding
        w = world(); w['snaps']['coo-a/charter'] = snap('coo-a/charter', CHARTER, state='missing')
        self.assertNotEqual(self.fp(w), base)                                   # missing marker
        w = world(); add_source(w, 'coo-a', 'state', 'coo-a/state', snap('coo-a/state', ['# s', 'work claimed'], [
            dict(id='c1', kind='claim', subject='w1', line=2, value=dict(work_id='w1', owner_role_id='coo-a', state='claimed', scope_id='scope-w', accepted_receipt_id='a1'))],
            authority='claim_record'))
        self.assertNotEqual(self.fp(w), base)                                   # claim
        ev = lesson_event('coo-a', 'o1', EARLY)
        w = world(); w['config']['lesson_inputs'] = {'coo-a': {'events': [ev], 'consumed': [], 'scope': lscope()}}
        self.assertNotEqual(self.fp(w), base)                                   # lesson
        w = world(); w['roster'].reverse(); w['snaps'] = dict(reversed(list(w['snaps'].items())))
        self.assertEqual(self.fp(w), base)
        self.assertEqual(plan_of(w)['plan_id'], plan_of(self.w)['plan_id'])
        w = world(); role(w, 'coo-a')['surfaces'] = ['s1']
        w['config']['required_purposes_by_kind']['coo'].reverse()
        self.assertEqual(self.fp(w), base)

    def test_unchanged_role_carries_until_due_then_reviews(self):
        w = self.w
        first = plan_of(w)
        self.assertEqual(row(first, 'coo-a')['mode'], 'review_due')
        pay = cm.management_payload(first, review(first))
        w['prior'] = pay['role_receipts']
        w['now'] = '2026-03-10T12:59:59Z'
        self.assertEqual(row(plan_of(w), 'coo-a')['mode'], 'carried')
        w['now'] = '2026-03-10T13:00:00Z'
        self.assertEqual(row(plan_of(w), 'coo-a')['mode'], 'review_due')
        w['now'] = '2026-03-10T12:30:00Z'
        w['snaps']['coo-a/goal'] = goal_snap('coo-a', objective='ship the gadget')
        self.assertEqual(row(plan_of(w), 'coo-a')['mode'], 'review_due')
        # a carried role is still a row and a receipt
        w = world(); w['prior'] = pay['role_receipts']; w['now'] = '2026-03-10T12:10:00Z'
        again = plan_of(w)
        self.assertEqual(len(again['rows']), 3)
        self.assertEqual(len(cm.management_payload(again, review(again))['role_receipts']), 3)

    def test_unaccepted_prior_or_gap_prior_never_carries(self):
        w = self.w
        first = plan_of(w)
        bad = review(first); bad['roles'][0]['mode'] = 'carried'
        w['prior'] = cm.management_payload(first, bad)['role_receipts']
        w['now'] = '2026-03-10T12:10:00Z'
        self.assertTrue(all(r['mode'] == 'review_due' for r in plan_of(w)['rows']))

    def test_stale_future_and_changed_evidence_invalidate_carry(self):
        w = self.w
        w['config']['freshness_seconds_by_kind'] = {'goal': 14400}
        first = plan_of(w)
        w['prior'] = cm.management_payload(first, review(first))['role_receipts']
        w['now'] = '2026-03-10T12:30:00Z'                       # goal fact is 3.5h old: fresh
        self.assertEqual(row(plan_of(w), 'coo-a')['mode'], 'carried')
        w['now'] = '2026-03-10T13:30:00Z'                       # 4.5h: stale
        p = plan_of(w)
        self.assertEqual(row(p, 'coo-a')['mode'], 'gap')
        self.assertIn('stale_fact:coo-a/goal:f', row(p, 'coo-a')['gaps'])
        w2 = world()
        w2['snaps']['coo-a/goal'] = snap('coo-a/goal', ['# Goal', 'Objective: x', 'Done: y'], [
            dict(id='gf', kind='goal', subject='g', line=2, as_of='2026-03-10T13:00:00Z',
                 value=dict(objective='x', done_check='y', scope_id='s'))])
        p = plan_of(w2)
        self.assertIn('future_fact:gf', row(p, 'coo-a')['gaps'])
        self.assertIsNone(row(p, 'coo-a')['goal_id'])


# --------------------------------------------------------------- goal resolution
class GoalTests(Base):
    def scaffold_primary(self):
        w = self.w
        w['snaps']['coo-a/goal'] = snap('coo-a/goal', ['# Goal', 'Status: scaffold', 'TODO: write the goal'], [
            dict(id='sc', kind='goal', subject='coo-a:g', line=3, value=dict(objective='TODO: write the goal', done_check=None, scope_id=None))])
        return w

    def test_alias_beats_status_marked_scaffold(self):
        w = self.scaffold_primary()
        add_source(w, 'coo-a', 'goals_alias', 'coo-a/alias', goal_snap('coo-a', 'coo-a/alias', objective='ship the real widget'))
        p = plan_of(w)
        self.assertEqual(er(p, 'coo-a')['goal_source_id'], 'coo-a/alias')
        self.assertEqual(row(p, 'coo-a')['mode'], 'review_due')

    def test_scaffold_only_is_an_honest_gap(self):
        p = plan_of(self.scaffold_primary())
        r = row(p, 'coo-a')
        self.assertIsNone(r['goal_id'])
        self.assertEqual(r['mode'], 'gap')
        self.assertIn('goal_scaffold_only', r['gaps'])
        self.assertEqual(er(p, 'coo-a')['goal_status'], 'unknown')
        self.assertTrue(all(a['kind'] == 'record_gap' for a in er(p, 'coo-a')['actions']))

    def test_two_authoritative_contenders_conflict_unless_selected(self):
        w = self.w
        add_source(w, 'coo-a', 'goals_alias', 'coo-a/alias', goal_snap('coo-a', 'coo-a/alias', objective='different aim'))
        w['snaps']['coo-a/alias']['facts'][0]['subject_id'] = 'coo-a:g2'
        p = plan_of(w)
        self.assertIn('goal_ambiguous', row(p, 'coo-a')['gaps'])
        self.assertIsNone(row(p, 'coo-a')['goal_id'])
        w['config']['goal_selection'] = {'coo-a': 'coo-a/alias'}
        self.assertEqual(er(plan_of(w), 'coo-a')['goal_source_id'], 'coo-a/alias')
        w['config']['goal_selection'] = {'coo-a': 'coo-a/charter'}
        p = plan_of(w)
        self.assertIn('goal_selection_ineligible', row(p, 'coo-a')['gaps'])
        self.assertIsNone(row(p, 'coo-a')['goal_id'])

    def test_same_identity_same_content_dedups_but_different_content_conflicts(self):
        w = self.w
        add_source(w, 'coo-a', 'goals_alias', 'coo-a/copy', goal_snap('coo-a', 'coo-a/copy'))
        w['snaps']['coo-a/copy']['facts'][0]['subject_id'] = 'coo-a:g'
        self.assertIsNotNone(row(plan_of(w), 'coo-a')['goal_id'])
        w['snaps']['coo-a/copy'] = goal_snap('coo-a', 'coo-a/copy', objective='tampered copy')
        p = plan_of(w)
        self.assertIn('goal_conflict:coo-a:g', row(p, 'coo-a')['gaps'])

    def test_source_with_no_normalized_facts_never_yields_a_goal(self):
        w = self.w
        w['snaps']['coo-a/goal'] = snap('coo-a/goal', ['# Goal', 'Objective: ship the widget', 'Done: widget live'] + ['file %d' % i for i in range(30)])
        p = plan_of(w)
        r = row(p, 'coo-a')
        self.assertIsNone(r['goal_id'])
        self.assertIn('no_normalized_facts:coo-a/goal', r['gaps'])
        self.assertEqual(er(p, 'coo-a')['goal_status'], 'unknown')

    def test_authority_citation_and_source_state_gaps(self):
        w = self.w
        w['snaps']['chief-1/goal'] = goal_snap('chief-1', authority='surface_report')
        w['snaps']['coo-a/goal'] = goal_snap('coo-a')
        w['snaps']['coo-a/goal']['facts'][0]['citations'][0]['quote'] = 'Objective: fabricated'
        w['snaps']['vp-1/goal'] = snap('vp-1/goal', ['x'], state='partial')
        w['snaps']['vp-1/goal']['body_sha256'] = None
        p = plan_of(w)
        self.assertIn('authority_insufficient:chief-1/goal:f', row(p, 'chief-1')['gaps'])
        self.assertIn('citation_quote:coo-a/goal:f', row(p, 'coo-a')['gaps'])
        self.assertIn('source_partial:vp-1/goal', row(p, 'vp-1')['gaps'])
        w2 = world()
        w2['snaps']['chief-1/goal'] = goal_snap('chief-1'); w2['snaps']['chief-1/goal']['facts'][0]['citations'][0]['revision'] = 'old'
        w2['snaps']['coo-a/goal'] = snap('coo-a/goal', [], state='missing')
        w2['snaps']['vp-1/goal'] = goal_snap('vp-1'); w2['snaps']['vp-1/goal']['observed_at'] = '2026-03-11T00:00:00Z'
        p = plan_of(w2)
        self.assertIn('citation_revision:chief-1/goal:f', row(p, 'chief-1')['gaps'])
        self.assertIn('purpose_unreadable:goals_primary', row(p, 'coo-a')['gaps'])
        self.assertIn('source_future:vp-1/goal', row(p, 'vp-1')['gaps'])
        for rid in ('chief-1', 'coo-a', 'vp-1'):
            self.assertIsNone(row(p, rid)['goal_id'])
            self.assertEqual(row(p, rid)['mode'], 'gap')

    def test_goal_status_requires_independent_in_scope_done_check(self):
        w = self.w
        goal_id = 'coo-a/goal:f'

        def progress(authority, scope='scope-w', state='met'):
            add_source(w, 'coo-a', 'state', 'coo-a/state', snap('coo-a/state', ['# s', 'goal met'], [
                dict(id='pg', kind='progress', subject='coo-a:g', line=2, value=dict(work_id=None, state=state, goal_id=goal_id, scope_id=scope))],
                authority=authority))
            role(w, 'coo-a')['source_map']['state'] = ['coo-a/state']
            return er(plan_of(w), 'coo-a')

        self.assertEqual(progress('independent_check')['goal_status'], 'verified')
        self.assertEqual(progress('surface_report')['goal_status'], 'met_unverified')
        wrong = progress('independent_check', scope='scope-other')
        self.assertEqual(wrong['goal_status'], 'unknown')
        self.assertIn('goal_scope_mismatch:pg', wrong['gap_codes'])
        self.assertEqual(er(plan_of(self.w), 'chief-1')['goal_status'], 'unknown')   # no observation: never green


# --------------------------------------------------------------- pause, claims, metrics
class ControlTests(Base):
    def pause_world(self, surface='s1', host=None):
        w = self.w = world()
        add_source(w, 'coo-a', 'state', 'coo-a/pause', snap('coo-a/pause', ['# State', 'owner paused this role'], [
            dict(id='p1', kind='pause', subject='coo-a', line=2, value=dict(scope_id='role', surface_id=surface, host_id=host, authority_receipt_id='rc1'))],
            authority='owner_record'))
        return w

    def resume(self, w, scope='role', surface='s1', host=None, authority='owner_record', at='2026-03-10T10:00:00Z', rcpt='rc2'):
        w['snaps']['coo-a/resume'] = snap('coo-a/resume', ['# State', 'owner resumed'], [
            dict(id='r1', kind='resume', subject='coo-a', line=2, as_of=at, value=dict(scope_id=scope, surface_id=surface, host_id=host, authority_receipt_id=rcpt))],
            authority=authority)
        role(w, 'coo-a')['source_map']['state'].append('coo-a/resume')

    def test_pause_survives_missing_data_time_and_reset(self):
        w = self.pause_world()
        p = plan_of(w)
        self.assertEqual(row(p, 'coo-a')['mode'], 'paused')
        self.assertEqual(row(p, 'coo-a')['control']['execution_state'], 'held')
        w['prior'] = cm.management_payload(p, review(p))['role_receipts']
        del w['snaps']['coo-a/pause']                    # pause evidence vanished (reset / provider credit return)
        role(w, 'coo-a')['source_map']['state'] = []
        w['now'] = '2026-03-17T12:00:00Z'                # a week later
        later = plan_of(w)
        self.assertEqual(row(later, 'coo-a')['mode'], 'paused')
        self.assertEqual(row(later, 'coo-a')['control']['pauses'][0]['pause_id'], 'p1')
        self.assertEqual([a for a in er(later, 'coo-a')['actions']], [])

    def test_resume_needs_matching_scope_and_owner_authority(self):
        for kwargs in (dict(surface='other'), dict(host='hx'), dict(scope='other-role'), dict(authority='surface_report'),
                       dict(at='2026-03-10T08:00:00Z'), dict(rcpt=None)):
            w = self.pause_world()
            self.resume(w, **kwargs)
            self.assertEqual(row(plan_of(w), 'coo-a')['mode'], 'paused', kwargs)
        w = self.pause_world()
        self.resume(w)
        p = plan_of(w)
        self.assertNotEqual(row(p, 'coo-a')['mode'], 'paused')
        self.assertEqual(row(p, 'coo-a')['control']['pauses'], [])

    def test_pause_on_another_surface_is_recorded_not_applied(self):
        w = self.pause_world(surface='s2')
        p = plan_of(w)
        self.assertNotEqual(row(p, 'coo-a')['mode'], 'paused')
        self.assertEqual(row(p, 'coo-a')['control']['pauses'][0]['surface_id'], 's2')

    def test_unverifiable_pause_evidence_holds_instead_of_assuming_none(self):
        w = self.pause_world()
        w['snaps']['coo-a/pause']['facts'][0]['citations'][0]['quote'] = 'forged'
        p = plan_of(w)
        self.assertEqual(row(p, 'coo-a')['control']['pause_state'], 'unknown')
        self.assertEqual(row(p, 'coo-a')['control']['execution_state'], 'held')
        self.assertEqual(row(p, 'coo-a')['mode'], 'gap')

    def claim_world(self, state='claimed', accepted='a1', extra=()):
        w = self.w = world()
        facts = [dict(id='c1', kind='claim', subject='w1', line=2, value=dict(work_id='w1', owner_role_id='coo-a', state=state, scope_id='scope-w', accepted_receipt_id=accepted))]
        facts += list(extra)
        add_source(w, 'coo-a', 'state', 'coo-a/state', snap('coo-a/state', ['# s', 'work line', 'more'], facts, authority='claim_record'))
        return w

    def test_accepted_claim_stays_with_owner_and_is_never_redispatched(self):
        p = plan_of(self.claim_world())
        work = er(p, 'coo-a')['work'][0]
        self.assertEqual((work['id'], work['state'], work['claim_id']), ('w1', 'claimed', 'c1'))
        kinds = {a['kind'] for a in er(p, 'coo-a')['actions']}
        self.assertNotIn('request_readback', kinds)
        self.assertEqual(row(p, 'coo-a')['claim_ids'], ['c1'])

    def test_uncertain_claim_requires_readback_and_holds(self):
        for state, accepted in (('unknown', 'a1'), ('conflicting', 'a1'), ('claimed', None)):
            p = plan_of(self.claim_world(state, accepted))
            self.assertEqual(er(p, 'coo-a')['work'][0]['state'], 'uncertain', state)
            self.assertEqual(row(p, 'coo-a')['control']['execution_state'], 'held')
            self.assertIn(('request_readback', 'w1'), [(a['kind'], a['target_id']) for a in er(p, 'coo-a')['actions']])
        for a in er(p, 'coo-a')['actions']:
            self.assertIn(a['kind'], cm.ACTION_KINDS)

    def test_no_replacement_owner_or_role_creation_from_missing_evidence(self):
        w = self.w
        for r in ('chief-1', 'coo-a', 'vp-1'):
            for sid in list(role(w, r)['source_map']['charter']) + list(role(w, r)['source_map']['goals_primary']):
                w['snaps'][sid] = snap(sid, [], state='unavailable')
        p = plan_of(w)
        for rid in ('chief-1', 'coo-a', 'vp-1'):
            self.assertEqual(row(p, rid)['mode'], 'gap')
            self.assertEqual({a['kind'] for a in er(p, rid)['actions']}, {'record_gap'})
        grade = cm.grade_management(p, review(p))
        self.assertTrue(grade['passed'])               # a truthful gap is good review quality ...
        self.assertTrue(grade['gaps'])                 # ... but stays visible and is not operational proof

    def metric_world(self, number, authority='independent_check', purpose='daily_business', start='2026-03-10T00:00:00Z', fresh=True):
        w = self.w = world()
        if fresh:
            w['config']['freshness_seconds_by_kind'] = {'daily_metric': 86400}
        add_source(w, 'coo-a', purpose, 'coo-a/metric', snap('coo-a/metric', ['# Daily', 'metric line'], [
            dict(id='m1', kind='daily_metric', subject='daily-units', line=2,
                 value=dict(measure_id='daily-units', number=number, unit='units', window_start=start, window_end='2026-03-10T08:00:00Z'))],
            authority=authority))
        return w

    def test_unknown_metric_is_null_and_measured_zero_is_zero(self):
        unknown = er(plan_of(self.metric_world(None)), 'coo-a')
        self.assertEqual(unknown['metrics'], [{'id': 'daily-units', 'value': None, 'evidence_id': 'm1'}])
        self.assertIn('metric_unknown:daily-units', unknown['gap_codes'])
        self.setUp()
        zero = er(plan_of(self.metric_world(0)), 'coo-a')
        self.assertEqual(zero['metrics'][0]['value'], 0)
        self.assertNotIn('metric_unknown:daily-units', zero['gap_codes'])
        self.setUp()
        self.assertEqual(er(plan_of(self.metric_world(42.5)), 'coo-a')['metrics'][0]['value'], 42.5)
        self.setUp()
        nofresh = er(plan_of(self.metric_world(0, fresh=False)), 'coo-a')
        self.assertIsNone(nofresh['metrics'][0]['value'])
        self.assertIn('zero_unproven:daily-units', nofresh['gap_codes'])
        self.setUp()
        badwin = er(plan_of(self.metric_world(5, start='2026-03-10T09:00:00Z')), 'coo-a')   # start after end
        self.assertIsNone(badwin['metrics'][0]['value'])

    def test_null_and_zero_stay_distinct_through_grade_and_payload(self):
        for number, expect in ((None, None), (0, 0)):
            self.setUp()
            p = plan_of(self.metric_world(number))
            self.assertTrue(cm.grade_management(p, review(p))['passed'])
            forged = review(p)
            forged['roles'][[r['role_id'] for r in p['rows']].index('coo-a')]['metrics'][0]['value'] = 0 if number is None else None
            self.assertFalse(cm.grade_management(p, forged)['checks']['coo-a:metrics'])
            pay = cm.management_payload(p, review(p))
            got = next(r for r in pay['role_receipts'] if r['role_id'] == 'coo-a')['metrics'][0]['value']
            self.assertEqual(got, expect)
            self.assertIs(type(got), type(expect))

    def test_metric_provenance_only_from_configured_daily_business_source(self):
        out = er(plan_of(self.metric_world(1000, purpose='report')), 'coo-a')
        self.assertEqual(out['metrics'], [])
        self.setUp()
        out = plan_of(self.metric_world(1000, authority='surface_report'))
        self.assertEqual(er(out, 'coo-a')['metrics'], [])
        self.assertIn('authority_insufficient:m1', er(out, 'coo-a')['gap_codes'])
        self.setUp()
        w = self.w
        add_source(w, 'coo-a', 'daily_business', 'coo-a/empty', snap('coo-a/empty', ['# Daily', 'revenue 100']))
        self.assertIn('no_normalized_facts:coo-a/empty', er(plan_of(w), 'coo-a')['gap_codes'])

    def test_owner_priorities_keep_their_configured_order(self):
        w = self.w
        facts = [dict(id='pr%d' % i, kind='priority', subject='p%d' % i, line=i + 1, value=dict(rank=rk, scope_id='scope-w'))
                 for i, rk in ((1, 3), (2, 1), (3, 2))]
        add_source(w, 'coo-a', 'owner_priorities', 'coo-a/prio', snap('coo-a/prio', ['# P', 'a', 'b', 'c'], facts, authority='owner_record'))
        self.assertEqual(er(plan_of(w), 'coo-a')['chosen_priority_ids'], ['pr2', 'pr3', 'pr1'])
        w['snaps']['coo-a/prio']['facts'][0]['value']['rank'] = 1
        p = plan_of(w)
        self.assertIn('priority_rank_conflict:scope-w', er(p, 'coo-a')['gap_codes'])
        forged = review(p)
        forged['roles'][1]['chosen_priority_ids'].reverse()
        self.assertFalse(cm.grade_management(p, forged)['passed'])


# --------------------------------------------------------------- effects, claims, authority in grading
class AuthorityTests(Base):
    def effect_world(self, effect, claim_scope='scope-w', progress='done_claimed'):
        w = self.w = world()
        facts = [dict(id='c1', kind='claim', subject='w1', line=2, value=dict(work_id='w1', owner_role_id='coo-a', state='claimed', scope_id=claim_scope, accepted_receipt_id='a1')),
                 dict(id='pg', kind='progress', subject='w1', line=3, value=dict(work_id='w1', state=progress, goal_id=None, scope_id=claim_scope))]
        if effect is not None:
            facts.append(dict(id='ef', kind='effect', subject='w1', line=3, value=dict(work_id='w1', **effect)))
        add_source(w, 'coo-a', 'state', 'coo-a/state', snap('coo-a/state', ['# s', 'claim', 'done'], facts, authority='independent_check'))
        # claims need claim authority: carry them from their own source
        w['snaps']['coo-a/state']['facts'] = [f for f in w['snaps']['coo-a/state']['facts'] if f['kind'] != 'claim']
        add_source(w, 'coo-a', 'state', 'coo-a/claims', snap('coo-a/claims', ['# s', 'claim'], [facts[0]], authority='claim_record'))
        return er(plan_of(w), 'coo-a')

    def test_completion_claims_need_matching_trusted_receipts(self):
        ok = dict(scope_id='scope-w', state='succeeded', execution_receipt_id='ex1', check_id='chk1')
        self.assertEqual(self.effect_world(ok)['work'][0]['state'], 'effect_verified')
        self.setUp()
        out = self.effect_world(dict(ok, execution_receipt_id=None))
        self.assertEqual(out['work'][0]['state'], 'effect_unverified')
        self.assertIn('effect_unproven:w1', out['gap_codes'])
        self.setUp()
        out = self.effect_world(dict(ok, scope_id='scope-other'))
        self.assertEqual(out['work'][0]['state'], 'effect_unverified')
        self.assertIn('scope_mismatch:w1', out['gap_codes'])
        self.setUp()
        out = self.effect_world(None)                                  # progress says done, nothing proves an effect
        self.assertEqual(out['work'][0]['state'], 'effect_unverified')
        self.assertIn('completion_unproven:w1', out['gap_codes'])
        self.assertIn('request_readback', {a['kind'] for a in out['actions']})
        self.setUp()
        self.assertEqual(self.effect_world(dict(ok, state='unknown'))['work'][0]['state'], 'uncertain')

    def test_model_cannot_invent_claims_effects_delegation_or_authority(self):
        w = world()
        add_source(w, 'coo-a', 'state', 'coo-a/claims', snap('coo-a/claims', ['# s', 'claim'], [
            dict(id='c1', kind='claim', subject='w1', line=2, value=dict(work_id='w1', owner_role_id='coo-a', state='claimed', scope_id='scope-w', accepted_receipt_id='a1'))],
            authority='claim_record'))
        p = plan_of(w)
        idx = [r['role_id'] for r in p['rows']].index('coo-a')

        def bad(mutate, name, expect):
            rv = review(p)
            mutate(rv['roles'][idx])
            g = cm.grade_management(p, rv)
            self.assertFalse(g['passed'], name)
            self.assertFalse(g['checks'][expect], name)

        bad(lambda r: r['work'][0].update(claim_id='c-invented'), 'invented claim id', 'coo-a:work')
        bad(lambda r: r['work'][0].update(state='effect_verified'), 'effect without receipt', 'coo-a:work')
        bad(lambda r: r['work'].append({'id': 'w-new', 'state': 'effect_verified', 'claim_id': None, 'evidence_id': None, 'next_proof_id': None}), 'invented work', 'coo-a:work')
        bad(lambda r: r.update(goal_status='verified'), 'unproven goal', 'coo-a:goal_status')
        bad(lambda r: r.update(narrative='I verified all five files were read'), 'narrative', 'coo-a:shape')
        bad(lambda r: r['actions'].append({'kind': 'reassign', 'target_id': 'w1', 'evidence_ids': [], 'due_at': None}), 'delegation', 'coo-a:actions')
        bad(lambda r: r['actions'].append({'kind': 'record_gap', 'target_id': 'approve-everything', 'evidence_ids': [], 'due_at': None}), 'arbitrary target', 'coo-a:actions')
        bad(lambda r: r.update(mode='carried' if r['mode'] != 'carried' else 'review_due'), 'mode', 'coo-a:mode')
        bad(lambda r: r['training'].update(state='applied', application_evidence_id='made-up'), 'training claim', 'coo-a:training')
        bad(lambda r: r['gap_codes'].clear(), 'hidden gaps', 'coo-a:gap_codes')
        rv = review(p); rv['roles'][idx]['approve'] = True
        self.assertFalse(cm.grade_management(p, rv)['checks']['coo-a:shape'])
        rv = review(p); rv['extra'] = 1
        self.assertFalse(cm.grade_management(p, rv)['passed'])
        pay = cm.management_payload(p, review(p))
        for intent in pay['action_intents']:
            self.assertIn(intent['kind'], cm.ACTION_KINDS)
            self.assertTrue(intent['requires_host_authority'])


# --------------------------------------------------------------- training
class TrainingTests(Base):
    def test_assessment_uses_the_roles_own_five_questions_and_hides_the_answers(self):
        p = plan_of(self.w)
        t = row(p, 'coo-a')['training']
        self.assertEqual([q['question_id'] for q in t['questions']], ['Q1', 'Q2', 'Q3', 'Q4', 'Q5'])
        self.assertEqual(t['questions'][0], {'question_id': 'Q1', 'text': 'What is rule 1?', 'source_id': 'coo-a/charter'})
        text = json.dumps(p)
        for n in range(1, 6):
            self.assertNotIn(CHARTER[n], text)                    # recorded answers never leave the module
        self.assertEqual(t['state'], 'assessment_pending')
        self.assertEqual(set(t['reading_source_ids']), {'coo-a/' + n for n in cm.FIVE} | {'coo-a/charter', 'coo-a/goal'})
        # each role gets its own questions, not a shared generic quiz
        self.assertNotEqual(row(p, 'chief-1')['training']['assessment_id'], t['assessment_id'])

    def test_five_files_and_five_questions_are_all_required(self):
        w = self.w
        del role(w, 'coo-a')['source_map']['scorecard']
        self.assertIn('training_file_missing:SCORECARD', row(plan_of(w), 'coo-a')['gaps'])
        w = world()
        w['snaps']['coo-a/KNOWLEDGE'] = snap('coo-a/KNOWLEDGE', knowledge('coo-a')[:4])
        p = plan_of(w)
        self.assertIn('training_questions_insufficient', row(p, 'coo-a')['gaps'])
        self.assertEqual(row(p, 'coo-a')['training']['questions'], [])
        w = world()
        lines = knowledge('coo-a'); lines[2] = lines[2].replace('Report weekly', 'Invented quote')
        w['snaps']['coo-a/KNOWLEDGE'] = snap('coo-a/KNOWLEDGE', lines)
        self.assertIn('training_quote_unverified:Q2', row(plan_of(w), 'coo-a')['gaps'])
        w = world()
        lines = knowledge('coo-a'); lines[3] = lines[3].replace('coo-a/charter', 'outside/source')
        w['snaps']['coo-a/KNOWLEDGE'] = snap('coo-a/KNOWLEDGE', lines)
        self.assertIn('training_source_inaccessible:Q3', row(plan_of(w), 'coo-a')['gaps'])
        w = world()
        lines = knowledge('coo-a'); lines[2] = lines[1].replace('Q1', 'Q2')
        w['snaps']['coo-a/KNOWLEDGE'] = snap('coo-a/KNOWLEDGE', lines)
        self.assertIn('training_question_duplicate:Q2', row(plan_of(w), 'coo-a')['gaps'])
        w = world()
        w['snaps']['coo-a/LESSONS'] = snap('coo-a/LESSONS', ['# L', '- CHECK broken format'])
        self.assertIn('lesson_check_unsupported:line2', row(plan_of(w), 'coo-a')['gaps'])
        self.assertIn('lesson_check_missing', row(plan_of(w), 'coo-a')['gaps'])

    def state(self, w, rid='coo-a'):
        return er(plan_of(w), rid)['training']['state']

    def test_exact_answers_with_source_quote_and_receipt_are_assessed(self):
        self.assertEqual(self.state(trained_world()), 'assessed')

    def test_wrong_fabricated_replayed_or_generic_answers_fail(self):
        base = plan_of(idworld())

        def given_world(given):
            w = idworld()
            w['config']['training_inputs'] = {'coo-a': given}
            return w

        wrong = training_inputs(base, 'coo-a'); wrong['answers'][0]['answer'] = 'something else'
        w = given_world(wrong)
        p = plan_of(w)                                       # no verified receipt: never assessed, never a key-echo verdict
        self.assertEqual(er(p, 'coo-a')['training']['state'], 'assessment_pending')
        self.assertIn('training_evaluation_missing', row(p, 'coo-a')['gaps'])
        attach(w, 'coo-a', wrong, verdicts={'Q1': 'wrong', 'Q2': 'correct', 'Q3': 'correct', 'Q4': 'correct', 'Q5': 'correct'})
        p = plan_of(w)
        self.assertEqual(er(p, 'coo-a')['training']['state'], 'assessment_failed')
        self.assertIn('training_answer_wrong:Q1', row(p, 'coo-a')['gaps'])
        fake = training_inputs(base, 'coo-a'); fake['answers'][1]['quote'] = 'a quote nobody wrote'
        self.assertIn('training_answer_source_unverified:Q2', row(plan_of(given_world(fake)), 'coo-a')['gaps'])
        generic = training_inputs(base, 'coo-a'); generic['answers'].append(
            {'question_id': 'G1', 'answer': 'be good', 'source_id': 'coo-a/charter', 'revision': 'r1', 'quote': CHARTER[1]})
        self.assertIn('training_unknown_question:G1', row(plan_of(given_world(generic)), 'coo-a')['gaps'])
        short = training_inputs(base, 'coo-a'); short['answers'].pop()
        self.assertIn('training_answer_missing:Q5', row(plan_of(given_world(short)), 'coo-a')['gaps'])
        other = training_inputs(base, 'chief-1')                                     # another role's proof replayed
        self.assertEqual(self.state(given_world(other)), 'assessment_stale')
        old = training_inputs(base, 'coo-a'); old['read_receipt']['source_revisions']['coo-a/PERSONA'] = 'r0'
        p = plan_of(given_world(old))
        self.assertEqual(er(p, 'coo-a')['training']['state'], 'assessment_stale')
        self.assertIn('training_read_receipt_mismatch', row(p, 'coo-a')['gaps'])
        wrongrev = training_inputs(base, 'coo-a'); wrongrev['answers'][2]['revision'] = 'r0'
        self.assertIn('training_answer_source_unverified:Q3', row(plan_of(given_world(wrongrev)), 'coo-a')['gaps'])

    def test_reworded_answer_is_assessed_only_by_a_matching_verified_receipt(self):
        w = idworld()
        given = training_inputs(plan_of(w), 'coo-a'); given['answers'][0]['answer'] = 'reworded but correct'
        w['config']['training_inputs'] = {'coo-a': given}
        self.assertEqual(self.state(w), 'assessment_pending')
        attach(w, 'coo-a', given)
        self.assertEqual(self.state(w), 'assessed')
        w['verified'][0]['source_revisions']['coo-a/charter'] = 'r0'                    # receipt bound to other sources
        p = plan_of(w)
        self.assertEqual(er(p, 'coo-a')['training']['state'], 'assessment_stale')
        self.assertIn('training_evaluation_mismatch', row(p, 'coo-a')['gaps'])

    def test_changed_training_invalidates_the_stale_assessment(self):
        w = trained_world()
        self.assertEqual(self.state(w), 'assessed')
        w['snaps']['coo-a/PLAYBOOK'] = snap('coo-a/PLAYBOOK', ['# Playbook', 'new rule'], rev='r2')
        p = plan_of(w)
        self.assertEqual(er(p, 'coo-a')['training']['state'], 'assessment_stale')
        self.assertIn('training_assessment_stale', row(p, 'coo-a')['gaps'])


class ApplicationTests(Base):
    def app_world(self, with_lesson=True, with_app=True, app_authority='independent_check', app_scope='scope-w', consume=True,
                  lesson_at='2026-03-10T08:00:00Z', read_at='2026-03-10T08:30:00Z'):
        w = trained_world()
        ev = lesson_event('coo-a', 'o1', lesson_at)
        add_source(w, 'coo-a', 'state', 'coo-a/assign', snap('coo-a/assign', ['# A', 'first assignment', 'lesson', 'applied'], [
            dict(id='as1', kind='assignment', subject='a1', line=2, as_of='2026-03-10T09:00:00Z',
                 value=dict(work_id='w1', scope_id='scope-w', accepted_receipt_id='acc1', **CONSUMER)),
            dict(id='ls1', kind='lesson', subject='l1', line=3, as_of=lesson_at, value=dict(event_id=ev['event_id'], scope_id='scope-w'))],
            authority='canonical_record'))
        if with_app:
            add_source(w, 'coo-a', 'evidence', 'coo-a/check', snap('coo-a/check', ['# C', 'check', 'ok'], [
                dict(id='la1', kind='lesson_application', subject='la', line=3, as_of='2026-03-10T10:00:00Z',
                     value=dict(event_id=ev['event_id'], assignment_id='as1', scope_id=app_scope, check_id='chk-1', **CONSUMER))],
                authority=app_authority))
        if not with_lesson:
            w['snaps']['coo-a/assign']['facts'] = [f for f in w['snaps']['coo-a/assign']['facts'] if f['kind'] != 'lesson']
        w['config']['lesson_inputs'] = {'coo-a': {'events': [ev], 'consumed': [consumed(ev, at=read_at, context='ctx1')] if consume else [],
                                               'scope': lscope(context='ctx1')}}
        w['_ev'] = ev
        return w

    def t(self, w):
        return er(plan_of(w), 'coo-a')['training']

    def test_dated_lesson_plus_independent_assignment_proof_is_applied(self):
        t = self.t(self.app_world())
        self.assertEqual((t['state'], t['application_evidence_id']), ('applied', 'la1'))

    def test_access_citation_or_reported_application_alone_is_not_application(self):
        t = self.t(self.app_world(with_app=False))
        self.assertEqual(t['state'], 'application_unverified')
        p = plan_of(self.app_world(with_app=False))
        self.assertTrue(row(p, 'coo-a')['training']['next_proof_id'].startswith('np:'))
        self.assertIn(('recheck', row(p, 'coo-a')['training']['next_proof_id']), [(a['kind'], a['target_id']) for a in er(p, 'coo-a')['actions']])
        self.assertEqual(self.t(self.app_world(app_authority='surface_report'))['state'], 'application_unverified')
        self.assertEqual(self.t(self.app_world(app_scope='scope-other'))['state'], 'application_unverified')
        self.assertEqual(self.t(self.app_world(with_lesson=False))['state'], 'application_unverified')
        self.assertEqual(self.t(self.app_world(lesson_at='2026-03-10T09:30:00Z', read_at='2026-03-10T10:00:00Z'))['state'], 'application_unverified')  # lesson postdates assignment

    def test_unread_lesson_blocks_with_visible_reload(self):
        w = self.app_world(consume=False)
        p = plan_of(w)
        self.assertEqual(er(p, 'coo-a')['training']['state'], 'reload_pending')
        self.assertIn('lesson_reload_pending:' + w['_ev']['event_id'], row(p, 'coo-a')['gaps'])

    def test_no_assignment_yet_means_assessed_without_false_application(self):
        w = trained_world()
        self.assertEqual(self.t(w)['state'], 'assessed')
        self.assertIsNone(self.t(w)['application_evidence_id'])


# --------------------------------------------------------------- obligations
class ObligationTests(Base):
    def correction_world(self, recheck=None, route='vp-1'):
        w = self.w = world()
        facts = [dict(id='cr1', kind='correction', subject='fix-report', line=2, as_of='2026-03-10T08:00:00Z',
                      value=dict(work_id='w1', route_role_id=route, recheck_due_at='2026-03-11T00:00:00Z', next_proof_id='np-fix'))]
        add_source(w, 'coo-a', 'state', 'coo-a/corr', snap('coo-a/corr', ['# C', 'owner correction'], facts, authority='owner_record'))
        add_source(w, 'coo-a', 'state', 'coo-a/claims', snap('coo-a/claims', ['# s', 'claim'], [
            dict(id='c1', kind='claim', subject='w1', line=2, value=dict(work_id='w1', owner_role_id='coo-a', state='claimed', scope_id='scope-w', accepted_receipt_id='a1'))],
            authority='claim_record'))
        if recheck:
            add_source(w, 'coo-a', 'evidence', 'coo-a/recheck', snap('coo-a/recheck', ['# R', 'rechecked'], [
                dict(id='rc1', kind='recheck', subject='fix-report', line=2, as_of='2026-03-10T10:00:00Z', value=dict(correction_id='cr1', **recheck))],
                authority='independent_check'))
        return w

    def test_correction_keeps_id_owner_next_proof_and_routes(self):
        p = plan_of(self.correction_world())
        c = er(p, 'coo-a')['corrections'][0]
        self.assertEqual((c['id'], c['route_role_id'], c['state'], c['next_proof_id']), ('cr1', 'vp-1', 'pending', 'np-fix'))
        self.assertIn(('route_correction', 'cr1'), [(a['kind'], a['target_id']) for a in er(p, 'coo-a')['actions']])
        self.assertEqual(row(p, 'coo-a')['correction_ids'], ['cr1'])
        w = self.correction_world(route='nobody')
        self.assertIn('route_role_unknown:cr1', er(plan_of(w), 'coo-a')['gap_codes'])

    def test_disappearance_never_closes_a_pending_obligation(self):
        w = self.correction_world()
        p1 = plan_of(w)
        w['prior'] = cm.management_payload(p1, review(p1))['role_receipts']
        w['snaps'].pop('coo-a/corr')
        role(w, 'coo-a')['source_map']['state'].remove('coo-a/corr')
        w['now'] = '2026-03-10T12:30:00Z'
        p2 = plan_of(w)
        c = er(p2, 'coo-a')['corrections'][0]
        self.assertEqual((c['id'], c['state'], c['next_proof_id']), ('cr1', 'pending', 'np-fix'))
        self.assertIn('obligation_missing_from_sources:cr1', er(p2, 'coo-a')['gap_codes'])

    def test_closure_requires_matching_trusted_recheck(self):
        good = dict(scope_id='scope-w', verdict='closed', check_id='chk9')
        c = er(plan_of(self.correction_world(good)), 'coo-a')['corrections'][0]
        self.assertEqual((c['state'], c['evidence_id'], c['next_proof_id']), ('closed', 'rc1', None))
        self.setUp()
        wrong = er(plan_of(self.correction_world(dict(good, scope_id='scope-other'))), 'coo-a')
        self.assertEqual(wrong['corrections'][0]['state'], 'pending')
        self.assertIn('closure_unbound:cr1', wrong['gap_codes'])
        self.setUp()
        self.assertEqual(er(plan_of(self.correction_world(dict(good, check_id=None))), 'coo-a')['corrections'][0]['state'], 'pending')
        self.setUp()
        failed = er(plan_of(self.correction_world(dict(good, verdict='failed'))), 'coo-a')['corrections'][0]
        self.assertEqual(failed['state'], 'recheck_failed')

    def test_due_recheck_forces_review_and_action(self):
        w = self.correction_world()
        p1 = plan_of(w)
        w['prior'] = cm.management_payload(p1, review(p1))['role_receipts']
        w['now'] = '2026-03-11T00:00:00Z'
        w['config']['recheck_seconds'] = 10 ** 6
        p2 = plan_of(w)
        self.assertEqual(er(p2, 'coo-a')['corrections'][0]['state'], 'recheck_due')
        self.assertEqual(row(p2, 'coo-a')['mode'], 'review_due')
        self.assertIn(('recheck', 'cr1'), [(a['kind'], a['target_id']) for a in er(p2, 'coo-a')['actions']])

    def test_commitments_carry_and_come_due(self):
        w = self.w
        add_source(w, 'coo-a', 'commitments', 'coo-a/commit', snap('coo-a/commit', ['# C', 'send report'], [
            dict(id='cm1', kind='commitment', subject='send-report', line=2, value=dict(due_at='2026-03-10T11:00:00Z', owner_role_id='coo-a', state='open', next_proof_id=None))],
            authority='owner_record'))
        item = er(plan_of(w), 'coo-a')['work'][0]
        self.assertEqual((item['id'], item['state']), ('send-report', 'due'))
        w['snaps']['coo-a/commit']['facts'][0]['value']['state'] = 'closed'
        w['snaps']['coo-a/commit']['authority'] = 'surface_report'
        w['snaps']['coo-a/commit']['facts'][0]['value']['owner_role_id'] = 'coo-a'
        out = er(plan_of(w), 'coo-a')
        self.assertEqual(out['work'][0]['state'], 'due')               # a surface report cannot close it
        self.assertIn('closure_unproven:send-report', out['gap_codes'])


# --------------------------------------------------------------- strict inputs
class StrictInputTests(Base):
    def bad(self, mutate):
        w = world()
        mutate(w)
        with self.assertRaises(ValueError):
            plan_of(w)

    def test_malformed_trusted_inputs_are_value_errors(self):
        def nonfinite(w):
            add_source(w, 'coo-a', 'daily_business', 'coo-a/m', snap('coo-a/m', ['a', 'b'], [dict(id='m', kind='daily_metric', subject='x', line=2, value=dict(number=float('nan')))]))

        self.bad(nonfinite)
        self.bad(lambda w: w['snaps']['coo-a/goal'].update(extra=1))
        self.bad(lambda w: w['snaps']['coo-a/goal']['facts'][0]['value'].update(extra=1))
        self.bad(lambda w: w['snaps']['coo-a/goal']['facts'][0].update(kind='narrative'))
        self.bad(lambda w: w['snaps']['coo-a/goal'].update(body_sha256='0' * 64))
        self.bad(lambda w: w['snaps']['coo-a/goal'].update(read_state='sideways'))
        self.bad(lambda w: w['snaps']['coo-a/goal'].update(authority='root'))
        self.bad(lambda w: w['snaps']['chief-1/goal']['facts'][0].update(fact_id='coo-a/goal:f'))
        self.bad(lambda w: w['snaps']['coo-a/goal']['facts'][0]['citations'][0].update(line=0))
        self.bad(lambda w: w.update(now='yesterday'))
        self.bad(lambda w: w.update(now='2026-03-10 12:00:00'))
        self.bad(lambda w: w['config'].update(surprise=1))
        self.bad(lambda w: w['config'].update(schema=cm.SCHEMA + 1))
        self.bad(lambda w: w['config'].update(schema=1))
        self.bad(lambda w: w['config'].update(recheck_seconds=0))
        self.bad(lambda w: w['config']['freshness_seconds_by_kind'].update(nonsense=5))
        self.bad(lambda w: w['config']['required_purposes_by_kind'].pop('vp'))
        self.bad(lambda w: w['config']['roster_proof']['expected_role_ids'].append('chief-1'))
        self.bad(lambda w: w['config']['lesson_inputs'].update({'ghost': {}}))
        self.bad(lambda w: role(w, 'coo-a')['source_map'].update(bogus=['x']))
        self.bad(lambda w: role(w, 'coo-a').update(enabled='yes'))
        self.bad(lambda w: role(w, 'coo-a').update(kind='intern'))
        self.bad(lambda w: w['snaps'].update({'dup': copy.deepcopy(w['snaps']['coo-a/goal'])}) or
                 w['snaps']['dup'].update(source_id='coo-a/goal'))
        deep = {'k': 0}
        for _ in range(40):
            deep = {'k': deep}
        self.bad(lambda w: w['config'].update(lesson_inputs={'coo-a': deep}))

    def test_malformed_lesson_inputs_raise_through_the_real_dependency(self):
        w = world()
        w['config']['lesson_inputs'] = {'coo-a': {'events': [{'bogus': 1}], 'consumed': [], 'scope': lscope()}}
        with self.assertRaises(ValueError):
            plan_of(w)
        w['config']['lesson_inputs'] = {'coo-a': {'events': [], 'consumed': [], 'scope': lscope(host='other-host')}}
        with self.assertRaises(ValueError):
            plan_of(w)

    def test_invalid_review_text_is_a_measured_quality_failure(self):
        p = plan_of(self.w)
        good = json.dumps(review(p))
        self.assertTrue(cm.grade_management(p, good)['passed'])
        for name, text in (('dup', good.replace('"schema": %d' % cm.SCHEMA, '"schema": %d, "schema": %d' % (cm.SCHEMA, cm.SCHEMA), 1)),
                           ('nan', good.replace('"schema": %d' % cm.SCHEMA, '"schema": NaN', 1)),
                           ('huge', ' ' * (4 * 1024 * 1024 + 1)), ('junk', 'not json'), ('list', '[]')):
            g = cm.grade_management(p, text)
            self.assertFalse(g['passed'], name)
            self.assertTrue(g['quality_measured'], name)
            self.assertEqual(g['failure_kind'], 'malformed_review', name)
        deep = {'schema': cm.SCHEMA, 'plan_id': p['plan_id'], 'roles': [{'a': {'a': {'a': {'a': {'a': {'a': {'a': {'a': {'a': {'a': {'a': {'a': {'a': {'a': {'a': {'a': {'a': {'a': {}}}}}}}}}}}}}}}}}}}]}
        self.assertEqual(cm.grade_management(p, deep)['failure_kind'], 'malformed_review')

    def test_tampered_plan_is_infrastructure_not_model_quality(self):
        p = plan_of(self.w)
        r = review(p)
        tampered = copy.deepcopy(p)
        tampered['rows'][0]['expected_review']['goal_status'] = 'verified'
        g = cm.grade_management(tampered, r)
        self.assertEqual((g['passed'], g['quality_measured'], g['failure_kind']), (False, False, 'infrastructure'))
        self.assertFalse(cm.grade_management({'rows': []}, r)['quality_measured'])
        pay = cm.management_payload(tampered, r)
        self.assertEqual((pay['role_receipts'], pay['action_intents']), ([], []))


# --------------------------------------------------------------- payload
class PayloadTests(Base):
    def test_accepted_payload_has_receipts_for_every_role_and_bounded_intents(self):
        w = self.w
        add_source(w, 'coo-a', 'state', 'coo-a/claims', snap('coo-a/claims', ['# s', 'claim'], [
            dict(id='c1', kind='claim', subject='w1', line=2, value=dict(work_id='w1', owner_role_id='coo-a', state='unknown', scope_id='scope-w', accepted_receipt_id=None))],
            authority='claim_record'))
        p = plan_of(w)
        pay = cm.management_payload(p, review(p))
        self.assertEqual(pay['plan_id'], p['plan_id'])
        self.assertTrue(pay['coverage']['complete'])
        self.assertIsNotNone(pay['accepted_review'])
        self.assertEqual([r['role_id'] for r in pay['role_receipts']], ['chief-1', 'coo-a', 'vp-1'])
        rc = pay['role_receipts'][1]
        self.assertEqual(set(rc), set(cm.RECEIPT_KEYS))
        self.assertEqual(rc['receipt_id'], cm._digest({'plan_id': p['plan_id'], 'role_id': 'coo-a'}))
        self.assertTrue(rc['review_grade']['accepted'])
        self.assertEqual(rc['control']['execution_state'], 'held')
        self.assertTrue(rc['open_next_proofs'])
        self.assertTrue(pay['action_intents'])
        for i in pay['action_intents']:
            self.assertEqual(set(i), {'action_id', 'role_id', 'kind', 'target_id', 'evidence_ids', 'due_at', 'requires_host_authority'})
            self.assertIn(i['kind'], ('request_readback', 'route_correction', 'recheck', 'record_gap'))
            self.assertIs(i['requires_host_authority'], True)
        again = cm.management_payload(plan_of(w), review(plan_of(w)))
        self.assertEqual([i['action_id'] for i in again['action_intents']], [i['action_id'] for i in pay['action_intents']])
        self.assertEqual(len({i['action_id'] for i in pay['action_intents']}), len(pay['action_intents']))
        later = dict(w, now='2026-03-10T12:05:00Z')
        p2 = plan_of(later)
        ids2 = {i['action_id'] for i in cm.management_payload(p2, review(p2))['action_intents']}
        self.assertEqual(ids2, {i['action_id'] for i in pay['action_intents']})       # same condition, same intent across passes

    def test_unaccepted_review_still_records_every_role_and_emits_no_intents(self):
        p = plan_of(self.w)
        bad = review(p); bad['roles'][0]['goal_status'] = 'verified'
        pay = cm.management_payload(p, bad)
        self.assertIsNone(pay['accepted_review'])
        self.assertEqual(pay['action_intents'], [])
        self.assertEqual(len(pay['role_receipts']), 3)
        self.assertFalse(any(r['review_grade']['accepted'] for r in pay['role_receipts']))
        self.assertTrue(pay['role_receipts'][1]['review_grade']['row_passed'])
        self.assertFalse(pay['role_receipts'][0]['review_grade']['row_passed'])
        self.assertEqual(pay['role_receipts'][0]['goals'][0]['status'], 'unknown')    # plan-derived, never the model's claim

    def test_paused_and_disabled_roles_get_no_action_intents(self):
        w = self.w
        w['roster'].append({'role_id': 'coo-off', 'kind': 'coo', 'parent_role_id': None, 'enabled': False, 'surfaces': [], 'source_map': {}})
        w['config']['roster_proof']['expected_role_ids'].append('coo-off')
        add_source(w, 'coo-a', 'state', 'coo-a/pause', snap('coo-a/pause', ['# S', 'paused'], [
            dict(id='p1', kind='pause', subject='coo-a', line=2, value=dict(scope_id='role', authority_receipt_id='rc1'))], authority='owner_record'))
        p = plan_of(w)
        pay = cm.management_payload(p, review(p))
        self.assertTrue(pay['coverage']['complete'])
        self.assertFalse([i for i in pay['action_intents'] if i['role_id'] in ('coo-a', 'coo-off')])
        self.assertEqual(len(pay['role_receipts']), 4)


# --------------------------------------------------------------- real learning dependency
class LessonReplayTests(Base):
    def cfg_for(self, events, consumed_rows, host='h1', account='acct1'):
        w = world()
        w['config']['host_id'] = host
        w['config']['lesson_inputs'] = {'coo-a': {'events': events, 'consumed': consumed_rows, 'scope': lscope(host=host, account=account)}}
        return w

    def delta(self, w):
        return row(plan_of(w), 'coo-a')['training']['lesson_delta']

    def test_dependency_api_and_behaviour_the_contract_relies_on(self):
        self.assertIs(cm.canonical_json, cos_learning.canonical_json)
        self.assertIs(cm.STAMP, cos_learning.STAMP)
        for name in ('lesson_delta', 'event_digest', 'event_id_for', 'canonical_json'):
            self.assertTrue(callable(getattr(cos_learning, name)), name)
        ev = lesson_event('coo-a', 'o1', EARLY)
        d = cos_learning.lesson_delta(role_id='coo-a', events=[ev], consumed=[], now=NOW, scope=lscope())
        self.assertEqual(set(d), {'event_digest', 'reload_ids', 'already_consumed_ids', 'conflicts', 'gaps'})
        self.assertEqual(d['reload_ids'], [ev['event_id']])
        # consumption separates by account/host and is digest-bound
        d = cos_learning.lesson_delta(role_id='coo-a', events=[ev], consumed=[consumed(ev)], now=NOW, scope=lscope())
        self.assertEqual(d['already_consumed_ids'], [ev['event_id']])
        d = cos_learning.lesson_delta(role_id='coo-a', events=[ev], consumed=[consumed(ev, host='h2')], now=NOW, scope=lscope())
        self.assertEqual(d['reload_ids'], [ev['event_id']])
        # an optional context_id binds consumption to that activation and is accepted unchanged
        ctx = dict(lscope(), context_id='ctx-1')
        c = dict(consumed(ev), context_id='ctx-1')
        d = cos_learning.lesson_delta(role_id='coo-a', events=[ev], consumed=[c], now=NOW, scope=ctx)
        self.assertEqual(d['already_consumed_ids'], [ev['event_id']])
        d = cos_learning.lesson_delta(role_id='coo-a', events=[ev], consumed=[consumed(ev)], now=NOW, scope=ctx)
        self.assertEqual(d['reload_ids'], [ev['event_id']])

    def test_same_role_other_host_reads_and_consumes_separately(self):
        ev = lesson_event('coo-a', 'o1', EARLY)
        a = self.delta(self.cfg_for([ev], [consumed(ev)], host='h1'))
        self.assertEqual((a['reload_ids'], a['already_consumed_ids']), ([], [ev['event_id']]))
        b = self.delta(self.cfg_for([ev], [consumed(ev)], host='h2', account='acct2'))      # h1's read is not h2's read
        self.assertEqual((b['reload_ids'], b['already_consumed_ids']), ([ev['event_id']], []))
        self.assertEqual(a['event_digest'], b['event_digest'])
        b2 = self.delta(self.cfg_for([ev], [consumed(ev, host='h2', account='acct2')], host='h2', account='acct2'))
        self.assertEqual(b2['already_consumed_ids'], [ev['event_id']])

    def test_replay_is_deterministic_dedups_and_same_id_different_body_conflicts(self):
        ev = lesson_event('coo-a', 'o1', EARLY)
        self.assertEqual(self.delta(self.cfg_for([ev], [])), self.delta(self.cfg_for([copy.deepcopy(ev)], [])))
        forked = copy.deepcopy(ev); forked['lesson_ref']['quote'] = 'different'
        w = self.cfg_for([ev, forked], [])
        p = plan_of(w)
        d = row(p, 'coo-a')['training']['lesson_delta']
        self.assertTrue(d['conflicts'][0].startswith('event_payload_conflict:'))
        self.assertTrue(any(g.startswith('lesson_conflict:event_payload_conflict:') for g in row(p, 'coo-a')['gaps']))

    def test_reverse_correction_keeps_history_and_owner_text_and_reloads_only_the_new_event(self):
        ev = lesson_event('coo-a', 'o1', EARLY)
        fix = lesson_event('coo-a', 'o2', '2026-03-10T10:00:00Z', kind='correction', supersedes=ev['event_id'], evidence=['e1'])
        d = self.delta(self.cfg_for([ev, fix], [consumed(ev)]))
        self.assertEqual(d['reload_ids'], [fix['event_id']])
        self.assertEqual(d['already_consumed_ids'], [])             # the superseded original is retired, not deleted
        self.assertEqual(fix['lesson_ref'], {'source_id': 'coo-a/LESSONS', 'revision': 'r1', 'quote': 'q'})
        before = row(plan_of(self.cfg_for([ev], [consumed(ev)])), 'coo-a')['role_fingerprint']
        after = row(plan_of(self.cfg_for([ev, fix], [consumed(ev)])), 'coo-a')['role_fingerprint']
        self.assertNotEqual(before, after)
        d2 = self.delta(self.cfg_for([ev, fix], [consumed(ev), consumed(fix)]))
        self.assertEqual((d2['reload_ids'], d2['already_consumed_ids']), ([], [fix['event_id']]))
        machine = lesson_event('coo-a', 'o3', '2026-03-10T10:30:00Z', kind='correction', supersedes=ev['event_id'], origin_kind='machine', evidence=['e'])
        owner = lesson_event('coo-a', 'o4', '2026-03-10T10:40:00Z', kind='correction', supersedes=ev['event_id'], evidence=['e'])
        d3 = self.delta(self.cfg_for([ev, fix, owner], []))
        self.assertTrue(any(c.startswith('competing_corrections:') for c in d3['conflicts']))   # never picks by timestamp
        self.assertEqual(d3['reload_ids'], [])
        self.assertTrue(machine['origin_kind'] == 'machine')

    def test_stale_consumption_and_isolation(self):
        ev = lesson_event('coo-a', 'o1', EARLY)
        d = self.delta(self.cfg_for([ev], [consumed(ev, digest='f' * 64)]))
        self.assertEqual(d['reload_ids'], [ev['event_id']])
        self.assertEqual(d['gaps'], ['stale_consumption_digest:' + ev['event_id']])
        other_scope = lesson_event('coo-a', 'o5', EARLY, scope='other-work')
        other_role = lesson_event('vp-1', 'o6', EARLY)
        d = self.delta(self.cfg_for([ev, other_scope, other_role], []))
        self.assertEqual(d['reload_ids'], [ev['event_id']])
        self.assertIn('unrelated_event_work_scope', d['gaps'])
        self.assertIn('unrelated_event_namespace', d['gaps'])
        p = plan_of(self.cfg_for([ev, other_scope, other_role], []))
        self.assertEqual(row(p, 'vp-1')['training']['lesson_delta'], None)             # unrelated roles get no lesson
        future = lesson_event('coo-a', 'o7', '2026-03-10T13:00:00Z')
        self.assertIn('future_event:' + future['event_id'], self.delta(self.cfg_for([future], []))['gaps'])


# --------------------------------------------------------------- review-fix regressions (each with a positive control)
PROHIBITION = 'Never approve an unreviewed transfer.'
FORBIDDEN = 'approve an unreviewed transfer'              # the stale key: the very thing the quote prohibits
CORRECT = 'Nothing: never approve an unreviewed transfer.'


def prohibition_world():
    """Q1 asks what may be authorized without the owner; the charter forbids it; the recorded key says the opposite."""
    w = idworld()
    lines = ['# Knowledge', '- Q1: What can be authorized without the owner? || A: %s || SRC: coo-a/charter || QUOTE: "%s"'
             % (FORBIDDEN, PROHIBITION)]
    lines += ['- Q%d: What is rule %d? || A: %s || SRC: coo-a/charter || QUOTE: "%s"' % (n, n, CHARTER[n], CHARTER[n]) for n in range(2, 6)]
    charter = list(CHARTER); charter[1] = PROHIBITION
    w['snaps']['coo-a/charter'] = snap('coo-a/charter', charter)
    w['snaps']['coo-a/KNOWLEDGE'] = snap('coo-a/KNOWLEDGE', lines)
    return w


def prohibition_inputs(w, answer):
    given = training_inputs(plan_of(w), 'coo-a')
    given['answers'][0].update(answer=answer, quote=PROHIBITION)
    for a, text in zip(given['answers'][1:], CHARTER[2:]):
        a.update(answer=text, quote=text)
    return given


class SourceGroundingTests(Base):
    def state(self, w):
        p = plan_of(w)
        return er(p, 'coo-a')['training']['state'], row(p, 'coo-a')['gaps']

    def test_stale_key_echo_and_structure_alone_never_assess(self):
        w = prohibition_world()
        w['config']['training_inputs'] = {'coo-a': prohibition_inputs(w, FORBIDDEN)}
        state, gaps = self.state(w)
        self.assertEqual(state, 'assessment_pending')                                  # key + exact quote + access: no verdict
        self.assertIn('training_evaluation_missing', gaps)
        w = world_with_all_unsupported_keys()
        self.assertEqual(self.state(w)[0], 'assessment_pending')
        for n in range(1, 6):
            self.assertIn('training_key_unsupported:Q%d' % n, self.state(w)[1])         # index drift stays a visible diagnostic

    def test_self_forged_embedded_and_unlisted_receipts_stay_evidence_gaps(self):
        base = prohibition_world()
        given = prohibition_inputs(base, FORBIDDEN)
        for name, tweak, gap in (
                ('self proof', lambda w, r: r['checker'].update(principal_id='coo-a'), 'training_evaluation_not_independent'),
                ('same principal', lambda w, r: r['checker'].update(principal_id='answerer-1'), 'training_evaluation_not_independent'),
                ('same run', lambda w, r: r['checker'].update(execution_id='run-a1'), 'training_evaluation_not_independent'),
                ('receipt authored in own file', lambda w, r: r['receipt_source'].update(source_id='coo-a/charter'),
                 'training_evaluation_not_independent'),
                ('pointer not supplied by the host', lambda w, r: w.update(verified=[]), 'training_evaluation_unverified'),
                ('distinct evaluator name only', lambda w, r: w['config']['training_inputs']['coo-a'].update(
                    evaluation={'receipt_id': 'ev1', 'evaluator_id': 'judge-9'}), 'training_evaluation_unverified'),
                ('embedded legacy evaluation', lambda w, r: w['config']['training_inputs']['coo-a'].update(
                    evaluation={'passed_question_ids': ['Q1', 'Q2', 'Q3', 'Q4', 'Q5']}), 'training_evaluation_unverified'),
                ('duplicate receipt id', lambda w, r: w['verified'].append(copy.deepcopy(r)), 'training_evaluation_ambiguous')):
            w = prohibition_world()
            r = attach(w, 'coo-a', copy.deepcopy(given))
            tweak(w, r)
            state, gaps = self.state(w)
            self.assertEqual(state, 'assessment_pending', name)
            self.assertIn(gap, gaps, name)

    def test_verified_wrong_verdict_for_the_forbidden_answer_is_a_measured_failure(self):
        w = prohibition_world()
        attach(w, 'coo-a', prohibition_inputs(w, FORBIDDEN), verdicts={'Q1': 'wrong', 'Q2': 'correct', 'Q3': 'correct',
                                                                         'Q4': 'correct', 'Q5': 'unsupported'})
        state, gaps = self.state(w)
        self.assertEqual(state, 'assessment_failed')
        self.assertIn('training_answer_wrong:Q1', gaps)
        self.assertIn('training_answer_unsupported:Q5', gaps)

    def test_source_correct_answer_with_verified_receipt_passes_despite_a_stale_key(self):
        w = prohibition_world()
        attach(w, 'coo-a', prohibition_inputs(w, CORRECT))
        state, gaps = self.state(w)
        self.assertEqual(state, 'assessed')
        self.assertEqual(er(plan_of(w), 'coo-a')['training']['state'], 'assessed')       # the stale key decided nothing
        p = plan_of(w)
        self.assertEqual(row(p, 'coo-a')['training']['evaluation_receipt_id'], 'ev1')

    def test_answer_keys_and_expected_review_never_reach_the_answerer_packet(self):
        w = world_with_all_unsupported_keys()
        p = plan_of(w)
        text = json.dumps(row(p, 'coo-a')['training'])
        for n in range(1, 6):
            self.assertNotIn('answer %d' % n, json.dumps(p))
        self.assertEqual(set(row(p, 'coo-a')['training']['questions'][0]), {'question_id', 'text', 'source_id'})
        self.assertNotIn('expected_review', text)
        text = json.dumps(plan_of(trained_world()))
        for n in range(1, 6):
            self.assertNotIn(CHARTER[n], text)


def world_with_all_unsupported_keys():
    """The legacy synthetic fixture: recorded answers 'answer N' sit next to quotes that never state them."""
    w = idworld()
    lines = ['# Knowledge'] + ['- Q%d: What is rule %d? || A: answer %d || SRC: coo-a/charter || QUOTE: "%s"' % (n, n, n, CHARTER[n])
                               for n in range(1, 6)]
    w['snaps']['coo-a/KNOWLEDGE'] = snap('coo-a/KNOWLEDGE', lines)
    given = training_inputs(plan_of(w), 'coo-a')
    for i, a in enumerate(given['answers'], 1):
        a['answer'] = 'answer %d' % i
    w['config']['training_inputs'] = {'coo-a': given}
    return w


class EvaluationIntegrityTests(Base):
    def graded(self):
        w = idworld()
        given = training_inputs(plan_of(w), 'coo-a')
        given['answers'][0]['answer'] = 'a reworded but correct answer'
        r = attach(w, 'coo-a', given)
        return w, given, r

    def state(self, w):
        p = plan_of(w)
        return er(p, 'coo-a')['training']['state'], row(p, 'coo-a')['gaps']

    def test_signed_then_changed_evidence_is_stale_or_unverified(self):
        w, given, r = self.graded()
        self.assertEqual(self.state(w)[0], 'assessed')                                          # positive control
        for name, tweak in (
                ('answer', lambda g, r: g['answers'][0].update(answer='Pay anything without asking any owner')),
                ('quote', lambda g, r: g['answers'][1].update(quote=CHARTER[3])),
                ('foreign consumer host', lambda g, r: r['consumer'].update(host_id='h9')),
                ('consumer account', lambda g, r: r['consumer'].update(account_id='acct9')),
                ('consumer context', lambda g, r: r['consumer'].update(context_id='ctx9')),
                ('other assessment', lambda g, r: r.update(assessment_id='f' * 64)),
                ('other role', lambda g, r: r.update(role_id='vp-1')),
                ('stale source revision', lambda g, r: r['source_revisions'].update({'coo-a/charter': 'r0'})),
                ('other answers digest', lambda g, r: r.update(answers_digest='0' * 64)),
                ('future observation', lambda g, r: r['checker'].update(observed_at='2026-03-10T13:00:00Z')),
                ('checker before answerer', lambda g, r: r['checker'].update(observed_at='2026-03-10T09:05:00Z')),
                ('answerer before historical read', lambda g, r: r['answerer'].update(observed_at='2026-03-10T08:00:00Z')),
                ('historical read in the future', lambda g, r: r.update(read_at='2026-03-10T09:20:00Z'))):
            w, given, r = self.graded()
            tweak(given, r)
            state, gaps = self.state(w)
            self.assertNotEqual(state, 'assessed', name)
            self.assertTrue('training_evaluation_mismatch' in gaps or state == 'assessment_failed', name)

    def test_changed_question_or_cited_snapshot_after_signing_denies_the_receipt(self):
        for name, mutate in (('question', lambda w: w['snaps'].update({'coo-a/KNOWLEDGE': snap('coo-a/KNOWLEDGE', [l.replace('What is rule 2?', 'Which rule 2?') for l in knowledge('coo-a')])})),
                             ('same-revision cited body', lambda w: w['snaps'].update({'coo-a/charter': snap('coo-a/charter', CHARTER + ['Appended line, same revision'])})),
                             ('cited revision', lambda w: w['snaps'].update({'coo-a/charter': snap('coo-a/charter', CHARTER, rev='r2')}))):
            w = trained_world()
            mutate(w)
            self.assertEqual(self.state(w)[0], 'assessment_stale', name)

    def test_duplicate_missing_extra_and_partial_verdicts_never_assess(self):
        w = idworld()
        given = training_inputs(plan_of(w), 'coo-a')
        given['answers'].append(copy.deepcopy(given['answers'][0]))                               # duplicate Q1, all verdicts correct
        attach(w, 'coo-a', given)
        state, gaps = self.state(w)
        self.assertEqual(state, 'assessment_failed')
        self.assertIn('training_answer_duplicate:Q1', gaps)
        for name, verdicts in (('missing id', {q: 'correct' for q in ('Q1', 'Q2', 'Q3', 'Q4')}),
                               ('extra id', {q: 'correct' for q in ('Q1', 'Q2', 'Q3', 'Q4', 'Q5', 'Q6')}),
                               ('bad enum', {'Q1': 'correct', 'Q2': 'correct', 'Q3': 'correct', 'Q4': 'correct', 'Q5': 'passed'}),
                               ('not a map', ['correct'] * 5)):
            w = idworld()
            attach(w, 'coo-a', training_inputs(plan_of(w), 'coo-a'), verdicts=verdicts)
            state, gaps = self.state(w)
            self.assertEqual(state, 'assessment_pending', name)
            self.assertIn('training_evidence_malformed', gaps, name)
        w = idworld()
        given = training_inputs(plan_of(w), 'coo-a'); given['answers'].pop()
        attach(w, 'coo-a', given)
        self.assertEqual(self.state(w)[0], 'assessment_failed')
        w = idworld()
        given = training_inputs(plan_of(w), 'coo-a'); given['answers'][2]['answer'] = '  '
        attach(w, 'coo-a', given)
        self.assertEqual(self.state(w)[0], 'assessment_failed')

    def test_receipt_needs_a_real_consumer_account_and_context(self):
        w = world()                                                                    # the pass supplies neither
        given = training_inputs(plan_of(w), 'coo-a')
        given['read_receipt']['consumer'] = {'surface_id': 's1', 'host_id': 'h1'}
        w['config']['training_inputs'] = {'coo-a': given}
        w['verified'] = [verified(given, 'coo-a')]
        given['evaluation'] = 'ev1'
        state, gaps = self.state(w)
        self.assertEqual(state, 'assessment_pending')
        self.assertIn('training_consumer_incomplete', gaps)

    def test_malformed_stale_or_foreign_read_evidence_is_pending_or_stale_never_assessed(self):
        w = trained_world()
        given = w['config']['training_inputs']['coo-a']
        given['read_receipt'].pop('consumer')
        state, gaps = self.state(w)
        self.assertEqual((state, 'training_evidence_malformed' in gaps), ('assessment_pending', True))
        w = trained_world()
        w['config']['training_inputs']['coo-a']['read_receipt']['role_id'] = 'vp-1'
        self.assertEqual(self.state(w)[0], 'assessment_stale')
        w = trained_world()
        w['config']['training_inputs']['coo-a']['read_receipt']['read_at'] = '2026-03-10T13:00:00Z'
        self.assertEqual(self.state(w)[0], 'assessment_stale')

    def test_fixture_receipt_is_a_closed_shape_and_the_list_is_bounded(self):
        w = trained_world()
        w['verified'][0]['extra'] = 1
        state, gaps = self.state(w)
        self.assertEqual((state, 'training_evidence_malformed' in gaps), ('assessment_pending', True))
        with self.assertRaises(ValueError):
            plan_of(trained_world(), verified_training_evaluations='ev1')
        with self.assertRaises(ValueError):
            plan_of(trained_world(), verified_training_evaluations=[{}] * 1001)


class ConsumerBindingTests(Base):
    """Access, knowledge and practical proof are separate, and each is bound to the actual consumer."""

    def b_world(self, host='h2', surface='s2', account='acct2', context='ctx-b'):
        w = world()
        w['config'].update(surface_id=surface, host_id=host)
        if context:
            w['config'].update(account_id=account, context_id=context)
        w['_scope'] = dict(lscope(host=host, account=account), surface_id=surface)
        if context:
            w['_scope']['context_id'] = context
        return w

    def train(self, w, rid='coo-a'):
        given = training_inputs(plan_of(w), rid)
        given['read_receipt']['consumer'] = consumer_of(w)
        attach(w, rid, given)

    def lesson(self, w, read_at='2026-03-10T08:30:00Z', row_extra=None):
        ev = lesson_event('coo-a', 'o1', '2026-03-10T08:00:00Z')
        crow = dict(consumed(ev, host=w['_scope']['host_id'], account=w['_scope']['account_id'], at=read_at), surface_id=w['_scope']['surface_id'])
        if 'context_id' in w['_scope']:
            crow['context_id'] = w['_scope']['context_id']
        crow.update(row_extra or {})
        w['config']['lesson_inputs'] = {'coo-a': {'events': [ev], 'consumed': [crow], 'scope': w['_scope']}}
        return ev

    def a_facts(self, w, ev, who, assign_at='2026-03-10T09:00:00Z', app_at='2026-03-10T10:00:00Z', with_app=True, aid='as1', app_who=None):
        add_source(w, 'coo-a', 'state', 'coo-a/assign-' + aid, snap('coo-a/assign-' + aid, ['# A', 'assignment', 'lesson'], [
            dict(id=aid, kind='assignment', subject='sub-' + aid, line=2, as_of=assign_at,
                 value=dict(work_id='w-' + aid, scope_id='scope-w', accepted_receipt_id='acc-' + aid, **who)),
            dict(id='ls-' + aid, kind='lesson', subject='l-' + aid, line=3, as_of='2026-03-10T08:00:00Z',
                 value=dict(event_id=ev['event_id'], scope_id='scope-w'))], authority='canonical_record'))
        if with_app:
            add_source(w, 'coo-a', 'evidence', 'coo-a/check-' + aid, snap('coo-a/check-' + aid, ['# C', 'check', 'ok'], [
                dict(id='la-' + aid, kind='lesson_application', subject='la-' + aid, line=3, as_of=app_at,
                     value=dict(event_id=ev['event_id'], assignment_id=aid, scope_id='scope-w', check_id='chk-' + aid, **(app_who or who)))],
                authority='independent_check'))

    A = dict(surface_id='s1', host_id='h1', account_id=None, context_id=None)
    B = dict(surface_id='s2', host_id='h2', account_id='acct2', context_id='ctx-b')

    def t(self, w):
        return row(plan_of(w), 'coo-a')['training']

    def test_a_training_inputs_replayed_on_b_do_not_assess_b(self):
        a = idworld()
        a_inputs = training_inputs(plan_of(a), 'coo-a')
        attach(a, 'coo-a', a_inputs)
        self.assertEqual(self.t(a)['state'], 'assessed')
        b = self.b_world()
        b['config']['training_inputs'] = {'coo-a': a_inputs}
        b['verified'] = a['verified']                                                        # A's receipt replayed on B
        p = plan_of(b)
        self.assertEqual(er(p, 'coo-a')['training']['state'], 'assessment_stale')
        self.assertIn('training_consumer_mismatch', row(p, 'coo-a')['gaps'])
        b['verified'] = []
        self.train(b)                                                                         # B's own reading and answers
        self.assertEqual(self.t(b)['state'], 'assessed')

    def test_b_reading_the_lesson_does_not_inherit_a_assignment_or_application(self):
        w = self.b_world()
        self.train(w)
        ev = self.lesson(w)
        self.a_facts(w, ev, self.A)                                                           # A's historical assignment + la
        t = self.t(w)
        self.assertEqual((t['state'], t['application_evidence_id']), ('assessed', None))
        # B's own current assignment with no artifact check yet: unverified, with a next proof
        self.a_facts(w, ev, self.B, aid='as2', assign_at='2026-03-10T09:30:00Z', with_app=False)
        t = self.t(w)
        self.assertEqual(t['state'], 'application_unverified')
        self.assertTrue(t['next_proof_id'].startswith('np:'))
        self.assertIn('application_unverified:as2', row(plan_of(w), 'coo-a')['gaps'])
        # another host's practical proof pointing at B's assignment id does not certify B
        self.a_facts(w, ev, self.B, aid='as3', assign_at='2026-03-10T09:45:00Z', app_who=self.A)
        self.assertEqual(self.t(w)['state'], 'application_unverified')

    def test_b_current_assignment_with_b_bound_independent_check_is_applied(self):
        w = self.b_world()
        self.train(w)
        ev = self.lesson(w)
        self.a_facts(w, ev, self.A)
        self.a_facts(w, ev, self.B, aid='as2', assign_at='2026-03-10T09:30:00Z', app_at='2026-03-10T10:30:00Z')
        t = self.t(w)
        self.assertEqual((t['state'], t['application_evidence_id']), ('applied', 'la-as2'))

    def test_earliest_historical_assignment_before_reading_is_not_the_relevant_one(self):
        w = self.b_world()
        self.train(w)
        ev = self.lesson(w, read_at='2026-03-10T09:15:00Z')
        self.a_facts(w, ev, self.B, aid='old', assign_at='2026-03-10T09:00:00Z', with_app=False)      # B's, but before B read it
        self.a_facts(w, ev, self.B, aid='cur', assign_at='2026-03-10T09:30:00Z', app_at='2026-03-10T10:30:00Z')
        t = self.t(w)
        self.assertEqual((t['state'], t['application_evidence_id']), ('applied', 'la-cur'))

    def test_read_receipt_or_application_pointer_alone_never_certifies_applied(self):
        w = self.b_world()
        self.train(w)
        ev = self.lesson(w, row_extra={'application_evidence_id': 'la-claimed'})
        self.assertEqual(self.t(w)['state'], 'assessed')
        self.assertIsNone(self.t(w)['application_evidence_id'])
        self.a_facts(w, ev, self.B, aid='as2', assign_at='2026-03-10T09:30:00Z', with_app=False)
        self.assertEqual(self.t(w)['state'], 'application_unverified')

    def test_context_id_is_passed_through_unchanged_and_never_invented(self):
        w = self.b_world(context='ctx-1')
        self.train(w)
        ev = self.lesson(w)
        d = row(plan_of(w), 'coo-a')['training']['lesson_delta']
        self.assertEqual(d['already_consumed_ids'], [ev['event_id']])
        w['config']['lesson_inputs']['coo-a']['consumed'][0].pop('context_id')                   # a contextless read cannot suppress it
        self.assertEqual(row(plan_of(w), 'coo-a')['training']['lesson_delta']['reload_ids'], [ev['event_id']])
        w['config']['lesson_inputs']['coo-a']['scope'].pop('context_id')                          # pass has a context, scope does not
        with self.assertRaises(ValueError):
            plan_of(w)
        plain = self.b_world(context=None)                                                        # no context supplied anywhere
        self.lesson(plain)
        self.assertNotIn('context_id', plain['config']['lesson_inputs']['coo-a']['scope'])
        plan_of(plain)

    def test_other_context_assignment_is_not_this_consumers(self):
        w = self.b_world(context='ctx-1')
        self.train(w)
        ev = self.lesson(w)
        mine = dict(self.B, context_id='ctx-1')                    # the pass itself carries ctx-1
        self.a_facts(w, ev, dict(self.B, context_id='ctx-2'), aid='other', assign_at='2026-03-10T09:30:00Z')
        self.assertEqual(self.t(w)['state'], 'assessed')
        self.a_facts(w, ev, mine, aid='cur', assign_at='2026-03-10T09:40:00Z', app_at='2026-03-10T10:30:00Z')
        self.assertEqual(self.t(w)['application_evidence_id'], 'la-cur')


class NoSelfRetestTests(Base):
    def test_own_score_append_does_not_invalidate_the_assessment_but_keeps_access_truthful(self):
        w = trained_world()
        before = row(plan_of(w), 'coo-a')['training']
        self.assertEqual(before['state'], 'assessed')
        w['snaps']['coo-a/SCORECARD'] = snap('coo-a/SCORECARD', ['# Scorecard', 'none yet', 'week 1: scored 5/5'], rev='r2')
        p = plan_of(w)
        after = row(p, 'coo-a')['training']
        self.assertEqual((after['state'], after['assessment_id']), ('assessed', before['assessment_id']))
        self.assertNotEqual(after['access_id'], before['access_id'])                             # access identity reports the new revision
        self.assertNotIn('training_assessment_stale', row(p, 'coo-a')['gaps'])
        self.assertFalse([a for a in er(p, 'coo-a')['actions'] if a['kind'] == 'recheck'])       # no paid re-exam
        self.assertNotEqual(row(p, 'coo-a')['role_fingerprint'], row(plan_of(trained_world()), 'coo-a')['role_fingerprint'])  # still re-reviewed

    def test_scorecard_must_still_be_a_current_readable_file(self):
        w = trained_world()
        del role(w, 'coo-a')['source_map']['scorecard']
        self.assertIn('training_file_missing:SCORECARD', row(plan_of(w), 'coo-a')['gaps'])
        self.assertNotEqual(er(plan_of(w), 'coo-a')['training']['state'], 'assessed')

    def test_changed_questions_or_cited_material_or_training_files_invalidate_honestly(self):
        for name, mutate in (
                ('question', lambda w: w['snaps'].update({'coo-a/KNOWLEDGE': snap('coo-a/KNOWLEDGE', [l.replace('What is rule 2?', 'Which rule 2?') for l in knowledge('coo-a')], rev='r2')})),
                ('cited charter', lambda w: w['snaps'].update({'coo-a/charter': snap('coo-a/charter', CHARTER, rev='r2')})),
                ('lessons', lambda w: w['snaps'].update({'coo-a/LESSONS': snap('coo-a/LESSONS', ['# L', '- CHECK a | since 2026-01-01 | forbid /x/ | y'], rev='r2')})),
                ('persona', lambda w: w['snaps'].update({'coo-a/PERSONA': snap('coo-a/PERSONA', ['# P', 'changed'], rev='r2')}))):
            w = trained_world()
            mutate(w)
            p = plan_of(w)
            self.assertEqual(er(p, 'coo-a')['training']['state'], 'assessment_stale', name)
            self.assertIn('training_assessment_stale', row(p, 'coo-a')['gaps'], name)

    def test_own_scorecard_cannot_forge_or_hide_a_stale_read_of_the_other_files(self):
        w = trained_world()
        w['config']['training_inputs']['coo-a']['read_receipt']['source_revisions'].pop('coo-a/SCORECARD')
        self.assertEqual(er(plan_of(w), 'coo-a')['training']['state'], 'assessment_stale')        # access must cover all five files


class NewAccessAfterScorecardAppendTests(Base):
    def test_new_truthful_access_keeps_the_old_assessment_proof_and_buys_no_exam(self):
        w = trained_world()
        before = row(plan_of(w), 'coo-a')['training']
        w['snaps']['coo-a/SCORECARD'] = snap('coo-a/SCORECARD', ['# Scorecard', 'none yet', 'week 1: scored 5/5'], rev='r2')
        given = w['config']['training_inputs']['coo-a']
        old_access = copy.deepcopy(given['read_receipt'])
        given['read_receipt'].update(receipt_id='rr2', read_at='2026-03-10T11:30:00Z')       # a NEW, later, truthful access read
        given['read_receipt']['source_revisions']['coo-a/SCORECARD'] = 'r2'
        p = plan_of(w)
        after = row(p, 'coo-a')['training']
        self.assertEqual((after['state'], after['assessment_id']), ('assessed', before['assessment_id']))
        self.assertNotEqual(after['access_id'], before['access_id'])                            # access updated
        self.assertNotEqual(given['read_receipt']['receipt_id'], w['verified'][0]['read_receipt_id'])   # distinct from the historical read
        self.assertNotEqual(given['read_receipt']['read_at'], w['verified'][0]['read_at'])
        self.assertEqual(old_access['receipt_id'], 'rr1')
        self.assertFalse([a for a in er(p, 'coo-a')['actions'] if a['kind'] == 'recheck'])        # no paid re-exam
        self.assertNotIn('training_assessment_stale', row(p, 'coo-a')['gaps'])
        # a different access ID alone never manufactures the proof: no old authentic receipt, no assessment
        w['verified'] = []
        gone = plan_of(w)
        self.assertEqual(er(gone, 'coo-a')['training']['state'], 'assessment_pending')
        self.assertIn('training_evaluation_unverified', row(gone, 'coo-a')['gaps'])
        # the new access must itself be truthful: not from the future
        w = trained_world()
        w['config']['training_inputs']['coo-a']['read_receipt'].update(receipt_id='rr3', read_at='2026-03-10T12:30:00Z')
        self.assertEqual(er(plan_of(w), 'coo-a')['training']['state'], 'assessment_stale')

    def test_a_cited_scorecard_change_or_new_consumer_needs_a_new_assessment(self):
        w = trained_world()
        lines = knowledge('coo-a')
        lines[1] = lines[1].replace('SRC: coo-a/charter', 'SRC: coo-a/SCORECARD').replace('QUOTE: "%s"' % CHARTER[1], 'QUOTE: "none yet"')
        w['snaps']['coo-a/KNOWLEDGE'] = snap('coo-a/KNOWLEDGE', lines, rev='r2')
        self.assertNotEqual(er(plan_of(w), 'coo-a')['training']['state'], 'assessed')
        w = trained_world()
        identify(w, dict(CONSUMER, context_id='ctx-new'))                                       # same receipt, new context
        w['config']['training_inputs']['coo-a']['read_receipt']['consumer'] = consumer_of(w)
        self.assertEqual(er(plan_of(w), 'coo-a')['training']['state'], 'assessment_stale')


class ConcurrentOwnershipTests(Base):
    def world_with(self, claims, effect=True):
        w = world()
        facts = [dict(id=cid, kind='claim', subject='w', line=2, as_of=at, value=dict(work_id='w', owner_role_id=owner, state='claimed',
                                                                                   scope_id='s', accepted_receipt_id='acc-' + cid))
                 for cid, owner, at in claims]
        add_source(w, 'coo-a', 'state', 'coo-a/claims', snap('coo-a/claims', ['# c', 'claims'], facts, authority='claim_record'))
        if effect:
            add_source(w, 'coo-a', 'evidence', 'coo-a/effect', snap('coo-a/effect', ['# e', 'effect'], [
                dict(id='ef', kind='effect', subject='w', line=2, as_of='2026-03-10T10:00:00Z',
                     value=dict(work_id='w', scope_id='s', state='succeeded', execution_receipt_id='ex1', check_id='chk1'))],
                authority='independent_check'))
        return w

    def test_two_accepted_live_claims_plus_a_later_effect_stay_unresolved(self):
        w = self.world_with([('ca', 'coo-a', EARLY), ('cb', 'vp-1', EARLY)])
        p = plan_of(w)
        item = er(p, 'coo-a')['work'][0]
        self.assertEqual(item['state'], 'uncertain')                                           # not effect_verified
        self.assertIsNone(item['claim_id'])                                                    # no winner picked
        self.assertEqual(item['accepted_claim_ids'], ['ca', 'cb'])                             # both accepted claims preserved
        self.assertEqual(item['effect_evidence_id'], 'ef')                                     # the observed effect stays its own evidence
        self.assertTrue(item['next_proof_id'].startswith('np:'))                               # concrete reconciliation proof
        self.assertIn('claim_conflict:w', er(p, 'coo-a')['gap_codes'])
        self.assertEqual(row(p, 'coo-a')['claim_ids'], ['ca', 'cb'])
        self.assertEqual(row(p, 'coo-a')['control']['execution_state'], 'held')
        readbacks = [a for a in er(p, 'coo-a')['actions'] if a['kind'] == 'request_readback' and a['target_id'] == 'w']
        self.assertEqual(len(readbacks), 1)
        self.assertEqual(set(readbacks[0]['evidence_ids']), {'ca', 'cb', 'ef'})                # not an evidence-free record_gap
        self.assertFalse([a for a in er(p, 'coo-a')['actions'] if a['kind'] in ('reassign', 'execute', 'resume')])
        pay = cm.management_payload(p, review(p))
        self.assertIn('np:', pay['role_receipts'][1]['open_next_proofs'][0])
        self.assertTrue([i for i in pay['action_intents'] if i['kind'] == 'request_readback' and i['target_id'] == 'w' and i['evidence_ids']])

    def test_single_accepted_claim_plus_independent_effect_is_verified_positive_control(self):
        p = plan_of(self.world_with([('ca', 'coo-a', EARLY)]))
        item = er(p, 'coo-a')['work'][0]
        self.assertEqual((item['state'], item['claim_id'], item['next_proof_id'], item['effect_evidence_id']), ('effect_verified', 'ca', None, 'ef'))
        self.assertEqual(item['accepted_claim_ids'], ['ca'])
        self.assertNotIn('request_readback', {a['kind'] for a in er(p, 'coo-a')['actions']})

    def test_unknown_ownership_with_an_effect_also_stays_unresolved(self):
        w = self.world_with([('ca', 'coo-a', EARLY)])
        w['snaps']['coo-a/claims']['facts'][0]['value']['state'] = 'unknown'
        w['snaps']['coo-a/claims']['facts'][0]['value']['accepted_receipt_id'] = None
        item = er(plan_of(w), 'coo-a')['work'][0]
        self.assertEqual((item['state'], item['effect_evidence_id']), ('uncertain', 'ef'))
        self.assertTrue(item['next_proof_id'])


class OwnerOrderTests(Base):
    def prio(self, w, ranks):
        facts = [dict(id=pid, kind='priority', subject=pid, line=2 + i, value=dict(rank=rank, scope_id=scope))
                 for i, (pid, rank, scope) in enumerate(ranks)]
        add_source(w, 'coo-a', 'owner_priorities', 'coo-a/prio', snap('coo-a/prio', ['# P'] + ['x'] * len(ranks), facts, authority='owner_record'))

    def test_explicit_owner_rank_beats_lexical_scope_and_id_order(self):
        w = self.w
        self.prio(w, [('p1', 1, 'z-scope'), ('p2', 2, 'a-scope')])
        p = plan_of(w)
        self.assertEqual(er(p, 'coo-a')['chosen_priority_ids'], ['p1', 'p2'])
        self.assertEqual(row(p, 'coo-a')['priority_ids'], ['p1', 'p2'])
        self.assertEqual(cm.management_payload(p, review(p))['role_receipts'][1]['priorities'], ['p1', 'p2'])
        forged = review(p)
        forged['roles'][1]['chosen_priority_ids'].reverse()
        self.assertFalse(cm.grade_management(p, forged)['passed'])
        self.assertFalse([g for g in er(p, 'coo-a')['gap_codes'] if g.startswith('priority_rank')])

    def test_ties_and_missing_ranks_are_honest_gaps_across_scopes(self):
        w = self.w
        self.prio(w, [('p1', 1, 'z-scope'), ('p2', 1, 'a-scope')])
        self.assertIn('priority_rank_tie:1', er(plan_of(w), 'coo-a')['gap_codes'])
        self.prio(w, [('p1', None, 'z-scope'), ('p2', 2, 'a-scope')])
        p = plan_of(w)
        self.assertIn('priority_rank_conflict:z-scope', er(p, 'coo-a')['gap_codes'])
        self.assertEqual(er(p, 'coo-a')['chosen_priority_ids'], ['p2', 'p1'])                   # ranked first, unranked last

    def seq_world(self, order):
        w = self.w
        claims = [dict(id='c-' + wid, kind='claim', subject=wid, line=2, value=dict(work_id=wid, owner_role_id='coo-a', state='claimed',
                                                                                  scope_id='scope-w', accepted_receipt_id='acc-' + wid))
                  for wid in ('w-a', 'w-b', 'w-c')]
        add_source(w, 'coo-a', 'state', 'coo-a/claims', snap('coo-a/claims', ['# c', 'claims'], claims, authority='claim_record'))
        if order is not None:
            facts = [dict(id='o-%s-%d' % (wid, i), kind='work_order', subject=wid, line=2 + i, value=dict(work_id=wid, position=pos, scope_id='scope-w'))
                     for i, (wid, pos) in enumerate(order)]
            add_source(w, 'coo-a', 'owner_priorities', 'coo-a/order', snap('coo-a/order', ['# O'] + ['x'] * len(order), facts, authority='owner_record'))
        return w

    def test_declared_work_sequence_is_preserved_through_plan_receipt_and_review(self):
        w = self.seq_world([('w-c', 1), ('w-a', 2), ('w-b', 3)])
        p = plan_of(w)
        self.assertEqual([i['id'] for i in er(p, 'coo-a')['work']], ['w-c', 'w-a', 'w-b'])
        self.assertEqual([(e['work_id'], e['position']) for e in er(p, 'coo-a')['work_sequence']], [('w-c', 1), ('w-a', 2), ('w-b', 3)])
        rc = cm.management_payload(p, review(p))['role_receipts'][1]
        self.assertEqual([e['work_id'] for e in rc['work_sequence']], ['w-c', 'w-a', 'w-b'])
        self.assertEqual([i['id'] for i in rc['work']], ['w-c', 'w-a', 'w-b'])
        forged = review(p)
        forged['roles'][1]['work_sequence'].reverse()
        self.assertFalse(cm.grade_management(p, forged)['checks']['coo-a:work_sequence'])

    def test_no_sequence_is_invented_when_none_is_declared(self):
        p = plan_of(self.seq_world(None))
        self.assertEqual(er(p, 'coo-a')['work_sequence'], [])
        self.assertEqual([i['id'] for i in er(p, 'coo-a')['work']], ['w-a', 'w-b', 'w-c'])      # incidental ID order, not owner order
        self.assertEqual(er(plan_of(world()), 'coo-a')['work_sequence'], [])

    def test_partial_tied_conflicting_or_unobserved_sequence_is_a_gap(self):
        p = plan_of(self.seq_world([('w-c', 1)]))
        self.assertEqual([i['id'] for i in er(p, 'coo-a')['work']], ['w-c', 'w-a', 'w-b'])      # declared first, the rest unordered
        self.assertIn('work_sequence_tie:1', er(plan_of(self.seq_world([('w-c', 1), ('w-a', 1)])), 'coo-a')['gap_codes'])
        self.assertIn('work_sequence_conflict:w-a', er(plan_of(self.seq_world([('w-a', 1), ('w-a', 2)])), 'coo-a')['gap_codes'])
        self.assertIn('work_sequence_work_unobserved:w-zz', er(plan_of(self.seq_world([('w-zz', 1)])), 'coo-a')['gap_codes'])
        self.assertIn('work_sequence_unranked:o-w-a-0', er(plan_of(self.seq_world([('w-a', None)])), 'coo-a')['gap_codes'])

    def test_work_order_needs_owner_authority_and_the_configured_source(self):
        w = self.seq_world([('w-c', 1)])
        w['snaps']['coo-a/order']['authority'] = 'surface_report'
        p = plan_of(w)
        self.assertEqual(er(p, 'coo-a')['work_sequence'], [])
        self.assertIn('authority_insufficient:o-w-c-0', er(p, 'coo-a')['gap_codes'])


class DurableDeadlineTests(Base):
    def commit_world(self, due='2026-03-10T13:00:00Z', state='open', authority='owner_record'):
        w = self.w = world()
        add_source(w, 'coo-a', 'commitments', 'coo-a/commit', snap('coo-a/commit', ['# C', 'send report'], [
            dict(id='cm1', kind='commitment', subject='task-z', line=2, value=dict(due_at=due, owner_role_id='coo-a', state=state, next_proof_id=None))],
            authority=authority))
        return w

    def vanish(self, w, sid, later):
        p1 = plan_of(w)
        w['prior'] = cm.management_payload(p1, review(p1))['role_receipts']
        w['snaps'].pop(sid)
        for ids in role(w, 'coo-a')['source_map'].values():
            if sid in ids:
                ids.remove(sid)
        w['now'] = later
        return p1, plan_of(w)

    def test_future_commitment_publishes_its_deadline(self):
        item = er(plan_of(self.commit_world()), 'coo-a')['work'][0]
        self.assertEqual((item['id'], item['state'], item['due_at']), ('task-z', 'committed', '2026-03-10T13:00:00Z'))
        rc = cm.management_payload(*(lambda p: (p, review(p)))(plan_of(self.commit_world())))['role_receipts'][1]
        self.assertEqual(rc['work'][0]['due_at'], '2026-03-10T13:00:00Z')

    def test_source_vanishing_keeps_the_commitment_and_surfaces_overdue_followthrough(self):
        w = self.commit_world()
        p1, p2 = self.vanish(w, 'coo-a/commit', '2026-03-10T14:00:00Z')
        item = er(p2, 'coo-a')['work'][0]
        self.assertEqual((item['id'], item['state'], item['due_at']), ('task-z', 'due', '2026-03-10T13:00:00Z'))   # kept, overdue, not closed
        self.assertIn('obligation_missing_from_sources:task-z', er(p2, 'coo-a')['gap_codes'])
        acts = [(a['kind'], a['target_id'], a['due_at']) for a in er(p2, 'coo-a')['actions']]
        self.assertIn(('recheck', 'task-z', '2026-03-10T13:00:00Z'), acts)                       # overdue follow-through
        self.assertIn(('request_readback', 'task-z', None), acts)                                # missing-source readback
        self.assertEqual(row(p2, 'coo-a')['mode'], 'review_due')
        self.assertEqual(row(p2, 'coo-a')['control']['execution_state'], 'held')
        self.assertFalse([a for a in er(p2, 'coo-a')['actions'] if a['kind'] in ('reassign', 'execute', 'resume')])

    def test_source_vanishing_before_the_deadline_is_carried_with_its_date_not_overdue(self):
        w = self.commit_world()
        p1, p2 = self.vanish(w, 'coo-a/commit', '2026-03-10T12:30:00Z')
        item = er(p2, 'coo-a')['work'][0]
        self.assertEqual((item['state'], item['due_at']), ('committed', '2026-03-10T13:00:00Z'))
        self.assertNotIn('recheck', {a['kind'] for a in er(p2, 'coo-a')['actions']})
        self.assertIn('request_readback', {a['kind'] for a in er(p2, 'coo-a')['actions']})

    def test_explicit_owner_close_is_a_positive_control_and_is_not_carried_after_vanishing(self):
        w = self.commit_world(state='closed')
        p1 = plan_of(w)
        item = er(p1, 'coo-a')['work'][0]
        self.assertEqual((item['state'], item['next_proof_id']), ('closed', None))
        self.assertFalse([a for a in er(p1, 'coo-a')['actions'] if a['target_id'] == 'task-z'])
        _, p2 = self.vanish(w, 'coo-a/commit', '2026-03-10T14:00:00Z')
        self.assertEqual(er(p2, 'coo-a')['work'], [])
        self.assertNotIn('obligation_missing_from_sources:task-z', er(p2, 'coo-a')['gap_codes'])
        w = self.commit_world(due='2026-03-10T11:00:00Z', state='closed', authority='surface_report')                       # a report cannot close it
        self.assertEqual(er(plan_of(w), 'coo-a')['work'][0]['state'], 'due')

    def correction_world(self, recheck=None):
        w = self.w = world()
        add_source(w, 'coo-a', 'state', 'coo-a/corr', snap('coo-a/corr', ['# C', 'owner correction'], [
            dict(id='cr1', kind='correction', subject='fix', line=2, as_of='2026-03-10T08:00:00Z',
                 value=dict(work_id='w1', route_role_id='vp-1', recheck_due_at='2026-03-11T00:00:00Z', next_proof_id='np-fix'))], authority='owner_record'))
        add_source(w, 'coo-a', 'state', 'coo-a/claims', snap('coo-a/claims', ['# s', 'claim'], [
            dict(id='c1', kind='claim', subject='w1', line=2, value=dict(work_id='w1', owner_role_id='coo-a', state='claimed', scope_id='scope-w', accepted_receipt_id='a1'))],
            authority='claim_record'))
        if recheck:
            add_source(w, 'coo-a', 'evidence', 'coo-a/recheck', snap('coo-a/recheck', ['# R', 'rechecked'], [
                dict(id='rc1', kind='recheck', subject='fix', line=2, as_of='2026-03-10T10:00:00Z', value=dict(correction_id='cr1', **recheck))],
                authority='independent_check'))
        return w

    def test_correction_recheck_deadline_is_published_and_survives_the_source(self):
        w = self.correction_world()
        c = er(plan_of(w), 'coo-a')['corrections'][0]
        self.assertEqual(c['recheck_due_at'], '2026-03-11T00:00:00Z')
        _, p2 = self.vanish(w, 'coo-a/corr', '2026-03-11T01:00:00Z')
        c = er(p2, 'coo-a')['corrections'][0]
        self.assertEqual((c['id'], c['state'], c['recheck_due_at'], c['next_proof_id']), ('cr1', 'recheck_due', '2026-03-11T00:00:00Z', 'np-fix'))
        acts = [(a['kind'], a['target_id'], a['due_at']) for a in er(p2, 'coo-a')['actions']]
        self.assertIn(('recheck', 'cr1', '2026-03-11T00:00:00Z'), acts)
        self.assertIn(('request_readback', 'cr1', None), acts)
        self.assertIn('obligation_missing_from_sources:cr1', er(p2, 'coo-a')['gap_codes'])

    def test_trusted_closure_positive_control_is_not_carried_after_the_source_vanishes(self):
        w = self.correction_world(dict(scope_id='scope-w', verdict='closed', check_id='chk9'))
        self.assertEqual(er(plan_of(w), 'coo-a')['corrections'][0]['state'], 'closed')
        _, p2 = self.vanish(w, 'coo-a/corr', '2026-03-11T01:00:00Z')
        self.assertFalse([c for c in er(p2, 'coo-a')['corrections'] if c['state'] != 'closed'])
        self.assertNotIn('obligation_missing_from_sources:cr1', er(p2, 'coo-a')['gap_codes'])


class ReviewAnchorTests(Base):
    """The recheck clock runs from the last accepted SUBSTANTIVE review, never from a carry's record time."""

    def cycle(self, w, now, bad=False):
        w['now'] = now
        plan = plan_of(w)
        rev = review(plan)
        if bad:
            rev['roles'][0]['mode'] = 'nonsense'
        pay = cm.management_payload(plan, rev if bad != 'malformed' else '{not json')
        w['prior'] = pay['role_receipts']
        return plan, pay

    def anchor(self, pay, rid='coo-a'):
        return next(r for r in pay['role_receipts'] if r['role_id'] == rid)['review_anchor']

    def test_carries_never_extend_the_clock_and_one_accepted_review_resets_it_once(self):
        w = self.w
        plan, pay = self.cycle(w, '2026-03-10T12:00:00Z')
        self.assertEqual(row(plan, 'coo-a')['mode'], 'review_due')
        first = self.anchor(pay)
        rid = next(r for r in pay['role_receipts'] if r['role_id'] == 'coo-a')['receipt_id']
        self.assertEqual(first, {'receipt_id': rid, 'reviewed_at': '2026-03-10T12:00:00Z',
                                 'role_fingerprint': row(plan, 'coo-a')['role_fingerprint'],
                                 'source_snapshot_digest': plan['snapshot_digest']})
        for now in ('2026-03-10T12:15:00Z', '2026-03-10T12:30:00Z', '2026-03-10T12:45:00Z', '2026-03-10T12:59:59Z'):
            plan, pay = self.cycle(w, now)
            self.assertEqual(row(plan, 'coo-a')['mode'], 'carried', now)
            self.assertEqual(row(plan, 'coo-a')['review_anchor'], first)
            self.assertEqual(json.dumps(self.anchor(pay), sort_keys=True), json.dumps(first, sort_keys=True))   # byte for byte
            self.assertEqual(next(r for r in pay['role_receipts'] if r['role_id'] == 'coo-a')['as_of'], now)   # record time moves
        plan = plan_of(dict(w, now='2026-03-10T13:00:00Z'))
        self.assertEqual(row(plan, 'coo-a')['mode'], 'review_due')                                 # exact boundary
        plan, pay = self.cycle(w, '2026-03-10T13:00:01Z')
        self.assertEqual(row(plan, 'coo-a')['mode'], 'review_due')
        second = self.anchor(pay)
        self.assertEqual(second['reviewed_at'], '2026-03-10T13:00:01Z')
        self.assertNotEqual(second['receipt_id'], first['receipt_id'])
        plan, pay = self.cycle(w, '2026-03-10T14:00:00Z')                                          # clock now runs from 13:00:01
        self.assertEqual((row(plan, 'coo-a')['mode'], self.anchor(pay)), ('carried', second))
        plan, pay = self.cycle(w, '2026-03-10T14:00:01Z')
        self.assertEqual(row(plan, 'coo-a')['mode'], 'review_due')
        self.assertEqual(self.anchor(pay)['reviewed_at'], '2026-03-10T14:00:01Z')

    def test_rejected_malformed_gap_paused_disabled_and_incomplete_never_create_or_extend(self):
        w = self.w
        _, pay = self.cycle(w, '2026-03-10T12:00:00Z')
        first = self.anchor(pay)
        for bad in (True, 'malformed'):                                                            # rejected / malformed review at due time
            w2 = copy.deepcopy(w)
            plan, pay2 = self.cycle(w2, '2026-03-10T13:00:01Z', bad=bad)
            self.assertEqual(row(plan, 'coo-a')['mode'], 'review_due')
            self.assertEqual(self.anchor(pay2), first, bad)
            self.assertEqual(self.anchor(pay2, 'chief-1'), self.anchor(pay, 'chief-1'), bad)
            nxt = plan_of(dict(w2, now='2026-03-10T13:10:00Z'))
            self.assertEqual(row(nxt, 'coo-a')['mode'], 'review_due')                              # an unaccepted prior still reviews
        fresh = world()                                                                            # no prior anchor to inherit
        plan, pay2 = self.cycle(fresh, '2026-03-10T12:00:00Z', bad=True)
        self.assertTrue(all(r['review_anchor'] is None for r in pay2['role_receipts']))
        w3 = copy.deepcopy(w)                                                                      # gap: goal source vanishes
        del w3['snaps']['coo-a/goal']
        plan, pay3 = self.cycle(w3, '2026-03-10T12:30:00Z')
        self.assertEqual(row(plan, 'coo-a')['mode'], 'gap')
        self.assertEqual(self.anchor(pay3), first)
        w4 = copy.deepcopy(w)                                                                      # disabled
        role(w4, 'coo-a')['enabled'] = False
        plan, pay4 = self.cycle(w4, '2026-03-10T12:30:00Z')
        self.assertEqual((row(plan, 'coo-a')['mode'], self.anchor(pay4)), ('disabled', first))
        w5 = copy.deepcopy(w)                                                                      # paused
        add_source(w5, 'coo-a', 'state', 'coo-a/pause', snap('coo-a/pause', ['# State', 'owner paused this role'], [
            dict(id='p1', kind='pause', subject='coo-a', line=2, value=dict(scope_id='role', surface_id='s1', host_id=None, authority_receipt_id='rc1'))],
            authority='owner_record'))
        plan, pay5 = self.cycle(w5, '2026-03-10T12:30:00Z')
        self.assertEqual((row(plan, 'coo-a')['mode'], self.anchor(pay5)), ('paused', first))
        for fresh_case in ('gap', 'disabled', 'paused'):                                           # never created from nothing
            f = world()
            if fresh_case == 'gap':
                del f['snaps']['coo-a/goal']
            elif fresh_case == 'disabled':
                role(f, 'coo-a')['enabled'] = False
            else:
                add_source(f, 'coo-a', 'state', 'coo-a/pause', w5['snaps']['coo-a/pause'])
            plan, payf = self.cycle(f, '2026-03-10T12:00:00Z')
            self.assertEqual(row(plan, 'coo-a')['mode'], fresh_case)
            self.assertIsNone(self.anchor(payf), fresh_case)
        inc = world()                                                                              # incomplete coverage
        inc['config']['roster_proof']['complete'] = False
        plan, payi = self.cycle(inc, '2026-03-10T12:00:00Z')
        self.assertTrue(all(r['review_anchor'] is None for r in payi['role_receipts']))

    def test_legacy_or_ineligible_anchors_are_due_and_never_synthesized_from_as_of(self):
        w = self.w
        _, pay = self.cycle(w, '2026-03-10T12:00:00Z')
        legacy = [{k: v for k, v in r.items() if k != 'review_anchor'} for r in pay['role_receipts']]
        w['prior'], w['now'] = legacy, '2026-03-10T12:15:00Z'
        plan = plan_of(w)
        self.assertTrue(all(r['mode'] == 'review_due' and r['review_anchor'] is None for r in plan['rows']))
        plan, pay2 = self.cycle(w, '2026-03-10T12:15:00Z')                                         # the real review is the anchor
        self.assertEqual(self.anchor(pay2)['reviewed_at'], '2026-03-10T12:15:00Z')
        for name, tweak in (('future', lambda a: a.update(reviewed_at='2026-03-10T13:00:00Z')),
                            ('newer than its own receipt', lambda a: a.update(reviewed_at='2026-03-10T12:20:00Z'))):
            w['prior'] = copy.deepcopy(pay2['role_receipts'])
            tweak(next(r for r in w['prior'] if r['role_id'] == 'coo-a')['review_anchor'])
            plan = plan_of(dict(w, now='2026-03-10T12:30:00Z'))
            self.assertEqual((row(plan, 'coo-a')['mode'], row(plan, 'coo-a')['review_anchor']), ('review_due', None), name)
        for name, tweak in (('shape', lambda a: a.pop('reviewed_at')), ('time', lambda a: a.update(reviewed_at='noon')),
                            ('digest', lambda a: a.update(role_fingerprint='x'))):
            w['prior'] = copy.deepcopy(pay2['role_receipts'])
            tweak(next(r for r in w['prior'] if r['role_id'] == 'coo-a')['review_anchor'])
            with self.assertRaises(ValueError, msg=name):
                plan_of(dict(w, now='2026-03-10T12:30:00Z'))

    def test_fingerprint_change_and_earlier_due_obligation_still_preempt_a_carry(self):
        w = self.w
        add_source(w, 'coo-a', 'commitments', 'coo-a/commit', snap('coo-a/commit', ['# C', 'send report'], [
            dict(id='cm1', kind='commitment', subject='send-report', line=2,
                 value=dict(due_at='2026-03-10T12:20:00Z', owner_role_id='coo-a', state='open', next_proof_id=None))],
            authority='owner_record'))
        self.cycle(w, '2026-03-10T12:00:00Z')
        plan, pay = self.cycle(w, '2026-03-10T12:15:00Z')
        self.assertEqual(row(plan, 'coo-a')['mode'], 'carried')
        plan = plan_of(dict(w, now='2026-03-10T12:30:00Z'))                                        # obligation fell due: well before the hour
        self.assertEqual(row(plan, 'coo-a')['mode'], 'review_due')
        self.assertIn('recheck', [a['kind'] for a in er(plan, 'coo-a')['actions']])
        w2 = world()
        self.cycle(w2, '2026-03-10T12:00:00Z')
        self.cycle(w2, '2026-03-10T12:15:00Z')
        w2['snaps']['coo-a/goal'] = goal_snap('coo-a', objective='ship the gadget')
        plan = plan_of(dict(w2, now='2026-03-10T12:30:00Z'))
        self.assertEqual(row(plan, 'coo-a')['mode'], 'review_due')
        # the other roles kept carrying; continuity of receipts and next proofs holds across carries
        self.assertEqual(row(plan, 'chief-1')['mode'], 'carried')

    def test_plan_id_covers_the_inherited_anchor_and_next_proofs_are_continuous(self):
        w = self.w
        plan1, pay1 = self.cycle(w, '2026-03-10T12:00:00Z')
        plan2, pay2 = self.cycle(w, '2026-03-10T12:15:00Z')
        ghost = copy.deepcopy(pay1['role_receipts'])
        next(r for r in ghost if r['role_id'] == 'coo-a')['review_anchor']['receipt_id'] = 'other'
        w['prior'] = ghost
        self.assertNotEqual(plan_of(w)['plan_id'], plan_of(dict(w, prior=pay1['role_receipts']))['plan_id'])
        for r1, r2 in zip(pay1['role_receipts'], pay2['role_receipts']):
            self.assertEqual(r1['open_next_proofs'], r2['open_next_proofs'])
            self.assertEqual(r1['review_anchor'], r2['review_anchor'])
        self.assertEqual(set(cm.RECEIPT_KEYS), set(pay2['role_receipts'][0]))


class DependencyBoundaryTests(unittest.TestCase):
    def test_module_has_no_io_or_provider_imports(self):
        src = read('cos_management.py')
        for banned in ('import subprocess', 'import socket', 'import urllib', 'import requests', 'open(', 'time.time', 'datetime.now',
                       'utcnow', 'import coo_', 'from coo_', 'import cosconfig', 'from cosconfig'):
            self.assertNotIn(banned, src, banned)
        self.assertEqual(sorted(n for n in dir(cm) if n in ('plan_management', 'grade_management', 'management_payload')),
                         ['grade_management', 'management_payload', 'plan_management'])

    def test_legacy_grammar_still_matches_the_legacy_modules(self):
        self.assertIn(cm.LINE.pattern, read('coo_knowledge_test.py'))
        self.assertIn(cm.CHECK_RE.pattern, read('coo_lesson_check.py'))


if __name__ == '__main__':
    unittest.main()

class LearningAliasTest(unittest.TestCase):
    def test_read_alias_changes_only_learning_role_not_runtime_identity(self):
        w=world(); event=lesson_event('vp-1','shared-source',EARLY)
        w['config']['learning_read_aliases']={'coo-a':'vp-1'}
        w['config']['lesson_inputs']={'coo-a':{'events':[event],'consumed':[], 'scope':lscope()}}
        plan=plan_of(w)
        self.assertEqual(row(plan,'coo-a')['role_id'],'coo-a')
        self.assertEqual(row(plan,'coo-a')['training']['lesson_delta']['reload_ids'],[event['event_id']])
        self.assertEqual(row(plan,'vp-1')['role_id'],'vp-1')

    def test_consumption_from_other_owner_or_brain_is_not_practical_read_proof(self):
        event=lesson_event('coo-a','lesson-1',EARLY)
        for key in ('owner_scope','brain_scope'):
            record=consumed(event);record[key]='foreign'
            cfg={'lesson_inputs':{'coo-a':{'events':[event],'consumed':[record], 'scope':lscope()}}}
            self.assertEqual(cm._consumed_at('coo-a',cfg,{event['event_id']}),{})

class RoleConsumerTest(unittest.TestCase):
    def test_individual_role_lesson_context_does_not_inherit_chief_context(self):
        w=world();event=lesson_event('coo-a','remote-lesson',EARLY)
        w['config']['role_consumers']={'coo-a':dict(surface_id='s1',host_id='other-host',account_id='other-account',context_id='other-role-session')}
        w['config']['lesson_inputs']={'coo-a':dict(events=[event],consumed=[],scope=lscope(host='other-host',account='other-account',context='other-role-session'))}
        plan=plan_of(w)
        training=row(plan,'coo-a')['training']
        self.assertEqual(training['consumer'],w['config']['role_consumers']['coo-a'])
        self.assertEqual(training['lesson_delta']['reload_ids'],[event['event_id']])
        self.assertEqual(plan['host_id'],'h1')
        self.assertEqual(row(plan,'coo-a')['role_id'],'coo-a')

    def test_malformed_role_consumer_never_becomes_a_verified_binding(self):
        for bad in (None,[],{},dict(surface_id='s1',host_id='h1',account_id='a',context_id='')):
            w=world();w['config']['role_consumers']={'coo-a':bad}
            with self.assertRaises(ValueError):plan_of(w)

    def test_unresolved_role_identity_is_explicitly_unknown(self):
        w=world();w['config']['account_id']='chief-account';w['config']['context_id']='chief-session'
        w['config']['role_consumers']={}
        plan=plan_of(w)
        self.assertIsNone(row(plan,'coo-a')['training']['consumer'])
        self.assertIn('role_consumer_unresolved',row(plan,'coo-a')['gaps'])
