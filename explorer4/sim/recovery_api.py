"""The existing native Jobs supervisor owns recovery; this API only binds fixed spools."""
import json
import re
from pathlib import Path
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field
from explorer4 import catalog
from explorer4.paths import DATA
from . import recovery


class Recover(BaseModel):
    model_config=ConfigDict(extra='forbid')
    kind:Literal['individual','shared']
    capture_id:str=Field(pattern='^[a-f0-9]{32}$')
    actor:Literal['unknown','human_operator','codex_agent']='unknown'


def describe(kind,ident):
    root=recovery.location(kind,ident)
    if kind=='shared':
        value=json.loads((root/'group.json').read_text())
        if value.get('schema')!='native.shared.capture.v1':raise ValueError('Unsupported shared capture')
        recovery.volume(root,value['storage_receipt']['spool_uuid'],0)
        if set(value.get('agents',{}))!={'so101','rosmaster','tank'}:raise ValueError('A shared camera stream is absent')
        committed=min(recovery.metadata(recovery.location('individual',entry['capture_id']))['frames'] for entry in value['agents'].values())
    else:
        value=recovery.metadata(root)
        if value.get('shared_world_episode_id'):raise ValueError('Recover this camera through its shared group')
    saved=(root/'imported.json').is_file() if kind=='individual' else value.get('state')=='saved'
    return {'kind':kind,'capture_id':ident,'profile':value.get('profile','fleet_lab_sim'),
            'recording_actor':value.get('recording_actor','unknown'),'capture_class':value.get('capture_class','unknown'),
            'frames':committed if kind=='shared' else value.get('frames',0),'capture_state':value.get('capture_state',value.get('state')),
            'saved':saved,'raw_files_preserved':True,'read_only':True}


def pending(kind,root):
    try:
        raw=json.loads((root/('manifest.json' if kind=='individual' else 'group.json')).read_text())
        if kind=='individual' and (raw.get('shared_world_episode_id') or raw.get('storage_receipt',{}).get('schema')!='native.simulation.storage.v1'):
            return None
        value=describe(kind,root.name)
        return None if value['saved'] else value
    except (OSError,ValueError,KeyError) as error:
        return {'kind':kind,'capture_id':root.name,'capture_state':'needs_review','frames':0,
                'reason':str(error),'raw_files_preserved':True,'saved':False,'read_only':True}


def storage():
    policy=json.loads((DATA/'configs/simulation-storage.json').read_text())
    if policy.get('schema')!='native.simulation.storage.v1':raise ValueError('Unsupported native simulation storage policy')
    recovery.volume(DATA/'checkpoints',policy['spool_uuid'],0)


def listing():
    try:storage()
    except (OSError,ValueError,KeyError) as error:return {'records':[],'read_only':True,'recovery_available':False,'reason':str(error)}
    parent=DATA/'checkpoints/sim-staging';records=[]
    candidates=[('individual',p.parent) for p in parent.glob('*/manifest.json')]
    candidates += [('shared',p.parent) for p in (parent/'shared-groups').glob('*/group.json')]
    for kind,root in sorted(candidates,key=lambda item:item[1].stat().st_mtime,reverse=True):
        if re.fullmatch('[a-f0-9]{32}',root.name) and len(records)<60:
            value=pending(kind,root)
            if value is not None:records.append(value)
    try:recovery.idle();ready=True
    except ValueError:ready=False
    active=[]
    for row in catalog.rows('jobs'):
        cfg=json.loads(row['config'])
        if row['status'] in {'queued','running'} and cfg.get('review',{}).get('recovery_schema')==recovery.SCHEMA:
            active.append({'job_id':row['id'],'state':row['status'],'capture_id':cfg.get('recovery_capture_id'),'kind':cfg.get('recovery_kind')})
    return {'records':records,'active_jobs':active[:5],'read_only':True,'recovery_available':ready,
            'reason':None if ready else 'Close native simulations before recovering retained frames'}


def release_exited():
    from explorer4 import lab_simulation
    from explorer4.lab_api import simulation_service
    for kind in ('individual','shared'):
        if kind in lab_simulation._reservations:lab_simulation.close(kind,simulation_service(kind),None)


def enqueue(jobs,body):
    recovery.idle();release_exited();info=describe(body.kind,body.capture_id)
    root=recovery.location(body.kind,body.capture_id)
    review={'recovery_schema':recovery.SCHEMA,'actor':body.actor}
    cfg={'kind':'sim_correction_import','spool':str(root),'review':review,'device':'cpu',
         'profile':info['profile'],'recovery_kind':body.kind,'recovery_capture_id':body.capture_id}
    with jobs.lock:
        matching=[row for row in catalog.rows('jobs') if row['status'] in {'queued','running'} and
                  json.loads(row['config']).get('spool')==str(root) and
                  json.loads(row['config']).get('review',{}).get('recovery_schema')==recovery.SCHEMA]
        ident=matching[0]['id'] if matching else jobs._insert(info['profile'],'dataset',cfg)
    return {'job_id':ident,'capture_id':body.capture_id,'kind':body.kind,'state':matching[0]['status'] if matching else 'queued',
            'supervisor':'Existing native Explorer Jobs','physical_commands':0,'training_started':False}


def job(jobs,ident):
    if not re.fullmatch('[a-f0-9]{32}',ident):raise ValueError('Invalid native recovery job')
    value=jobs.get(ident);cfg=json.loads(value['config'])
    if cfg.get('kind')!='sim_correction_import' or cfg.get('review',{}).get('recovery_schema')!=recovery.SCHEMA:
        raise ValueError('This is not a native capture recovery job')
    path=DATA/'jobs'/ident/'result.json';log=DATA/'logs'/(ident+'.log')
    result=json.loads(path.read_text()) if path.is_file() else None
    tail=None
    if value['status'] in {'failed','interrupted'} and log.is_file():
        with log.open('rb') as stream:stream.seek(max(0,log.stat().st_size-4000));tail=stream.read().decode(errors='replace')
    return {'job_id':ident,'state':value['status'],'error':value.get('error'),'log_tail':tail,'result':result,
            'capture_id':cfg['recovery_capture_id'],'kind':cfg['recovery_kind'],'read_only':True,'training_started':False}


def install(app,jobs):
    @app.get('/api/lab/simulation-recovery')
    def captures():return listing()

    @app.post('/api/lab/simulation-recovery')
    def recover(body:Recover):
        try:return enqueue(jobs,body)
        except (OSError,ValueError,PermissionError) as error:raise HTTPException(409,str(error)) from error

    @app.get('/api/lab/simulation-recovery/jobs/{ident}')
    def status(ident:str):
        try:return job(jobs,ident)
        except ValueError as error:raise HTTPException(404,str(error)) from error
