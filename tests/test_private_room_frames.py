"""Static composition and inert task-frame/camera checks; no simulation stepping."""
import copy
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import mujoco
import numpy as np
import pytest

from explorer4.sim import fleet,private_room,studio
from test_private_room_loader import private_assets,fixture_placement
from test_private_room_loader import update_registration
import hashlib
import json
import warnings

ROBOT = ('<mujoco><option/><asset/><worldbody><geom name="floor" type="plane" size="2 2 .01"/>'
         '<body name="base" pos="0 .1 .02"><joint name="axis" type="hinge"/>'
         '<geom type="sphere" size=".01" mass=".1"/><camera name="front_cam"/></body>'
         '<body name="object" pos=".2 0 .05"><freejoint name="object_free"/>'
         '<geom type="box" size=".02 .02 .02" mass=".1"/></body></worldbody>'
         '<actuator><position name="motor" joint="axis"/></actuator></mujoco>')


@pytest.fixture
def composed(private_assets,monkeypatch):
    monkeypatch.setattr(fleet,'so101_model',lambda:(ROBOT,{}))
    monkeypatch.setattr(fleet,'rosmaster_arm_model',lambda:(ROBOT,{}))
    monkeypatch.setattr(fleet,'model_xml',lambda _:(ROBOT,None,{}))
    model,manifest=fleet.build('my-room-baseline')
    return model,manifest


def inert_data(model):
    return SimpleNamespace(qpos=model.qpos0.copy(),qvel=np.zeros(model.nv),ctrl=np.zeros(model.nu),
                           qacc_warmstart=np.zeros(model.nv),qfrc_applied=np.zeros(model.nv),time=0.)


def test_attachment_task_origin_and_named_cameras_use_one_frozen_private_descriptor(composed):
    model,manifest=composed;placement=fixture_placement()
    assert manifest['physical_placement']['effective_so101_height_m']==.812
    assert manifest['physical_placement']['common_world_transform_verified'] is False
    for name,origin in placement['zones'].items():
        np.testing.assert_allclose(model.body(name+'/base').pos,np.asarray(origin)+[0,.1,.02])
    for name,camera in placement['cameras'].items():
        np.testing.assert_allclose(model.camera(name).pos,camera['pos'])
    assert mujoco.mj_name2id(model,mujoco.mjtObj.mjOBJ_GEOM,'floor')==-1
    assert mujoco.mj_name2id(model,mujoco.mjtObj.mjOBJ_GEOM,'room/floor_support')>=0
    assert studio.room_framing(model)==placement['viewer']


def test_inert_task_view_roundtrip_uses_scene_origin_and_clears_no_foreign_frames(composed):
    model,manifest=composed
    local=mujoco.MjModel.from_xml_string(ROBOT)
    env=SimpleNamespace(model=local,data=inert_data(local),reset=lambda **_:None)
    data=inert_data(model);origin=copy.deepcopy(manifest['zones']['so101'])
    view=fleet.TaskView('so101',env,model,data,origin)
    origin[0]+=99
    view.reset(7)
    free=view.free[0];target=env.data.qpos[free:free+3]+manifest['zones']['so101']
    np.testing.assert_allclose(data.qpos[view.q][free:free+3],target)
    local_before=env.data.qpos.copy();view.read()
    np.testing.assert_allclose(env.data.qpos,local_before)
    np.testing.assert_allclose(view.origin,manifest['zones']['so101'])


def test_verified_private_asset_revision_changes_world_hash_without_rewriting_old_manifest(composed,private_assets):
    old_model,old_manifest=composed
    root,bundle,registry=private_assets
    mesh=bundle/'meshes/toy.obj'
    mesh.write_text(mesh.read_text().replace('v .1 0 0','v .11 0 0'))
    proof=json.loads((bundle/'provenance.json').read_text())
    proof['visual_assets']['toy']['sha256']=hashlib.sha256(mesh.read_bytes()).hexdigest()
    update_registration(root,registry,'provenance_sha256','provenance.json',proof)
    new_model,new_manifest=fleet.build('my-room-baseline')
    assert old_manifest['xml_sha256']!=new_manifest['xml_sha256']
    assert old_manifest['room']['layout_sha256']!=new_manifest['room']['layout_sha256']
    assert old_manifest['zones']==new_manifest['zones']


def test_original_robot_asset_bytes_are_frozen_for_mixed_private_vfs_composition(private_assets):
    root,bundle,registry=private_assets
    source=root/'manufacturer cache';source.mkdir()
    path=source/'original.obj';path.write_bytes((bundle/'meshes/toy.obj').read_bytes())
    robot=ET.fromstring(ROBOT);ET.SubElement(robot,'compiler',meshdir=str(source))
    ET.SubElement(robot.find('asset'),'mesh',file=path.name)
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter('always')
        spec=fleet.robot_spec('so101',lambda:(ET.tostring(robot,encoding='unicode'),{}),ET.Element('visual'),False,True)
        path.unlink()
        parent=mujoco.MjSpec.from_string(ET.tostring(fleet.world_root(),encoding='unicode'))
        private_room.attach(parent,private_room.freeze('my-room-baseline'))
        parent.attach(spec,prefix='so101/',frame=parent.worldbody.add_frame())
        model=parent.compile()
    assert model.nmesh==2 and not captured
    assert mujoco.mj_name2id(model,mujoco.mjtObj.mjOBJ_MESH,'so101/original')>=0


def test_fleet_constructor_passes_manifest_origins_instead_of_global_historical_zones(composed,monkeypatch):
    model,manifest=composed;origins={}
    monkeypatch.setattr(fleet,'build',lambda *_args,**_kwargs:(model,copy.deepcopy(manifest)))
    monkeypatch.setattr(fleet.mujoco,'MjData',lambda _:SimpleNamespace(inert_fixture_only=True))
    monkeypatch.setattr(fleet,'make',lambda _:SimpleNamespace(manifest={'fixture_only':True}))
    monkeypatch.setattr(fleet.FleetWorld,'reset',lambda *_:None)
    def task_view(name,env,_model,_data,origin):
        origins[name]=origin.copy()
        return SimpleNamespace(env=env)
    monkeypatch.setattr(fleet,'TaskView',task_view)
    world=fleet.FleetWorld(scene='my-room-baseline')
    assert world.data.inert_fixture_only and origins==manifest['zones']
    assert origins['so101'][2]!=fleet.ZONES['so101'][2]


def test_optional_task_camera_framing_uses_validated_private_model_text(composed):
    model,manifest=composed
    camera=SimpleNamespace(lookat=np.zeros(3),distance=0,azimuth=0,elevation=0)
    plugin=SimpleNamespace(viewer=SimpleNamespace(camera=camera))
    studio.TaskCamera.frame_task(plugin,SimpleNamespace(model=model))
    framing=fixture_placement()['viewer']
    np.testing.assert_allclose(camera.lookat,framing['lookat'])
    assert (camera.distance,camera.azimuth,camera.elevation)==(5,135,-65)


def test_native_spectator_free_camera_starts_with_the_same_declared_room_framing(composed):
    model,_=composed;camera=mujoco.MjvCamera()
    mujoco.mjv_defaultFreeCamera(model,camera)
    framing=fixture_placement()['viewer']
    np.testing.assert_allclose(camera.lookat,framing['lookat'])
    assert camera.distance==pytest.approx(framing['distance'])
    assert camera.azimuth==pytest.approx(framing['azimuth'])
    assert camera.elevation==pytest.approx(framing['elevation'])


def test_historical_camera_fallback_stays_unchanged_and_invalid_optional_text_does_not_take_over(private_assets):
    model=mujoco.MjModel.from_xml_string(ROBOT)
    camera=SimpleNamespace(lookat=np.zeros(3),distance=0,azimuth=0,elevation=0)
    plugin=SimpleNamespace(viewer=SimpleNamespace(camera=camera))
    studio.TaskCamera.frame_task(plugin,SimpleNamespace(model=model))
    np.testing.assert_allclose(camera.lookat,[.15,0,.15])
    assert (camera.distance,camera.azimuth,camera.elevation)==(.75,135,-25)
    root=ET.Element('mujoco');ET.SubElement(ET.SubElement(root,'custom'),'text',name='explorer_room_viewer',data='{invalid')
    invalid=mujoco.MjModel.from_xml_string(ET.tostring(root,encoding='unicode'))
    assert studio.room_framing(invalid) is None
