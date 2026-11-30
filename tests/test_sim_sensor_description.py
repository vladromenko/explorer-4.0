"""Visualization export excludes evaluator geometry and cannot mutate native state."""
import io
import json
import struct
import zipfile
import xml.etree.ElementTree as ET
import mujoco
import numpy as np
import pytest
from explorer4.sim import sensor_description as description,sensor_http
from test_sim_sensor_state import fixture_worker
from test_sim_sensor_http import Guard


def test_visual_archive_has_only_robot_links_and_explicit_native_provenance():
    worker=fixture_worker();before=worker.env.data.qpos.copy();before_xml=mujoco.mj_sizeModel(worker.env.model)
    with zipfile.ZipFile(io.BytesIO(description.build(worker))) as archive:
        assert set(archive.namelist())=={'so101.urdf','manifest.json'}
        root=ET.fromstring(archive.read('so101.urdf'));manifest=json.loads(archive.read('manifest.json'))
        assert {link.get('name') for link in root.findall('link')}=={'base','link'}
        assert b'evaluator_target' not in archive.read('so101.urdf')
        assert manifest['world_id']==worker.world_id and manifest['model_sha256']=='source'
        assert manifest['evaluator_or_room_geometry'] is False
    assert np.array_equal(worker.env.data.qpos,before) and mujoco.mj_sizeModel(worker.env.model)==before_xml


def test_binary_stl_preserves_compiled_mesh_vertices_and_face_count():
    vertices=np.array([[1.,0.,0.],[0.,2.,0.],[0.,0.,3.]],np.float32)
    raw=description.stl(vertices,np.array([[0,1,2]]));assert len(raw)==134
    assert struct.unpack_from('<I',raw,80)==(1,)
    assert np.array_equal(np.frombuffer(raw[96:132],'<f4').reshape(3,3),vertices)
    assert np.isclose(np.linalg.norm(np.frombuffer(raw[84:96],'<f4')),1.)


def test_export_compiles_without_physics_lock_and_cached_bytes_follow_world_identity(monkeypatch):
    worker=fixture_worker();worker.guard=Guard();calls=[]
    def build(snapshot):
        assert not worker.guard.held
        calls.append(snapshot.world_id);return snapshot.world_id.encode()
    monkeypatch.setattr(description,'build',build)
    assert sensor_http.description(worker)==b'a'*32
    assert sensor_http.description(worker)==b'a'*32 and len(calls)==1
    worker.world_id='c'*32
    assert sensor_http.description(worker)==b'c'*32 and len(calls)==2


def test_world_change_during_export_rejects_obsolete_description(monkeypatch):
    worker=fixture_worker();worker.guard=Guard()
    def build(_):worker.world_id='d'*32;return b'old'
    monkeypatch.setattr(description,'build',build)
    with pytest.raises(ValueError,match='world changed'):sensor_http.description(worker)
    assert not hasattr(worker,'observation_description')
