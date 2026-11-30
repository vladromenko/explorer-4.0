"""Read-only shared group receipts; every stream remains a native catalog episode."""
import json
import re
from fastapi import HTTPException
from explorer4.paths import DATA
from explorer4.episode_playback import receipt


def group(ident):
    if not re.fullmatch('[a-f0-9]{32}',ident):raise HTTPException(404)
    root=DATA/'datasets/sim/groups';path=root/(ident+'.json')
    if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):raise HTTPException(404)
    value=json.loads(path.read_text())
    if value.get('schema')!='native.shared.capture.v1' or value.get('group_episode_id')!=ident:
        raise HTTPException(409,'Shared group identity mismatch')
    if value.get('state')!='saved' or value.get('readback')!='PASS':raise HTTPException(409,'Shared native save is incomplete')
    if value.get('fps')!=20 or value.get('frames',0)<1 or value.get('training_eligible') is not False:
        raise HTTPException(409,'Shared capture rate/eligibility contract requires review')
    if set(value.get('native_episodes',{}))!={'so101','rosmaster','tank'}:raise HTTPException(409,'Shared robot stream is absent')
    for name,native_id in value['native_episodes'].items():
        stream=receipt(native_id);hardware=stream['provenance']['hardware']
        if (stream['validation'].get('readback')!='PASS' or stream['provenance'].get('domain')!='sim' or
            hardware.get('shared_world_episode_id')!=ident or hardware.get('timeline_id')!=value['timeline_id'] or
            hardware.get('simulation_world_id')!=value['simulation_world_id'] or stream['episode']['frames']!=value['frames'] or
            stream['provenance']['profile']['fps']!=value['fps'] or hardware.get('fixed_robot_camera')!=value['agents'][name]['camera']):
            raise HTTPException(409,'Shared native stream identity/clock/camera mismatch: '+name)
    return {**value,'read_only':True}


def catalog():
    root=DATA/'datasets/sim/groups';records=[]
    for path in sorted(root.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:60]:
        if re.fullmatch('[a-f0-9]{32}',path.stem):
            try:value=group(path.stem)
            except (HTTPException,OSError,ValueError,KeyError) as error:
                value={'group_episode_id':path.stem,'state':'needs_review','reason':str(getattr(error,'detail',error))}
            records.append(value)
    return {'records':records,'read_only':True}


def install(app):
    @app.get('/api/lab/shared-episodes')
    def groups():return catalog()

    @app.get('/api/lab/shared-episodes/{ident}')
    def saved_group(ident:str):return group(ident)
