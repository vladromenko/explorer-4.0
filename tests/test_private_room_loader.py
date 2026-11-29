"""Synthetic private asset fixtures: static compilation only, no personal geometry."""
import hashlib
import json
from pathlib import Path
import socket
import xml.etree.ElementTree as ET

import mujoco
import pytest

from explorer4.sim import private_room,room,room_placement


def save(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,sort_keys=True))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture_placement():
    return {'schema':'explorer.room-placement.v1','units':'metres','calibration_status':'provisional_reconstruction',
            'physical_world_transform_verified':False,'zones':{'so101':[.4,.3,.812],'rosmaster':[0,-.6,0],'tank':[0,.7,0]},
            'cameras':{'overview':{'pos':[3,-3,5],'xyaxes':[1,1,0,-1,1,2]},
                       'room_top':{'pos':[0,0,5],'xyaxes':[1,0,0,0,1,0]},
                       'room_inside':{'pos':[0,-1,1.3],'xyaxes':[1,0,0,0,0,1]}},
            'viewer':{'lookat':[0,0,.6],'distance':5,'azimuth':135,'elevation':-65}}


def fixture_geometry(bundle):
    mesh = bundle/'meshes/toy.obj';mesh.parent.mkdir(parents=True)
    mesh.write_text('v 0 0 0\nv .1 0 0\nv 0 .1 0\nv 0 0 .1\nf 1 3 2\nf 1 2 4\nf 1 4 3\nf 2 3 4\n')
    xml = ('<mujoco><compiler meshdir="meshes"/><asset><mesh name="toy" file="toy.obj"/></asset><worldbody>'
           '<geom name="floor_support" type="box" pos="0 0 -.05" size="2 2 .05"/>'
           '<geom name="toy_visual" type="mesh" mesh="toy" contype="0" conaffinity="0" mass="0"/>'
           '</worldbody></mujoco>')
    scenes = []
    for name in ('room_baseline.xml','room_photo_corrected.xml'):
        path=bundle/name;path.write_text(xml)
        scenes.append({'file':name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
    return {'schema':'homebrain.private-room-candidate.v1',
            'frame':{'units':'metres','room_up':'Z','up_axis_conversion_count':1,'section_transform_applied_to_meshes':False},
            'visual_assets':{'toy':{'file':'meshes/toy.obj','sha256':hashlib.sha256(mesh.read_bytes()).hexdigest()}},
            'scene_assets':scenes,'fixture_only':True}


@pytest.fixture
def private_assets(tmp_path,monkeypatch):
    root=tmp_path/'private-cache';bundle=root/'synthetic-room';bundle.mkdir(parents=True)
    proof=fixture_geometry(bundle)
    placement={'file':'placement.json','sha256':save(bundle/'placement.json',fixture_placement())}
    arrangement={'file':'arrangement.json','sha256':save(bundle/'arrangement.json',
        {'schema':'explorer.room-arrangement.v1','units':'metres','calibration_status':'simulation_assumptions','objects':[]})}
    entry={'directory':'synthetic-room','provenance_sha256':save(bundle/'provenance.json',proof),
           'placement':placement,'arrangement':arrangement}
    registry={'schema':'explorer.private-room-registry.v1','scenes':{name:entry.copy() for name in private_room.SCENES}}
    save(root/'registry.json',registry)
    monkeypatch.setenv('EXPLORER4_ROOM_ASSETS',str(root))
    def denied(*_args,**_kwargs):
        raise AssertionError('Only static MjModel compilation and inert coordinate fixtures are allowed')
    monkeypatch.setattr(socket.socket,'connect',denied)
    for name in ('MjData','mj_step','Renderer'):monkeypatch.setattr(mujoco,name,denied)
    return root,bundle,registry


def update_registration(root,registry,field,filename,value):
    digest=save(root/'synthetic-room'/filename,value)
    for entry in registry['scenes'].values():
        if field=='provenance_sha256':entry[field]=digest
        else:entry[field]={'file':filename,'sha256':digest}
    save(root/'registry.json',registry)


def test_operator_catalog_adds_explicit_private_choices_without_changing_historical_research_presets(private_assets):
    before=json.dumps(room.PRESETS,sort_keys=True)
    choices=room.scene_catalog()
    assert set(room.PRESETS)=={'workshop','storage','inspection'}
    assert set(choices)==set(room.PRESETS)|set(private_room.SCENES)
    assert all(choices[name]['available'] for name in private_room.SCENES)
    assert json.dumps(room.PRESETS,sort_keys=True)==before


def test_no_registration_preserves_original_operator_choices(tmp_path,monkeypatch):
    monkeypatch.setenv('EXPLORER4_ROOM_ASSETS',str(tmp_path))
    assert set(room.scene_catalog())==set(room.PRESETS)
    with pytest.raises(ValueError,match='not registered'):
        private_room.freeze('my-room-baseline')


def test_frozen_vfs_keeps_verified_geometry_when_on_disk_asset_changes(private_assets):
    root,bundle,registry=private_assets
    frozen=private_room.freeze('my-room-baseline')
    (bundle/'meshes/toy.obj').write_text('Changed source; next selection must reject this')
    parent=mujoco.MjSpec.from_string('<mujoco><worldbody/></mujoco>')
    private_room.attach(parent,frozen)
    model=parent.compile()
    assert model.nmesh==1 and model.nq==0
    assert frozen['placement']['zones']['so101'][2]==.812
    with pytest.raises(ValueError,match='hash changed'):
        private_room.freeze('my-room-baseline')


@pytest.mark.parametrize('change',['directory_escape','mesh_escape','mesh_symlink','unregistered_xml','include'])
def test_private_asset_fences_reject_foreign_or_unregistered_paths(private_assets,change):
    root,bundle,registry=private_assets
    proof=json.loads((bundle/'provenance.json').read_text())
    if change=='directory_escape':
        registry['scenes']['my-room-baseline']['directory']='../outside';save(root/'registry.json',registry)
    if change=='mesh_escape':
        proof['visual_assets']['toy']['file']='../../outside.obj'
    if change=='mesh_symlink':
        outside=root.parent/'outside.obj';outside.write_bytes((bundle/'meshes/toy.obj').read_bytes())
        (bundle/'meshes/toy.obj').unlink();(bundle/'meshes/toy.obj').symlink_to(outside)
    if change in ('unregistered_xml','include'):
        path=bundle/'room_baseline.xml';tree=ET.parse(path)
        if change=='unregistered_xml':tree.find('asset/mesh').set('file','outside.obj')
        else:ET.SubElement(tree.getroot(),'include',file='../../outside.xml')
        path.write_text(ET.tostring(tree.getroot(),encoding='unicode'))
        proof['scene_assets'][0]['sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
    if change!='directory_escape':update_registration(root,registry,'provenance_sha256','provenance.json',proof)
    with pytest.raises(ValueError):private_room.freeze('my-room-baseline')


@pytest.mark.parametrize('change',['physical_claim','floor_height','missing_robot','nonfinite','camera_axes','viewer'])
def test_provisional_frame_validation_rejects_inconsistent_or_fabricated_registration(private_assets,change):
    root,bundle,registry=private_assets;placement=fixture_placement()
    if change=='physical_claim':placement['physical_world_transform_verified']=True
    if change=='floor_height':placement['zones']['tank'][2]=.1
    if change=='missing_robot':placement['zones'].pop('so101')
    if change=='nonfinite':placement['zones']['so101'][0]=float('nan')
    if change=='camera_axes':placement['cameras']['room_top']['xyaxes']=[0]*6
    if change=='viewer':placement['viewer']['distance']=-1
    update_registration(root,registry,'placement','placement.json',placement)
    with pytest.raises(ValueError):private_room.freeze('my-room-baseline')


def test_editable_arrangement_requires_explicit_assumptions_and_changes_only_on_reload(private_assets):
    root,bundle,registry=private_assets
    before=private_room.freeze('my-room-editable')
    value={'schema':'explorer.room-arrangement.v1','units':'metres','calibration_status':'simulation_assumptions',
           'objects':[{'id':'fixture_box','type':'box','pos':[.2,.4,.1],'size':[.1,.1,.1],
                       'rgba':[.3,.4,.5,1],'mass':.2,'movable':True,'measured':False,'source':'Inert synthetic fixture'}]}
    update_registration(root,registry,'arrangement','arrangement.json',value)
    after=private_room.freeze('my-room-editable')
    assert before['manifest']['arrangement']==[]
    assert before['manifest']['layout_sha256']!=after['manifest']['layout_sha256']
    model=mujoco.MjSpec.from_string(after['xml'],assets=after['assets']).compile()
    assert model.nq==7 and model.nu==0
    value['objects'][0]['measured']=True
    with pytest.raises(ValueError,match='assumed simulation'):room_placement.arrangement(value)


@pytest.mark.parametrize('broken',['registry','placement','provenance'])
def test_malformed_private_registration_reports_unavailable_without_hiding_historical_choices(private_assets,broken):
    root,bundle,registry=private_assets
    if broken=='registry':save(root/'registry.json',[])
    if broken=='placement':update_registration(root,registry,'placement','placement.json',None)
    if broken=='provenance':update_registration(root,registry,'provenance_sha256','provenance.json',None)
    with pytest.raises(ValueError):private_room.freeze('my-room-baseline')
    choices=room.scene_catalog()
    assert all(choices[name]['available'] for name in room.PRESETS)
    assert not choices['my-room-baseline']['available'] and choices['my-room-baseline']['reason']
