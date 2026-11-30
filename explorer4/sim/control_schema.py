"""Named input layout is separate from immutable historical recording contracts."""


def schema(cfg):
    result={key:cfg.get(key) for key in ('channels','units','state_channels','state_units')}
    if cfg.get('control_layout'):
        result['layout']=cfg['control_layout']
    elif len(cfg.get('channels',[]))==6:
        result['layout']={'kind':'arm','base_channels':[],'arm_channels':list(range(6)),
            'gripper_channel':5,'gripper_open_sign':-1 if cfg.get('robot')=='rosmaster' else 1}
    else:result['layout']={'kind':'base','base_channels':list(range(len(cfg.get('channels',[])))),'arm_channels':[]}
    return result


def response_kind(profile):
    return {'tank_dock_sim':'previous_command_estimate_no_wheel_feedback',
            'rosmaster_dock_sim':'simulated_base_velocity',
            'rosmaster_mobile_arm_v1_sim':'simulated_base_velocity_and_joint_position'}.get(profile,'simulated_joint_position')


def controller(env):
    if getattr(env,'mobile_arm_version',None)==1:
        return {'name':'existing_planar_force_and_native_position_lag','lag_s':env.lag_s,
            'base_lag_s':env.base_lag_s,'base_slip':env.slip,'delay_frames':1,'dynamics_calibrated':False}
    return {'name':'native_position_lag' if 'pick_place' in env.profile else 'planar_force_velocity_controller',
            'lag_s':env.lag_s,'delay_frames':1}
