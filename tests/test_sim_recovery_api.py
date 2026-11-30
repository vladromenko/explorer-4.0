"""Only typed native spool identities can enqueue the existing recovery import job."""
import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from explorer4.sim import recovery,recovery_api
from explorer4.sim.recording_intent import intent


@pytest.fixture
def api(monkeypatch,tmp_path):
    monkeypatch.setattr(recovery_api,'DATA',tmp_path);monkeypatch.setattr(recovery,'DATA',tmp_path)
    monkeypatch.setattr(recovery,'volume',lambda *_:None);monkeypatch.setattr(recovery,'idle',lambda:None)
    monkeypatch.setattr(recovery_api,'release_exited',lambda:None);rows=[]
    monkeypatch.setattr(recovery_api.catalog,'rows',lambda _:rows)
    (tmp_path/'configs').mkdir();(tmp_path/'configs/simulation-storage.json').write_text(json.dumps({'schema':'native.simulation.storage.v1','spool_uuid':'fixture'}))
    ident='a'*32;root=tmp_path/'checkpoints/sim-staging'/ident;root.mkdir(parents=True)
    meta={**intent({'actor':'codex_agent'}),'profile':'so101_pick_place_sim','frames':4,'domain':'sim',
          'capture_state':'incomplete','storage_receipt':{'schema':'native.simulation.storage.v1','spool_uuid':'fixture'}}
    (root/'manifest.json').write_text(json.dumps(meta))
    jobs=SimpleNamespace(lock=threading.RLock(),_insert=Mock(return_value='b'*32),get=Mock())
    app=FastAPI();recovery_api.install(app,jobs)
    return SimpleNamespace(client=TestClient(app),jobs=jobs,root=root,ident=ident,rows=rows,data=tmp_path)


def test_fixed_recovery_job_reuses_the_existing_supervisor_and_preserves_actor(api):
    assert api.client.get('/api/lab/simulation-recovery').json()['records'][0]['capture_id']==api.ident
    result=api.client.post('/api/lab/simulation-recovery',json={'kind':'individual','capture_id':api.ident,'actor':'codex_agent'})
    assert result.status_code==200 and result.json()['job_id']=='b'*32
    name,policy,cfg=api.jobs._insert.call_args.args
    assert name=='so101_pick_place_sim' and policy=='dataset' and cfg['kind']=='sim_correction_import'
    assert cfg['review']=={'recovery_schema':recovery.SCHEMA,'actor':'codex_agent'}
    assert cfg['spool']==str(api.root) and cfg['device']=='cpu'


def test_live_simulation_or_untrusted_request_cannot_start_a_recovery_writer(api,monkeypatch):
    monkeypatch.setattr(recovery,'idle',Mock(side_effect=ValueError('Close native simulations')))
    result=api.client.post('/api/lab/simulation-recovery',json={'kind':'individual','capture_id':api.ident})
    assert result.status_code==409 and 'Close' in result.text;api.jobs._insert.assert_not_called()
    for body in ({'kind':'real','capture_id':api.ident},{'kind':'individual','capture_id':'../outside'},
                 {'kind':'individual','capture_id':api.ident,'maximum_frames':1}):
        assert api.client.post('/api/lab/simulation-recovery',json=body).status_code==422


def test_repeated_queue_request_returns_the_same_native_job(api):
    cfg={'kind':'sim_correction_import','spool':str(api.root),'review':{'recovery_schema':recovery.SCHEMA}}
    api.rows.append({'id':'c'*32,'status':'queued','config':json.dumps(cfg)})
    value=api.client.post('/api/lab/simulation-recovery',json={'kind':'individual','capture_id':api.ident}).json()
    assert value['job_id']=='c'*32;api.jobs._insert.assert_not_called()


def test_missing_storage_and_corrupt_metadata_remain_visible_without_fallback(api,monkeypatch):
    (api.root/'manifest.json').write_text('{broken')
    result=api.client.get('/api/lab/simulation-recovery').json()
    assert result['records'][0]['capture_state']=='needs_review'
    monkeypatch.setattr(recovery_api,'storage',Mock(side_effect=ValueError('Approved volume absent')))
    result=api.client.get('/api/lab/simulation-recovery').json()
    assert not result['recovery_available'] and result['reason']=='Approved volume absent'


def test_only_this_recovery_job_type_has_a_bounded_read_only_result(api):
    ident='d'*32;cfg={'kind':'sim_correction_import','review':{'recovery_schema':recovery.SCHEMA},
                    'recovery_capture_id':api.ident,'recovery_kind':'individual'}
    api.jobs.get.return_value={'status':'failed','config':json.dumps(cfg),'error':'Process exit1'}
    (api.data/'logs').mkdir();(api.data/'logs'/(ident+'.log')).write_text('x'*5000+'retained source error')
    result=api.client.get('/api/lab/simulation-recovery/jobs/'+ident).json()
    assert result['state']=='failed' and len(result['log_tail'])<=4000 and result['log_tail'].endswith('retained source error')
    api.jobs.get.return_value={'status':'completed','config':json.dumps({'kind':'evaluate'})}
    assert api.client.get('/api/lab/simulation-recovery/jobs/'+ident).status_code==404
