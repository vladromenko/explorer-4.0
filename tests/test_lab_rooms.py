"""Isolated native DTO/routing checks; no worker, camera or actuator owner."""
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from explorer4 import lab_rooms


def client():
    app=FastAPI();lab_rooms.install(app);return TestClient(app)


def test_malformed_object_reports_native_conflict_without_loading_a_world(monkeypatch):
    monkeypatch.setattr(lab_rooms.room_editor,'save',lambda *_:(_ for _ in ()).throw(AttributeError('Invalid object')))
    result=client().post('/api/lab/private-room/arrangement',json={'expected_sha256':'a'*64,'objects':[{}]})
    assert result.status_code==409 and result.json()['detail']=='Invalid object'


def test_native_dto_rejects_physical_commands(monkeypatch):
    monkeypatch.setattr(lab_rooms.room_editor,'save',lambda *_:pytest.fail('No command may reach the data editor'))
    assert client().post('/api/lab/private-room/arrangement',json={'expected_sha256':'a'*64,'objects':[],'command':'drive'}).status_code==422
