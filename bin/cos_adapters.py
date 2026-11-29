"""Supported local execution adapters. Web surfaces never inherit CLI capabilities."""
import json
import os
import subprocess
from pathlib import Path

CAPABILITIES = {
    'codex': {'execute': True, 'select_model': True, 'select_effort': True,
              'observe_model': True, 'observe_effort': True, 'observe_service_tier': True},
    'claude': {'execute': True, 'select_model': True, 'select_effort': True,
               'observe_model': True, 'observe_effort': False},
    'chatgpt': {'execute': False, 'select_model': False, 'select_effort': False,
                'reason': 'Requires separately observed native web/cloud adapter'},
    'perplexity': {'execute': False, 'select_model': False, 'select_effort': False,
                   'reason': 'Requires separately observed native web/cloud adapter'},
    'botreeve': {'execute': False, 'reason': 'Inactive adapter seam'},
}


def command(surface, executable, decision, output, session_id=None, tool_policy=None, execution_profile=None):
    if decision.get('status') != 'selected':
        raise ValueError('A successful policy selection is required')
    model, effort = decision['model'], decision['effort']
    if surface == 'codex':
        if tool_policy:
            raise ValueError('Codex CLI cannot translate Claude worker tool allow/deny policy; use a supported scoped worker adapter')
        if execution_profile not in (None,'user-config','workspace-write','read-only'):
            raise ValueError('Unsupported Codex execution profile')
        args = [executable, 'exec']
        if session_id:
            args += ['resume']
        args += ['--json', '--model', model, '-c', 'model_reasoning_effort=' + json.dumps(effort)]
        if execution_profile in ('workspace-write','read-only'):
            args += ['--sandbox',execution_profile]
        args += ['-c', 'service_tier=' + json.dumps(decision.get('service_tier') or 'default')]
        if not session_id:
            args += ['--skip-git-repo-check', '-o', str(output)]
        if session_id:
            args += [session_id]
        return args + ['-']
    if surface == 'claude':
        args = [executable, '-p', '--model', model, '--effort', effort,
                '--output-format', 'json']
        if session_id:
            args += ['--resume', session_id]
        if tool_policy:
            available = sorted({rule.split('(',1)[0] for rule in tool_policy['allowed']})
            args += ['--permission-mode','default','--tools', ','.join(available), '--allowedTools', ','.join(tool_policy['allowed']),
                     '--disallowedTools', ','.join(tool_policy['denied'])]
        return args
    raise ValueError('No supported execution adapter for ' + surface)


def execute(surface, executable, decision, prompt, cwd, output, session_id=None,
            lease_check=None, timeout_seconds=900, tool_policy=None, execution_profile=None):
    """Preserve installed user auth/config and safety controls; fence only our subprocess."""
    args = command(surface, executable, decision, output, session_id, tool_policy, execution_profile)
    if lease_check is not None and not lease_check():
        raise RuntimeError('Execution lease is not valid before subprocess start')
    env = dict(os.environ, COS_SURFACE=surface)
    if surface == "claude":
        env["CLAUDE_CODE_EFFORT_LEVEL"] = decision["effort"]
    process = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                               start_new_session=True)
    elapsed = 0
    first = True
    while True:
        try:
            stdout, stderr = process.communicate(input=prompt if first else None, timeout=10)
            break
        except subprocess.TimeoutExpired:
            first = False
            elapsed += 10
            if elapsed >= timeout_seconds or (lease_check is not None and not lease_check()):
                import signal
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate()
                raise RuntimeError('Execution stopped: timeout or execution lease lost')
    if lease_check is not None and not lease_check():
        raise RuntimeError('Execution lease lost before accepting subprocess result')
    Path(str(output) + '.events').write_text(stdout)
    return {'returncode': process.returncode, 'stdout': stdout, 'stderr': stderr,
            'requested': {'model': decision['model'], 'effort': decision['effort'],
                          'service_tier': decision.get('service_tier')},
            'cli_accepted': process.returncode == 0, 'observed': None,
            'argv': args}


def observe(surface, result, not_before):
    """Read actual persisted runtime evidence; requested arguments are never observations."""
    from datetime import datetime, timezone
    if surface == 'claude':
        try:
            payload = json.loads(result['stdout'])
            models = list((payload.get('modelUsage') or {}).keys())
            if len(models) == 1:
                return {'model': models[0], 'observed_at': datetime.now(timezone.utc).isoformat(),
                        'source': 'claude-cli:result.modelUsage', 'evidence_kind': 'runtime_observation'}
        except (ValueError, TypeError):
            pass
        return None
    events = []
    for line in result['stdout'].splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    ids = [e.get('thread_id') for e in events if e.get('type') == 'thread.started' and e.get('thread_id')]
    if not ids:
        return None
    import glob
    base = os.environ.get('CODEX_HOME') or str(Path.home()/'.codex')
    paths = sorted(glob.glob(str(Path(base)/'sessions'/'**'/('*'+ids[-1]+'.jsonl')), recursive=True))
    earliest = datetime.fromisoformat(not_before.replace('Z','+00:00'))
    found = None
    for path in paths:
        for line in Path(path).read_text().splitlines():
            try:
                event = json.loads(line)
                if event.get('type') != 'turn_context':
                    continue
                observed_at = event.get('timestamp')
                if datetime.fromisoformat(observed_at.replace('Z','+00:00')) < earliest:
                    continue
                payload = event['payload']
                found = {key:payload[key] for key in ('model','effort','service_tier') if key in payload}
                found.update(observed_at=observed_at, source=path, evidence_kind='runtime_observation')
            except (ValueError, KeyError, TypeError):
                continue
    return found
