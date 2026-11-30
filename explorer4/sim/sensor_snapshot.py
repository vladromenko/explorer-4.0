"""Snapshot existing robot cameras on the physics/render thread; encode elsewhere.

This diagnostic observation pack is capped separately from native episode cameras.
It never adds a depth camera to monocular SO101 or a volumetric lidar.
"""
from . import sensor_geometry as geometry,sensor_state

# Exact source frames and representative angular grids, not calibrated optical scattering.
# Tank source revolution length/first angle can vary; parameters are a versioned sample.
SCANS={'tank':[('scan','lidar_frame',449,.013264140114188194,.013995823450386524,.05)],
       'rosmaster':[('scan','laser0_frame',666,0.,.009434211999177933,.02),
                    ('scan_rear','laser1_frame',666,0.,.009434211999177933,.02)]}


def depth(renderer,model,data,camera):
    renderer.enable_depth_rendering()
    try:
        renderer.update_scene(data,camera=camera)
        return renderer.render().copy()
    finally:renderer.disable_depth_rendering()


def images(worker,name,value):
    if hasattr(worker,'world'):
        rgb=worker.world.render(name);renderer=worker.world.agent_renderers[name]
        model,data=worker.world.model,worker.world.data
    else:
        rgb=worker.env.render();renderer=worker.env.renderer;model,data=worker.env.model,worker.env.data
    camera=value['prefix']+value['env'].camera_name
    arrays={name+'__rgb':rgb}
    if name in ('tank','rosmaster'):arrays[name+'__depth']=depth(renderer,model,data,camera)
    return arrays


def sample(worker):
    model,data,_,robots=sensor_state.context(worker);meta=sensor_state.state(worker);arrays={}
    meta.update(schema='explorer.sim-observation-packet.v1',camera_sampling='same current MjData for all robot frames',
        scan_sampling='ideal instantaneous planar rays; physical rolling-scan acquisition is not modelled',
        diagnostic_max_wall_hz=2,noise_calibration='unidentified; ideal native model observations')
    for name,value in robots.items():
        arrays.update(images(worker,name,value));streams={}
        for key,frame,count,minimum,step,near in SCANS.get(name,[]):
            info=geometry.planar_scan(model,data,value['prefix']+frame,count=count,angle_min=minimum,
                angle_increment=step,range_min=near,range_max=12)
            arrays[name+'__'+key]=info.pop('ranges');info.pop('geom_ids')
            streams[key]={**info,'frame':value['prefix']+frame,'time_increment':0.,'units':'metres',
                'mount_calibration':'original URDF pose, unverified on physical robot','angular_grid':'representative source sample, not a fixed hardware beam-count claim'}
        meta['robots'][name]['scans']=streams
    return meta,arrays


