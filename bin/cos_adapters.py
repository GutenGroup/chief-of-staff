"""Supported local execution adapters. Web surfaces never inherit CLI capabilities."""
import json
import os
import subprocess
from pathlib import Path

CAPABILITIES = {
    'codex': {'execute': True, 'select_model': True, 'select_effort': True,
              'observe_model': True, 'observe_effort': True},
    'claude': {'execute': True, 'select_model': True, 'select_effort': True,
               'observe_model': True, 'observe_effort': False},
    'chatgpt': {'execute': False, 'select_model': False, 'select_effort': False,
                'reason': 'Requires separately observed native web/cloud adapter'},
    'perplexity': {'execute': False, 'select_model': False, 'select_effort': False,
                   'reason': 'Requires separately observed native web/cloud adapter'},
    'botreeve': {'execute': False, 'reason': 'Inactive adapter seam'},
}


def command(surface, executable, decision, output, session_id=None):
    if decision.get('status') != 'selected':
        raise ValueError('A successful policy selection is required')
    model, effort = decision['model'], decision['effort']
    if surface == 'codex':
        args = [executable, 'exec']
        if session_id:
            args += ['resume']
        args += ['--json', '--model', model, '-c', 'model_reasoning_effort=' + json.dumps(effort)]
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
        return args
    raise ValueError('No supported execution adapter for ' + surface)


def execute(surface, executable, decision, prompt, cwd, output, session_id=None,
            lease_check=None, timeout_seconds=900):
    """Preserve installed user auth/config and safety controls; fence only our subprocess."""
    args = command(surface, executable, decision, output, session_id)
    env = dict(os.environ, COS_SURFACE=surface)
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
    Path(str(output) + '.events').write_text(stdout)
    return {'returncode': process.returncode, 'stdout': stdout, 'stderr': stderr,
            'requested': {'model': decision['model'], 'effort': decision['effort'],
                          'service_tier': decision.get('service_tier')},
            'cli_accepted': process.returncode == 0, 'observed': None,
            'argv': args}
