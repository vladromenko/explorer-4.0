"""Nonphysical lidar transport, expiry, fallback and reconnection checks."""
import json
import threading
import time
import numpy as np
from explorer4 import lab_lidar as lidar


def packet(age=.05, rear=False):
    info = {'age_s': age, 'angle_min': 0, 'angle_increment': .1, 'range_min': .05,
            'range_max': 12, 'sequence': 7, 'source_timestamp_ns': 123, 'frame_id': 'fixture_laser'}
    names = ('scan', 'scan_rear') if rear else ('scan',)
    return {'meta': {'streams': {name: dict(info) for name in names}},
            'arrays': {name: np.array([.2, np.nan, np.inf, .01, 14, 2]) for name in names},
            'received_ns': time.monotonic_ns(), 'request_elapsed_s': .02}


def test_invalid_returns_and_expired_distances_are_not_displayed():
    scan = lidar.describe(packet(), 'scan', 'fixture')
    fresh = lidar.current(scan, scan['cached_at'])
    assert fresh['fresh'] and fresh['nearest_m'] == .2 and fresh['valid_count'] == 2
    assert fresh['ranges_m'] == [.2, None, None, None, None, 2]
    json.dumps(fresh, allow_nan=False)
    stale = lidar.current(scan, scan['cached_at']+2)
    assert not stale['fresh'] and stale['ranges_m'] == [] and stale['nearest_m'] is None


def test_stale_ros_observer_uses_existing_agent_without_acquiring_hardware(monkeypatch):
    calls = []
    def observer(robot, isolated=False):
        calls.append(('observer', isolated))
        return packet(20, True), 'fixture_observer'
    def agent(robot):
        calls.append(('agent', robot))
        return packet(.01, True), 'fixture_agent'
    monkeypatch.setattr(lidar, 'sensor_packet', observer)
    monkeypatch.setattr(lidar, 'agent_packet', agent)
    scans = lidar.fetch('rosmaster')
    assert calls == [('observer', False), ('agent', 'rosmaster')]
    assert set(scans) == {'scan', 'scan_rear'}
    assert all(value['source'] == 'fixture_agent' for value in scans.values())


def test_failed_source_expires_and_later_request_recovers(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(lidar.time, 'monotonic', lambda: now[0])
    available = [True]
    def fetch(robot):
        return {'scan': lidar.describe(packet(), 'scan', 'fixture')} if available[0] else {}
    monkeypatch.setattr(lidar, 'fetch', fetch)
    reader = lidar.LidarReadback()
    assert reader.read('tank')['scans'][0]['fresh']
    available[0] = False;now[0] += 3
    assert reader.read('tank')['scans'][0]['nearest_m'] is None
    available[0] = True;now[0] += 1
    assert reader.read('tank')['scans'][0]['fresh']


def test_concurrent_requests_share_one_bounded_refresh(monkeypatch):
    entered = threading.Event();release = threading.Event();calls = []
    def fetch(robot):
        calls.append(robot);entered.set();assert release.wait(2)
        return {'scan': lidar.describe(packet(), 'scan', 'fixture')}
    monkeypatch.setattr(lidar, 'fetch', fetch)
    reader = lidar.LidarReadback()
    worker = threading.Thread(target=reader.read, args=('tank',))
    worker.start();assert entered.wait(2)
    assert reader.read('tank')['refreshing']
    release.set();worker.join(2)
    assert calls == ['tank'] and reader.read('tank')['scans'][0]['fresh']
