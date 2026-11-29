"""Canonical role source bindings and bounded read-only snapshots.

Explicit historical paths outrank defaults. Reading a source proves access only;
knowledge answers, practical application and source authority need separate checks.
"""
import hashlib
from datetime import datetime, timezone
import codecs
import json
import os
import re
import stat
import sys
from pathlib import Path

from cos_learning import _bounded_command

FIVE = ('PERSONA', 'PLAYBOOK', 'KNOWLEDGE', 'LESSONS', 'SCORECARD')
MAX_SOURCES = 64
MAX_BYTES = 65536
HISTORICAL = {'GOALS.md': 'goals_primary', 'COO_CHARTER.md': 'charter',
              'COO_LESSONS.md': 'lesson_log',
              '_COO_STATE.md': 'state', 'COO_STATE.md': 'state', 'STATE.md': 'state',
              'DECISIONS.md': 'decisions', '_Decisions.md': 'decisions'}


def load_role_bindings(path, *, timeout=3):
    """Read explicitly configured aliases under the same killable source deadline.

    Missing/malformed configured bindings never fall back to scaffold sources.
    An absent setting is the only empty/default mapping.
    """
    if path is None or path=='':return {}
    if type(path) is not str or len(path)>4096:raise ValueError('configured role bindings path invalid')
    result=collect_sources({'role_bindings':str(Path(path).expanduser())},timeout=timeout)
    row=result['snapshots'].get('role_bindings',{})
    if row.get('read_state')!='read':raise ValueError('configured role bindings unavailable')
    def pairs(items):
        if len({key for key,value in items})!=len(items):raise ValueError('duplicate role binding')
        return dict(items)
    try:data=json.loads(row['body'],object_pairs_hook=pairs)
    except (ValueError,TypeError):raise ValueError('configured role bindings invalid') from None
    if type(data) is not dict or len(data)>200:raise ValueError('configured role bindings invalid')
    return data


def resolve_role_sources(root, role_id, configured=None):
    """Return named paths without filesystem access or inferred company aliases.

configured is an explicit purpose->path object, or the historical source list.
Historical training basenames identify purposes, including existing Growth files.
Other list entries remain separately visible instead of replacing canonical facts.
"""
    if not isinstance(role_id, str) or len(role_id) > 256 or not re.fullmatch(r'[\w.-]+', role_id) or role_id in ('.', '..'):
        raise ValueError('invalid canonical role id')
    root = Path(os.path.abspath(os.path.expanduser(str(root))))
    folder = root / 'Context' / role_id
    paths = {'goals_primary': folder / 'GOALS.md', 'charter': folder / 'COO_CHARTER.md',
             'state': folder / '_COO_STATE.md', 'decisions': folder / 'DECISIONS.md',
             'lesson_log': folder / 'COO_LESSONS.md'}
    paths.update({name.lower(): folder / 'coo' / (name + '.md') for name in FIVE})
    if configured is None:
        configured = {}
    if isinstance(configured, list):
        if len(configured) > MAX_SOURCES:
            raise ValueError('too many configured sources')
        named = {}
        for index, value in enumerate(configured):
            if not isinstance(value, str):
                raise ValueError('source paths must be text')
            match = re.fullmatch(r'(PERSONA|PLAYBOOK|KNOWLEDGE|LESSONS|SCORECARD)(?:_Growth)?\.md',
                                 Path(value).name)
            key = (match.group(1).lower() if match else
                   HISTORICAL.get(Path(value).name, 'configured_source_' + str(index)))
            if key in named:
                raise ValueError('ambiguous historical training binding')
            named[key] = value
        configured = named
    if not isinstance(configured, dict) or len(configured) > MAX_SOURCES:
        raise ValueError('source bindings must be a bounded object or path list')
    for key, value in configured.items():
        if not isinstance(key, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', key):
            raise ValueError('invalid source purpose')
        if not isinstance(value, str) or not value or len(value) > 4096 or '\x00' in value or '\n' in value:
            raise ValueError('invalid source path')
        path = Path(os.path.expanduser(value))
        paths[key] = path if path.is_absolute() else root / path
    if len(paths) > MAX_SOURCES:
        raise ValueError('too many source bindings')
    return {key: str(value) for key, value in paths.items()}


def collect_sources(paths, *, timeout=5, required=None, runner=None):
    """Read fixed paths under one child deadline. No parent filesystem discovery.

All child errors/timeouts remain unavailable; access never implies training or
verified source authority. No source is written or recursively enumerated.
    complete means every source was fully read; required_complete covers only the
    explicit obligations. Optional absence/partial excerpts remain visible gaps.
"""
    if not isinstance(paths, dict) or not paths or len(paths) > MAX_SOURCES:
        raise ValueError('bounded source object required')
    if any(not isinstance(k, str) or len(k) > 128 or not isinstance(p, str) or not p or len(p) > 4096 or '\x00' in p
           for k, p in paths.items()):
        raise ValueError('invalid source bindings')
    if type(timeout) not in (int, float) or not 0 < timeout <= 60:
        raise ValueError('bounded deadline required')
    required = set(paths) if required is None else set(required)
    if not required <= set(paths):
        raise ValueError('required sources must have explicit bindings')
    request = json.dumps(paths)
    try:
        result = (runner or _bounded_command)([sys.executable, __file__, '--collect'],
                                             input=request, timeout=timeout)
        data = json.loads(result.stdout)
        if result.returncode or not isinstance(data, dict) or set(data) != set(paths):
            raise ValueError('invalid source snapshot result')
        return {'complete': all(row.get('read_state') == 'read' for row in data.values()),
                'required_complete': all(data[key].get('read_state') == 'read' for key in required),
                'required_sources': sorted(required),
                'snapshots': data, 'gaps': [key + ':' + row['read_state'] for key, row in data.items()
                                          if row.get('read_state') != 'read'],
                'required_gaps': [key + ':' + data[key]['read_state'] for key in sorted(required)
                                  if data[key].get('read_state') != 'read']}
    except Exception:
        return {'complete': False, 'required_complete': False, 'required_sources': sorted(required),
                'snapshots': {}, 'gaps': ['source_read_unavailable_or_deadline'],
                'required_gaps': ['source_read_unavailable_or_deadline']}


def _collect(paths):
    result = {}
    for purpose, path in paths.items():
        row = {'source_id': path, 'read_state': 'unavailable', 'revision': None, 'body': None,
               'excerpts': [], 'source_size': None, 'source_modified_at': None, 'file_observation_id': None}
        try:
            with open(path, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise ValueError('not a regular source')
                raw = stream.read(MAX_BYTES + 1)
                excerpts = []
                if len(raw) > MAX_BYTES:
                    half = MAX_BYTES // 2
                    excerpts.append((0, raw[:half]))
                    start = max(half, before.st_size - half)
                    stream.seek(start)
                    excerpts.append((start, stream.read(half)))
                after = os.fstat(stream.fileno())
            named = os.stat(path)
            identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
            if identity(before) != identity(after) or identity(after) != identity(named):
                row['read_state'] = 'changed'
            elif len(raw) > MAX_BYTES:
                # A stat-bound observation detects edits outside retained excerpts.
                # It is NOT a full content digest/revision or complete-source claim.
                row['file_observation_id']='stat:'+hashlib.sha256(repr(identity(after)).encode()).hexdigest()
                row.update(read_state='partial', source_size=after.st_size,
                           excerpts=[_excerpt(start, chunk) for start, chunk in excerpts])
            else:
                row.update(read_state='read', revision=hashlib.sha256(raw).hexdigest(), body=raw.decode('utf-8'),
                           source_size=len(raw), source_modified_at=datetime.fromtimestamp(after.st_mtime, timezone.utc).isoformat())
        except FileNotFoundError:
            row['read_state'] = 'missing'
        except (OSError, ValueError, UnicodeError):
            pass
        result[purpose] = row
    return result


def _excerpt(start, chunk):
    # Trim only split UTF-8 boundary characters; never manufacture quote bytes.
    while chunk and chunk[0] & 0xc0 == 0x80:
        chunk, start = chunk[1:], start + 1
    body = codecs.getincrementaldecoder('utf-8')('strict').decode(chunk, final=False)
    exact = body.encode('utf-8')
    return {'byte_start': start, 'byte_end': start + len(exact),
            'digest': hashlib.sha256(exact).hexdigest(), 'body': body}


if __name__ == '__main__':
    if sys.argv[1:] != ['--collect']:
        raise SystemExit(2)
    request = sys.stdin.read(262145)
    if len(request) > 262144:
        raise SystemExit(2)
    print(json.dumps(_collect(json.loads(request))))
