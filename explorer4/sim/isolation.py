"""Interactive workers use virtual actuators and loopback-only Python transports."""
import os
import sys

ACTIVE=None


def environment(module):
    kind='shared' if module.endswith('.fleet_worker') else 'individual'
    return {'ROS_DOMAIN_ID':'74','ROS_LOCALHOST_ONLY':'1','ROS_AUTOMATIC_DISCOVERY_RANGE':'LOCALHOST',
            'ROS_NAMESPACE':'/homebrain_sim/'+kind,'EXPLORER4_CONTROL_BACKEND':'simulation'}


class TransportGuard:
    def __init__(self,ports):self.ports=set(ports)

    def __call__(self,event,args):
        if event=='open' and isinstance(args[0],(str,bytes)):
            path=os.fsdecode(args[0])
            if path.startswith(('/dev/tty','/dev/serial','/dev/video','/dev/hidraw','/dev/bus/usb')):
                raise PermissionError('Simulation cannot open physical robot or camera devices')
        if event in {'socket.connect','socket.bind'}:
            address=args[1]
            if not isinstance(address,tuple) or address[0] not in {'127.0.0.1','::1','localhost'}:
                raise PermissionError('Simulation transport is loopback only')
            if event=='socket.connect' and address[1] not in self.ports:
                raise PermissionError('Simulation cannot connect to physical services')


def install(api_port,viewer_port,module):
    global ACTIVE
    os.environ.update(environment(module))
    if ACTIVE is None:
        ACTIVE=TransportGuard((api_port,viewer_port));sys.addaudithook(ACTIVE)


def policy():
    from .factory import ENVIRONMENTS
    return {'backend':'simulation','physical_actuators':[],'virtual_profile_allowlist':list(ENVIRONMENTS),
            'ros_domain':74,'ros_namespace':os.environ.get('ROS_NAMESPACE'),
            'python_transport_guard_active':ACTIVE is not None,'guard_scope':'Python device-open and socket audit events'}
