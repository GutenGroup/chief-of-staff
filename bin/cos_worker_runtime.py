"""Persist trusted worker observations through local transactions or configured atomic authority."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from datetime import datetime,timezone
from cos_worker_registry import register_worker

SYNCED=('dropbox','cloudstorage','onedrive','icloud','google drive')


def persist(config,registry_path,observation,approved_roots,archive_manifest=None,surface=None):
    observation=dict(observation)
    try:
        cwd=Path(observation['cwd']).resolve(strict=True)
        if not cwd.is_dir():raise ValueError('worker cwd is not a directory')
        observation['cwd']=str(cwd)
        roots={role:[str(Path(root).resolve(strict=True)) for root in values]
               for role,values in approved_roots.items()}
    except (KeyError,OSError,ValueError,TypeError) as error:
        return {'ok':False,'gaps':['unverified_canonical_worker_path'],'detail':str(error)}
    command=config.get((surface or '')+'_worker_registry_command')
    if not command and config.get('worker_registry_command'):
        declared=config.get('worker_registry_surface')
        enabled=config.get('enabled_surfaces',[])
        if surface and declared!=surface and not (declared is None and enabled==[surface]):
            return {'ok':False,'gaps':['worker_registry_surface_binding_required']}
        command=config['worker_registry_command']
    if command:
        if not isinstance(command,list) or not command or not all(isinstance(v,str) for v in command):
            return {'ok':False,'gaps':['invalid_worker_registry_command']}
        authority_path=config.get((surface or '')+'_worker_registry_path') or config.get('worker_registry_path') or str(registry_path)
        request={'op':'register_worker','surface':surface,'registry_path':authority_path,'observation':observation,
                 'approved_roots':roots,'archive_manifest':archive_manifest}
        try:
            process=subprocess.run(command,input=json.dumps(request),capture_output=True,text=True,timeout=30)
            response=json.loads(process.stdout)
            if process.returncode or not isinstance(response,dict) or response.get('ok') is not True or response.get('atomic') is not True:
                return {'ok':False,'gaps':response.get('gaps',['worker_registry_authority_denied']) if isinstance(response,dict) else ['invalid_worker_registry_receipt']}
            try:
                observed=datetime.fromisoformat(response['observedAt'].replace('Z','+00:00'))
                age=(datetime.now(timezone.utc)-observed).total_seconds()
                if observed.tzinfo is None or age<0 or age>300:raise ValueError('stale worker registration receipt')
            except (KeyError,ValueError,TypeError):
                return {'ok':False,'gaps':['invalid_worker_registry_timestamp']}
            # Revalidate returned authoritative ownership; transport success alone grants nothing.
            validated=register_worker(response.get('registry'),observation,roots,archive_manifest)
            if not validated['ok'] or validated['worker']!=response.get('worker') or not response.get('source') or not response.get('observedAt'):
                return {'ok':False,'gaps':['worker_registry_receipt_mismatch']}
            return {key:response[key] for key in ('ok','atomic','worker','source','observedAt')}
        except (OSError,ValueError,subprocess.SubprocessError) as error:
            return {'ok':False,'gaps':['worker_registry_authority_unavailable'],'detail':str(error)}
    target=Path(registry_path).expanduser().resolve()
    if (config.get('worker_registry_scope')=='cross-host' or config.get('coordination_scope')=='cross-host' and config.get('worker_registry_scope')!='local') or any(marker in str(target).lower() for marker in SYNCED):
        return {'ok':False,'gaps':['atomic_worker_registry_authority_required']}
    if not target.is_file():return {'ok':False,'gaps':['existing_role_registry_required']}
    import fcntl
    with target.with_suffix(target.suffix+'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        try:registry=json.loads(target.read_text())
        except (OSError,ValueError):return {'ok':False,'gaps':['invalid_existing_role_registry']}
        result=register_worker(registry,observation,roots,archive_manifest)
        if not result['ok']:return result
        fd,temporary=tempfile.mkstemp(prefix='.workers-',dir=target.parent)
        try:
            with os.fdopen(fd,'w') as handle:
                json.dump(result['registry'],handle,indent=2);handle.write('\n');handle.flush();os.fsync(handle.fileno())
            os.replace(temporary,target)
        finally:
            if os.path.exists(temporary):os.unlink(temporary)
        return {'ok':True,'atomic':True,'worker':result['worker'],'source':str(target),
                'observedAt':datetime.now(timezone.utc).isoformat()}
