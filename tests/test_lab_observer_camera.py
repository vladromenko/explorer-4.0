"""Passive camera fallback fixtures cannot acquire remote or physical devices."""
import json
import socket
from types import SimpleNamespace
import numpy as np
import pytest
from explorer4 import lab_observation as observation


@pytest.fixture(autouse=True)
def blocked_network(monkeypatch):
    monkeypatch.setattr(socket.socket,'connect',lambda *args:pytest.fail('Outbound socket is blocked'))
    monkeypatch.setattr(observation.time,'monotonic_ns',lambda:1_000_000_000)
    from explorer4 import local_work
    observation.close_observer_clients()
    monkeypatch.setattr(observation,'_OBSERVER_POOL_CLOSED',False)
    monkeypatch.setattr(local_work,'require_hardware_mode',lambda robot:None)
    yield
    observation.close_observer_clients()


def packet():
    rgb = {'received_ns':9_900_000_000,'age_s':.1,'source_timestamp_ns':99_850_000_000,
           'source_clock':'tank_ros_time','sequence':7,'width':4,'height':3,'topic':'/native/tank/rgb'}
    return {'meta':{'robot':'tank','read_only':True,'motion_commands_sent':0,'boot_id':'tank-current-boot',
                   'monotonic_ns':10_000_000_000,'clock_pair':{'ros_time_ns':100_000_000_000,'use_sim_time':False},
                   'streams':{'rgb':rgb}},'arrays':{'rgb':np.zeros((3,4,3),np.uint8)},
            'received_ns':1_000_000_000,'request_elapsed_s':.02}


def test_observer_preview_preserves_source_identity_and_conservative_age():
    response = observation.observer_response(packet(),'tank','native_observer')
    assert response.media_type == 'image/jpeg' and response.body[:2] == b'\xff\xd8'
    assert float(response.headers['X-Frame-Age-Ms']) == pytest.approx(170.)
    assert response.headers['X-Frame-Robot'] == 'tank'
    assert response.headers['X-Frame-Clock'] == 'tank_ros_time'
    metadata = json.loads(response.headers['X-Frame-Metadata'])
    assert metadata['boot_id'] == 'tank-current-boot' and metadata['sequence'] == 7
    assert metadata['observer_source'] == 'native_observer'
    assert response.headers['Cache-Control'] == 'no-store'


@pytest.mark.parametrize('fault',['robot','read_only','motion','boot','simulation','future','source_clock','stale_source','negative_age','nan_age','shape','uncertainty'])
def test_wrong_scope_clock_and_stale_observer_frames_are_rejected(fault):
    value = packet();meta=value['meta'];rgb=meta['streams']['rgb']
    if fault=='robot':meta['robot']='rosmaster'
    if fault=='read_only':meta['read_only']=False
    if fault=='motion':meta['motion_commands_sent']=1
    if fault=='boot':meta['boot_id']=''
    if fault=='simulation':meta['clock_pair']['use_sim_time']=True
    if fault=='future':rgb['source_timestamp_ns']=100_001_000_000
    if fault=='source_clock':rgb['source_clock']='rosmaster_ros_time'
    if fault=='stale_source':rgb['source_timestamp_ns']=99_000_000_000
    if fault=='negative_age':rgb['age_s']=-.1
    if fault=='nan_age':rgb['age_s']=float('nan')
    if fault=='shape':rgb['width']=5
    if fault=='uncertainty':meta['clock_pair']['uncertainty_ns']=400_000_000
    with pytest.raises(ValueError):
        observation.observer_response(value,'tank','fixture')


def test_stale_primary_uses_existing_alternate_observer_without_control(monkeypatch):
    from explorer4 import sensors,tank
    calls = []
    class Client:
        def __init__(self,*,robot,isolated):
            self.isolated=isolated;self.http=SimpleNamespace(timeout=None)
            calls.append(('open',robot,isolated))
        def snapshot(self,*,only):
            assert only == ('rgb',)
            value=packet()
            if not self.isolated:value['meta']['streams']['rgb']['age_s']=2.
            return value
        def close(self):
            calls.append(('close',self.isolated))
    monkeypatch.setattr(sensors,'SensorClient',Client)
    monkeypatch.setattr(tank,'client',lambda:pytest.fail('Fresh observer preview must not open a control connection'))
    response = observation.tank_frame()
    assert json.loads(response.headers['X-Frame-Metadata'])['observer_source']=='isolated_observer'
    assert calls == [('open','tank',False),('close',False),('open','tank',True)]


def test_missing_observers_can_use_fresh_existing_agent_frame(monkeypatch):
    import httpx
    from explorer4 import tank
    monkeypatch.setattr(observation,'observer_frame',lambda _:(_ for _ in ()).throw(ValueError('unavailable')))
    result=httpx.Response(200,content=b'jpeg',request=httpx.Request('GET','http://fixture/frame'),headers={
        'X-Explorer-Camera':json.dumps({'received_ns':1_000_000,'sequence':8}),
        'X-Explorer-Observation':json.dumps({'monotonic_ns':2_000_000})})
    class Client:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def get(self,path,*,timeout):
            assert path=='/frame.jpg' and timeout==.35
            return result
    monkeypatch.setattr(tank,'client',Client)
    response=observation.tank_frame()
    assert response.headers['X-Frame-Sequence']=='8'
