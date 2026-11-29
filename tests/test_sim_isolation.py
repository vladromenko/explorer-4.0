"""Real-service and device attempts fail before Python initiates their I/O."""
import pytest
from explorer4.sim.isolation import TransportGuard,environment


@pytest.mark.parametrize('event,address',[
    ('socket.connect',('127.0.0.1',8020)),('socket.connect',('127.0.0.1',8030)),
    ('socket.connect',('192.168.0.30',8080)),('socket.bind',('0.0.0.0',8032)),
    ('socket.connect','/run/physical-control.sock')])
def test_physical_routes_are_outside_the_simulation_transport_allowlist(event,address):
    guard=TransportGuard((8032,8036))
    with pytest.raises(PermissionError):guard(event,(object(),address))


@pytest.mark.parametrize('path',['/dev/ttyUSB0','/dev/serial/by-id/robot','/dev/video0','/dev/hidraw0','/dev/bus/usb/001/001'])
def test_device_owners_cannot_be_opened_by_a_simulation_worker(path):
    with pytest.raises(PermissionError):TransportGuard((8032,8036))('open',(path,'rb',0))


def test_rendering_files_and_loopback_viewer_stay_available_and_ros_is_separate():
    guard=TransportGuard((8032,8036));guard('socket.connect',(object(),('127.0.0.1',8036)))
    guard('socket.bind',(object(),('127.0.0.1',8032)));guard('open',('/dev/nvidia0','rb',0))
    env=environment('explorer4.sim.worker')
    assert env['ROS_DOMAIN_ID']=='74' and env['ROS_NAMESPACE']=='/homebrain_sim/individual'
    assert env['EXPLORER4_CONTROL_BACKEND']=='simulation'
