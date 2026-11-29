"""Charging policy contracts using inert callbacks/transports only; no device construction."""
import ast
import asyncio
import json
from pathlib import Path
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi import Request
from fastapi.responses import Response
from fastapi.testclient import TestClient

from explorer4 import fleet_config, local_work
from agents.rosmaster import charging_policy
from agents.tank.motion_permission import charging_status, require_motion_permission

ROOT=Path(__file__).resolve().parents[1]
REASON='Charging: physical motion inhibited; explicit release requires charging cables removed.'


@pytest.fixture(autouse=True)
def no_physical_effects(monkeypatch):
    import socket
    import subprocess
    from explorer4 import catalog
    def denied(*args,**kwargs):raise AssertionError('Charging fixtures cannot open devices or outgoing connections')
    monkeypatch.setattr(socket.socket,'connect',denied)
    monkeypatch.setattr(subprocess,'Popen',denied)
    monkeypatch.setattr(catalog,'event',lambda *args,**kwargs:None)
    try:import serial
    except ImportError:serial=None
    if serial is not None:monkeypatch.setattr(serial,'Serial',denied)


@pytest.fixture
def fleet(tmp_path,monkeypatch):
    from explorer4.permission_migration import migrate
    migrate(tmp_path)
    monkeypatch.setattr(fleet_config,'DATA',tmp_path)
    monkeypatch.setattr(local_work,'DATA',tmp_path)
    return tmp_path


def write_policy(root,state):
    (root/'config').mkdir(exist_ok=True)
    (root/'config/agent.json').write_text(json.dumps({'motion_state':state}))
    (root/'config.json').write_text(json.dumps({'motion_state':state}))


@pytest.mark.parametrize('value',[None,False,'invalid','charging',1,{},[]])
def test_native_missing_invalid_and_charging_policies_fail_closed(tmp_path,value):
    assert not charging_status(tmp_path)['motion_allowed']
    assert not charging_policy.status(tmp_path)['motion_allowed']
    write_policy(tmp_path,value)
    for read,require in [(charging_status,require_motion_permission),(charging_policy.status,charging_policy.require_motion)]:
        assert read(tmp_path)['state']=='charging'
        with pytest.raises(PermissionError,match='Charging'):require(tmp_path)


def test_motion_policy_is_persistent_and_independent_of_read_admission(fleet):
    for robot in ('tank','rosmaster'):
        assert fleet_config.robot_allowed(robot,fleet)[0]
        assert not fleet_config.motion_policy(robot,fleet)['motion_allowed']
        fleet_config.update_robot(robot,enabled=False,root=fleet)
        fleet_config.update_robot(robot,enabled=True,root=fleet)
        assert not fleet_config.motion_policy(robot,fleet)['motion_allowed']
        fleet_config.update_robot(robot,motion_state='released',root=fleet)
        assert fleet_config.motion_policy(robot,fleet)['motion_allowed']
        fleet_config.update_robot(robot,motion_state='charging',root=fleet)
        assert fleet_config.load(fleet)['robots'][robot]['motion_state']=='charging'


def test_native_malformed_config_fails_closed_without_initialization(tmp_path):
    write_policy(tmp_path,'released')
    for content in ('[]','null','{bad json'):
        (tmp_path/'config.json').write_text(content)
        (tmp_path/'config/agent.json').write_text(content)
        assert not charging_status(tmp_path)['motion_allowed']
        assert not charging_policy.status(tmp_path)['motion_allowed']


def test_read_only_policy_api_does_not_enable_or_start_anything(fleet):
    from fastapi import FastAPI
    from explorer4.lab_api import install_motion_policy
    app=FastAPI();install_motion_policy(app)
    value=TestClient(app).get('/api/lab/motion-policy').json()
    assert value['contract_version']=='homebrain.motion-policy.v1'
    assert all(row['state']=='charging' and not row['motion_allowed'] for row in value['robots'].values())
    assert fleet_config.robot_allowed('tank',fleet)[0]


def test_normal_mobile_recorders_are_rejected_before_writer_or_handoff(fleet):
    from explorer4.lab_api import Bridge,Start
    from explorer4.rosmaster_session import require_recording_start
    source=SimpleNamespace(start=Mock(),thread=None)
    bridge=Bridge(SimpleNamespace(),source)
    with pytest.raises(PermissionError,match='Charging'):
        asyncio.run(bridge.start(Start(owner='old-browser',profile='tank_dock',scene='fixture',expected_generation=0)))
    with pytest.raises(PermissionError,match='Charging'):
        require_recording_start('rosmaster_pick_place','fixture','demonstration',None,False)
    source.start.assert_not_called()


def test_cached_http_transport_rereads_policy_and_does_not_queue_motion(fleet):
    calls=[];revoked=[]
    handler=lambda request:calls.append((request.method,request.url.path)) or httpx.Response(200,json={})
    hook=local_work.request_guard('tank',lambda:revoked.append('cleared'))
    with httpx.Client(base_url='http://fixture',transport=httpx.MockTransport(handler),event_hooks={'request':[hook]}) as client:
        client.get('/health');client.post('/stop')
        for endpoint in ('/session','/command','/preset','/pan-tilt','/calibration'):
            with pytest.raises(httpx.ConnectError,match='Charging'):client.post(endpoint,json={'old_target':1})
        fleet_config.update_robot('tank',motion_state='released',root=fleet)
        assert calls==[('GET','/health'),('POST','/stop')]
        client.post('/session',json={'explicit_new_start':True})
    assert revoked==['cleared']*5 and calls[-1]==('POST','/session')


@pytest.mark.parametrize('healthy',[True,False])
def test_ros_health_failure_cannot_start_agent_while_charging(fleet,healthy):
    request=Mock(return_value={}) if healthy else Mock(side_effect=httpx.ConnectError('offline fixture'))
    process=Mock(side_effect=AssertionError('Must not start an onboard service'))
    namespace={'__package__':'explorer4','request':request,'httpx':httpx,'DATA':fleet,
        'json':json,'Path':Path,'subprocess':SimpleNamespace(run=process)}
    exec(function('explorer4/rosmaster_control.py','ensure_agent'),namespace)
    if healthy:assert namespace['ensure_agent']() is False
    else:
        with pytest.raises(PermissionError,match='Charging'):namespace['ensure_agent']()
    request.assert_called_once_with('/health');process.assert_not_called()


def test_ros_recovery_keeps_existing_start_path_only_after_explicit_release(fleet):
    fleet_config.update_robot('rosmaster',motion_state='released',root=fleet)
    (fleet/'configs/rosmaster-agent.json').write_text('{"host":"fixture","ssh_user":"fixture"}')
    request=Mock(side_effect=[httpx.ConnectError('offline fixture'),{}])
    process=Mock(return_value=SimpleNamespace(returncode=0,stderr=''))
    namespace={'__package__':'explorer4','request':request,'httpx':httpx,'DATA':fleet,'json':json,'Path':Path,
        'subprocess':SimpleNamespace(run=process),'time':SimpleNamespace(monotonic=lambda:10.)}
    exec(function('explorer4/rosmaster_control.py','ensure_agent'),namespace)
    assert namespace['ensure_agent']() is True
    assert process.call_args.args[0][-1]=='systemctl --user start explorer3-rosmaster-agent.service'
    assert request.call_count==2


def test_tank_recovery_handoff_cannot_start_or_restore_owners_while_charging(fleet,monkeypatch):
    from explorer4 import tank_handoff
    process=Mock(return_value=SimpleNamespace(returncode=0,stdout='{}'))
    monkeypatch.setattr(tank_handoff.subprocess,'run',process)
    for action in ('enter','restore'):
        with pytest.raises(PermissionError,match='Charging'):tank_handoff.invoke(action)
    process.assert_not_called()
    assert tank_handoff.invoke('status')=={}
    assert process.call_count==1


def test_charging_clears_tank_held_inputs_and_requires_new_acquire(fleet):
    from explorer4.control import Control
    control=Control();control.robot='tank'
    with pytest.raises(PermissionError,match='Charging'):control.acquire('old-browser')
    control.base_keys={'up'};control.base_inputs={'old':'up'}
    assert control.base_action()==[0.,0.] and not control.base_inputs
    fleet_config.update_robot('tank',motion_state='released',root=fleet)
    assert control.base_action()==[0.,0.] and control.owner is None


def function(path,name):
    tree=ast.parse((ROOT/path).read_text())
    node=next(node for node in ast.walk(tree) if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name==name)
    node.decorator_list=[]
    return compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec')


@pytest.mark.parametrize('robot',['tank','rosmaster'])
def test_agent_guard_preserves_get_and_stop_and_denies_every_other_write(tmp_path,robot):
    write_policy(tmp_path,'charging');stops=[];passed=[]
    owner=SimpleNamespace(stop=lambda reason:stops.append(reason))
    namespace={'Request':Request,'Response':Response,'ROOT':tmp_path,'runtime':owner,'hardware':owner,
        'charging_status':charging_status if robot=='tank' else charging_policy.status,
        'hmac':__import__('hmac'),'CONFIG':{'allowed_clients':['fixture'],'token':'fixture'},
        'config':lambda:{'homebrain':'fixture','token':'fixture'}}
    name='guard' if robot=='tank' else 'authenticate'
    exec(function(Path('agents')/robot/'agent.py',name),namespace)
    async def next_handler(request):passed.append(request.url.path);return Response(status_code=204)
    def request(method,path):
        return SimpleNamespace(client=SimpleNamespace(host='fixture'),headers={'X-Explorer-Token':'fixture'},
            method=method,url=SimpleNamespace(path=path))
    for method,path in [('GET','/health'),('GET','/frame.jpg'),('POST','/stop')]:
        assert asyncio.run(namespace[name](request(method,path),next_handler)).status_code==204
    for path in ('/session','/acquire','/command','/preset','/mirror_config','/homing','/calibrate','/pan-tilt','/restore','/console8090'):
        response=asyncio.run(namespace[name](request('POST',path),next_handler))
        assert response.status_code==409
    assert passed==['/health','/frame.jpg','/stop'] and len(stops)==10
    write_policy(tmp_path,'released')
    assert passed==['/health','/frame.jpg','/stop']


def test_tank_final_serial_guard_rejects_drive_servo_and_initialization_but_preserves_neutral(tmp_path):
    from agents.tank.serial_guard import CheckedSerial
    sent=[];journal=SimpleNamespace(emit=lambda value:True)
    port=SimpleNamespace(write=lambda packet:sent.append(packet) or len(packet),out_waiting=0)
    serial=CheckedSerial(port,journal,motion_check=lambda:require_motion_permission(tmp_path))
    neutral=bytes.fromhex('aa5503160104000000000001000000000200000000030000000007')
    drive=bytes.fromhex('aa550316010400af4cd9be01af4cd9be02af4cd93e03af4cd93e98')
    for packet in (drive,b'PWM-servo-target',b'bus-servo-calibration',b'motor-settings'):
        with pytest.raises(PermissionError,match='Charging'):serial.write(packet)
    assert serial.write(neutral)==27 and sent==[neutral]
    write_policy(tmp_path,'released')
    assert sent==[neutral]


def test_startup_rejects_before_native_driver_or_ros_serial_construction(tmp_path):
    write_policy(tmp_path,'charging')
    for path,namespace,owner in [
        ('agents/tank/native_client.py',{'ROOT':tmp_path,'require_motion_permission':require_motion_permission},SimpleNamespace()),
        ('agents/rosmaster/runtime.py',{'require_motion':charging_policy.require_motion},SimpleNamespace(root=tmp_path))]:
        exec(function(path,'start'),namespace)
        with pytest.raises(PermissionError,match='Charging'):namespace['start'](owner)
    assert not (tmp_path/'native-driver-active.json').exists()


def test_private_tank_driver_write_gate_keeps_original_stop_available(tmp_path):
    from contextlib import asynccontextmanager
    write_policy(tmp_path,'charging')
    driver=SimpleNamespace(status=lambda:{'armed':False},command=Mock(return_value={}),stop=Mock(return_value={}))
    namespace={'ROOT':tmp_path,'require_motion_permission':require_motion_permission,'asynccontextmanager':asynccontextmanager}
    exec(function('agents/tank/native_driver.py','make_app'),namespace)
    client=TestClient(namespace['make_app'](driver))
    assert client.get('/health').status_code==200
    assert client.post('/command',json={'v':.1,'w':.2}).status_code==409
    driver.command.assert_not_called()
    assert client.post('/stop').status_code==200
    assert driver.stop.call_count==2
    write_policy(tmp_path,'released');driver.command.assert_not_called()


def test_usb_reconnection_does_not_defer_driver_initialization(tmp_path):
    write_policy(tmp_path,'charging')
    owner=SimpleNamespace(recovery_needed=True)
    namespace={'ROOT':tmp_path,'charging_status':charging_status,'time':SimpleNamespace(monotonic=lambda:10.),
        'controller_present':Mock(side_effect=AssertionError('Must not inspect/open a driver'))}
    exec(function('agents/tank/agent.py','_auto_recover'),namespace)
    namespace['_auto_recover'](owner)
    assert not owner.recovery_needed
    write_policy(tmp_path,'released');namespace['_auto_recover'](owner)
    namespace['controller_present'].assert_not_called()


def test_ros_final_packet_guard_disarms_and_clears_obsolete_targets(tmp_path):
    write_policy(tmp_path,'charging')
    class Parent:
        def _send(self,kind,data=b'',**kwargs):self.sent.append(kind);return 1
    L=SimpleNamespace(ARM=1,ARM_ENABLE=2,BASE=3,HOLD=4,ARM_CANCEL=5,RESULT_NAMES=['NOT_READY','EXPIRED'])
    tree=ast.parse((ROOT/'agents/rosmaster/leased_core.py').read_text())
    cls=next(node for node in tree.body if isinstance(node,ast.ClassDef))
    namespace={'BridgeCore':Parent,'L':L,'struct':struct,'Path':Path,'require_motion':charging_policy.require_motion}
    exec(compile(ast.Module(body=[cls],type_ignores=[]),'inert-LeasedCore','exec'),namespace)
    core=namespace['LeasedCore'].__new__(namespace['LeasedCore'])
    core.motion_check=lambda:charging_policy.require_motion(tmp_path)
    core.sent=[];core.link=SimpleNamespace(boot_id=1);core.permitted=True;core.arm_target=[90]*6;core.cmd=(1,0,0)
    for kind,payload in [(L.ARM,b'target'),(L.ARM_ENABLE,b''),(L.BASE,struct.pack('<fff',1,0,0)),(99,b'initialization')]:
        with pytest.raises(PermissionError,match='Charging'):core._send(kind,payload)
    assert core.sent==[L.HOLD,L.ARM_CANCEL] and core.arm_target is None and core.cmd==(0.,0.,0.)
    write_policy(tmp_path,'released');core.check_motion()
    assert not core.permitted and core.arm_target is None


def test_stationary_capture_reuses_mcap_subscriber_without_actuator_start(fleet,monkeypatch):
    from explorer4 import fleet_capture, fleet_live
    monkeypatch.setattr(fleet_capture,'DATA',fleet);monkeypatch.setattr(fleet_capture,'_active',None)
    monkeypatch.setattr(fleet_live,'read_hub_status',lambda:{'running':True,'robots':{'tank':{'ages_s':{'rgb':.1}}}})
    monkeypatch.setattr(fleet_capture.shutil,'disk_usage',lambda path:SimpleNamespace(free=2*1024**3))
    monkeypatch.setattr(fleet_capture.threading,'Thread',lambda **kwargs:SimpleNamespace(start=lambda:None))
    record=fleet_capture.start(15,actor='codex_agent')
    value=json.loads((fleet_capture.entry(record['id'])/'manifest.json').read_text())
    assert value['capture_class']=='TECHNICAL' and value['domain']=='REAL' and value['outcome']=='unknown'
    assert not value['training_eligible'] and value['motion_commands_sent']==0
    assert value['recording_actor']=='codex_agent' and value['capture_intent']=='stationary_charging'
    assert all(row['state']=='charging' for row in value['motion_policy'].values())
    source=(ROOT/'scripts/capture_ros2_observations.py').read_text()
    assert 'create_publisher' not in source and 'create_subscription' in source


def test_capture_api_actor_is_explicit_and_defaults_to_unknown(monkeypatch):
    from fastapi import FastAPI
    from explorer4 import lab_capture,fleet_capture
    calls=[]
    def start(seconds,actor='unknown'):calls.append(actor);return {'id':'fixture','actor':actor}
    monkeypatch.setattr(fleet_capture,'start',start)
    app=FastAPI();lab_capture.install(app);client=TestClient(app)
    assert client.post('/api/lab/observation/capture',json={'seconds':15}).json()['actor']=='unknown'
    assert client.post('/api/lab/observation/capture',json={'seconds':15,'actor':'codex_agent'}).json()['actor']=='codex_agent'
    assert client.post('/api/lab/observation/capture',json={'seconds':15,'actor':'invented'}).status_code==422
    assert calls==['unknown','codex_agent']
