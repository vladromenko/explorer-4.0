"""Recovery imports only a reviewed committed prefix and preserves every raw tail."""
import json
from pathlib import Path
from unittest.mock import Mock
import cv2
import numpy as np
import pytest
from explorer4.sim import recovery,import_recovery,import_episode
from explorer4.sim.recording_intent import intent


@pytest.fixture
def files(monkeypatch,tmp_path):
    monkeypatch.setattr(recovery,'DATA',tmp_path);monkeypatch.setattr(import_episode,'DATA',tmp_path)
    monkeypatch.setattr(recovery,'idle',lambda:None);monkeypatch.setattr(recovery,'volume',lambda *_:None)
    monkeypatch.setattr(recovery,'finalization',lambda *_:None);monkeypatch.setattr(import_recovery,'candidates',lambda _:[])
    (tmp_path/'checkpoints/sim-staging').mkdir(parents=True);(tmp_path/'datasets/sim').mkdir(parents=True)
    return tmp_path


def spool(base,ident,committed=2,lines=4,*,actor='codex_agent',category='TECHNICAL',world='world',timeline='clock',group=None):
    root=base/'checkpoints/sim-staging'/ident;root.mkdir()
    meta={**intent({'actor':actor,'capture_class':category}),'frames':committed,'domain':'sim','profile':'so101_pick_place_sim',
          'session':ident,'lineage':ident,'scene':'fixture','model':{'xml_sha256':'fixture'},'camera':'wrist',
          'simulation_world_id':world,'timeline_id':timeline,'capture_state':'incomplete','outcome':'aborted',
          'shared_world_episode_id':group,'storage_receipt':{'schema':'native.simulation.storage.v1','spool_uuid':'fixture'}}
    (root/'manifest.json').write_text(json.dumps(meta));rows=[]
    for index in range(lines):
        image=f'{index:06}.png';cv2.imwrite(str(root/image),np.zeros((4,4,3),dtype=np.uint8))
        rows.append({'observation_timestamp_ns':index+1,'image_path':image,'camera':{},'observation.state':[0.],'action':[0.]})
    (root/'samples.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))
    return root,meta


def review():return {'recovery_schema':recovery.SCHEMA,'actor':'codex_agent'}


def test_committed_prefix_and_original_actor_are_preserved_without_deleting_unpaired_rows(files,monkeypatch):
    root,meta=spool(files,'a'*32);before=(root/'manifest.json').read_bytes();raw=(root/'samples.jsonl').read_bytes()
    value=recovery.capture(root,recovery.metadata(root),review())
    assert value['frames']==2 and value['capture_state']=='closed' and value['training_eligible'] is False
    assert value['recording_actor']=='codex_agent' and value['recovery']['raw_unimported_tail_lines']==2
    assert (root/'samples.jsonl').read_bytes()==raw
    assert next(root.glob('manifest-before-recovery-*.json')).read_bytes()==before
    writer=Mock();monkeypatch.setattr(import_episode,'DATA',files)
    from explorer4.sim import capture_storage
    monkeypatch.setattr(capture_storage,'finalization',lambda *_:None)
    import_episode.add_samples(root,value,writer)
    assert writer.add.call_count==2 and len(list(root.glob('*.png')))==4


@pytest.mark.parametrize('actor,category',[('human_operator','HUMAN_DEMONSTRATION'),('codex_agent','TECHNICAL')])
def test_recovery_actor_does_not_replace_the_actual_recording_actor(files,actor,category):
    root,meta=spool(files,'b'*32,actor=actor,category=category)
    value=recovery.capture(root,meta,review())
    assert value['recording_actor']==actor and value['capture_class']==category
    assert value['recovery']['actor']=='codex_agent' and value['task_outcome']=='unknown' and value['outcome']=='aborted'


def test_missing_explicit_review_or_missing_committed_camera_leaves_original_metadata_intact(files):
    root,meta=spool(files,'c'*32);before=(root/'manifest.json').read_bytes()
    with pytest.raises(ValueError):recovery.capture(root,meta,{})
    (root/'000001.png').unlink()
    with pytest.raises(ValueError,match='missing'):recovery.capture(root,meta,review())
    assert (root/'manifest.json').read_bytes()==before and not list(root.glob('*before-recovery*'))


def shared(files):
    ident='d'*32;root=files/'checkpoints/sim-staging/shared-groups'/ident;root.mkdir(parents=True)
    agents={};paths={}
    for index,name in enumerate(('so101','rosmaster','tank'),1):
        key=str(index)*32;path,meta=spool(files,key,committed=index+1,lines=5,group=ident)
        agents[name]={'capture_id':key,'profile':meta['profile'],'frames':0,'camera':name+'/fixed'};paths[name]=path
    group={**intent({'actor':'codex_agent'}),'schema':'native.shared.capture.v1','group_episode_id':ident,
           'domain':'sim','simulation_world_id':'world','timeline_id':'clock','agents':agents,'native_episodes':{},
           'frames':0,'fps':20,'state':'recording','storage_receipt':{'schema':'fixture'}}
    (root/'group.json').write_text(json.dumps(group));return root,paths


def test_recovered_group_uses_one_committed_clock_prefix_and_keeps_every_original_tail(files,monkeypatch):
    root,paths=shared(files);before=(root/'group.json').read_bytes()
    native=Mock(side_effect=lambda path,_:{'episode_id':path.name,'readback':'PASS'});monkeypatch.setattr(import_episode,'import_locked',native)
    result=recovery.group(root,review())
    assert result['frames']==2 and result['state']=='saved' and result['training_eligible'] is False
    assert len(result['native_episodes'])==3 and native.call_count==3
    assert all(entry['frames']==2 for entry in result['agents'].values())
    assert next(root.glob('group-before-recovery-*.json')).read_bytes()==before
    for path in paths.values():
        assert len((path/'samples.jsonl').read_text().splitlines())==5 and len(list(path.glob('*.png')))==5
        value=json.loads((path/'manifest.json').read_text());assert value['frames']==2 and value['recovery']['raw_unimported_tail_lines']==3


def test_mismatched_shared_clock_or_lineage_never_mutates_any_original_metadata(files,monkeypatch):
    root,paths=shared(files);path=paths['tank'];meta=json.loads((path/'manifest.json').read_text());meta['timeline_id']='different'
    (path/'manifest.json').write_text(json.dumps(meta));before={p:(p/'manifest.json').read_bytes() for p in paths.values()}
    with pytest.raises(ValueError,match='lineage/clock'):recovery.group(root,review())
    assert all((p/'manifest.json').read_bytes()==raw for p,raw in before.items())
    assert not (files/'datasets/sim/groups'/('d'*32+'.json')).exists()
