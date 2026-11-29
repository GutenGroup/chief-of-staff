"""Pure default-management contract: plan, grade and payload for a full-roster review pass.

No filesystem, clock, provider, persistence, lock, claim, dispatch or role creation lives here.
The host gathers trusted inputs and owns every effect. Body text is never executable authority:
only normalized facts, each cited to an exact line of a hashed snapshot and carrying a
host-assigned source authority, become evidence. The lesson replay is the frozen cos_learning
module, reused unchanged. Training vocabulary (the Q/A/SRC/QUOTE line and the CHECK line) is the
legacy coo_knowledge_test / coo_lesson_check grammar, copied as patterns so no legacy IO or LLM
path is imported.
"""
import hashlib
import json
import math
import os
import re
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import cos_learning  # noqa: E402
from cos_learning import STAMP, canonical_json  # noqa: E402

SCHEMA = 2
ROLE_KINDS = ('chief', 'coo', 'vp')
PURPOSES = ('goals_primary', 'goals_alias', 'charter', 'state', 'decisions', 'commitments', 'report',
            'persona', 'playbook', 'knowledge', 'lessons', 'scorecard', 'owner_priorities',
            'daily_business', 'evidence')
FIVE = ('PERSONA', 'PLAYBOOK', 'KNOWLEDGE', 'LESSONS', 'SCORECARD')
READ_STATES = ('read', 'missing', 'unavailable', 'partial')
AUTHORITIES = ('owner_record', 'canonical_record', 'surface_report', 'independent_check', 'claim_record', 'unknown')
ACTION_KINDS = ('request_readback', 'route_correction', 'recheck', 'record_gap')
GOAL_STATUS = ('verified', 'met_unverified', 'in_progress', 'held', 'unknown')

# 'x' text|null, 'id' token|null, 't' UTC time|null, 'n' finite number|null, 'r' rank int>=1|null
VALUE_SPEC = {
    'goal': {'objective': 'x', 'done_check': 'x', 'scope_id': 'id'},
    'commitment': {'due_at': 't', 'owner_role_id': 'id', 'state': 'id', 'next_proof_id': 'id'},
    'priority': {'rank': 'r', 'scope_id': 'id'},
    'daily_metric': {'measure_id': 'id', 'number': 'n', 'unit': 'id', 'window_start': 't', 'window_end': 't'},
    'pause': {'scope_id': 'id', 'surface_id': 'id', 'host_id': 'id', 'authority_receipt_id': 'id'},
    'resume': {'scope_id': 'id', 'surface_id': 'id', 'host_id': 'id', 'authority_receipt_id': 'id'},
    'blocker': {'work_id': 'id', 'reason_code': 'id', 'next_proof_id': 'id'},
    'claim': {'work_id': 'id', 'owner_role_id': 'id', 'state': 'id', 'scope_id': 'id', 'accepted_receipt_id': 'id'},
    'progress': {'work_id': 'id', 'state': 'id', 'goal_id': 'id', 'scope_id': 'id'},
    'effect': {'work_id': 'id', 'scope_id': 'id', 'state': 'id', 'execution_receipt_id': 'id', 'check_id': 'id'},
    'correction': {'work_id': 'id', 'route_role_id': 'id', 'recheck_due_at': 't', 'next_proof_id': 'id'},
    'recheck': {'correction_id': 'id', 'scope_id': 'id', 'verdict': 'id', 'check_id': 'id'},
    'lesson': {'event_id': 'id', 'scope_id': 'id'},
    'assignment': {'work_id': 'id', 'scope_id': 'id', 'accepted_receipt_id': 'id', 'surface_id': 'id', 'host_id': 'id',
                   'account_id': 'id', 'context_id': 'id'},
    'lesson_application': {'event_id': 'id', 'assignment_id': 'id', 'scope_id': 'id', 'check_id': 'id', 'surface_id': 'id',
                           'host_id': 'id', 'account_id': 'id', 'context_id': 'id'},
    'work_order': {'work_id': 'id', 'position': 'r', 'scope_id': 'id'},
}
FACT_KINDS = tuple(VALUE_SPEC)
KIND_AUTH = {
    'goal': ('owner_record', 'canonical_record'),
    'commitment': ('owner_record', 'canonical_record', 'surface_report'),
    'priority': ('owner_record', 'canonical_record'),
    'daily_metric': ('independent_check', 'canonical_record', 'owner_record'),
    'pause': ('owner_record', 'canonical_record'),
    'resume': ('owner_record',),
    'blocker': ('owner_record', 'canonical_record', 'surface_report', 'independent_check'),
    'claim': ('claim_record', 'canonical_record'),
    'progress': ('surface_report', 'canonical_record', 'independent_check', 'claim_record', 'owner_record'),
    'effect': ('independent_check', 'canonical_record'),
    'correction': ('owner_record', 'canonical_record', 'surface_report'),
    'recheck': ('independent_check', 'canonical_record'),
    'lesson': ('owner_record', 'canonical_record'),
    'assignment': ('owner_record', 'canonical_record', 'claim_record'),
    'lesson_application': ('independent_check',),
    'work_order': ('owner_record', 'canonical_record'),
}
KIND_STATES = {
    ('commitment', 'state'): ('open', 'closed'),
    ('claim', 'state'): ('claimed', 'released', 'unknown', 'conflicting'),
    ('progress', 'state'): ('in_progress', 'blocked', 'met', 'done_claimed', 'unknown'),
    ('effect', 'state'): ('succeeded', 'failed', 'unknown'),
    ('recheck', 'verdict'): ('closed', 'failed', 'pending'),
}
# Kinds that count only from the source purpose the host configured for them.
KIND_PURPOSES = {'goal': ('goals_primary', 'goals_alias'), 'priority': ('owner_priorities',),
                 'daily_metric': ('daily_business',), 'work_order': ('owner_priorities', 'daily_business')}
FACT_EXPECTED = {'goals_primary': 'goal', 'goals_alias': 'goal', 'owner_priorities': 'priority',
                 'daily_business': 'daily_metric'}
SCAFFOLD = re.compile(r'^\s*(?:\[?scaffold\]?|todo|tbd)\b', re.I)
LINE = re.compile(r'^\s*-\s*Q(\d+):\s*(?P<q>.+?)\s*\|\|\s*A:\s*(?P<a>.+?)\s*\|\|\s*SRC:\s*(?P<src>.+?)\s*\|\|\s*QUOTE:\s*"(?P<quote>.+)"\s*$')
CHECK_RE = re.compile(r"^\s*-\s*CHECK\s+(?P<id>[\w.-]+)\s*\|\s*since\s+(?P<since>\S+)\s*\|\s*forbid\s+/(?P<rx>.+)/\s*\|\s*(?P<why>.*)$")
MAX_BODY = 1_000_000


# ----------------------------------------------------------------- primitives
def _digest(value):
    return cos_learning.event_digest(value)


def _tok(value, name, limit=256):
    if type(value) is not str or not value or value != value.strip() or len(value) > limit or not value.isprintable():
        raise ValueError('invalid ' + name)
    return value


def _at(value, name='timestamp'):
    if type(value) is not str or not STAMP.fullmatch(value):
        raise ValueError(name + ' must be UTC RFC3339')
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc)
    except ValueError as error:
        raise ValueError('invalid ' + name) from error


def _closed(value, keys, name):
    if type(value) is not dict or set(value) != set(keys):
        raise ValueError('invalid ' + name + ' fields')
    return value


def _pos_int(value, name):
    if type(value) is not int or value < 1 or value > 10 ** 9:
        raise ValueError('invalid ' + name)
    return value


def _norm(text):
    return re.sub(r'\s+', ' ', text).strip().lower()


def _typed(value, code, name):
    if value is None:
        return None
    if code == 'x':
        if type(value) is not str or len(value) > 4096:
            raise ValueError('invalid ' + name)
    elif code == 'id':
        _tok(value, name)
    elif code == 't':
        _at(value, name)
    elif code == 'n':
        if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e15:
            raise ValueError('invalid ' + name)
    elif code == 'r':
        _pos_int(value, name)
    return value


# ----------------------------------------------------------------- input parsing
def _roster(roster):
    if type(roster) is not list or len(roster) > 500:
        raise ValueError('roster must be a bounded list')
    canonical_json(roster)
    out = {}
    for row in roster:
        _closed(row, ('role_id', 'kind', 'parent_role_id', 'enabled', 'surfaces', 'source_map'), 'roster row')
        rid = _tok(row['role_id'], 'role_id')
        if rid in out:
            raise ValueError('duplicate canonical role_id')
        if row['kind'] not in ROLE_KINDS:
            raise ValueError('invalid role kind')
        if row['parent_role_id'] is not None:
            _tok(row['parent_role_id'], 'parent_role_id')
        if type(row['enabled']) is not bool:
            raise ValueError('enabled must be boolean')
        if type(row['surfaces']) is not list or len(set(row['surfaces'])) != len(row['surfaces']):
            raise ValueError('invalid surfaces')
        for s in row['surfaces']:
            _tok(s, 'surface')
        if type(row['source_map']) is not dict:
            raise ValueError('invalid source_map')
        for purpose, ids in row['source_map'].items():
            if purpose not in PURPOSES or type(ids) is not list or len(set(ids)) != len(ids):
                raise ValueError('invalid source_map purpose')
            for sid in ids:
                _tok(sid, 'source_id')
        out[rid] = row
    return out


def _snapshots(snapshots):
    if type(snapshots) is not list or len(snapshots) > 4000:
        raise ValueError('snapshots must be a bounded list')
    out, fact_ids = {}, set()
    for snap in snapshots:
        _closed(snap, ('source_id', 'locator', 'revision', 'read_state', 'observed_at', 'body', 'body_sha256',
                       'authority', 'facts'), 'snapshot')
        sid = _tok(snap['source_id'], 'source_id')
        if sid in out:
            raise ValueError('duplicate source_id')
        _tok(snap['locator'], 'locator', 1024)
        state = snap['read_state']
        if state not in READ_STATES or snap['authority'] not in AUTHORITIES:
            raise ValueError('invalid snapshot state or authority')
        _at(snap['observed_at'], 'observed_at')
        body, digest = snap['body'], snap['body_sha256']
        if state in ('missing', 'unavailable'):
            if body is not None or digest is not None or snap['revision'] is not None or snap['facts']:
                raise ValueError('absent source carries content')
        else:
            _tok(snap['revision'], 'revision', 512)
            if type(body) is not str or len(body) > MAX_BODY:
                raise ValueError('invalid snapshot body')
            if state == 'read' and digest != hashlib.sha256(body.encode('utf-8')).hexdigest():
                raise ValueError('snapshot digest does not bind the body')
            if state == 'partial' and digest is not None:
                raise ValueError('partial snapshot cannot claim a full-body digest')
        if type(snap['facts']) is not list:
            raise ValueError('facts must be a list')
        canonical_json(snap['facts'])
        for fact in snap['facts']:
            _closed(fact, ('fact_id', 'kind', 'subject_id', 'value', 'as_of', 'citations'), 'fact')
            fid = _tok(fact['fact_id'], 'fact_id')
            if fid in fact_ids:
                raise ValueError('duplicate fact_id')
            fact_ids.add(fid)
            if fact['kind'] not in FACT_KINDS:
                raise ValueError('unsupported fact kind')
            _tok(fact['subject_id'], 'subject_id')
            spec = VALUE_SPEC[fact['kind']]
            _closed(fact['value'], spec, 'fact value')
            for key, code in spec.items():
                _typed(fact['value'][key], code, key)
            if fact['as_of'] is not None:
                _at(fact['as_of'], 'as_of')
            if type(fact['citations']) is not list or len(fact['citations']) > 16:
                raise ValueError('invalid citations')
            for cite in fact['citations']:
                _closed(cite, ('source_id', 'revision', 'line', 'quote'), 'citation')
                _tok(cite['source_id'], 'citation source')
                _tok(cite['revision'], 'citation revision', 512)
                _pos_int(cite['line'], 'citation line')
                if type(cite['quote']) is not str:
                    raise ValueError('invalid citation quote')
        out[sid] = snap
    return out


def _config(config, at):
    required = ('schema', 'surface_id', 'host_id', 'scheduled_for', 'required_purposes_by_kind',
                'freshness_seconds_by_kind', 'recheck_seconds', 'lesson_inputs', 'roster_proof')
    optional = ('goal_selection', 'training_inputs', 'account_id', 'context_id', 'learning_read_aliases', 'role_consumers')
    if type(config) is not dict or not set(required) <= set(config) or set(config) - set(required) - set(optional):
        raise ValueError('invalid config fields')
    canonical_json(config)
    if type(config['schema']) is not int or config['schema'] != SCHEMA:
        raise ValueError('unsupported config schema')
    _tok(config['surface_id'], 'surface_id')
    _tok(config['host_id'], 'host_id')
    for key in ('account_id', 'context_id'):
        if key in config:
            _tok(config[key], key)
    _at(config['scheduled_for'], 'scheduled_for')
    req = config['required_purposes_by_kind']
    if type(req) is not dict:
        raise ValueError('invalid required purposes')
    for kind, purposes in req.items():
        if kind not in ROLE_KINDS or type(purposes) is not list or any(p not in PURPOSES for p in purposes):
            raise ValueError('invalid required purposes')
    fresh = config['freshness_seconds_by_kind']
    if type(fresh) is not dict:
        raise ValueError('invalid freshness policy')
    for kind, seconds in fresh.items():
        if kind not in FACT_KINDS:
            raise ValueError('invalid freshness kind')
        _pos_int(seconds, 'freshness seconds')
    _pos_int(config['recheck_seconds'], 'recheck_seconds')
    for key in ('lesson_inputs', 'training_inputs', 'goal_selection'):
        if key in config and type(config[key]) is not dict:
            raise ValueError('invalid ' + key)
    consumers=config.get('role_consumers',{})
    if type(consumers) is not dict or len(consumers)>200:
        raise ValueError('invalid role consumers')
    for rid,consumer in consumers.items():
        _tok(rid,'consumer role')
        _closed(consumer,('surface_id','host_id','account_id','context_id'),'role consumer')
        for key,value in consumer.items():_tok(value,'role consumer '+key)
    aliases=config.get('learning_read_aliases',{})
    if type(aliases) is not dict or len(aliases)>200:
        raise ValueError('invalid learning read aliases')
    for reader,canonical in aliases.items():
        _tok(reader,'learning reader role')
        _tok(canonical,'canonical learning role')
        if canonical in aliases and aliases[canonical] != canonical:
            raise ValueError('learning aliases must name the canonical writer directly')
    proof = config['roster_proof']
    if proof is not None:
        _closed(proof, ('revision', 'complete', 'expected_role_ids'), 'roster_proof')
        _tok(proof['revision'], 'roster revision')
        if type(proof['complete']) is not bool or type(proof['expected_role_ids']) is not list:
            raise ValueError('invalid roster_proof')
        if len(set(proof['expected_role_ids'])) != len(proof['expected_role_ids']):
            raise ValueError('duplicate expected role id')
        for rid in proof['expected_role_ids']:
            _tok(rid, 'expected role id')
    return config


LEGACY_RECEIPT_KEYS = ('receipt_id', 'role_id', 'surface_id', 'host_id', 'as_of', 'role_fingerprint', 'source_snapshot_digest',
                       'mode', 'review_grade', 'goals', 'priorities', 'work_sequence', 'metrics', 'work', 'training',
                       'corrections', 'open_next_proofs', 'gaps', 'control')
RECEIPT_KEYS = LEGACY_RECEIPT_KEYS + ('review_anchor',)
ANCHOR_KEYS = ('receipt_id', 'reviewed_at', 'role_fingerprint', 'source_snapshot_digest')
HEX64 = re.compile(r'[0-9a-f]{64}')
VERDICTS = ('correct', 'wrong', 'unsupported')


def _anchor(value, as_of, at):
    """A modern prior's anchor: null or a closed, well-formed record. Future or newer-than-its-receipt is ineligible (None)."""
    if value is None:
        return None
    _closed(value, ANCHOR_KEYS, 'review anchor')
    _tok(value['receipt_id'], 'anchor receipt_id')
    reviewed = _at(value['reviewed_at'], 'anchor reviewed_at')
    for key in ('role_fingerprint', 'source_snapshot_digest'):
        if type(value[key]) is not str or not HEX64.fullmatch(value[key]):
            raise ValueError('invalid anchor ' + key)
    if reviewed > at or reviewed > as_of:
        return None
    return value


def _priors(prior_receipts, roles, cfg, at):
    if type(prior_receipts) is not list or len(prior_receipts) > 4000:
        raise ValueError('prior_receipts must be a bounded list')
    canonical_json(prior_receipts)
    out = {}
    for row in prior_receipts:
        # A legacy receipt has no anchor field: its last substantive review is unknown, never inferred from as_of.
        _closed(row, RECEIPT_KEYS if type(row) is dict and 'review_anchor' in row else LEGACY_RECEIPT_KEYS, 'receipt')
        rid = _tok(row['role_id'], 'role_id')
        _tok(row['surface_id'], 'surface_id')
        _tok(row['host_id'], 'host_id')
        received = _at(row['as_of'], 'receipt as_of')
        row = dict(row, review_anchor=_anchor(row.get('review_anchor'), received, at))
        if type(row['review_grade']) is not dict or type(row['control']) is not dict:
            raise ValueError('invalid receipt shape')
        for key in ('priorities', 'work_sequence', 'metrics', 'work', 'corrections', 'open_next_proofs', 'gaps'):
            if type(row[key]) is not list:
                raise ValueError('invalid receipt ' + key)
        key = (rid, row['surface_id'], row['host_id'])
        if key in out:
            raise ValueError('duplicate prior receipt')
        out[key] = row
    return {rid: out[(rid, cfg['surface_id'], cfg['host_id'])] for rid in roles
            if (rid, cfg['surface_id'], cfg['host_id']) in out}


# ----------------------------------------------------------------- evidence vetting
def _vet(snaps, at, fresh):
    """Per snapshot: the facts that survive, and a named gap for everything that does not."""
    lines = {sid: s['body'].split('\n') for sid, s in snaps.items() if s['body'] is not None}
    out = {}
    for sid, snap in snaps.items():
        gaps, facts, dropped = set(), [], []
        state = snap['read_state']
        if state != 'read':
            gaps.add('source_%s:%s' % (state, sid))
        elif _at(snap['observed_at']) > at:
            gaps.add('source_future:' + sid)
        elif snap['authority'] == 'unknown' and snap['facts']:
            gaps.add('source_authority_unknown:' + sid)
        else:
            for fact in snap['facts']:
                reason = _reject(fact, snap, snaps, lines, at, fresh)
                if reason:
                    gaps.add('%s:%s' % (reason, fact['fact_id']))
                    dropped.append(fact['kind'])
                    continue
                facts.append({'id': fact['fact_id'], 'kind': fact['kind'], 'subject': fact['subject_id'],
                              'value': fact['value'], 'as_of': _at(fact['as_of']), 'as_of_s': fact['as_of'],
                              'authority': snap['authority'], 'sid': sid, 'cites': fact['citations']})
        if state != 'read':
            dropped.extend(f['kind'] for f in snap['facts'])
        out[sid] = {'facts': facts, 'gaps': gaps, 'dropped': dropped}
    return out


def _reject(fact, snap, snaps, lines, at, fresh):
    kind = fact['kind']
    if fact['as_of'] is None:
        return 'fact_undated'
    when = _at(fact['as_of'])
    if when > at:
        return 'future_fact'
    if kind in fresh and (at - when).total_seconds() > fresh[kind]:
        return 'stale_fact'
    if not fact['citations']:
        return 'fact_unsourced'
    for cite in fact['citations']:
        target = snaps.get(cite['source_id'])
        if target is None:
            return 'citation_source_missing'
        if target['read_state'] == 'partial':
            return 'citation_partial'
        if target['read_state'] != 'read':
            return 'citation_source_unavailable'
        if _at(target['observed_at']) > at:
            return 'citation_future'
        if cite['revision'] != target['revision']:
            return 'citation_revision'
        body = lines[cite['source_id']]
        if cite['line'] > len(body) or body[cite['line'] - 1] != cite['quote']:
            return 'citation_quote'
    if snap['authority'] not in KIND_AUTH[kind]:
        return 'authority_insufficient'
    for (k, field), allowed in KIND_STATES.items():
        if k == kind and fact['value'][field] not in allowed:
            return 'state_unrecognized'
    return None


# ----------------------------------------------------------------- role analysis
def _gen(role_id, *parts):
    return 'np:' + _digest([role_id] + list(parts))[:20]


def _goal(role, vetted, snaps, cfg, gaps):
    cands = []
    for purpose in ('goals_primary', 'goals_alias'):
        for sid in role['source_map'].get(purpose, []):
            if sid not in [c[0] for c in cands]:
                cands.append((sid, purpose))
    eligible, scaffold, weak = [], [], []
    for sid, purpose in cands:
        if sid not in snaps or snaps[sid]['read_state'] != 'read':
            continue
        goals = [f for f in vetted[sid]['facts'] if f['kind'] == 'goal']
        if not goals:
            gaps.add('no_normalized_facts:' + sid)
        for f in goals:
            v = f['value']
            sub = bool(v['objective']) and bool(v['done_check']) and not SCAFFOLD.match(v['objective']) \
                and not SCAFFOLD.match(v['done_check']) and v['scope_id'] is not None
            if not sub:
                scaffold.append(f)
            else:
                eligible.append(f)
    if not cands:
        gaps.add('goal_source_missing')
        return None
    # Same canonical identity and revision with identical content is one contender; different content conflicts.
    uniq = {}
    for f in eligible:
        key = (f['subject'], snaps[f['sid']]['revision'])
        sig = (f['value']['objective'], f['value']['done_check'], f['value']['scope_id'])
        if key in uniq and uniq[key][0] != sig:
            gaps.add('goal_conflict:' + f['subject'])
            return None
        uniq.setdefault(key, (sig, f))
    contenders = sorted({f['subject']: f for _, f in uniq.values()}.values(), key=lambda f: f['id'])
    pick = cfg.get('goal_selection', {}).get(role['role_id'])
    if pick is not None:
        chosen = [f for f in contenders if f['sid'] == pick]
        if not chosen:
            gaps.add('goal_selection_ineligible')
            return None
        return chosen[0]
    if len(contenders) == 1:
        return contenders[0]
    if len(contenders) > 1:
        gaps.add('goal_ambiguous')
        return None
    gaps.add('goal_scaffold_only' if scaffold else 'goal_unresolved')
    return None


def _questions(role_id, files, rsnaps, gaps):
    """The role's own five Q/A/SRC/QUOTE entries; the answers stay out of every plan output.

    Q and the cited authority determine the question. The historical A is never a scoring oracle: structure
    (index, unique IDs, one unambiguous accessible source with known authority, quote present) only establishes
    access, and an A absent from its cited source is an index-drift diagnostic that neither passes nor blocks.
    """
    snap = files.get('KNOWLEDGE')
    if snap is None:
        return []
    seen, nums, verified = set(), set(), []
    for line in snap['body'].split('\n'):
        m = LINE.match(line)
        if not m:
            continue
        n = int(m.group(1))
        q = _norm(m['q'])
        if n in nums or q in seen:
            gaps.add('training_question_duplicate:Q%d' % n)
            continue
        nums.add(n)
        seen.add(q)
        found = [s for s in rsnaps if s['read_state'] == 'read' and m['src'] in (s['source_id'], s['locator'])]
        if not found:
            gaps.add('training_source_inaccessible:Q%d' % n)
        elif len(found) > 1:
            gaps.add('training_source_ambiguous:Q%d' % n)
        elif found[0]['authority'] == 'unknown':
            gaps.add('training_source_authority:Q%d' % n)
        elif _norm(m['quote']) not in _norm(found[0]['body']):
            gaps.add('training_quote_unverified:Q%d' % n)
        else:
            src = found[0]
            if _norm(m['a']) not in _norm(src['body']):
                gaps.add('training_key_unsupported:Q%d' % n)
            verified.append({'n': n, 'q': m['q'], 'src': src['source_id'], 'rev': src['revision'],
                             'sha': src['body_sha256'], 'quote': m['quote']})
    verified.sort(key=lambda e: e['n'])
    if len(verified) < 5:
        gaps.add('training_questions_insufficient')
        return []
    return verified[:5]


def _consumer(cfg):
    """The actual consumer identity of this pass; optional account/context are never invented."""
    out = {'surface_id': cfg['surface_id'], 'host_id': cfg['host_id']}
    for key in ('account_id', 'context_id'):
        if key in cfg:
            out[key] = cfg[key]
    return out


def _mine(value, cfg):
    """Evidence value bound to this pass's consumer, exactly, including unsupplied optional identity."""
    return value['surface_id'] == cfg['surface_id'] and value['host_id'] == cfg['host_id'] \
        and all(value[key] == cfg.get(key) for key in ('account_id', 'context_id'))


def _training(role, rsnaps, cfg, delta, facts_by_kind, gaps, at, receipts):
    rid = role['role_id']
    by_id = {s['source_id']: s for s in rsnaps}
    files = {}
    for name in FIVE:
        ids = role['source_map'].get(name.lower(), [])
        found = [by_id[i] for i in ids if i in by_id and by_id[i]['read_state'] == 'read']
        if len(found) != 1 or len(ids) != 1:
            gaps.add(('training_file_ambiguous:' if len(found) > 1 or len(ids) > 1 else 'training_file_missing:') + name)
        elif found[0]['authority'] == 'unknown':
            gaps.add('training_file_authority:' + name)
        else:
            files[name] = found[0]
    out = {'state': 'gap', 'assessment_id': None, 'access_id': None, 'questions': [], 'reading_source_ids': sorted(by_id),
           'lesson_delta': delta, 'application_evidence_id': None, 'next_proof_id': None,
           'evaluation_receipt_id': None, 'evaluation_digest': None}
    if 'LESSONS' in files:
        checks = 0
        for n, line in enumerate(files['LESSONS']['body'].split('\n'), 1):
            if 'CHECK ' not in line:
                continue
            m = CHECK_RE.match(line)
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
    if len(files) < len(FIVE):
        return out, []
    # Access: all five current files were readable. It is a separate identity from the knowledge assessment so
    # that the role appending its own score to SCORECARD cannot invalidate (and re-buy) the exam.
    out['access_id'] = _digest({'role_id': rid, 'files': {n: files[n]['revision'] for n in FIVE}})
    questions = _questions(rid, files, rsnaps, gaps)
    if not questions:
        return out, []
    aid = _digest({'role_id': rid, 'files': {n: files[n]['revision'] for n in FIVE if n != 'SCORECARD'},
                   'questions': [['Q%d' % e['n'], e['q'], e['src'], e['rev'], e['sha'], e['quote']] for e in questions]})
    out['assessment_id'] = aid
    out['questions'] = [{'question_id': 'Q%d' % e['n'], 'text': e['q'], 'source_id': e['src']} for e in questions]
    out['state'] = _assessment(rid, files, questions, aid, cfg.get('training_inputs', {}).get(rid), by_id, gaps, cfg, at,
                               receipts, out)
    out['next_proof_id'] = _gen(rid, 'assessment', aid) if out['state'] != 'assessed' else None
    if out['state'] != 'assessed':
        return out, questions
    _application(rid, out, delta, facts_by_kind, gaps, cfg)
    return out, questions


def _assessment(rid, files, questions, aid, given, by_id, gaps, cfg, at, receipts, out):
    if given is None:
        gaps.add('training_assessment_pending')
        return 'assessment_pending'
    try:
        return _assess(rid, files, questions, aid, given, by_id, gaps, cfg, at, receipts, out)
    except (ValueError, TypeError, KeyError):
        # Malformed evidence is never a pass and never an infrastructure crash: pending with a named gap.
        gaps.add('training_evidence_malformed')
        return 'assessment_pending'


def _assess(rid, files, questions, aid, given, by_id, gaps, cfg, at, receipts, out):
    _closed(given, ('assessment_id', 'read_receipt', 'answers', 'evaluation'), 'training input')
    if given['assessment_id'] != aid:
        gaps.add('training_assessment_stale')
        return 'assessment_stale'
    consumer = _consumer(cfg)
    # The current five-file ACCESS receipt: independent of the historical read the assessment was graded on.
    receipt = given['read_receipt']
    _closed(receipt, ('receipt_id', 'role_id', 'consumer', 'read_at', 'source_revisions'), 'read receipt')
    _tok(receipt['receipt_id'], 'receipt_id')
    read_at = _at(receipt['read_at'], 'read_at')
    wanted = {files[n]['source_id']: files[n]['revision'] for n in FIVE if n != 'SCORECARD'}
    wanted.update({e['src']: e['rev'] for e in questions})
    score = files['SCORECARD']['source_id']
    revs = receipt['source_revisions']
    if type(revs) is not dict:
        raise ValueError('invalid source_revisions')
    if receipt['role_id'] != rid or set(revs) != set(wanted) | {score} or type(revs[score]) is not str \
            or any(revs[k] != v for k, v in wanted.items()):
        gaps.add('training_read_receipt_mismatch')
        return 'assessment_stale'
    if receipt['consumer'] != consumer or read_at > at:
        gaps.add('training_consumer_mismatch')
        return 'assessment_stale'
    answers = {}
    for a in given['answers']:
        _closed(a, ('question_id', 'answer', 'source_id', 'revision', 'quote'), 'answer')
        if a['question_id'] in answers:
            gaps.add('training_answer_duplicate:' + a['question_id'])
        answers[a['question_id']] = a
    # Exact answers digest: any edit to any answer after a verified check voids that check.
    answers_digest = _digest(sorted([a['question_id'], a['answer'], a['source_id'], a['revision'], a['quote']]
                                    for a in given['answers']))
    known = {'Q%d' % e['n'] for e in questions}
    ok = len(given['answers']) == len(answers)
    for extra in sorted(set(answers) - known):
        gaps.add('training_unknown_question:' + extra)
        ok = False
    for e in questions:
        qid = 'Q%d' % e['n']
        a = answers.get(qid)
        if a is None:
            gaps.add('training_answer_missing:' + qid)
            ok = False
        elif a['source_id'] != e['src'] or a['revision'] != e['rev'] or type(a['quote']) is not str \
                or not a['quote'] or _norm(a['quote']) not in _norm(by_id[e['src']]['body']):
            gaps.add('training_answer_source_unverified:' + qid)
            ok = False
        elif type(a['answer']) is not str or not a['answer'].strip():
            gaps.add('training_answer_blank:' + qid)
            ok = False
    if not ok:
        return 'assessment_failed'
    return _verified(rid, aid, given['evaluation'], consumer, wanted, answers_digest, known, by_id, gaps, at, receipts, out)


def _verified(rid, aid, ref, consumer, wanted, answers_digest, known, by_id, gaps, at, receipts, out):
    """Verdicts come only from a host-supplied verified receipt bound to this exact assessment.

    The pure validator checks the bindings the host supplies; it cannot authenticate a source or a model call.
    """
    if ref is None:
        gaps.add('training_evaluation_missing')
        return 'assessment_pending'
    if type(ref) is not str:
        gaps.add('training_evaluation_unverified')          # a legacy embedded evaluation is no evidence
        return 'assessment_pending'
    matches = [r for r in receipts if type(r) is dict and r.get('receipt_id') == ref]
    if len(matches) != 1:
        gaps.add('training_evaluation_ambiguous' if matches else 'training_evaluation_unverified')
        return 'assessment_pending'
    r = matches[0]
    out['evaluation_receipt_id'] = ref
    out['evaluation_digest'] = _digest(r)
    _closed(r, ('receipt_id', 'receipt_source', 'role_id', 'consumer', 'assessment_id', 'read_receipt_id', 'read_at',
                'answers_digest', 'source_revisions', 'answerer', 'checker', 'verdicts'), 'verified evaluation')
    src = _closed(r['receipt_source'], ('source_id', 'revision'), 'receipt source')
    _tok(src['source_id'], 'receipt source_id')
    _tok(src['revision'], 'receipt revision', 512)
    _tok(r['read_receipt_id'], 'read_receipt_id')
    historical = _at(r['read_at'], 'historical read_at')
    who = {}
    for key in ('answerer', 'checker'):
        e = _closed(r[key], ('principal_id', 'execution_id', 'observed_at'), key)
        _tok(e['principal_id'], key + ' principal_id')
        _tok(e['execution_id'], key + ' execution_id')
        who[key] = (e['principal_id'], e['execution_id'], _at(e['observed_at'], key + ' observed_at'))
    _closed(r['consumer'], ('surface_id', 'host_id', 'account_id', 'context_id'), 'evaluation consumer')
    verdicts = r['verdicts']
    if type(verdicts) is not dict or set(verdicts) != known or any(v not in VERDICTS for v in verdicts.values()):
        raise ValueError('invalid verdicts')
    if 'account_id' not in consumer or 'context_id' not in consumer:
        gaps.add('training_consumer_incomplete')
        return 'assessment_pending'
    if src['source_id'] in by_id or who['checker'][0] == rid or who['answerer'][0] == who['checker'][0] \
            or who['answerer'][1] == who['checker'][1]:
        gaps.add('training_evaluation_not_independent')
        return 'assessment_pending'
    if r['assessment_id'] != aid or r['role_id'] != rid or r['source_revisions'] != wanted or r['consumer'] != consumer \
            or r['answers_digest'] != answers_digest \
            or not historical <= who['answerer'][2] <= who['checker'][2] <= at:
        gaps.add('training_evaluation_mismatch')
        return 'assessment_stale'
    bad = False
    for qid in sorted(known):
        if verdicts[qid] != 'correct':
            gaps.add('training_answer_%s:%s' % (verdicts[qid], qid))
            bad = True
    return 'assessment_failed' if bad else 'assessed'


def _application(rid, out, delta, facts_by_kind, gaps, cfg):
    if delta is not None and delta['reload_ids']:
        out['state'] = 'reload_pending'
        out['next_proof_id'] = _gen(rid, 'reload', _digest(delta['reload_ids']))
        return
    # Only this consumer's own assignments count; another host's practical proof is never ours.
    mine = sorted((f for f in facts_by_kind.get('assignment', []) if _mine(f['value'], cfg)), key=lambda f: (f['as_of'], f['id']))
    if not mine:
        return
    applicable = set(delta['already_consumed_ids']) if delta else set()
    read_at = _consumed_at(rid, cfg, applicable)

    def lessons_for(assign):
        return {f['value']['event_id']: f for f in facts_by_kind.get('lesson', [])
                if f['value']['scope_id'] == assign['value']['scope_id'] and f['as_of'] <= assign['as_of']
                and f['value']['event_id'] in applicable and f['value']['event_id'] in read_at
                and read_at[f['value']['event_id']] <= assign['as_of']}

    relevant = [a for a in mine if lessons_for(a)]
    first = (relevant or mine)[0]
    lessons = lessons_for(first)
    for app in sorted(facts_by_kind.get('lesson_application', []), key=lambda f: f['id']):
        v = app['value']
        if v['assignment_id'] == first['id'] and v['scope_id'] == first['value']['scope_id'] and _mine(v, cfg) \
                and v['event_id'] in lessons and v['check_id'] and app['as_of'] >= first['as_of']:
            out['state'] = 'applied'
            out['application_evidence_id'] = app['id']
            out['next_proof_id'] = None
            return
    if not lessons:
        gaps.add('no_applicable_lesson:' + first['id'])
    gaps.add('application_unverified:' + first['id'])
    out['state'] = 'application_unverified'
    out['next_proof_id'] = _gen(rid, 'application', first['id'])


def _consumed_at(rid, cfg, applicable):
    """Earliest valid consumption time of each applicable event by this exact consumer."""
    lesson = cfg['lesson_inputs'].get(rid)
    if lesson is None:
        return {}
    digests = {e['event_id']: cos_learning.event_digest(e) for e in lesson['events']}
    scope, out = lesson['scope'], {}
    for row in lesson['consumed']:
        eid = row['event_id']
        if eid not in applicable or row['event_digest'] != digests.get(eid) or row['role_id'] != cfg.get('learning_read_aliases',{}).get(rid,rid) \
                or any(row[k] != scope[k] for k in ('owner_scope', 'brain_scope', 'surface_id', 'account_id', 'host_id')) \
                or ('context_id' in scope and row.get('context_id') != scope['context_id']):
            continue
        when = _at(row['consumed_at'], 'consumed_at')
        if eid not in out or when < out[eid]:
            out[eid] = when
    return out


def _control(facts_by_kind, prior, dropped_kinds, cfg, gaps):
    pauses = {}
    for f in facts_by_kind.get('pause', []):
        v = f['value']
        pauses[f['id']] = {'pause_id': f['id'], 'scope_id': v['scope_id'], 'surface_id': v['surface_id'],
                           'host_id': v['host_id'], 'as_of': f['as_of_s']}
    for p in (prior or {}).get('control', {}).get('pauses', []):
        if type(p) is dict and set(p) == {'pause_id', 'scope_id', 'surface_id', 'host_id', 'as_of'}:
            pauses.setdefault(p['pause_id'], p)
    resumes = [f for f in facts_by_kind.get('resume', []) if f['value']['authority_receipt_id']]
    active = []
    for p in sorted(pauses.values(), key=lambda p: p['pause_id']):
        lifted = any(r['value']['scope_id'] == p['scope_id'] and r['value']['surface_id'] == p['surface_id']
                     and r['value']['host_id'] == p['host_id'] and r['as_of'] >= _at(p['as_of']) for r in resumes)
        if not lifted:
            active.append(p)
    here = [p for p in active if p['surface_id'] in (None, cfg['surface_id']) and p['host_id'] in (None, cfg['host_id'])]
    if here:
        state = 'paused'
        gaps.add('owner_pause_active')
    elif 'pause' in dropped_kinds or 'resume' in dropped_kinds:
        state = 'unknown'
        gaps.add('pause_evidence_invalid')
    else:
        state = 'none'
    return state, active


def _work(rid, facts_by_kind, roles, at, gaps):
    def pick(kind, wid):
        return sorted((f for f in facts_by_kind.get(kind, []) if f['value']['work_id'] == wid),
                      key=lambda f: (f['as_of'], f['id']))
    wids = sorted({f['value']['work_id'] for k in ('claim', 'progress', 'blocker', 'effect', 'assignment')
                   for f in facts_by_kind.get(k, []) if f['value']['work_id']})
    items, scopes = [], {}
    for wid in wids:
        claims, progress, blockers = pick('claim', wid), pick('progress', wid), pick('blocker', wid)
        effects, assigns = pick('effect', wid), pick('assignment', wid)
        wscopes = {f['value']['scope_id'] for f in claims + progress + assigns if f['value']['scope_id']}
        scopes[wid] = wscopes
        state, claim_id, evidence, effect_id = 'unknown', None, None, None
        for f in progress:
            st = f['value']['state']
            state = {'in_progress': 'in_progress', 'blocked': 'blocked', 'unknown': 'unknown'}.get(st, 'effect_unverified')
            evidence = f['id']
        if assigns and state == 'unknown':
            evidence = assigns[-1]['id']
        owners = {c['value']['owner_role_id'] for c in claims if c['value']['state'] == 'claimed'}
        # Every accepted live claim stays on the record; a conflict never picks or drops an owner.
        accepted = sorted(c['id'] for c in claims if c['value']['state'] == 'claimed' and c['value']['accepted_receipt_id'])
        unresolved = False
        if claims:
            latest = claims[-1]
            evidence = latest['id']
            conflict = len(owners) > 1 or any(c['value']['state'] == 'conflicting' for c in claims)
            if conflict:
                state, unresolved = 'uncertain', True
                gaps.add('claim_conflict:' + wid)
            elif latest['value']['state'] == 'unknown':
                state, unresolved = 'uncertain', True
                gaps.add('claim_unknown:' + wid)
            elif latest['value']['state'] == 'claimed':
                claim_id = latest['id']
                if not latest['value']['accepted_receipt_id']:
                    state, unresolved = 'uncertain', True
                    gaps.add('claim_unaccepted:' + wid)
                elif state in ('unknown', 'in_progress'):
                    state = 'claimed'
        if effects:
            e = effects[-1]
            v = e['value']
            effect_id = e['id']
            if not unresolved:
                evidence = e['id']
            if v['state'] == 'succeeded':
                bound = bool(v['execution_receipt_id']) and bool(v['check_id']) and v['scope_id'] is not None
                if not bound:
                    state = 'effect_unverified'
                    gaps.add('effect_unproven:' + wid)
                elif not wscopes or wscopes != {v['scope_id']}:
                    state = 'effect_unverified'
                    gaps.add('scope_mismatch:' + wid)
                elif not unresolved:
                    state = 'effect_verified'
            elif v['state'] == 'failed':
                state = 'uncertain' if unresolved else 'blocked'
            else:
                state = 'uncertain'
                gaps.add('effect_unknown:' + wid)
        elif state == 'effect_unverified':
            gaps.add('completion_unproven:' + wid)
        if unresolved:
            state = 'uncertain'        # an observed effect never closes unresolved ownership
        proof = None
        if state in ('uncertain', 'effect_unverified', 'blocked'):
            proof = blockers[-1]['value']['next_proof_id'] if blockers and blockers[-1]['value']['next_proof_id'] \
                else _gen(rid, 'work', wid, state)
        items.append({'id': wid, 'state': state, 'claim_id': claim_id, 'accepted_claim_ids': accepted if unresolved else
                      ([claim_id] if claim_id and claim_id in accepted else []),
                      'evidence_id': evidence, 'effect_evidence_id': effect_id, 'next_proof_id': proof, 'due_at': None,
                      '_missing': False})
    for f in sorted(facts_by_kind.get('commitment', []), key=lambda f: f['id']):
        v = f['value']
        if v['owner_role_id'] != rid:
            gaps.add('commitment_foreign_owner:' + f['subject'])
            continue
        state = 'committed'
        if v['state'] == 'closed':
            if f['authority'] in ('owner_record', 'canonical_record'):
                state = 'closed'
            else:
                gaps.add('closure_unproven:' + f['subject'])
        if state == 'committed':
            if v['due_at'] is None:
                gaps.add('commitment_undated:' + f['subject'])
            elif _at(v['due_at']) <= at:
                state = 'due'
        items.append({'id': f['subject'], 'state': state, 'claim_id': None, 'accepted_claim_ids': [], 'evidence_id': f['id'],
                      'effect_evidence_id': None,
                      'next_proof_id': None if state == 'closed' else (v['next_proof_id'] or _gen(rid, 'commitment', f['subject'])),
                      'due_at': v['due_at'], '_missing': False})
    return items, scopes


def _corrections(rid, facts_by_kind, scopes, roles, at, gaps):
    rechecks = facts_by_kind.get('recheck', [])
    items = []
    for f in sorted(facts_by_kind.get('correction', []), key=lambda f: f['id']):
        v = f['value']
        state, evidence = 'pending', f['id']
        if v['route_role_id'] is None or v['route_role_id'] not in roles:
            gaps.add('route_role_unknown:' + f['id'])
        for r in sorted((r for r in rechecks if r['value']['correction_id'] == f['id']), key=lambda r: (r['as_of'], r['id'])):
            rv = r['value']
            if r['as_of'] < f['as_of']:
                continue
            if rv['verdict'] == 'failed':
                state, evidence = 'recheck_failed', r['id']
            elif rv['verdict'] == 'closed':
                wscope = scopes.get(v['work_id'], set())
                if rv['check_id'] and wscope and wscope == {rv['scope_id']}:
                    state, evidence = 'closed', r['id']
                else:
                    gaps.add('closure_unbound:' + f['id'])
        if state == 'pending' and v['recheck_due_at'] is not None and _at(v['recheck_due_at']) <= at:
            state = 'recheck_due'
        items.append({'id': f['id'], 'route_role_id': v['route_role_id'], 'state': state, 'evidence_id': evidence,
                      'next_proof_id': None if state == 'closed' else (v['next_proof_id'] or _gen(rid, 'correction', f['id'])),
                      'recheck_due_at': v['recheck_due_at'], '_missing': False})
    return items


def _metrics(facts_by_kind, fresh, at, gaps):
    latest = {}
    for f in facts_by_kind.get('daily_metric', []):
        cur = latest.get(f['subject'])
        if cur is None or (f['as_of'], f['id']) > (cur['as_of'], cur['id']):
            latest[f['subject']] = f
    out = []
    for sid in sorted(latest):
        f = latest[sid]
        v = f['value']
        value = v['number']
        window = v['window_start'] is not None and v['window_end'] is not None \
            and _at(v['window_start']) <= _at(v['window_end']) <= at
        if value is None:
            gaps.add('metric_unknown:' + sid)
        elif not window:
            value = None
            gaps.add('metric_window_invalid:' + sid)
        elif value == 0 and 'daily_metric' not in fresh:
            value = None
            gaps.add('zero_unproven:' + sid)
        out.append({'id': sid, 'value': value, 'evidence_id': f['id']})
    return out


def _goal_status(goal, facts_by_kind, gaps):
    if goal is None:
        return 'unknown'
    status = 'unknown'
    for f in sorted(facts_by_kind.get('progress', []), key=lambda f: (f['as_of'], f['id'])):
        v = f['value']
        if v['goal_id'] != goal['id']:
            continue
        if v['scope_id'] != goal['value']['scope_id']:
            gaps.add('goal_scope_mismatch:' + f['id'])
            continue
        st = v['state']
        if st == 'met':
            status = 'verified' if f['authority'] == 'independent_check' else 'met_unverified'
        elif st == 'in_progress':
            status = 'in_progress'
        elif st in ('blocked',):
            status = 'held'
    if status == 'unknown':
        gaps.add('goal_progress_unobserved:' + goal['id'])
    return status


def _carry(prior, items, corrections, gaps, at):
    """Pending obligations survive a pass with their durable deadlines; vanishing from a source closes nothing."""
    if not prior:
        return
    have = {i['id'] for i in items} | {c['id'] for c in corrections}
    for w in prior['work']:
        if type(w) is dict and w.get('id') not in have and w.get('state') not in ('closed', 'effect_verified'):
            item = {k: w.get(k) for k in ('id', 'state', 'claim_id', 'evidence_id', 'effect_evidence_id', 'next_proof_id', 'due_at')}
            item['accepted_claim_ids'] = list(w.get('accepted_claim_ids') or [])
            item['_missing'] = True
            if item['state'] in ('committed', 'due') and type(item['due_at']) is str and _at(item['due_at']) <= at:
                item['state'] = 'due'
            items.append(item)
            gaps.add('obligation_missing_from_sources:%s' % w.get('id'))
    for c in prior['corrections']:
        if type(c) is dict and c.get('id') not in have and c.get('state') != 'closed':
            item = {k: c.get(k) for k in ('id', 'route_role_id', 'state', 'evidence_id', 'next_proof_id', 'recheck_due_at')}
            item['_missing'] = True
            if item['state'] == 'pending' and type(item['recheck_due_at']) is str and _at(item['recheck_due_at']) <= at:
                item['state'] = 'recheck_due'
            corrections.append(item)
            gaps.add('obligation_missing_from_sources:%s' % c.get('id'))


def _actions(items, corrections, training, gaps, mode, order):
    acts = []
    if mode in ('paused', 'disabled'):
        return acts
    for w in items:
        claims = list(w.get('accepted_claim_ids') or [])
        if w['state'] in ('uncertain', 'effect_unverified'):
            ev = ([w['evidence_id']] if w['evidence_id'] else []) + [c for c in claims if c != w['evidence_id']] \
                + ([w['effect_evidence_id']] if w.get('effect_evidence_id') else [])
            acts.append({'kind': 'request_readback', 'target_id': w['id'], 'evidence_ids': ev, 'due_at': None})
        elif w['_missing']:
            acts.append({'kind': 'request_readback', 'target_id': w['id'], 'evidence_ids': [w['evidence_id']] if w['evidence_id'] else [], 'due_at': None})
        if w['state'] == 'due':
            acts.append({'kind': 'recheck', 'target_id': w['id'], 'evidence_ids': [w['evidence_id']] if w['evidence_id'] else [], 'due_at': w['due_at']})
    for c in corrections:
        if c['_missing']:
            acts.append({'kind': 'request_readback', 'target_id': c['id'], 'evidence_ids': [c['evidence_id']] if c['evidence_id'] else [], 'due_at': None})
        if c['state'] in ('pending', 'recheck_failed'):
            acts.append({'kind': 'route_correction', 'target_id': c['id'], 'evidence_ids': [c['evidence_id']] if c['evidence_id'] else [], 'due_at': c['recheck_due_at']})
        elif c['state'] == 'recheck_due':
            acts.append({'kind': 'recheck', 'target_id': c['id'], 'evidence_ids': [c['evidence_id']] if c['evidence_id'] else [], 'due_at': c['recheck_due_at']})
    if training['state'] == 'application_unverified':
        acts.append({'kind': 'recheck', 'target_id': training['next_proof_id'], 'evidence_ids': [], 'due_at': None})
    for code in gaps:
        acts.append({'kind': 'record_gap', 'target_id': code, 'evidence_ids': [], 'due_at': None})
    # A declared work sequence orders actions on that work; nothing is ordered by comparing ID strings alone.
    return sorted(acts, key=lambda a: (a['kind'], order.get(a['target_id'], len(order)), a['target_id']))


def _public(items):
    return [{k: v for k, v in i.items() if not k.startswith('_')} for i in items]


def plan_management(*, roster, snapshots, prior_receipts, now, config, verified_training_evaluations=()):
    at = _at(now, 'now')
    if type(verified_training_evaluations) not in (list, tuple) or len(verified_training_evaluations) > 1000:
        raise ValueError('verified_training_evaluations must be a bounded list')
    receipts = list(verified_training_evaluations)
    canonical_json(receipts)
    cfg = _config(config, at)
    roles = _roster(roster)
    snaps = _snapshots(snapshots)
    priors = _priors(prior_receipts, roles, cfg, at)
    for key in ('lesson_inputs', 'training_inputs', 'goal_selection', 'learning_read_aliases', 'role_consumers'):
        if set(cfg.get(key, {})) - set(roles):
            raise ValueError('foreign role in ' + key)
    for kind in {r['kind'] for r in roles.values()}:
        if kind not in cfg['required_purposes_by_kind']:
            raise ValueError('no required purposes configured for ' + kind)
    proof = cfg['roster_proof']
    coverage_gaps, missing, foreign = [], [], []
    if proof is None:
        coverage_gaps.append('roster_proof_missing')
    else:
        missing = sorted(set(proof['expected_role_ids']) - set(roles))
        foreign = sorted(set(roles) - set(proof['expected_role_ids']))
        if not proof['complete']:
            coverage_gaps.append('roster_proof_incomplete')
        if missing:
            coverage_gaps.append('roster_missing_ids')
        if foreign:
            coverage_gaps.append('roster_foreign_ids')
    if not roles:
        coverage_gaps.append('roster_empty')
    coverage = {'complete': not coverage_gaps, 'revision': proof['revision'] if proof else None,
                'expected_count': len(proof['expected_role_ids']) if proof else None, 'role_count': len(roles),
                'missing_role_ids': missing, 'foreign_role_ids': foreign, 'gap_codes': sorted(coverage_gaps)}
    vetted = _vet(snaps, at, cfg['freshness_seconds_by_kind'])
    rows = [_row(roles[rid], roles, snaps, vetted, priors.get(rid), cfg, at, receipts) for rid in sorted(roles)]
    roster_digest = _digest({'roles': [roles[r] | {'surfaces': sorted(roles[r]['surfaces']),
                                                  'source_map': {p: sorted(v) for p, v in roles[r]['source_map'].items()}}
                                       for r in sorted(roles)], 'proof': proof})
    snapshot_digest = _digest([{k: snaps[s][k] for k in ('source_id', 'locator', 'revision', 'read_state', 'observed_at',
                                                       'body_sha256', 'authority')} | {'facts': sorted(snaps[s]['facts'], key=lambda f: f['fact_id'])}
                               for s in sorted(snaps)])
    plan = {'schema': SCHEMA, 'plan_id': None, 'scheduled_for': cfg['scheduled_for'], 'as_of': now,
            'surface_id': cfg['surface_id'], 'host_id': cfg['host_id'], 'roster_digest': roster_digest,
            'snapshot_digest': snapshot_digest, 'coverage': coverage, 'rows': rows}
    plan['plan_id'] = _plan_id(plan)
    return plan


def _plan_id(plan):
    return _digest({k: plan[k] for k in plan if k != 'plan_id'})


def _row(role, roles, snaps, vetted, prior, cfg, at, receipts):
    rid = role['role_id']
    smap = role['source_map']
    sids = sorted({sid for ids in smap.values() for sid in ids})
    purposes_of = {}
    for purpose, ids in smap.items():
        for sid in ids:
            purposes_of.setdefault(sid, set()).add(purpose)
    gaps, dropped = set(), []
    facts = {}
    rsnaps = []
    for sid in sids:
        if sid not in snaps:
            gaps.add('source_missing:' + sid)
            continue
        rsnaps.append(snaps[sid])
        gaps |= vetted[sid]['gaps']
        dropped.extend(vetted[sid]['dropped'])
        for f in vetted[sid]['facts']:
            allowed = KIND_PURPOSES.get(f['kind'])
            if allowed and not (purposes_of[sid] & set(allowed)):
                continue
            facts.setdefault(f['kind'], {})[f['id']] = f
    by_kind = {k: sorted(v.values(), key=lambda f: (f['as_of'], f['id'])) for k, v in facts.items()}
    base = {'role_id': rid, 'kind': role['kind'], 'enabled': role['enabled'], 'source_ids': sids}
    if not role['enabled']:
        return _finish(base, 'disabled', None, 'unknown', [], [], [], [], [], {}, _dead_training('disabled'),
                       {'pause_state': 'none', 'execution_state': 'disabled', 'pauses': []}, set(),
                       _digest({'static': [rid, role['kind'], False]}), prior['review_anchor'] if prior else None)
    blocking = False
    for purpose in cfg['required_purposes_by_kind'][role['kind']]:
        ids = smap.get(purpose, [])
        if not ids:
            gaps.add('purpose_missing:' + purpose)
            blocking = True
        elif not any(i in snaps and snaps[i]['read_state'] == 'read' for i in ids):
            gaps.add('purpose_unreadable:' + purpose)
            blocking = True
    for purpose, kind in FACT_EXPECTED.items():
        if purpose in ('goals_primary', 'goals_alias'):
            continue
        for sid in smap.get(purpose, []):
            if sid in snaps and snaps[sid]['read_state'] == 'read' and not any(fact['kind'] == kind for fact in snaps[sid]['facts']):
                gaps.add('no_normalized_facts:' + sid)
    goal = _goal(role, vetted, snaps, cfg, gaps)
    # A configured Chief/VP mandate is not ownership of another project's goal.
    # The host may require its real charter instead of an invented personal goal;
    # missing project goals remain visible without blocking that separate mandate.
    charter_direction=(role['kind'] in ('chief','vp')
        and 'goals_primary' not in cfg['required_purposes_by_kind'][role['kind']]
        and 'goals_alias' not in cfg['required_purposes_by_kind'][role['kind']]
        and any(i in snaps and snaps[i]['read_state']=='read' and snaps[i]['body'].strip()
                for i in smap.get('charter',[])))
    if goal is None and not charter_direction:
        blocking = True
    # The owner's explicit rank is the order; scope and ID text never reorder it. A shared or missing rank is an
    # honest gap (the ID tiebreak only keeps output deterministic, it is not an owner decision).
    pri = sorted(by_kind.get('priority', []), key=lambda f: (f['value']['rank'] is None, f['value']['rank'] or 0, f['id']))
    seen, ranks = set(), {}
    for f in pri:
        key = (f['value']['scope_id'], f['value']['rank'])
        if f['value']['rank'] is None or key in seen:
            gaps.add('priority_rank_conflict:' + (f['value']['scope_id'] or 'none'))
        seen.add(key)
        ranks[f['value']['rank']] = ranks.get(f['value']['rank'], 0) + 1
    for rank, count in ranks.items():
        if rank is not None and count > 1:
            gaps.add('priority_rank_tie:%d' % rank)
    metrics = _metrics(by_kind, cfg['freshness_seconds_by_kind'], at, gaps)
    status = _goal_status(goal, by_kind, gaps)
    work, scopes = _work(rid, by_kind, roles, at, gaps)
    sequence, order = _sequence(by_kind, work, gaps)
    corrections = _corrections(rid, by_kind, scopes, roles, at, gaps)
    training_cfg=dict(cfg)
    if 'role_consumers' in cfg:
        # A Chief's context is not evidence that another role read/applied a lesson.
        training_cfg.pop('account_id',None)
        training_cfg.pop('context_id',None)
        training_cfg.update(cfg['role_consumers'].get(rid,{}))
    lesson = cfg['lesson_inputs'].get(rid)
    delta = None
    if lesson is not None:
        _closed(lesson, ('events', 'consumed', 'scope'), 'lesson input')
        sc = lesson['scope']
        if type(sc) is dict and (sc.get('surface_id') != training_cfg['surface_id'] or sc.get('host_id') != training_cfg['host_id']
                                 or any(key in training_cfg and sc.get(key) != training_cfg[key] for key in ('account_id', 'context_id'))):
            raise ValueError('lesson scope identity differs from the pass')
        delta = cos_learning.lesson_delta(role_id=cfg.get('learning_read_aliases',{}).get(rid,rid), events=lesson['events'], consumed=lesson['consumed'],
                                          now=_iso(at), scope=sc)
    if delta is None:
        gaps.add('lesson_inputs_missing')
    else:
        gaps.update('lesson_reload_pending:' + eid for eid in delta['reload_ids'])
        gaps.update('lesson_conflict:' + code for code in delta['conflicts'])
        gaps.update('lesson_gap:' + code for code in delta['gaps'])
    training, _q = _training(role, rsnaps, training_cfg, delta, by_kind, gaps, at, receipts)
    training['consumer']=_consumer(training_cfg)
    if 'role_consumers' in cfg and rid not in cfg['role_consumers']:
        training['consumer']=None
        gaps.add('role_consumer_unresolved')
    pause_state, pauses = _control(by_kind, prior, dropped, cfg, gaps)
    pre = sorted(gaps)
    fingerprint = _digest({
        'static': [rid, role['kind'], True, sorted(role['surfaces']), {p: sorted(v) for p, v in smap.items()}],
        'sources': [{k: s[k] for k in ('source_id', 'revision', 'read_state', 'body_sha256', 'authority')}
                    | {'facts': sorted(s['facts'], key=lambda f: f['fact_id'])} for s in sorted(rsnaps, key=lambda s: s['source_id'])],
        'lessons': delta, 'training_input': cfg.get('training_inputs', {}).get(rid), 'gaps': pre,
        'evaluation': [training['evaluation_receipt_id'], training['evaluation_digest']],
        'surface': [cfg['surface_id'], cfg['host_id'], cfg.get('account_id'), cfg.get('context_id')], 'role_consumer':training.get('consumer'), 'selection': cfg.get('goal_selection', {}).get(rid)})
    _carry(prior, work, corrections, gaps, at)
    held = pause_state != 'none' or any(w['state'] in ('uncertain', 'effect_unverified') or w['_missing'] for w in work) \
        or any(c['_missing'] for c in corrections)
    control = {'pause_state': pause_state, 'execution_state': 'held' if held else 'eligible', 'pauses': pauses}
    if pause_state == 'paused':
        mode = 'paused'
    elif blocking or pause_state == 'unknown':
        mode = 'gap'
    else:
        mode = 'review_due' if _due(prior, fingerprint, work, corrections, cfg, at) else 'carried'
    anchor = prior['review_anchor'] if prior else None
    return _finish(base, mode, goal, status, pri, metrics, work, corrections, sequence, order, training, control, gaps,
                   fingerprint, anchor)


def _iso(at):
    return at.strftime('%Y-%m-%dT%H:%M:%SZ')


def _due(prior, fingerprint, work, corrections, cfg, at):
    """Due against the last SUBSTANTIVE review (the anchor), never against the latest carry's record time."""
    anchor = prior['review_anchor'] if prior else None
    if anchor is None or prior['review_grade'].get('accepted') is not True or prior['mode'] not in ('review_due', 'carried'):
        return True
    if anchor['role_fingerprint'] != fingerprint or prior['role_fingerprint'] != fingerprint:
        return True
    start = _at(anchor['reviewed_at'])
    if start > at or (at - start).total_seconds() >= cfg['recheck_seconds']:
        return True
    return any(i['state'] in ('due', 'recheck_due') for i in work + corrections)


def _dead_training(state):
    return {'state': state, 'assessment_id': None, 'access_id': None, 'questions': [], 'reading_source_ids': [], 'lesson_delta': None,
            'application_evidence_id': None, 'next_proof_id': None,
            'evaluation_receipt_id': None, 'evaluation_digest': None}


def _sequence(facts_by_kind, work, gaps):
    """The owner's declared work sequence, if any, exactly as sourced; none is ever inferred."""
    declared = sorted((f for f in facts_by_kind.get('work_order', []) if f['value']['work_id']),
                      key=lambda f: (f['value']['position'] is None, f['value']['position'] or 0, f['id']))
    seq, positions, works = [], {}, {}
    for f in declared:
        v = f['value']
        if v['position'] is None:
            gaps.add('work_sequence_unranked:' + f['id'])
            continue
        positions[v['position']] = positions.get(v['position'], 0) + 1
        works[v['work_id']] = works.get(v['work_id'], 0) + 1
        seq.append({'work_id': v['work_id'], 'position': v['position'], 'evidence_id': f['id']})
    for position, count in positions.items():
        if count > 1:
            gaps.add('work_sequence_tie:%d' % position)
    for wid, count in works.items():
        if count > 1:
            gaps.add('work_sequence_conflict:' + wid)
    order = {}
    for entry in seq:
        order.setdefault(entry['work_id'], len(order))
    present = {w['id'] for w in work}
    for wid in order:
        if wid not in present:
            gaps.add('work_sequence_work_unobserved:' + wid)
    work.sort(key=lambda w: order.get(w['id'], len(order)))        # stable: undeclared work keeps its existing order
    return seq, order


def _finish(base, mode, goal, status, pri, metrics, work, corrections, sequence, order, training, control, gaps, fingerprint,
            anchor):
    gap_list = sorted(gaps)
    if goal is None:
        status = 'unknown'
    actions = _actions(work, corrections, training, gap_list, mode, order)
    pub_work, pub_corr = _public(work), _public(corrections)
    expected = {
        'role_id': base['role_id'], 'role_fingerprint': fingerprint, 'mode': mode,
        'goal_source_id': goal['sid'] if goal else None, 'goal_status': status,
        'chosen_priority_ids': [f['id'] for f in pri], 'work_sequence': sequence, 'metrics': metrics, 'work': pub_work,
        'corrections': pub_corr,
        'training': {'state': training['state'], 'assessment_id': training['assessment_id'],
                     'application_evidence_id': training['application_evidence_id'], 'consumer':training.get('consumer',{})},
        'actions': actions, 'gap_codes': gap_list}
    return {'role_id': base['role_id'], 'role_fingerprint': fingerprint, 'mode': mode, 'source_ids': base['source_ids'],
            'goal_id': goal['id'] if goal else None, 'priority_ids': expected['chosen_priority_ids'],
            'metric_ids': [m['id'] for m in metrics], 'obligation_ids': sorted(w['id'] for w in pub_work),
            'claim_ids': sorted({c for w in pub_work for c in [w['claim_id']] + w['accepted_claim_ids'] if c}),
            'correction_ids': sorted(c['id'] for c in pub_corr), 'training': training, 'control': control,
            'expected_review': expected, 'gaps': gap_list, 'review_anchor': anchor}


# ----------------------------------------------------------------- grading
def _strict_loads(text):
    def pairs(items):
        keys = [k for k, _ in items]
        if len(set(keys)) != len(keys):
            raise ValueError('duplicate key')
        return dict(items)

    def bad(_):
        raise ValueError('nonfinite number')
    return json.loads(text, object_pairs_hook=pairs, parse_constant=bad)


REVIEW_KEYS = ('role_id', 'role_fingerprint', 'mode', 'goal_source_id', 'goal_status', 'chosen_priority_ids', 'work_sequence',
               'metrics', 'work', 'corrections', 'training', 'actions', 'gap_codes')
ASSERT_FIELDS = (('role_fingerprint', 'fingerprint'), ('mode', 'mode'), ('goal_source_id', 'goal_source'),
                 ('goal_status', 'goal_status'), ('chosen_priority_ids', 'priorities'), ('work_sequence', 'work_sequence'), ('metrics', 'metrics'),
                 ('work', 'work'), ('corrections', 'corrections'), ('training', 'training'), ('actions', 'actions'),
                 ('gap_codes', 'gap_codes'))


def _check_plan(plan):
    keys = ('schema', 'plan_id', 'scheduled_for', 'as_of', 'surface_id', 'host_id', 'roster_digest', 'snapshot_digest',
            'coverage', 'rows')
    _closed(plan, keys, 'plan')
    canonical_json(plan)
    if plan['schema'] != SCHEMA or _plan_id(plan) != plan['plan_id'] or type(plan['rows']) is not list:
        raise ValueError('plan integrity failure')
    ids = [r['role_id'] for r in plan['rows']]
    if len(set(ids)) != len(ids):
        raise ValueError('plan duplicate roles')
    return {r['role_id']: r for r in plan['rows']}


def _grade(plan, review_json):
    try:
        rows = _check_plan(plan)
    except (ValueError, KeyError, TypeError):
        return {'passed': False, 'quality_measured': False, 'failure_kind': 'infrastructure',
                'checks': {'plan:integrity': False}, 'gaps': []}, None
    gaps = sorted('%s:%s' % (rid, g) for rid, r in rows.items() for g in r['gaps'])
    checks = {}
    try:
        if type(review_json) is str:
            if len(review_json) > 4 * 1024 * 1024:
                raise ValueError('review too large')
            review = _strict_loads(review_json)
        else:
            review = review_json
        canonical_json(review)
        _closed(review, ('schema', 'plan_id', 'roles'), 'review')
        if type(review['roles']) is not list or review['schema'] != SCHEMA:
            raise ValueError('invalid review')
    except (ValueError, TypeError, RecursionError):
        return {'passed': False, 'quality_measured': True, 'failure_kind': 'malformed_review',
                'checks': {'review:well_formed': False}, 'gaps': gaps}, None
    checks['plan:plan_id'] = review['plan_id'] == plan['plan_id']
    got, dup, foreign, shaped = {}, False, False, True
    for row in review['roles']:
        if type(row) is not dict or type(row.get('role_id')) is not str:
            shaped = False
            continue
        if row['role_id'] in got:
            dup = True
        if row['role_id'] not in rows:
            foreign = True
        got[row['role_id']] = row
    checks['plan:row_shape'] = shaped
    checks['plan:no_duplicate_roles'] = not dup
    checks['plan:no_foreign_roles'] = not foreign
    checks['plan:row_count'] = len(review['roles']) == len(rows)
    row_ok = {}
    for rid, plan_row in sorted(rows.items()):
        row = got.get(rid)
        checks[rid + ':present'] = row is not None
        ok = row is not None
        if row is not None:
            checks[rid + ':shape'] = set(row) == set(REVIEW_KEYS)
            ok = checks[rid + ':shape']
            if checks[rid + ':shape']:
                for field, name in ASSERT_FIELDS:
                    good = canonical_json(row[field]) == canonical_json(plan_row['expected_review'][field])
                    checks['%s:%s' % (rid, name)] = good
                    ok = ok and good
                kinds_ok = all(type(a) is dict and a.get('kind') in ACTION_KINDS for a in row['actions']) \
                    if type(row['actions']) is list else False
                checks[rid + ':action_kinds'] = kinds_ok
                ok = ok and kinds_ok
        row_ok[rid] = bool(ok)
    complete = plan['coverage']['complete']
    checks['plan:coverage_complete'] = complete
    passed = complete and all(checks.values())
    kind = None
    if not passed:
        kind = 'coverage_incomplete' if not complete else 'review_mismatch'
    return {'passed': passed, 'quality_measured': complete, 'failure_kind': kind, 'checks': checks, 'gaps': gaps}, row_ok


def grade_management(plan, review_json):
    return _grade(plan, review_json)[0]


def management_payload(plan, review_json):
    grade, row_ok = _grade(plan, review_json)
    if grade['failure_kind'] == 'infrastructure':
        return {'schema': SCHEMA, 'plan_id': None, 'coverage': None, 'accepted_review': None, 'role_receipts': [],
                'action_intents': [], 'grade': grade}
    accepted = grade['passed']
    receipts, intents = [], []
    for row in plan['rows']:
        exp = row['expected_review']
        proofs = sorted({i['next_proof_id'] for i in exp['work'] + exp['corrections']
                         if i['next_proof_id'] and i['state'] not in ('closed', 'effect_verified')}
                        | ({row['training']['next_proof_id']} if row['training']['next_proof_id'] else set()))
        receipt_id = _digest({'plan_id': plan['plan_id'], 'role_id': row['role_id']})
        # Only an accepted whole review of a normally due, unpaused row is substantive; every other outcome inherits.
        anchor = row['review_anchor']
        if accepted and row['mode'] == 'review_due':
            anchor = {'receipt_id': receipt_id, 'reviewed_at': plan['as_of'], 'role_fingerprint': row['role_fingerprint'],
                      'source_snapshot_digest': plan['snapshot_digest']}
        receipts.append({
            'receipt_id': receipt_id,
            'role_id': row['role_id'], 'surface_id': plan['surface_id'], 'host_id': plan['host_id'],
            'as_of': plan['as_of'], 'role_fingerprint': row['role_fingerprint'],
            'source_snapshot_digest': plan['snapshot_digest'], 'mode': row['mode'],
            'review_grade': {'accepted': accepted, 'row_passed': (row_ok or {}).get(row['role_id'], False),
                             'failure_kind': grade['failure_kind']},
            'goals': [{'goal_id': row['goal_id'], 'source_id': exp['goal_source_id'], 'status': exp['goal_status']}]
            if row['goal_id'] else [],
            'priorities': exp['chosen_priority_ids'], 'work_sequence': exp['work_sequence'], 'metrics': exp['metrics'], 'work': exp['work'],
            'training': exp['training'], 'corrections': exp['corrections'], 'open_next_proofs': proofs,
            'gaps': row['gaps'], 'control': row['control'], 'review_anchor': anchor})
        if accepted:
            for a in exp['actions']:
                intents.append({'action_id': _digest({'role_id': row['role_id'], 'kind': a['kind'], 'target_id': a['target_id']}),
                                'role_id': row['role_id'], 'kind': a['kind'], 'target_id': a['target_id'],
                                'evidence_ids': a['evidence_ids'], 'due_at': a['due_at'], 'requires_host_authority': True})
    coverage = dict(plan['coverage'], reviewed=accepted)
    return {'schema': SCHEMA, 'plan_id': plan['plan_id'], 'coverage': coverage,
            'accepted_review': (_strict_loads(review_json) if type(review_json) is str else review_json) if accepted else None,
            'role_receipts': receipts, 'action_intents': intents}
