"""Passive preview pooling through the real SensorClient and HTTP parser."""
import io
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import cv2
import httpx
import numpy as np
import pytest
from explorer4 import lab_observation as view,local_work,sensors,tank


def payload(robot,sequence,stale=False):
    rgb={'received_ns':9_900_000_000,'age_s':.1,'source_timestamp_ns':99_850_000_000,
         'source_clock':robot+'_ros_time','sequence':sequence,'width':4,'height':3}
    if stale:rgb['source_timestamp_ns']=99_000_000_000
    meta={'version':1,'robot':robot,'read_only':True,'motion_commands_sent':0,
          'boot_id':'fixture-boot','monotonic_ns':10_000_000_000,
          'clock_pair':{'ros_time_ns':100_000_000_000,'use_sim_time':False},'streams':{'rgb':rgb}}
    out=io.BytesIO();jpeg=cv2.imencode('.jpg',np.zeros((3,4,3),np.uint8))[1]
    np.savez(out,metadata=np.frombuffer(json.dumps(meta).encode(),dtype=np.uint8),rgb_jpeg=jpeg)
    return out.getvalue()


@pytest.fixture
def rig(monkeypatch,tmp_path):
    view.close_observer_clients();monkeypatch.setattr(view,'_OBSERVER_POOL_CLOSED',False)
    monkeypatch.setattr(view.time,'monotonic_ns',lambda:1_000_000_000)
    state={'clients':[],'requests':[],'admissions':[],'failure':None,'stale':False,'block':None}
    def admit(robot):
        state['admissions'].append(robot)
        if state.get('denied'):raise PermissionError('Physical mode unavailable')
    monkeypatch.setattr(local_work,'require_hardware_mode',admit)
    monkeypatch.setattr(tank,'config',lambda:{'host':'tank.fixture','token':'fixture'})
    (tmp_path/'configs').mkdir();(tmp_path/'configs/rosmaster-agent.json').write_text(
        json.dumps({'host':'rosmaster.fixture','token':'fixture'}))
    monkeypatch.setattr(sensors,'DATA',tmp_path)
    original=httpx.Client
    def route(request):
        state['requests'].append(request)
        if state['block']:
            entered,release=state['block'];entered.set();assert release.wait(2)
        if state['failure']:raise state['failure']
        robot='rosmaster' if request.url.host.startswith('rosmaster') else 'tank'
        return httpx.Response(200,content=payload(robot,len(state['requests']),state['stale']))
    def client(**kwargs):
        instance=original(**kwargs,transport=httpx.MockTransport(route))
        state['clients'].append(instance);return instance
    monkeypatch.setattr(sensors.httpx,'Client',client)
    yield state
    view.close_observer_clients()


def test_real_sensor_client_is_reused_and_no_frame_is_cached(rig):
    first=view._observer_preview('tank',False);second=view._observer_preview('tank',False)
    assert len(rig['clients'])==1 and len(rig['requests'])==2
    assert first.headers['X-Frame-Sequence']!=second.headers['X-Frame-Sequence']
    timeout=rig['clients'][0].timeout
    assert timeout.connect==.2 and timeout.read==.35
    assert all(r.url.path=='/snapshot.npz' and r.method=='GET' for r in rig['requests'])
    assert all(r.url.params['only']=='rgb' for r in rig['requests'])
    assert not rig['clients'][0].is_closed


def test_identity_keys_do_not_mix_robot_or_observer(rig):
    for robot,isolated in (('tank',False),('tank',True),('rosmaster',False)):
        response=view._observer_preview(robot,isolated)
        assert response.headers['X-Frame-Robot']==robot
    assert len(rig['clients'])==3
    assert {r.url.port for r in rig['requests']}=={8043,8044,8053}


def test_fresh_permission_is_checked_after_reuse(rig):
    view._observer_preview('tank',False);rig['denied']=True
    with pytest.raises(PermissionError):view._observer_preview('tank',False)
    assert len(rig['requests'])==1 and rig['clients'][0].is_closed


@pytest.mark.parametrize('fault',['network','stale'])
def test_errors_invalidate_without_stale_bypass_and_next_read_reconnects(rig,fault):
    view._observer_preview('tank',False)
    if fault=='network':rig['failure']=httpx.ConnectTimeout('fixture connect')
    else:rig['stale']=True
    with pytest.raises((httpx.ConnectTimeout,ValueError)):view._observer_preview('tank',False)
    assert rig['clients'][0].is_closed
    rig['failure']=None;rig['stale']=False
    view._observer_preview('tank',False)
    assert len(rig['clients'])==2 and len(rig['requests'])==3


def test_concurrent_reads_share_one_client_and_shutdown_waits(rig):
    entered,release=threading.Event(),threading.Event();rig['block']=(entered,release)
    with ThreadPoolExecutor(max_workers=2) as executor:
        reading=executor.submit(view._observer_preview,'tank',False)
        assert entered.wait(1)
        closing=executor.submit(view.close_observer_clients)
        assert not closing.done() and not rig['clients'][0].is_closed
        release.set();assert reading.result(timeout=2).status_code==200
        closing.result(timeout=2)
    assert rig['clients'][0].is_closed
    with pytest.raises(OSError):view._observer_preview('tank',False)
    assert len(rig['requests'])==1


def test_concurrent_reads_reuse_single_client(rig):
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures=[executor.submit(view._observer_preview,'tank',False) for _ in range(4)]
        assert all(f.result(timeout=2).status_code==200 for f in futures)
    assert len(rig['clients'])==1 and len(rig['requests'])==4


def test_shutdown_attempts_other_clients_when_one_close_fails(rig,monkeypatch):
    view._observer_preview('tank',False);view._observer_preview('tank',True)
    first,second=rig['clients'];close=first.close
    def failing_close():close();raise RuntimeError('fixture close failed')
    monkeypatch.setattr(first,'close',failing_close)
    with pytest.raises(RuntimeError,match='fixture close failed'):view.close_observer_clients()
    assert first.is_closed and second.is_closed and not view._OBSERVER_CLIENTS


def test_queued_read_cannot_start_after_shutdown_begins(rig):
    view._observer_preview('tank',False)
    waiting,closing=threading.Event(),threading.Event()
    class Gate:
        def __init__(self):self.lock=threading.RLock()
        def __enter__(self):
            (closing if view._OBSERVER_POOL_CLOSED else waiting).set()
            self.lock.acquire();return self
        def __exit__(self,*args):self.lock.release()
    gate=Gate();view._OBSERVER_CLIENTS[('tank',False)]['lock']=gate
    gate.lock.acquire()
    with ThreadPoolExecutor(max_workers=2) as executor:
        queued=executor.submit(view._observer_preview,'tank',False)
        assert waiting.wait(1)
        cleanup=executor.submit(view.close_observer_clients)
        assert closing.wait(1)
        gate.lock.release()
        with pytest.raises(OSError):queued.result(timeout=2)
        cleanup.result(timeout=2)
    assert len(rig['requests'])==1 and rig['clients'][0].is_closed


@pytest.mark.parametrize('nicegui',[False,True])
def test_installed_shutdown_hook_closes_preview_pool(nicegui):
    from fastapi import FastAPI
    app=FastAPI();callbacks=[]
    if nicegui:app.on_shutdown=callbacks.append
    view.install(app)
    assert view.close_observer_clients in (callbacks if nicegui else app.router.on_shutdown)
