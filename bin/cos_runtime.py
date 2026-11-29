#!/usr/bin/env python3
"""Policy decisions for native and CLI dispatch, with durable pre-dispatch receipts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime, timezone
import cos_task_policy as policy_core


def stamp():
    return datetime.now(timezone.utc).isoformat()


def read(path, default=None):
    return json.loads(Path(path).read_text()) if path else default


def write(path, value):
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + target.name, dir=target.parent)
    try:
        with os.fdopen(fd, 'w') as handle:
            json.dump(value, handle, indent=2)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def selection(task_class, surface, catalog, policy, reconciliation, owner_pick=None,
              failures=None):
    # Only actual quality checks count; provider transport/auth failures cannot buy escalation.
    unique_failures = set()
    for item in failures or []:
        if (item.get('kind') == 'quality_verification' and item.get('passed') is False
                and item.get('source') and item.get('evidence')):
            identity = json.dumps({'task': item.get('task_id'),
                                   'check': item.get('check_id') or item.get('run_id'),
                                   'source': item['source'], 'evidence': item['evidence']}, sort_keys=True)
            unique_failures.add(hashlib.sha256(identity.encode()).hexdigest())
    quality_failures = len(unique_failures)
    if reconciliation is None and not owner_pick:
        decision = {'status': 'gap', 'model': None, 'gap': {'code': 'missing_reconciliation'}}
    else:
        decision = policy_core.select_task(task_class, surface, catalog, policy,
                    owner_pick=owner_pick, verification_failures=quality_failures,
                    reconciliation=reconciliation)
    result = {'schema': 1, 'selected_at': stamp(), 'surface': surface,
              'task_class': task_class, 'decision': decision, 'dispatched': False,
              'observed': None, 'quality_failures': quality_failures}
    if decision.get('status') == 'selected':
        result['native_dispatch'] = ({'model': decision['model'], 'thinking': decision['effort']}
                                     if surface == 'codex' else None)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    select = commands.add_parser('select')
    select.add_argument('--surface', required=True, choices=['codex', 'claude'])
    select.add_argument('--task-class', required=True)
    select.add_argument('--catalog', required=True)
    select.add_argument('--policy')
    select.add_argument('--reconciliation')
    select.add_argument('--owner-pick')
    select.add_argument('--failures')
    select.add_argument('--output', required=True, help='Durable decision written before dispatch')
    args = parser.parse_args(argv)
    result = selection(args.task_class, args.surface, read(args.catalog),
                       policy_core.load_policy(args.policy), read(args.reconciliation),
                       read(args.owner_pick), read(args.failures, []))
    write(args.output, result)
    print(json.dumps(result, indent=2))
    return 0 if result['decision'].get('status') == 'selected' else 2


if __name__ == '__main__':
    raise SystemExit(main())
