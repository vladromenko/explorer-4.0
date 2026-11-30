"""Camera ownership fixtures; no robot, ROS context or SDK device is opened."""
import json
import os
from pathlib import Path
import threading
from types import SimpleNamespace
import pytest
from agents.tank import agent


class Camera:
    def __init__(self):self.stopped=False;self.signals=[]
    def poll(self):return 0 if self.stopped else None
    def send_signal(self,value):self.signals.append(value)
    def wait(self,timeout):self.stopped=True


def hardware(tmp_path,monkeypatch):
    monkeypatch.setattr(agent,'ROOT',tmp_path)
    boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    (tmp_path/'handoff-active.json').write_text(json.dumps({'boot_id':boot}))
    value=agent.Hardware.__new__(agent.Hardware)
    value.lifecycle=threading.RLock();value.lock=threading.RLock()
    value.preview_requested=False;value.camera=None;value.board=None;value.armed=False
    value.image=None;value.image_info=None;value.node=None;value.ros_thread=None
    value.ros_stop=threading.Event();value.opens=0
    def camera():value.opens+=1;value.camera=Camera()
    value.start_camera=camera
    monkeypatch.setattr(agent,'NativeDriver',lambda:pytest.fail('Preview must never open the motor driver'))
    return value


def test_preview_is_explicit_idempotent_and_does_not_open_motors(tmp_path,monkeypatch):
    value=hardware(tmp_path,monkeypatch)
    assert value.preview_status()['active'] is False
    assert value.opens==0
    assert value.preview(True)['requested'] is True
    assert value.preview(True)['active'] is True
    assert value.opens==1 and value.board is None and not value.armed
    agent.Hardware.start_camera(value)  # Existing acquisition is reused before ROS or SDK imports.
    assert value.opens==1


def test_motor_close_preserves_explicit_preview_and_explicit_preview_stop_releases(tmp_path,monkeypatch):
    value=hardware(tmp_path,monkeypatch);value.preview(True);camera=value.camera
    closed=[];value.board=SimpleNamespace(close=lambda:closed.append(True),process=None)
    errors=[];value._close(errors)
    assert errors==[] and closed==[True] and value.board is None
    assert value.camera is camera and not camera.stopped
    assert value.preview(False)['active'] is False
    assert camera.stopped and camera.signals


def test_preview_stop_keeps_camera_needed_by_current_motor_owner(tmp_path,monkeypatch):
    value=hardware(tmp_path,monkeypatch);value.preview(True);camera=value.camera
    value.board=object()
    assert value.preview(False)['requested'] is False
    assert value.camera is camera and not camera.stopped


def test_preview_does_not_override_factory_or_external_camera_owner(tmp_path,monkeypatch):
    value=hardware(tmp_path,monkeypatch)
    (tmp_path/'camera-active.json').write_text(json.dumps({
        'pid':os.getpid(),'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip()}))
    with pytest.raises(RuntimeError,match='Existing native camera owner'):value.preview(True)
    assert value.opens==0 and value.board is None
    (tmp_path/'handoff-active.json').unlink()
    with pytest.raises(PermissionError,match='Factory owns'):value.preview(True)
    assert value.opens==0


def test_preview_rejects_lifecycle_overlap(tmp_path,monkeypatch):
    value=hardware(tmp_path,monkeypatch)
    value.lifecycle=threading.Lock();value.lifecycle.acquire()
    with pytest.raises(RuntimeError,match='lifecycle'):value.preview(True)
    assert value.opens==0
