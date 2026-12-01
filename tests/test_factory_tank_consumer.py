"""Actual factory transport reply through the actual native TankSource consumer."""
import importlib.util
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from explorer4 import tank

STAGE = Path(__file__).resolve().parents[1] / 'agents' / 'tank'


def factory_transport(monkeypatch):
    spec=importlib.util.spec_from_file_location('reviewed_factory_manual',STAGE/'factory_manual.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    class Twist:
        def __init__(self):
            self.linear=SimpleNamespace(x=0.,y=0.,z=0.)
            self.angular=SimpleNamespace(x=0.,y=0.,z=0.)
    messages=[]
    publisher=SimpleNamespace(get_subscription_count=lambda:1,
        publish=lambda msg:messages.append(msg),wait_for_all_acked=lambda timeout:True)
    node=SimpleNamespace(create_publisher=lambda *args:publisher)
    duration=SimpleNamespace(Duration=lambda **kwargs:kwargs)
    monkeypatch.setitem(sys.modules,'rclpy.duration',duration)
    return module.FactoryManual(node,Twist),messages


def source_for_response(monkeypatch,response):
    requests=[]
    def route(request):
        requests.append(request)
        return httpx.Response(200,json=response)
    http=httpx.Client(base_url='http://actual-consumer.test',transport=httpx.MockTransport(route))
    monkeypatch.setattr(tank,'client',lambda:http)
    source=tank.TankSource(SimpleNamespace())
    source.lease='native-test-lease'
    return source,requests


def test_real_factory_zero_reply_has_no_motor_or_serial_claim(monkeypatch):
    factory,messages=factory_transport(monkeypatch)
    reply=factory.command(0.,0.)
    assert 'motor_targets_rps' not in reply
    source,requests=source_for_response(monkeypatch,reply)
    result=source.send([0.,0.])
    assert result['action']==[0.,0.]
    assert result['motor_targets_rps'] is None
    assert result['robot_serial_send_start_ns'] is None
    assert result['robot_serial_send_end_ns'] is None
    assert result['robot_transport_send_start_ns']==reply['send_start_ns']
    assert result['robot_transport_send_end_ns']==reply['send_end_ns']
    assert result['robot_control_transport']=='factory_ros_cmd_vel'
    assert result['robot_control_topic']=='/cmd_vel'
    assert not result['action_acknowledged']
    assert result['dds_transport_acknowledged'] is True
    assert len(messages)==1 and len(requests)==1


def test_original_serial_response_preserves_motor_fields(monkeypatch):
    now=time.monotonic_ns()
    reply={'action':[0.,0.],'send_start_ns':now,'send_end_ns':now+1,
           'motor_targets_rps':[0.,0.,0.,0.]}
    source,_=source_for_response(monkeypatch,reply)
    result=source.send([0.,0.])
    assert result['motor_targets_rps']==[0.,0.,0.,0.]
    assert result['robot_serial_send_start_ns']==now
    assert result['robot_serial_send_end_ns']==now+1
    assert result['robot_control_transport']=='native_driver'


def test_unknown_response_does_not_silently_hide_missing_targets(monkeypatch):
    reply={'action':[0.,0.],'send_start_ns':1,'send_end_ns':2}
    source,_=source_for_response(monkeypatch,reply)
    with pytest.raises(KeyError,match='motor_targets_rps'):
        source.send([0.,0.])
