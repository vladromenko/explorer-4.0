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


def active_channels(payload):
    if 'active_channels' not in payload:return None
    value=payload['active_channels'];target=payload.get('target')
    if not isinstance(target,list):raise ValueError('Active simulation channels require an explicit target vector')
    size=len(target)
    if not isinstance(value,list) or len(value)>size or any(type(index) is not int or not 0<=index<size for index in value):
        raise ValueError('Invalid active simulation input channels')
    if len(set(value))!=len(value):raise ValueError('Duplicate active simulation input channel')
    return list(value)


def released_target(env,channels):
    """Latch inactive goals; clear an actively held arm target at its measured release pose."""
    measured=env.neutral_action()
    if channels is None or len(measured) not in {6,9}:return measured
    if not hasattr(env,'pending') or not hasattr(env,'from_radians'):return measured
    offset=3 if getattr(env,'mobile_arm_version',None)==1 else 0
    arm=env.from_radians(env.pending[offset:]).tolist()
    result=[0.,0.,0.]+arm if offset else arm
    for index in channels:
        if offset<=index<len(result):result[index]=measured[index]
    return result
