import asyncio
import json
import threading
import time
from types import SimpleNamespace
import pytest
from fastapi import WebSocketDisconnect
from explorer4.lab_api import Bridge, Start, public_sample


class Control:
    def __init__(self):
        self.owner = None
        self.generation = 0
        self.robot = 'tank'
        self.session = 'native-session'
        self.last_stop_reason = None
        self.lock = threading.RLock()
        self.cleared = False

    def stop(self, reason):
        self.generation += 1
        self.owner = None
        self.last_stop_reason = reason

    def clear_base_inputs(self):
        self.cleared = True

    def heartbeat(self, owner):
        self.last_heartbeat = owner


class Session:
    def __init__(self, control):
        self.control = control
        self.thread = None
        self.latest = None
        self.phase = 'idle'
        self.record_requested = False
        self.frame_count = 0
        self.last_episode_id = 'old-episode'
        self.error = None
        self.started = False

    def start(self, owner, profile, scene, **kwargs):
        self.started = True
        self.control.owner = owner

    def finish(self, outcome, reason):
        self.outcome = outcome
        self.control.stop(reason)


def test_stale_generation_and_missing_focused_browser_reject_start():
    control = Control()
    session = Session(control)
    bridge = Bridge(control, session)
    body = Start(owner='focused-browser', profile='tank_dock', scene='fixture', expected_generation=0)
    with pytest.raises(PermissionError):
        asyncio.run(bridge.start(body))
    bridge.connections[body.owner] = time.monotonic()
    control.stop('independent STOP')
    with pytest.raises(ValueError):
        asyncio.run(bridge.start(body))
    assert not session.started


def test_stop_during_manual_handover_fences_record_start():
    control = Control()
    session = Session(control)
    control.owner = 'focused-browser'
    class Thread:
        def is_alive(self):
            return True
        def join(self, timeout):
            control.stop('STOP during handover')
    session.thread = Thread()
    bridge = Bridge(control, session)
    bridge.connections[control.owner] = time.monotonic()
    body = Start(owner=control.owner, profile='tank_dock', scene='fixture', expected_generation=0)
    with pytest.raises(PermissionError):
        asyncio.run(bridge.start(body))
    assert not session.started


def test_public_sample_never_serializes_raw_pixels():
    sample = {'images': {'front': {'image': object(), 'sequence': 7, 'reused': True}}, 'state_valid': False}
    public = public_sample(sample)
    assert public['images']['front'] == {'sequence':7, 'reused':True}
    assert json.loads(json.dumps(public))['state_valid'] is False
