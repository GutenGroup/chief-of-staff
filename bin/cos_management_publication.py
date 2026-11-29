"""Immutable generated management receipts in the existing configured fleet.

These are filesystem projection readbacks, never remote atomicity assertions or
product-effect authority. An owner-edited existing receipt is held, not replaced.
All path discovery/read/write runs in the owned bounded child.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

from cos_learning import LearningCommand, _bounded_command, canonical_json

LIMIT=4*1024*1024


def publish_management(fleet,surface,host_id,payload,execution,observed_at,*,timeout=5):
    if (type(payload) is not dict or payload.get('coverage',{}).get('reviewed') is not True
        or surface not in ('claude','codex') or type(host_id) is not str or not host_id.strip()):
        return dict(status='pending',gaps=['management_publication_input_unverified'])
    request=dict(fleet=str(fleet),surface=surface,host_id=host_id,payload=payload,
                 execution=execution,observed_at=observed_at)
    try:
        wire=canonical_json(request)
        if len(wire.encode())>LIMIT or type(timeout) not in (int,float) or not 0<timeout<=30:
            raise ValueError('bounded publication required')
        result=_bounded_command([sys.executable,str(Path(__file__).absolute()),'--publish'],input=wire,timeout=timeout)
        if result.returncode!=0:raise ValueError('publication failed')
        response=LearningCommand._json(result.stdout)
        if (response.get('status')!='published' or response.get('plan_id')!=payload.get('plan_id')
            or response.get('role_ids')!=sorted(r['role_id'] for r in payload['role_receipts'])):
            raise ValueError('publication readback mismatch')
        return response
    except Exception:
        return dict(status='pending',gaps=['management_projection_readback_required'],
                    effect_outcome='unknown',retry='same immutable receipt IDs only')


def _directory(parent,name):
    try:
        os.mkdir(name,mode=0o700,dir_fd=parent)
        os.fsync(parent)
    except FileExistsError:pass
    return os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)


def _record(directory,name,value):
    body=(canonical_json(value)+'\n').encode()
    if len(body)>LIMIT:raise ValueError('bounded receipt required')
    try:
        fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
    except FileExistsError:
        fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
        try:
            observed=os.fstat(fd)
            if not stat.S_ISREG(observed.st_mode) or observed.st_nlink!=1 or observed.st_size!=len(body):
                raise ValueError('existing immutable receipt changed')
            chunks=[];total=0
            while total<len(body):
                part=os.read(fd,min(65536,len(body)-total))
                if not part:break
                chunks.append(part);total+=len(part)
            if b''.join(chunks)!=body:raise ValueError('existing immutable receipt changed')
            after=os.fstat(fd);named=os.stat(name,dir_fd=directory,follow_symlinks=False)
            key=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
            if key(observed)!=key(after) or key(after)!=key(named):
                raise ValueError('named immutable receipt changed during readback')
        finally:os.close(fd)
    else:
        try:
            offset=0
            while offset<len(body):offset+=os.write(fd,body[offset:offset+65536])
            os.fsync(fd)
        finally:os.close(fd)
        os.fsync(directory)
        # Read back the named file using the same immutable checks.
        return _record(directory,name,value)
    return dict(name=name,sha256=hashlib.sha256(body).hexdigest())


def _publish(request):
    payload=request['payload'];surface=request['surface'];host=request['host_id']
    if surface not in ('claude','codex') or payload['coverage'].get('reviewed') is not True:
        raise ValueError('verified review required')
    receipts=payload['role_receipts']
    if (type(receipts) is not list or not receipts or len(receipts)>200
        or len({r['role_id'] for r in receipts})!=len(receipts)
        or any(r.get('surface_id')!=surface or r.get('host_id')!=host
               or r.get('review_grade',{}).get('accepted') is not True for r in receipts)):
        raise ValueError('exact reviewed role scope required')
    root=Path(request['fleet']).resolve(strict=True)
    descriptors=[os.open(str(root),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)]
    names=('management-reviews',surface,hashlib.sha256(host.encode()).hexdigest())
    try:
        for name in names:
            descriptors.append(_directory(descriptors[-1],name))
        directory=descriptors[-1];records=[];ids=[]
        for receipt in receipts:
            identity=receipt['receipt_id']
            if type(identity) is not str or not re.fullmatch('[0-9a-f]{64}',identity):
                raise ValueError('canonical receipt ID required')
            ids.append(receipt['role_id'])
            value=dict(type='management_role_review',entity=receipt['role_id'],timestamp=receipt['as_of'],
                       origin='machine',surface=surface,host_id=host,role_receipt=receipt,execution=request['execution'])
            records.append(_record(directory,identity+'.json',value))
        if len(ids)!=len(set(ids)):raise ValueError('duplicate role receipt')
        manifest_id=hashlib.sha256(canonical_json([payload['plan_id'],records]).encode()).hexdigest()
        manifest=_record(directory,manifest_id+'.manifest.json',
            dict(type='management_review_manifest',entity='Chief_of_Staff',timestamp=max(r['as_of'] for r in receipts),
                 origin='machine',plan_id=payload['plan_id'],surface=surface,host_id=host,records=records,
                 scope='generated audit receipts only',authorizes_effects=False))
        # Open directory descriptors prevent redirection. Also require their
        # names still point to them before reporting the projection visible.
        if Path(request['fleet']).resolve(strict=True)!=root:raise ValueError('configured fleet changed')
        key=lambda s:(s.st_dev,s.st_ino)
        if key(os.stat(root,follow_symlinks=False))!=key(os.fstat(descriptors[0])):
            raise ValueError('fleet replaced during publication')
        for index,name in enumerate(names):
            if key(os.stat(name,dir_fd=descriptors[index],follow_symlinks=False))!=key(os.fstat(descriptors[index+1])):
                raise ValueError('publication directory replaced')
        return dict(status='published',plan_id=payload['plan_id'],role_ids=sorted(ids),records=records,
                    manifest=manifest,storage_observation='local_filesystem_projection_readback',
                    projection_observed_at=request['observed_at'],
                    remote_atomicity_observed=False,authorizes_effects=False)
    finally:
        for fd in reversed(descriptors):os.close(fd)


if __name__=='__main__':
    try:
        if sys.argv[1:]!=['--publish']:raise ValueError('explicit publication entrypoint required')
        wire=sys.stdin.buffer.read(LIMIT+1)
        if len(wire)>LIMIT:raise ValueError('bounded request required')
        request=LearningCommand._json(wire.decode())
        print(canonical_json(_publish(request)))
    except Exception:
        print(canonical_json(dict(status='pending',gaps=['management_projection_conflict_or_unavailable'])))
        raise SystemExit(2)
