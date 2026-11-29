"""Pure existing-role assessment helper: prepare, structurally grade, prepare a semantic check, admit evidence.

No filesystem, clock, subprocess, provider, persistence, role creation or registry/scorecard/lesson write lives
here. The host supplies every input and owns every effect. Read-only dependencies are the actual cos_management
and cos_learning modules: each role's own five PERSONA/PLAYBOOK/KNOWLEDGE/LESSONS/SCORECARD files, the existing
Q/A/SRC/QUOTE grammar, the CHECK grammar and the canonical answers digest. No question, knowledge base or answer
key is created here, and a historical A key is never an oracle or prompt content.

Limits that stay with the host: this module cannot authenticate an observation, a receipt source or a model call,
and cannot know which model really ran. It only checks that the supplied runtime observations are closed, nonblank,
chronologically bounded, from different canonical model IDs and different executions, and bound to this exact role,
consumer, assessment, authority revisions and answers. Structural answer checks never certify semantics, and nothing
here certifies practical application of a lesson.
"""
import hashlib
import os
import re
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import cos_learning  # noqa: E402,F401  (frozen read-only dependency of cos_management)
import cos_management as cm  # noqa: E402

SCHEMA = 1
QUESTION_COUNT = 5
CONSUMER_KEYS = ('surface_id', 'host_id', 'account_id', 'context_id')
ANSWER_KEYS = ('question_id', 'answer', 'source_id', 'revision', 'quote')
OBSERVATION_KEYS = ('surface', 'model', 'execution_id', 'observed_at', 'source', 'evidence_kind')
RECEIPT_SOURCE_KEYS = ('source_id', 'revision')
READ_RECEIPT_KEYS = ('receipt_id', 'role_id', 'consumer', 'read_at', 'source_revisions')
META_KEYS = ('schema', 'role_id', 'consumer', 'assessment_id', 'access_id', 'scorecard_source_id', 'read_revisions',
             'source_revisions', 'questions', 'authority', 'reading_source_ids', 'metadata_digest')
EVIDENCE_KIND = 'runtime_observation'
MAX_AGE_SECONDS = 300
MAX_RESPONSE = 200_000
MAX_ANSWER = 8000
MAX_QUOTE = 16000
MAX_AUTHORITY = 200_000
MAX_SOURCES = 500
MAX_IDS = 64
NON_MODELS = frozenset(('unknown', 'none', 'null', 'n/a', 'na', 'default', 'auto', 'unspecified', 'unobserved'))
NON_BLOCKING = ('training_key_unsupported:',)          # historical A key drift: diagnostic only, never an oracle
OBSERVED = re.compile(r'^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?(Z|[+-]\d\d:\d\d)$')
INPUT_ERRORS = (ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError, OverflowError)


# ----------------------------------------------------------------- primitives
def _tok(value, name, limit=256):
    return cm._tok(value, name, limit)


def _closed(value, keys, name):
    return cm._closed(value, keys, name)


def _digest(value):
    return cm._digest(value)


def _blocking(gaps):
    return any(not g.startswith(NON_BLOCKING) for g in gaps)


def _aware(value, name):
    """RFC3339 with an explicit offset, normalized to UTC. Naive or malformed timestamps are rejected."""
    if type(value) is not str or len(value) > 64:
        raise ValueError('invalid ' + name)
    m = OBSERVED.fullmatch(value)
    if not m:
        raise ValueError(name + ' must be an aware RFC3339 timestamp')
    zone = '+00:00' if m[3] == 'Z' else m[3]
    return datetime.fromisoformat('%s.%s%s' % (m[1], (m[2] or '').ljust(6, '0'), zone)).astimezone(timezone.utc)


def _consumer(value, name='consumer'):
    _closed(value, CONSUMER_KEYS, name)
    for key in CONSUMER_KEYS:
        _tok(value[key], name + ' ' + key)
    return dict(value)


def _source_map(value):
    if type(value) is not dict or len(value) > len(cm.PURPOSES):
        raise ValueError('invalid source_map')
    total = 0
    for purpose, ids in value.items():
        if purpose not in cm.PURPOSES or type(ids) is not list or len(ids) > MAX_IDS or len(set(ids)) != len(ids):
            raise ValueError('invalid source_map purpose')
        total += len(ids)
        for sid in ids:
            _tok(sid, 'source_id')
    if total > MAX_SOURCES:
        raise ValueError('source_map exceeds bound')
    return value


def _strict(text):
    if type(text) is not str or not text.strip() or len(text) > MAX_RESPONSE:
        raise ValueError('response must be bounded nonblank text')
    return cm._strict_loads(text)


def _meta_digest(meta):
    body = {k: v for k, v in meta.items() if k != 'metadata_digest'}
    body['authority'] = {sid: {'revision': a['revision'], 'body_sha256': a['body_sha256']} for sid, a in meta['authority'].items()}
    return _digest(body)


def _meta(metadata):
    """Validate metadata produced by prepare_role_assessment; integrity-checked, not authenticated."""
    _closed(metadata, META_KEYS, 'metadata')
    if metadata['schema'] != SCHEMA or type(metadata['schema']) is not int:
        raise ValueError('unsupported metadata schema')
    _tok(metadata['role_id'], 'role_id')
    _consumer(metadata['consumer'])
    for key in ('assessment_id', 'access_id', 'scorecard_source_id', 'metadata_digest'):
        _tok(metadata[key], key)
    for key in ('read_revisions', 'source_revisions'):
        if type(metadata[key]) is not dict or len(metadata[key]) > MAX_IDS:
            raise ValueError('invalid ' + key)
        for sid, rev in metadata[key].items():
            _tok(sid, 'source_id')
            _tok(rev, 'revision', 512)
    if type(metadata['reading_source_ids']) is not list or len(metadata['reading_source_ids']) > MAX_SOURCES:
        raise ValueError('invalid reading_source_ids')
    for sid in metadata['reading_source_ids']:
        _tok(sid, 'source_id')
    auth = metadata['authority']
    if type(auth) is not dict or not auth or len(auth) > QUESTION_COUNT:
        raise ValueError('invalid authority')
    for sid, a in auth.items():
        _tok(sid, 'authority source_id')
        _closed(a, ('revision', 'body_sha256', 'body'), 'authority')
        _tok(a['revision'], 'authority revision', 512)
        if type(a['body']) is not str or len(a['body']) > MAX_AUTHORITY \
                or hashlib.sha256(a['body'].encode('utf-8')).hexdigest() != a['body_sha256']:
            raise ValueError('authority body does not bind its digest')
    questions = metadata['questions']
    if type(questions) is not list or len(questions) != QUESTION_COUNT:
        raise ValueError('metadata needs exactly five questions')
    for q in questions:
        _closed(q, ('question_id', 'text', 'source_id', 'revision', 'quote'), 'question')
        for key in ('question_id', 'text', 'source_id'):
            _tok(q[key], key, 4096)
        _tok(q['revision'], 'revision', 512)
        if type(q['quote']) is not str or not q['quote'] or q['source_id'] not in auth or auth[q['source_id']]['revision'] != q['revision']:
            raise ValueError('question is not bound to its authority')
    if len({q['question_id'] for q in questions}) != QUESTION_COUNT:
        raise ValueError('duplicate question id')
    if metadata['metadata_digest'] != _meta_digest(metadata):
        raise ValueError('metadata digest mismatch')
    return metadata


def _qorder(questions):
    return sorted(questions, key=lambda q: int(q['question_id'][1:]))


# ----------------------------------------------------------------- authority prompt text
def _authority_text(meta):
    parts = []
    for q in _qorder(meta['questions']):
        a = meta['authority'][q['source_id']]
        parts.append('%s: %s\n  authority source_id: %s\n  authority revision: %s\n  recorded quote: %s\n--- authority text begin (%s) ---\n%s\n--- authority text end ---'
                     % (q['question_id'], q['text'], q['source_id'], q['revision'], q['quote'], q['source_id'], a['body']))
    return '\n\n'.join(parts)


def _replies_schema():
    return '{"answers":[{"question_id":"Q1","answer":"...","source_id":"...","revision":"...","quote":"..."}, ...five entries]}'


# ----------------------------------------------------------------- 1. prepare
def prepare_role_assessment(*, role_id, consumer, training, source_map, snapshots):
    """-> {prompt, metadata, gaps}. prompt and metadata are None while any blocking gap remains."""
    gaps = set()
    try:
        return _prepare(role_id, consumer, training, source_map, snapshots, gaps)
    except INPUT_ERRORS:
        gaps.add('training_input_malformed')
        return {'prompt': None, 'metadata': None, 'gaps': sorted(gaps)}


def _prepare(role_id, consumer, training, source_map, snapshots, gaps):
    def pending():
        return {'prompt': None, 'metadata': None, 'gaps': sorted(gaps)}

    _tok(role_id, 'role_id')
    smap = _source_map(source_map)
    if type(training) is not dict:
        raise ValueError('training must be the current plan row training')
    if consumer is None or training.get('consumer') is None:
        gaps.add('role_consumer_unresolved')
        return pending()
    consumer = _consumer(consumer)
    if training['consumer'] != consumer:
        gaps.add('role_consumer_mismatch')
        return pending()
    snaps = cm._snapshots(snapshots)
    sids = sorted({sid for ids in smap.values() for sid in ids})
    rsnaps = [snaps[sid] for sid in sids if sid in snaps]
    gaps.update('source_missing:' + sid for sid in sids if sid not in snaps)
    by_id = {s['source_id']: s for s in rsnaps}
    files = {}
    for name in cm.FIVE:
        ids = smap.get(name.lower(), [])
        found = [by_id[i] for i in ids if i in by_id and by_id[i]['read_state'] == 'read']
        if len(ids) != 1:
            gaps.add('training_file_ambiguous:' + name if len(ids) > 1 else 'training_file_missing:' + name)
        elif ids[0] not in by_id:
            gaps.add('training_file_missing:' + name)
        elif len(found) != 1:
            gaps.add('training_file_inaccessible:' + name)
        elif found[0]['authority'] == 'unknown':
            gaps.add('training_file_authority:' + name)
        else:
            files[name] = found[0]
    if 'LESSONS' in files:
        checks = 0
        for n, line in enumerate(files['LESSONS']['body'].split('\n'), 1):
            if 'CHECK ' not in line:
                continue
            m = cm.CHECK_RE.match(line)
            if not m:
                if line.lstrip().startswith('- CHECK'):
                    gaps.add('lesson_check_unsupported:line%d' % n)
                continue
            try:
                re.compile(m['rx'])
                checks += 1
            except re.error:
                gaps.add('lesson_check_unsupported:line%d' % n)
        if not checks:
            gaps.add('lesson_check_missing')
    if len(files) < len(cm.FIVE):
        return pending()
    questions = cm._questions(role_id, files, rsnaps, gaps)
    if not questions:
        return pending()
    score = files['SCORECARD']['source_id']
    wanted = {files[n]['source_id']: files[n]['revision'] for n in cm.FIVE if n != 'SCORECARD'}
    wanted.update({e['src']: e['rev'] for e in questions})
    authority = {}
    for e in questions:
        qid = 'Q%d' % e['n']
        if e['src'] in (score, files['KNOWLEDGE']['source_id']):
            gaps.add('training_question_cites_%s:%s' % ('scorecard' if e['src'] == score else 'knowledge_index', qid))
            continue
        body = by_id[e['src']]['body']
        if len(body) > MAX_AUTHORITY:
            gaps.add('training_authority_too_large:' + qid)
            continue
        authority[e['src']] = {'revision': e['rev'], 'body_sha256': e['sha'], 'body': body}
    aid = _digest({'role_id': role_id, 'files': {n: files[n]['revision'] for n in cm.FIVE if n != 'SCORECARD'},
                   'questions': [['Q%d' % e['n'], e['q'], e['src'], e['rev'], e['sha'], e['quote']] for e in questions]})
    access = _digest({'role_id': role_id, 'files': {n: files[n]['revision'] for n in cm.FIVE}})
    plan_questions = [{'question_id': 'Q%d' % e['n'], 'text': e['q'], 'source_id': e['src']} for e in questions]
    if training.get('assessment_id') != aid or training.get('access_id') != access or training.get('questions') != plan_questions:
        gaps.add('training_plan_mismatch')
    if training.get('reading_source_ids') != sorted(by_id):
        gaps.add('training_reading_sources_mismatch')
    if _blocking(gaps):
        return pending()
    meta = {'schema': SCHEMA, 'role_id': role_id, 'consumer': consumer, 'assessment_id': aid, 'access_id': access,
            'scorecard_source_id': score, 'read_revisions': {files[n]['source_id']: files[n]['revision'] for n in cm.FIVE},
            'source_revisions': wanted,
            'questions': [{'question_id': 'Q%d' % e['n'], 'text': e['q'], 'source_id': e['src'], 'revision': e['rev'],
                           'quote': e['quote']} for e in questions],
            'authority': authority, 'reading_source_ids': sorted(by_id)}
    meta['metadata_digest'] = _meta_digest(meta)
    prompt = ('ROLE KNOWLEDGE ASSESSMENT\n'
              'Role: %s\nAssessment: %s\n\n'
              'Answer each of the five questions below from the cited authority text only. The authority is the current '
              'canonical source; a statement that forbids, denies or limits something answers the question as a '
              'prohibition, never as a permission. If the authority does not settle a question, say so in the answer.\n'
              'For every answer cite the authority source_id and revision exactly as listed, and copy one exact, '
              'contiguous quote from that authority text (same characters, same spacing).\n\n'
              '%s\n\n'
              'Reply with ONE JSON object and nothing else (no prose before or after, no code fence, no duplicate keys):\n%s\n'
              'Use exactly the five question IDs above, each once.\n'
              % (role_id, aid, _authority_text(meta), _replies_schema()))
    return {'prompt': prompt, 'metadata': meta, 'gaps': sorted(gaps)}


# ----------------------------------------------------------------- 2. structural grading
def _answer_rows(meta, answers, gaps):
    """Closed, exact five answers bound to the cited authority; structure only. Returns sorted rows or None."""
    if type(answers) is not list or len(answers) != QUESTION_COUNT:
        gaps.add('answers_not_five')
        return None
    by_q, ok = {}, True
    for a in answers:
        if type(a) is not dict or set(a) != set(ANSWER_KEYS):
            gaps.add('answer_fields_invalid')
            ok = False
            continue
        qid = a['question_id']
        if type(qid) is not str or qid in by_q:
            gaps.add('answer_duplicate:' + str(qid)[:32])
            ok = False
            continue
        by_q[qid] = a
    known = {q['question_id']: q for q in meta['questions']}
    for extra in sorted(set(by_q) - set(known)):
        gaps.add('answer_unknown_question:' + extra[:32])
        ok = False
    for qid in sorted(known):
        a, q = by_q.get(qid), known[qid]
        if a is None:
            gaps.add('answer_missing:' + qid)
            ok = False
            continue
        if any(type(a[k]) is not str for k in ANSWER_KEYS):
            gaps.add('answer_fields_invalid')
            ok = False
        elif not a['answer'].strip() or len(a['answer']) > MAX_ANSWER:
            gaps.add('answer_blank_or_oversize:' + qid)
            ok = False
        elif a['source_id'] != q['source_id']:
            gaps.add('answer_source_mismatch:' + qid)
            ok = False
        elif a['revision'] != q['revision']:
            gaps.add('answer_revision_mismatch:' + qid)
            ok = False
        elif not a['quote'] or len(a['quote']) > MAX_QUOTE or a['quote'] not in meta['authority'][q['source_id']]['body']:
            gaps.add('answer_quote_absent:' + qid)
            ok = False
    if not ok:
        return None
    return [{k: by_q[q['question_id']][k] for k in ANSWER_KEYS} for q in _qorder(meta['questions'])]


def _answers_digest(rows):
    return _digest(sorted([r['question_id'], r['answer'], r['source_id'], r['revision'], r['quote']] for r in rows))


def grade_role_answers(metadata, response):
    """-> {ready_for_independent_check, answers, answers_digest, gaps}. Structure only: never assessed/pass."""
    gaps = set()
    out = {'ready_for_independent_check': False, 'answers': [], 'answers_digest': None}
    try:
        meta = _meta(metadata)
        obj = _strict(response)
        if type(obj) is not dict or set(obj) != {'answers'}:
            raise ValueError('response must be exactly {answers}')
        rows = _answer_rows(meta, obj['answers'], gaps)
        if rows is not None:
            out.update(ready_for_independent_check=True, answers=rows, answers_digest=_answers_digest(rows))
    except INPUT_ERRORS:
        gaps.add('answers_response_malformed')
    out['gaps'] = sorted(gaps)
    return out


# ----------------------------------------------------------------- 3. semantic check prompt
def prepare_role_check(metadata, answers):
    """-> {prompt, gaps}. The checker sees questions, actual answers and current cited authority; no answer key."""
    gaps = set()
    try:
        meta = _meta(metadata)
        rows = _answer_rows(meta, answers, gaps)
        if rows is None:
            return {'prompt': None, 'gaps': sorted(gaps)}
        by_q = {r['question_id']: r for r in rows}
        blocks = []
        for q in _qorder(meta['questions']):
            a = by_q[q['question_id']]
            blocks.append('%s: %s\n  answer: %s\n  answer cites: %s @ %s\n  answer quote: %s'
                          % (q['question_id'], q['text'], a['answer'], a['source_id'], a['revision'], a['quote']))
        prompt = ('INDEPENDENT SEMANTIC CHECK\n'
                  'Role: %s\nAssessment: %s\n\n'
                  'Grade each answer against the current cited canonical authority below. There is no answer key: judge '
                  'semantic truth. A quoted phrase that is a prohibition or a negation does not support an answer that '
                  'treats it as permitted; a substring match is not correctness. Apply the latest owner authority where '
                  'the text states one, and do not accept costs, claims or scope the authority does not state or that '
                  'exceed its scope.\n'
                  'Verdicts: correct = the answer is true and fully supported by the authority; wrong = the authority '
                  'contradicts it, inverts a prohibition, or misstates scope; unsupported = the authority does not '
                  'establish it.\n\n'
                  '=== ANSWERS ===\n%s\n\n=== CURRENT AUTHORITY ===\n%s\n\n'
                  'For every question cite the authority source_id and revision exactly as listed and copy one exact '
                  'contiguous quote from that authority text that your verdict rests on.\n'
                  'Reply with ONE JSON object and nothing else (no prose, no code fence, no duplicate keys):\n'
                  '{"verdicts":{"Q1":"correct|wrong|unsupported", ...five IDs},'
                  '"evidence":{"Q1":{"source_id":"...","revision":"...","quote":"..."}, ...five IDs}}\n'
                  % (meta['role_id'], meta['assessment_id'], '\n\n'.join(blocks), _authority_text(meta)))
        return {'prompt': prompt, 'gaps': []}
    except INPUT_ERRORS:
        gaps.add('check_input_malformed')
    return {'prompt': None, 'gaps': sorted(gaps)}


def _checker_verdicts(meta, response, gaps):
    obj = _strict(response)
    if type(obj) is not dict or set(obj) != {'verdicts', 'evidence'}:
        gaps.add('checker_response_malformed')
        return None
    verdicts, evidence = obj['verdicts'], obj['evidence']
    known = {q['question_id']: q for q in meta['questions']}
    if type(verdicts) is not dict or set(verdicts) != set(known) or any(type(v) is not str or v not in cm.VERDICTS for v in verdicts.values()):
        gaps.add('checker_verdicts_invalid')
        return None
    if type(evidence) is not dict or set(evidence) != set(known):
        gaps.add('checker_evidence_invalid')
        return None
    ok = True
    for qid, q in known.items():
        e = evidence[qid]
        if type(e) is not dict or set(e) != {'source_id', 'revision', 'quote'} or any(type(v) is not str for v in e.values()):
            gaps.add('checker_evidence_invalid')
            return None
        if e['source_id'] != q['source_id'] or e['revision'] != q['revision']:
            gaps.add('checker_evidence_authority_mismatch:' + qid)
            ok = False
        elif not e['quote'] or len(e['quote']) > MAX_QUOTE or e['quote'] not in meta['authority'][q['source_id']]['body']:
            gaps.add('checker_evidence_quote_absent:' + qid)
            ok = False
    return {qid: verdicts[qid] for qid in sorted(known, key=lambda x: int(x[1:]))} if ok else None


# ----------------------------------------------------------------- 4. admission
def _observation(value, label, surface, gaps):
    """Closed actual runtime observation -> (canonical model, execution_id, observed UTC, source) or None."""
    if value is None:
        gaps.add(label + '_observation_missing')
        return None
    _closed(value, OBSERVATION_KEYS, label + ' observation')
    model = value['model']
    if type(model) is not str or not model.strip() or model.strip().casefold() in NON_MODELS:
        gaps.add(label + '_model_missing')
        return None
    for key in ('surface', 'model', 'execution_id', 'source'):
        _tok(value[key], label + ' ' + key, 128)
    canonical = model.casefold()
    if re.search(r'\s', canonical):
        raise ValueError('model id must not contain whitespace')
    if value['evidence_kind'] != EVIDENCE_KIND:
        gaps.add(label + '_not_runtime_observation')
        return None
    if value['surface'] != surface:
        gaps.add(label + '_surface_mismatch')
        return None
    return canonical, value['execution_id'], _aware(value['observed_at'], label + ' observed_at'), value['source']


def _utc(dt):
    text = dt.strftime('%Y-%m-%dT%H:%M:%S')
    return text + ('.%06d' % dt.microsecond if dt.microsecond else '') + 'Z'


def admit_role_evaluation(metadata, answers, checker_response, *, answerer_observation, checker_observation,
                          receipt_source, read_receipt, now):
    """-> {receipt, gaps}. receipt is the exact cos_management verified_training_evaluations DTO or None.

    The host must already have validated the observations with its own trusted tools and persisted the raw answer,
    checker and source receipts. This only checks the supplied bindings; wrong/unsupported verdicts still form a
    genuine failing evaluation and nothing here ever marks a role assessed.
    """
    gaps = set()
    try:
        receipt = _admit(metadata, answers, checker_response, answerer_observation, checker_observation,
                         receipt_source, read_receipt, now, gaps)
    except INPUT_ERRORS:
        gaps.add('evaluation_input_malformed')
        receipt = None
    return {'receipt': receipt if not gaps else None, 'gaps': sorted(gaps)}


def _admit(metadata, answers, checker_response, answerer_observation, checker_observation, receipt_source, read_receipt, now, gaps):
    meta = _meta(metadata)
    rows = _answer_rows(meta, answers, gaps)
    verdicts = _checker_verdicts(meta, checker_response, gaps)
    surface = meta['consumer']['surface_id']
    ans = _observation(answerer_observation, 'answerer', surface, gaps)
    chk = _observation(checker_observation, 'checker', surface, gaps)
    now_at = _aware(now, 'now')
    src = _closed(receipt_source, RECEIPT_SOURCE_KEYS, 'receipt source')
    _tok(src['source_id'], 'receipt source_id')
    _tok(src['revision'], 'receipt revision', 512)
    if src['source_id'] in meta['reading_source_ids'] or src['source_id'] in meta['read_revisions']:
        gaps.add('receipt_source_not_independent')
    rr = _closed(read_receipt, READ_RECEIPT_KEYS, 'read receipt')
    _tok(rr['receipt_id'], 'read receipt_id')
    revs = rr['source_revisions']
    if type(revs) is not dict or len(revs) > MAX_IDS:
        raise ValueError('invalid read receipt source_revisions')
    score = meta['scorecard_source_id']
    wanted = meta['source_revisions']
    # The historical read need only name a nonblank SCORECARD revision; it may differ from the current one.
    if rr['role_id'] != meta['role_id'] or set(revs) != set(wanted) | {score} or type(revs[score]) is not str \
            or not revs[score].strip() or any(revs[k] != v for k, v in wanted.items()):
        gaps.add('read_receipt_mismatch')
    if _consumer(rr['consumer'], 'read receipt consumer') != meta['consumer']:
        gaps.add('read_receipt_consumer_mismatch')
    read_at = cm._at(rr['read_at'], 'read_at')
    if rows is None or verdicts is None or ans is None or chk is None or gaps:
        return None
    if ans[0] == chk[0]:
        gaps.add('models_not_independent')
    if ans[1] == chk[1]:
        gaps.add('executions_not_distinct')
    if not read_at <= ans[2] <= chk[2] <= now_at:
        gaps.add('evaluation_chronology_invalid')
    elif now_at - min(ans[2], chk[2]) > timedelta(seconds=MAX_AGE_SECONDS):
        gaps.add('observation_stale')
    if gaps:
        return None
    who = {}
    for label, o in (('answerer', ans), ('checker', chk)):
        who[label] = {'principal_id': 'observed:%s+%s' % (surface, o[0]), 'execution_id': o[1], 'observed_at': _utc(o[2])}
    proof = {'role_id': meta['role_id'], 'consumer': meta['consumer'], 'assessment_id': meta['assessment_id'],
             'read_receipt_id': rr['receipt_id'], 'read_at': rr['read_at'], 'answers_digest': _answers_digest(rows),
             'source_revisions': dict(wanted), 'receipt_source': dict(src),
             'answerer': who['answerer'], 'checker': who['checker'], 'sources': [ans[3], chk[3]], 'verdicts': verdicts}
    receipt = {'receipt_id': 'derived-evaluation:' + _digest(proof), 'receipt_source': dict(src), 'role_id': meta['role_id'],
               'consumer': dict(meta['consumer']), 'assessment_id': meta['assessment_id'], 'read_receipt_id': rr['receipt_id'],
               'read_at': rr['read_at'], 'answers_digest': proof['answers_digest'], 'source_revisions': dict(wanted),
               'answerer': who['answerer'], 'checker': who['checker'], 'verdicts': verdicts}
    return receipt
