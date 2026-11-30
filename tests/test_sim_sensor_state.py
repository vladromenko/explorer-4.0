"""Native model snapshots preserve state and keep spectator/evaluator objects out of TF."""
from types import SimpleNamespace
import mujoco
import numpy as np
from explorer4.sim import sensor_state


def fixture_worker():
    xml='<mujoco><worldbody><body name="base"><joint name="joint" type="hinge"/><geom type="sphere" size=".1"/><body name="link" pos="0 0 .2"><geom type="sphere" size=".05"/><camera name="wrist"/></body></body><body name="evaluator_target" pos="1 0 0"><joint name="hidden" type="hinge"/><geom type="sphere" size=".1"/></body></worldbody></mujoco>'
    m=mujoco.MjModel.from_xml_string(xml);d=mujoco.MjData(m);mujoco.mj_forward(m,d)
    env=SimpleNamespace(profile='so101_pick_place_sim',model=m,data=d,manifest={'xml_sha256':'source'},camera_name='wrist')
    return SimpleNamespace(env=env,world_id='a'*32,timeline_id='b'*32)


def test_state_comes_from_same_world_clock_without_advancing_or_claiming_control():
    worker=fixture_worker();worker.env.data.time=1.25;before=worker.env.data.qpos.copy()
    value=sensor_state.state(worker)
    assert value['simulation_time_ns']==1_250_000_000 and value['world_id']==worker.world_id
    assert value['domain']=='SIM' and value['actuation_commands']==0 and not value['policy_observation_modified']
    assert np.array_equal(worker.env.data.qpos,before) and not hasattr(worker,'lease')


def test_only_robot_descendants_are_published_not_hidden_evaluator_object_poses():
    value=sensor_state.state(fixture_worker());robot=value['robots']['so101']
    assert set(robot['body_frames'])=={'base','link'}
    assert robot['joints']['names']==['joint'] and 'hidden' not in str(value)
    assert 'evaluator_target' not in str(value) and 'source_assets' not in value


def test_world_and_timeline_identity_survive_reset_without_reusing_the_old_clock():
    worker=fixture_worker();first=sensor_state.state(worker);worker.timeline_id='c'*32
    second=sensor_state.state(worker);assert first['world_id']==second['world_id']
    assert first['timeline_id']!=second['timeline_id'] and first['simulation_time_ns']==second['simulation_time_ns']==0


def test_recording_identity_does_not_invent_an_actor_outcome_or_evaluator_state():
    worker=fixture_worker();worker.capture=SimpleNamespace(ident='c'*32)
    value=sensor_state.state(worker)['native_recording']
    assert value['active'] and value['capture_id']=='c'*32 and value['group_episode_id'] is None
    assert 'actor' not in value and 'outcome' not in value
    worker.capture=None;assert sensor_state.state(worker)['native_recording']['active'] is False
