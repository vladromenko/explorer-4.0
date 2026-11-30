"""ROS source admission is read-only and bound to one exact virtual world/timeline."""
import json,time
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
