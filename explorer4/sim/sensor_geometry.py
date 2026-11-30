"""Read-only MuJoCo observation geometry; no stepping, controls or hardware transport.

Camera frames follow REP-103 optical axes; joints stay in native radians/metres.
Planar rays use the upstream mj_multiRay visibility convention: zero-alpha geoms
are skipped, just as in the official mujoco_3d_lidar extension. These ideal rays
are not a model of glass, material scattering or a calibrated physical scanner.
"""
import math
import mujoco
import numpy as np


def quaternion(rotation):
    value=np.zeros(4);mujoco.mju_mat2Quat(value,np.ascontiguousarray(rotation).reshape(9))
    return value[[1,2,3,0]].tolist()


def camera(model,data,name,width,height):
    ident=model.camera(name).id;sensor=model.cam_sensorsize[ident];intrinsic=model.cam_intrinsic[ident]
    if width<=0 or height<=0:raise ValueError('Camera needs positive raster dimensions')
    if np.all(sensor>0):
        fx,fy=intrinsic[:2]*[width,height]/sensor
        cx,cy=np.array([width,height])*(.5-intrinsic[2:]/sensor)
    else:
        fy=height/(2*math.tan(math.radians(float(model.cam_fovy[ident]))/2));fx=fy;cx=width/2;cy=height/2
    rotation=data.cam_xmat[ident].reshape(3,3)@np.diag([1.,-1.,-1.])
    return {'width':int(width),'height':int(height),'k':[float(fx),0.,float(cx),0.,float(fy),float(cy),0.,0.,1.],
        'p':[float(fx),0.,float(cx),0.,0.,float(fy),float(cy),0.,0.,0.,1.,0.],
        'd':[],'distortion_model':'plumb_bob','lens_model':'ideal_native_pinhole_no_lens_distortion',
        'translation_m':data.cam_xpos[ident].tolist(),'quaternion_xyzw':quaternion(rotation),
        'axes':'REP103 optical: x right, y down, z forward','calibration':'exact_simulated_projection_not_physical_registration'}


def joints(model,data,prefix='',body_ids=None):
    ids=[i for i in range(model.njnt) if model.joint(i).name.startswith(prefix)
        and (body_ids is None or int(model.jnt_bodyid[i]) in body_ids)
        and int(model.jnt_type[i]) in (mujoco.mjtJoint.mjJNT_HINGE,mujoco.mjtJoint.mjJNT_SLIDE)]
    return {'names':[model.joint(i).name for i in ids],
        'position':[float(data.qpos[model.jnt_qposadr[i]]) for i in ids],
        'velocity':[float(data.qvel[model.jnt_dofadr[i]]) for i in ids],
        'units':['radian' if model.jnt_type[i]==mujoco.mjtJoint.mjJNT_HINGE else 'metre' for i in ids],
        'source':'native MjData joint coordinates; not raw physical servo degrees'}


def body(model,data,name):
    ident=model.body(name).id;velocity=np.zeros(6)
    mujoco.mj_objectVelocity(model,data,mujoco.mjtObj.mjOBJ_XBODY,ident,velocity,1)
    return {'translation_m':data.xpos[ident].tolist(),'quaternion_xyzw':data.xquat[ident][[1,2,3,0]].tolist(),
        'angular_velocity_rad_s':velocity[:3].tolist(),'linear_velocity_m_s':velocity[3:].tolist(),
        'twist_frame':'body_local','pose_frame':'simulation_world','source':'MuJoCo kinematics, not physical encoder feedback'}


def imu(model,data,name):
    ident=model.body(name).id;velocity=np.zeros(6);acceleration=np.zeros(6)
    mujoco.mj_rnePostConstraint(model,data)
    mujoco.mj_objectVelocity(model,data,mujoco.mjtObj.mjOBJ_XBODY,ident,velocity,1)
    mujoco.mj_objectAcceleration(model,data,mujoco.mjtObj.mjOBJ_XBODY,ident,acceleration,1)
    return {'angular_velocity_rad_s':velocity[:3].tolist(),'specific_force_m_s2':acceleration[3:].tolist(),
        'quaternion_xyzw':data.xquat[ident][[1,2,3,0]].tolist(),
        'frame':'body_local_at_original_URDF_IMU_origin','noise':'ideal ground truth; no measured physical bias/noise model',
        'mount_calibration':'original_model_mount_not_verified_on_physical_robot','included_in_policy_observation':False}


def planar_scan(model,data,name,*,count,angle_min,angle_increment,range_min,range_max):
    if not 2<=count<=2048 or not 0<=range_min<range_max<=100:raise ValueError('Invalid bounded virtual scan configuration')
    ident=model.body(name).id;rotation=data.xmat[ident].reshape(3,3)
    angles=angle_min+np.arange(count)*angle_increment
    vectors=np.ascontiguousarray(np.stack([np.cos(angles),np.sin(angles),np.zeros(count)],axis=1)@rotation.T)
    ranges=np.empty(count);geoms=np.empty(count,dtype=np.int32)
    mujoco.mj_multiRay(model,data,data.xpos[ident],vectors.reshape(-1),None,True,ident,geoms,ranges,None,count,range_max)
    valid=np.isfinite(ranges)&(ranges>=range_min)&(ranges<range_max)
    return {'ranges':np.where(valid,ranges,np.inf).astype(np.float32),'geom_ids':geoms,
        'translation_m':data.xpos[ident].tolist(),'quaternion_xyzw':data.xquat[ident][[1,2,3,0]].tolist(),
        'angle_min':float(angle_min),'angle_increment':float(angle_increment),'range_min':float(range_min),'range_max':float(range_max),
        'count':int(count),'layers':1,'native_api':'mj_multiRay','material_model':'ideal visibility-filtered native geometry; no calibrated scattering or noise'}
