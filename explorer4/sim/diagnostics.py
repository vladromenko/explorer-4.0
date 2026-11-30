"""Privileged virtual base readback stays outside the policy observation tensor."""
from .mobile import MobileDock


def base_pose(env):
    source=getattr(env,'env',env)
    if not isinstance(source,MobileDock) and getattr(source,'mobile_arm_version',None)!=1:return None
    return {'source':'native_MjData_planar_joint_positions_and_velocities','frame':'agent_task_frame',
            'axes':['x','y','yaw'],'pose':source.data.qpos[:3].tolist(),
            'pose_units':['m','m','rad'],'velocity':source.data.qvel[:3].tolist(),
            'velocity_units':['m/s','m/s','rad/s'],'simulation_time_s':float(source.data.time),
            'privileged_validation_only':True,'included_in_policy_observation':False}
