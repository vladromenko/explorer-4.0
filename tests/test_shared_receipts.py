"""A group receipt cannot hide a missing, mismatched or invalid native robot stream."""
import copy
import json
import pytest
from fastapi import HTTPException
from explorer4.sim import shared_receipts as module


@pytest.fixture
def stored(monkeypatch,tmp_path):
    ident='a'*32;root=tmp_path/'datasets/sim/groups';root.mkdir(parents=True)
    ids={name:str(index)*32 for index,name in enumerate(('so101','rosmaster','tank'),1)}
    group={'schema':'native.shared.capture.v1','group_episode_id':ident,'state':'saved','readback':'PASS',
           'native_episodes':ids,'fps':20,'frames':3,'simulation_world_id':'one-world','timeline_id':'one-clock',
           'training_eligible':False,'agents':{name:{'camera':name+'/fixed-camera'} for name in ids}}
    streams={value:{'episode':{'frames':3},'validation':{'readback':'PASS'},'provenance':{'domain':'sim','profile':{'fps':20},
        'hardware':{'shared_world_episode_id':ident,'simulation_world_id':'one-world','timeline_id':'one-clock',
                    'fixed_robot_camera':name+'/fixed-camera'}}} for name,value in ids.items()}
    path=root/(ident+'.json');path.write_text(json.dumps(group));monkeypatch.setattr(module,'DATA',tmp_path)
    monkeypatch.setattr(module,'receipt',lambda key:streams[key])
    return ident,path,group,streams


def test_group_reopens_only_with_all_authoritative_same_clock_native_robot_receipts(stored):
    ident,_,group,_=stored;result=module.group(ident)
    assert result['read_only'] and result['native_episodes']==group['native_episodes']
    assert len(module.catalog()['records'])==1


@pytest.mark.parametrize('fault',['timeline','camera','frames','native_readback','domain','fps'])
def test_group_with_changed_native_stream_is_reviewable_instead_of_a_success(stored,fault):
    ident,_,group,streams=stored;stream=streams[group['native_episodes']['tank']]
    if fault=='timeline':stream['provenance']['hardware']['timeline_id']='other-clock'
    if fault=='camera':stream['provenance']['hardware']['fixed_robot_camera']='spectator'
    if fault=='frames':stream['episode']['frames']=2
    if fault=='native_readback':stream['validation']['readback']='FAIL'
    if fault=='domain':stream['provenance']['domain']='real'
    if fault=='fps':stream['provenance']['profile']['fps']=30
    with pytest.raises(HTTPException):module.group(ident)
    assert module.catalog()['records'][0]['state']=='needs_review'


@pytest.mark.parametrize('ident',['../private','g'*32,'a'*31])
def test_group_paths_are_native_identities_only(ident):
    with pytest.raises(HTTPException):module.group(ident)
