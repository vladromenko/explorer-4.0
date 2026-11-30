"""ROS source admission is read-only and bound to one exact virtual world/timeline."""
import json,time,sys
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from explorer4.sim.ros_observer_source import Source
from explorer4.sim.ros_observer import Observer


def source():return Source('shared','a'*32,'b'*32)


def state():return {'schema':'explorer.sim-observation-state.v1','domain':'SIM','world_id':'a'*32,'timeline_id':'b'*32,'simulation_time_ns':0}


def test_source_paths_cannot_target_hardware_control_or_an_arbitrary_endpoint(monkeypatch):
    open_=Mock();monkeypatch.setattr('urllib.request.urlopen',open_)
    for path in ('/api/lab/record','/api/lab/stop','http://physical/api','/','/observations/packet?command=drive'):
        with pytest.raises(ValueError):source().get(path)
    open_.assert_not_called()


def test_state_read_requires_exact_context_and_keeps_zero_simulation_time(monkeypatch):
    value=source();monkeypatch.setattr(value,'get',lambda path:(200,json.dumps(state()).encode()))
    assert value.state()==state()


@pytest.mark.parametrize('patch',[{'domain':'REAL'},{'world_id':'c'*32},{'timeline_id':'d'*32},{'simulation_time_ns':-1},{'schema':'physical'}])
def test_reconnected_or_foreign_sources_cannot_become_the_previous_clock(patch):
    with pytest.raises(ValueError):source().validate({**state(),**patch},'explorer.sim-observation-state.v1')


def test_expired_camera_packet_is_not_restamped_as_current():
    value=source();packet={'meta':{'sampled_host_monotonic_ns':time.monotonic_ns()-2_000_000_000}}
    value.latest=packet;assert value.packet() is None;assert value.latest is packet


@pytest.mark.parametrize('robot,key',[('hardware','rgb'),('tank','cmd_vel'),('rosmaster','arm_goal'),('so101','servo_targets')])
def test_observer_cannot_publish_actuator_topics(robot,key):
    value=Observer.__new__(Observer);value.node=Mock()
    with pytest.raises(ValueError):value.emit(robot,key,object())
    value.node.create_publisher.assert_not_called()


def paused_observer(monkeypatch):
    clock=SimpleNamespace(clock=SimpleNamespace(sec=0,nanosec=0))
    monkeypatch.setitem(sys.modules,'rosgraph_msgs.msg',SimpleNamespace(Clock=lambda:clock))
    monkeypatch.setattr('explorer4.sim.ros_messages.transforms',lambda *_:[])
    for name in ('joint_state','odometry','imu'):
        monkeypatch.setattr('explorer4.sim.ros_messages.'+name,lambda *args:SimpleNamespace(source_ns=args[-1]))
    counts={'/tf':1};value=Observer.__new__(Observer)
    value.node=Mock();value.node.count_subscribers.side_effect=lambda topic:counts.get(topic,0)
    value.clock=Mock();value.tf=Mock();value.emit=Mock();value.root='test'
    value.source=SimpleNamespace(kind='individual');value.last_state=None;value.last_subscribers=-1;value.state_subscribers={};value.last_state_sent=0.
    snapshot={'simulation_time_ns':0,'robots':{'rosmaster':{'imu':{'source':'fixture'}}},'native_recording':{'active':False}}
    return value,counts,snapshot


def test_paused_late_state_subscriber_receives_state_without_needing_a_new_tf_subscriber(monkeypatch):
    value,counts,snapshot=paused_observer(monkeypatch);value.state(snapshot);value.emit.reset_mock();value.tf.reset_mock()
    counts['/homebrain_sim/individual/rosmaster/ground_truth/joint_states']=1
    value.state(snapshot)
    assert {row.args[1] for row in value.emit.call_args_list}=={'ground_truth/joint_states','ground_truth/odometry','imu'}
    value.tf.sendTransform.assert_called_once();assert value.last_state==0


def test_paused_unchanged_subscribers_do_not_continuously_republish_state(monkeypatch):
    value,counts,snapshot=paused_observer(monkeypatch);value.state(snapshot);value.emit.reset_mock();value.tf.reset_mock()
    value.state(snapshot);value.state(snapshot)
    value.emit.assert_not_called();value.tf.sendTransform.assert_not_called()
    assert value.clock.publish.call_count==3


def test_paused_state_heartbeat_covers_discovery_race_without_advancing_source_time(monkeypatch):
    now=[5.];monkeypatch.setattr('explorer4.sim.ros_observer.time.monotonic',lambda:now[0])
    value,counts,snapshot=paused_observer(monkeypatch);value.state(snapshot);value.emit.reset_mock();value.tf.reset_mock()
    now[0]+=1.;value.state(snapshot)
    assert {row.args[1] for row in value.emit.call_args_list}=={'ground_truth/joint_states','ground_truth/odometry','imu'}
    assert all(row.args[-1].source_ns==0 for row in value.emit.call_args_list)
    value.tf.sendTransform.assert_called_once();assert value.last_state==0
    value.emit.reset_mock();value.tf.reset_mock();value.state(snapshot)
    value.emit.assert_not_called();value.tf.sendTransform.assert_not_called()
