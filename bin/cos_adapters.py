"""Supported local execution adapters. Web surfaces never inherit CLI capabilities."""
import json
import os
import subprocess
from pathlib import Path


class ExecutionUncertain(RuntimeError):
    """A child started; its effects cannot be inferred from interruption alone."""
    def __init__(self, reason, execution):
        super().__init__('Execution outcome unknown: ' + reason)
        self.reason, self.execution = reason, execution

CAPABILITIES = {
    'codex': {'execute': True, 'select_model': True, 'select_effort': True,
              'observe_model': True, 'observe_effort': True, 'observe_service_tier': True,'legacy_worker_scope':False},
    'claude': {'execute': True, 'select_model': True, 'select_effort': True,
               'observe_model': True, 'observe_effort': False,'legacy_worker_scope':False},
    'chatgpt': {'execute': False, 'select_model': False, 'select_effort': False,
                'reason': 'Requires separately observed native web/cloud adapter'},
    'perplexity': {'execute': False, 'select_model': False, 'select_effort': False,
                   'reason': 'Requires separately observed native web/cloud adapter'},
    'botreeve': {'execute': False, 'reason': 'Inactive adapter seam'},
}


def command(surface, executable, decision, output, session_id=None, tool_policy=None, execution_profile=None, additional_directories=None):
    if decision.get('status') != 'selected':
        raise ValueError('A successful policy selection is required')
    model, effort = decision['model'], decision['effort']
    if tool_policy:
        raise ValueError('Legacy scoped-worker policy is not enforceable with inherited CLI grants/MCP tools; use a proven scoped host adapter or an explicitly authorized new native profile')
    if surface == 'codex':
        if execution_profile not in (None,'user-config','workspace-write','read-only'):
            raise ValueError('Unsupported Codex execution profile')
        if session_id and (additional_directories or execution_profile in ('workspace-write','read-only')):
            raise ValueError('Installed Codex resume does not expose add-dir/sandbox flags; preserve the session scope or use a supported native adapter')
        args = [executable, 'exec']
        if session_id:
            args += ['resume']
        args += ['--json', '--model', model]
        if effort is not None:
            args += ['-c', 'model_reasoning_effort=' + json.dumps(effort)]
        for directory in additional_directories or []:args += ['--add-dir',str(directory)]
        if execution_profile in ('workspace-write','read-only'):
            args += ['--sandbox',execution_profile]
        args += ['-c', 'service_tier=' + json.dumps(decision.get('service_tier') or 'default')]
        args += ['--skip-git-repo-check', '-o', str(output)]
        if session_id:
            args += [session_id]
        return args + ['-']
    if surface == 'claude':
        args = [executable, '-p', '--model', model, '--output-format', 'json']
        if effort is not None:
            args += ['--effort',effort]
        if session_id:
            args += ['--resume', session_id]
        for directory in additional_directories or []:args += ['--add-dir',str(directory)]
        return args
    raise ValueError('No supported execution adapter for ' + surface)


def execute(surface, executable, decision, prompt, cwd, output, session_id=None,
            lease_check=None, timeout_seconds=900, tool_policy=None, execution_profile=None, additional_directories=None):
    """Preserve installed user auth/config and safety controls; fence only our subprocess."""
    if surface=='claude' and os.environ.get('CLAUDECODE'):
        raise RuntimeError('Claude nesting guard: use the existing external runner or supported native subagent; environment is not stripped')
    output=Path(output).expanduser()
    args = command(surface, executable, decision, output, session_id, tool_policy, execution_profile, additional_directories)
    if lease_check is not None and not lease_check():
        raise RuntimeError('Execution lease is not valid before subprocess start')
    output.parent.mkdir(parents=True,exist_ok=True)
    env = dict(os.environ, COS_SURFACE=surface)
    if session_id is None or decision.get('capture_origin')=='machine':
        env['COS_CAPTURE_ORIGIN']='machine'
    if surface == "claude" and decision.get("effort") is not None:
        env["CLAUDE_CODE_EFFORT_LEVEL"] = decision["effort"]
    process = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                               start_new_session=True)
    import time
    started = time.monotonic()
    first = True
    interruption = None
    partial=['','']
    stop_errors=[]
    def lease_valid():
        try:
            return lease_check is None or lease_check()
        except Exception:
            return False
    def stop_and_drain():
        import signal
        for sig in (signal.SIGTERM,signal.SIGKILL):
            if process.returncode is not None:
                # Reaped PIDs can be reused. Preserve uncertainty rather than
                # signal an unpinned group that may now belong to another job.
                stop_errors.append('parent_already_reaped')
                return tuple(partial)
            try:
                os.killpg(process.pid,sig)
            except ProcessLookupError:
                pass
            except OSError as error:
                stop_errors.append(type(error).__name__)
            try:
                return process.communicate(timeout=5)
            except Exception as error:
                actual_out=getattr(error,'output',None)
                actual_err=getattr(error,'stderr',None)
                if actual_out is not None:partial[0]=actual_out
                if actual_err is not None:partial[1]=actual_err
        return tuple(partial)
    while True:
        try:
            remaining = max(0.01, timeout_seconds - (time.monotonic() - started))
            stdout, stderr = process.communicate(input=prompt if first else None, timeout=min(10, remaining))
            break
        except subprocess.TimeoutExpired as pending:
            first = False
            if pending.output is not None:partial[0]=pending.output
            if pending.stderr is not None:partial[1]=pending.stderr
            expired = time.monotonic() - started >= timeout_seconds
            lease_lost = not lease_valid()
            if expired or lease_lost:
                interruption = 'timeout' if expired else 'execution_lease_lost'
                stdout,stderr=stop_and_drain()
                break
        except Exception as error:
            # A transport error after Popen is not proof that the child made no changes.
            interruption='transport_error_'+type(error).__name__
            stdout,stderr=stop_and_drain()
            break
    if interruption is None and not lease_valid():
        interruption = 'execution_lease_lost_after_exit'
    event_source=Path(str(output)+'.events')
    stdout=stdout.decode('utf-8',errors='replace') if isinstance(stdout,bytes) else stdout
    stderr=stderr.decode('utf-8',errors='replace') if isinstance(stderr,bytes) else stderr
    event_error=None
    try:
        event_source.write_text(stdout)
    except OSError as error:
        event_error=type(error).__name__
    result = {'returncode': process.returncode, 'stdout': stdout, 'stderr': stderr,
            'event_source':str(event_source.resolve()) if event_error is None else None,'event_error':event_error,
            'requested': {'model': decision['model'], 'effort': decision['effort'],
                          'service_tier': decision.get('service_tier')},
            'cli_accepted': process.returncode == 0 and interruption is None, 'observed': None,
            'argv': args, 'spawned': True, 'pid': process.pid,'parent_exited':process.poll() is not None,
            'stop_errors':stop_errors}
    if interruption:
        raise ExecutionUncertain(interruption, result)
    if process.returncode != 0:
        raise ExecutionUncertain('provider_nonzero_exit', result)
    return result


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


def identity(surface,result):
    """Actual CLI session identity, separately from model/effort observations."""
    if surface=='claude':
        try:
            payload=json.loads(result['stdout'])
            value=payload.get('session_id')
            return value if isinstance(value,str) and value else None
        except (ValueError,TypeError):return None
    for line in result['stdout'].splitlines():
        try:payload=json.loads(line)
        except ValueError:continue
        if payload.get('type')=='thread.started' and isinstance(payload.get('thread_id'),str):
            return payload['thread_id']
    return None
