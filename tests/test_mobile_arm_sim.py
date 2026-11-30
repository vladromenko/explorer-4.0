"""Real MuJoCo state/force checks for the versioned virtual mobile+arm contract."""
import numpy as np
import pytest
from explorer4.sim.mobile_arm import RosmasterMobileArm
from explorer4.sim.models import rosmaster_arm_model


@pytest.fixture
def env():
    value=RosmasterMobileArm()
    for _ in range(15):value.step(value.neutral_action())
    yield value
    value.close()


@pytest.mark.parametrize('axis,direction',[(0,1),(0,-1),(1,1),(1,-1),(2,1),(2,-1)])
def test_existing_force_servo_moves_each_base_axis_in_the_commanded_direction(env,axis,direction):
    before=env.data.qpos[:3].copy();action=env.neutral_action();action[axis]=direction*(.15 if axis==2 else .08)
    for _ in range(15):env.step(action)
    delta=env.data.qpos[:3]-before
    assert delta[axis]*direction>(.02 if axis==2 else .01)
    assert env.observation()['state'][axis]*direction>0
    assert np.all(np.abs(env.data.ctrl[:3])<=np.array([20.,20.,4.]))
    assert np.isfinite(env.data.qpos).all()


@pytest.mark.parametrize('joint',range(6))
def test_arm_joint_and_gripper_follow_both_directions_with_existing_servo_limits(env,joint):
    channel=joint+3
    for direction in (1,-1):
        before=float(env.observation()['state'][channel]);action=env.neutral_action()
        action[channel]=np.clip(before+direction*1.5,env.action_space.low[channel],env.action_space.high[channel])
        for _ in range(18):env.step(action)
        after=float(env.observation()['state'][channel])
        assert (after-before)*direction>.05,(joint,direction,before,after)
        assert np.all(np.abs(env.data.actuator_force[3:])<=3.+1e-9)


def test_simultaneous_base_and_arm_input_uses_the_same_integrated_state(env):
    before=env.observation()['state'].copy();x=float(env.data.qpos[0]);action=env.neutral_action()
    action[0]=.06;action[3]+=1.5;action[8]+=1.5
    for _ in range(18):env.step(action)
    after=env.observation()['state']
    assert env.data.qpos[0]-x>.02 and after[3]-before[3]>.5 and after[8]-before[8]>.1
    assert np.shares_memory(env.base.data.ctrl,env.data.ctrl)
    assert np.shares_memory(env.arm.data.ctrl,env.data.ctrl)
    assert env.model.nu==9 and env.data.time==pytest.approx(env.steps/env.fps)


def test_release_zeroes_base_target_and_latches_measured_arm_without_future_windup(env):
    action=env.neutral_action();action[0]=.08;action[3]+=1.5
    for _ in range(12):env.step(action)
    hold=env.neutral_action();expected=env.prepare_action(hold)
    for _ in range(30):env.step(hold)
    assert np.array_equal(env.pending,expected) and np.allclose(env.filtered,expected,atol=1e-5)
    assert np.linalg.norm(env.data.qvel[:3])<.001
    assert np.array_equal(np.asarray(hold[:3]),np.zeros(3))


def test_snapshot_replays_same_base_arm_dynamics_after_control_views_are_rebound(env):
    action=env.neutral_action();action[1]=.05;action[4]+=1.
    for _ in range(6):env.step(action)
    saved=env.snapshot();expected=[]
    for _ in range(8):env.step(action);expected.append(env.data.qpos.copy())
    env.base_lag_s=9.;env.slip=.1;env.restore(saved)
    observed=[]
    for _ in range(8):env.step(action);observed.append(env.data.qpos.copy())
    assert np.allclose(observed,expected,atol=1e-12,rtol=0)


def test_versioned_model_keeps_historical_arm_geometry_hash_and_limits():
    xml,source=rosmaster_arm_model()
    with RosmasterMobileArm() as env:
        assert env.manifest['source_model_sha256']==source['xml_sha256']
        assert env.manifest['xml_sha256']!=source['xml_sha256']
        assert np.array_equal(env.model.actuator_forcerange[3:],np.tile([-3.,3.],(6,1)))
        assert env.profile=='rosmaster_mobile_arm_v1_sim'
        assert env.action_space.shape==env.observation_space['state'].shape==(9,)
        assert env.neutral_action()[8]==30. and env.gripper_is_open()


def test_versioned_shared_world_integrates_mobile_base_arm_and_all_peer_robots():
    from explorer4.sim.fleet import FleetWorld,PROFILES
    world=FleetWorld(layout='mobile_arm_v1')
    try:
        view=world.views['rosmaster'];env=view.env
        assert env.profile=='rosmaster_mobile_arm_v1_sim' and PROFILES['rosmaster']=='rosmaster_pick_place_sim'
        assert world.profile=='fleet_lab_mobile_arm_v1' and not world.can_demonstrate()
        action=env.neutral_action();action[0]=.06;action[3]+=1.5;action[8]+=1.5
        before=env.observation()['state'].copy();x=float(env.data.qpos[0])
        for _ in range(22):world.step({'rosmaster':action},ignore_task_boundaries=True)
        after=env.observation()['state']
        assert env.data.qpos[0]-x>.02 and after[3]-before[3]>.5 and after[8]-before[8]>.1
        assert np.array_equal(world.data.qpos[view.q[:14]],env.data.qpos[:14])
        assert world.data.time==pytest.approx(env.data.time)
        world.stop();assert np.array_equal(env.pending[:3],np.zeros(3))
        assert np.allclose(env.pending[3:],env.data.qpos[3:9],atol=.002)
        assert world.views['so101'].env.profile=='so101_pick_place_sim'
        assert world.views['tank'].env.profile=='tank_dock_sim'
    finally:world.close()


def test_repeated_base_only_pulses_preserve_inactive_arm_goals(env):
    from explorer4.sim.control_schema import released_target
    latched=env.from_radians(env.pending[3:]).copy()
    for pulse in range(8):
        target=np.r_[[.04 if pulse%2 else -.04,0.,0.],latched]
        for _ in range(8):env.step(target)
        hold=released_target(env,[0]);env.pending=env.prepare_action(hold);env.filtered=env.pending.copy()
        for _ in range(8):env.step(hold)
        assert np.allclose(hold[3:],latched,atol=1e-12,rtol=0)
    assert abs(env.observation()['state'][4]-latched[1])<.3


def test_release_discards_only_the_actively_held_arm_target(env):
    from explorer4.sim.control_schema import released_target
    old=env.neutral_action();old[3]+=2.;old[4]+=1.
    env.pending=env.prepare_action(old)
    measured=env.neutral_action();hold=released_target(env,[3])
    assert hold[3]==measured[3] and abs(hold[4]-old[4])<1e-12
    assert hold[:3]==[0.,0.,0.] and hold[3]!=old[3]
