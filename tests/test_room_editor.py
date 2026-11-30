"""Synthetic private files and static compiler only; no devices or personal geometry."""
import copy
import hashlib
import json
import pytest
from explorer4.sim import private_room,room_editor
from test_private_room_loader import private_assets


@pytest.fixture(autouse=True)
def local_locks(tmp_path,monkeypatch):
    monkeypatch.setattr('explorer4.resources.DATA',tmp_path/'leases')


def object_value():
    return {'id':'backpack','type':'box','pos':[.5,0,.15],'size':[.1,.12,.15],
            'rgba':[.2,.2,.2,1],'mass':1,'movable':True,'measured':False,'source':'Synthetic unmeasured fixture'}


def test_edit_preserves_baseline_old_bytes_and_frozen_world(private_assets):
    root,bundle,registry=private_assets;before=room_editor.read()
    baseline=private_room.freeze('my-room-baseline');frozen=private_room.freeze('my-room-editable')
    files={str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}
    result=room_editor.save(before['arrangement_sha256'],[object_value()],'codex_agent')
    assert result['reload_required'] and result['actor']=='codex_agent'
    assert result['objects']==[object_value()] and not result['physical_world_transform_verified']
    current=json.loads((root/'registry.json').read_text())
    assert current['scenes']['my-room-baseline']==registry['scenes']['my-room-baseline']
    assert private_room.freeze('my-room-baseline')==baseline
    assert frozen['manifest']['arrangement']==[] and 'clutter_backpack' not in frozen['xml']
    loaded=private_room.freeze('my-room-editable')
    assert loaded['manifest']['arrangement']==[object_value()] and 'clutter_backpack' in loaded['xml']
    assert loaded['manifest']['layout_sha256']!=frozen['manifest']['layout_sha256']
    for name,raw in files.items():
        if name!='registry.json':assert (root/name).read_bytes()==raw
    assert (root/'edit-history'/('registry-'+hashlib.sha256(files['registry.json']).hexdigest()+'.json')).read_bytes()==files['registry.json']
    audit=json.loads((root/'edit-history'/(result['audit_id']+'.json')).read_text())
    assert audit['baseline_entry_unchanged'] and not audit['loaded_world_modified'] and audit['physical_commands']==0
    assert audit['actor']=='codex_agent'


def test_stale_screen_cannot_overwrite_newer_geometry(private_assets):
    before=room_editor.read();first=room_editor.save(before['arrangement_sha256'],[object_value()])
    with pytest.raises(ValueError,match='another screen'):
        room_editor.save(before['arrangement_sha256'],[],'human_operator')
    assert room_editor.read()['arrangement_sha256']==first['arrangement_sha256']


def test_unchanged_save_does_not_create_layout_identity_or_files(private_assets):
    root,_,_=private_assets;before={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
    current=room_editor.read();result=room_editor.save(current['arrangement_sha256'],current['objects'])
    assert result['unchanged'] and not result['reload_required']
    assert {p:p.read_bytes() for p in root.rglob('*') if p.is_file()}==before


@pytest.mark.parametrize('patch',[
    {'id':'../outside'},{'measured':True},{'pos':[float('nan'),0,0]},{'pos':[11,0,0]},
    {'size':[0,.1,.1]},{'mass':0},{'source':''},{'type':'mesh'},{'pos':[True,0,0]},
    {'source':'x'*1201}])
def test_invalid_edit_preserves_registry(private_assets,patch):
    root,_,_=private_assets;before=(root/'registry.json').read_bytes();value=object_value();value.update(patch)
    with pytest.raises((ValueError,KeyError,TypeError)):
        room_editor.save(room_editor.read()['arrangement_sha256'],[value])
    assert (root/'registry.json').read_bytes()==before


def test_duplicate_objects_and_unknown_actor_are_rejected(private_assets):
    digest=room_editor.read()['arrangement_sha256']
    with pytest.raises(ValueError,match='distinct'):room_editor.save(digest,[object_value(),object_value()])
    with pytest.raises(ValueError,match='actor'):room_editor.save(digest,[],'invented_operator')


def test_publish_conflict_preserves_external_registry(private_assets,monkeypatch):
    root,_,_=private_assets;before=(root/'registry.json').read_bytes();original=room_editor.immutable
    def concurrent(path,raw):
        original(path,raw)
        if path.name.startswith('registry-'):(root/'registry.json').write_bytes(before+b' ')
    monkeypatch.setattr(room_editor,'immutable',concurrent)
    with pytest.raises(ValueError,match='changed during save'):
        room_editor.save(room_editor.read()['arrangement_sha256'],[object_value()])
    assert (root/'registry.json').read_bytes()==before+b' '
    assert not list(root.glob('*.tmp'))


def test_shared_edit_lock_rejects_competing_writer(private_assets):
    from explorer4.resources import ResourceLease,ResourceBusy
    with ResourceLease('private-room-assets'):
        with pytest.raises(ResourceBusy):room_editor.save(room_editor.read()['arrangement_sha256'],[object_value()])
