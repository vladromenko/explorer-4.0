"""Compact diagnostics from the existing world; no evaluator object poses or control owner."""
import time
import mujoco
from . import sensor_geometry as geometry

ROOTS={'so101':'base','rosmaster':'base_link','tank':'base'}


def context(worker):
    if hasattr(worker,'world'):
        value=worker.world
        robots={name:{'env':view.env,'prefix':name+'/'} for name,view in value.views.items()}
        return value.model,value.data,value.manifest,robots
    value=worker.env;name=value.profile.split('_')[0]
    if name not in ROOTS:raise ValueError('No diagnostic sensor contract for this simulation profile')
    return value.model,value.data,value.manifest,{name:{'env':value,'prefix':''}}


def descendants(model,root):
    ids={root}
    for index in range(root+1,model.nbody):
        if int(model.body_parentid[index]) in ids:ids.add(index)
    return ids


def robot(model,data,name,value):
    prefix=value['prefix'];root=prefix+ROOTS[name];ids=descendants(model,model.body(root).id)
    camera=prefix+value['env'].camera_name;imu_frame=prefix+{'tank':'imu_link','rosmaster':'imu_frame'}.get(name,'')
    imu=geometry.imu(model,data,imu_frame) if name!='so101' and mujoco.mj_name2id(model,mujoco.mjtObj.mjOBJ_BODY,imu_frame)>=0 else None
    return {'base_frame':root,'base':geometry.body(model,data,root),
        'joints':geometry.joints(model,data,prefix,ids),
        'body_frames':{model.body(i).name:{'translation_m':data.xpos[i].tolist(),
            'quaternion_xyzw':data.xquat[i][[1,2,3,0]].tolist()} for i in sorted(ids)},
        'pose_semantics':'Simulation ground truth for operator diagnostics; excluded from policy observations',
        'camera':{'name':camera,'projection':geometry.camera(model,data,camera,640,getattr(value['env'],'height',480))},
        'imu':{'frame':imu_frame,'observation':imu} if imu else None}


def state(worker):
    model,data,manifest,robots=context(worker)
    return {'schema':'explorer.sim-observation-state.v1','domain':'SIM','purpose':'operator_diagnostics',
        'world_id':worker.world_id,'timeline_id':worker.timeline_id,'simulation_time_ns':round(float(data.time)*1e9),
        'sampled_host_monotonic_ns':time.monotonic_ns(),'clock':'simulation_monotonic_ns',
        'native_capture_timestamp_offset_ns':1,
        'model_sha256':manifest['xml_sha256'],'physical_world_transform_verified':False,
        'robots':{name:robot(model,data,name,value) for name,value in robots.items()},
        'native_recording':recording(worker),
        'policy_observation_modified':False,'actuation_commands':0}


def recording(worker):
    capture=getattr(worker,'capture',None);shared=hasattr(worker,'world')
    return {'active':capture is not None,'group_episode_id':getattr(capture,'ident',None) if shared else None,
        'capture_id':getattr(capture,'ident',None) if not shared else None,
        'scope':'Native recording identity only; observations and evaluator data are unchanged'}
