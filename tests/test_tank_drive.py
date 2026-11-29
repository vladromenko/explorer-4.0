"""Tank driving from the Explorer panel: native controller, clamps, TTL zero, no permit files."""
import time

import pytest

from agents.tank import agent, limits, motion_permission


class Board:
    def __init__(self, battery=7.6):
        self.sent, self.battery = [], battery
    def status(self):
        return {'battery_voltage': self.battery, 'battery_received_ns': time.monotonic_ns(), 'imu': None,
                'imu_received_ns': None, 'latched': False, 'reason': None}
    def command(self, v, w):
        self.sent.append([v, w]); return {'action': [v, w], 'send_start_ns': 1, 'send_end_ns': 2, 'motor_targets_rps': []}
    def stop(self):
        self.sent.append('STOP')
    def close(self):
        pass


@pytest.fixture
def hw(tmp_path, monkeypatch):
    (tmp_path/'config.json').write_text('{"motion_state":"released"}')
    monkeypatch.setattr(agent, 'ROOT', tmp_path)
    h = agent.Hardware()
    yield h
    h.done.set(); h.watchdog.join(timeout=1)


def arm(h, board):
    h.board = board; h.armed = True; h.lease = 'op'; h.expires = time.monotonic() + 1


def test_no_permit_files_gate_motion(tmp_path):
    (tmp_path / 'incident-block.json').write_text('{}')          # legacy files are ignored
    (tmp_path/'config.json').write_text('{"motion_state":"released"}')
    assert motion_permission.require_motion_permission(tmp_path) is None
    assert motion_permission.limited_command(tmp_path, .2, .5) == (.2, .5)


def test_speed_clamps_follow_factory_ceiling(tmp_path):
    value = limits.load(tmp_path)
    assert limits.clip(value, 5., -9.) == (.3, -1.)                         # manual defaults
    (tmp_path / 'configs').mkdir()
    (tmp_path / 'configs/tank-limits.json').write_text('{"version":2,"manual":{"v":0.9,"w":3.0}}')
    assert limits.clip(limits.load(tmp_path), 5., -9.) == (.6, -2.)        # never above the factory ceiling


def test_drives_without_camera_lidar_imu(hw):
    arm(hw, Board())
    out = hw.command('op', 1, .2, .5)
    assert out['accepted_by_agent'] and hw.board.sent[-1] != [0., 0.]
    assert not out['motion_paused']


def test_command_pause_sends_zero_but_keeps_session(hw):
    arm(hw, Board())
    for i in range(1, 12):
        hw.command('op', i, .3, 0.)
    hw.expires = time.monotonic() - .01
    deadline = time.monotonic() + 1
    while hw.board.sent[-1] != [0., 0.] and time.monotonic() < deadline:
        time.sleep(.01)
    assert hw.board.sent[-1] == [0., 0.] and hw.armed
    assert hw.command('op', 99, .2, 0.)['accepted_by_agent']      # resumes without a new start


def test_low_but_usable_battery_does_not_block(hw):
    arm(hw, Board(battery=6.6)); hw.battery = 6.6
    assert hw.command('op', 1, .2, 0.)['action'] != [0., 0.]


def test_deep_discharge_and_optional_obstacle_stop():
    value = limits.load('/nonexistent')
    assert limits.guard(value, .2, 0., battery=6.0)[0] == (0., 0.)
    assert limits.guard(value, .2, 0., battery=7.5, front=.05)[0] == (.2, 0.)      # obstacle stop off by default
    value['obstacle_stop'] = True
    assert limits.guard(value, .2, .3, battery=7.5, front=.05)[0] == (0., .3)       # turning in place still allowed
    assert limits.guard(value, -.2, 0., battery=7.5, front=.05)[0] == (-.2, 0.)     # reversing away allowed


def test_stop_always_works(hw):
    arm(hw, Board())
    hw.stop('STOP')
    assert hw.board.sent[-1] == 'STOP' and not hw.armed


@pytest.fixture
def command_http(hw, monkeypatch):
    from fastapi.testclient import TestClient

    arm(hw, Board())
    monkeypatch.setattr(agent, 'hardware', hw)
    monkeypatch.setattr(agent, 'CONFIG', {'allowed_clients': ['testclient'], 'token': 'test-token'})
    # The in-process transport without a lifespan uses only our explicit fake hardware.
    client = TestClient(agent.app, headers={'X-Explorer-Token': 'test-token'})
    yield lambda seq, **fields: client.post('/command', json={
        'lease': 'op', 'sequence': seq, 'v': .5, 'w': .5, **fields})
    client.close()


@pytest.mark.parametrize('mode,flag', [('manual', True), ('policy', False), ('replay', False)])
def test_http_autonomous_sources_stop_before_fake_board_on_expired_sensor(hw, command_http, mode, flag):
    hw.mode = mode
    hw.scan_front = hw.scan_rear = 1.0
    hw.scan_time = time.monotonic_ns() - 600_000_000
    hw.ramp.previous = (.15, .4)
    for index, reason in enumerate(('лидара', 'камеры', 'глубины')):
        if index >= 1:
            hw.scan_time = time.monotonic_ns()
        if index == 2:
            hw.image_info = {'received_ns': time.monotonic_ns()}
            hw.environment = True
        result = command_http(index, autonomous_goal=flag)
        assert result.status_code == 200
        assert result.json()['autonomous_guard'] and reason in result.json()['pause_reason']
        assert hw.board.sent[-1] == [0., 0.]


def test_http_goal_adds_policy_caps_to_manual_caps_and_keeps_plain_manual(hw, command_http, tmp_path):
    import json

    (tmp_path / 'configs').mkdir()
    (tmp_path / 'configs/tank-limits.json').write_text(json.dumps(
        {'version': 2, 'manual': {'v': .20, 'w': .22}, 'policy': {'v': .08, 'w': .40}}))
    hw.ramp.previous = (.20, .22)
    ordinary = command_http(1)
    assert ordinary.status_code == 200 and not ordinary.json()['autonomous_guard']
    assert hw.board.sent[-1] == [.20, .22]
    hw.scan_front = hw.scan_rear = 1.0
    hw.scan_time = time.monotonic_ns()
    hw.image_info = {'received_ns': time.monotonic_ns()}
    automatic = command_http(2, autonomous_goal=True)
    assert automatic.status_code == 200 and automatic.json()['autonomous_guard']
    assert hw.board.sent[-1] == [.08, .22]
    assert command_http(3, autonomous_goal='false').status_code == 422
    assert len(hw.board.sent) == 2


def test_onboard_health_attests_only_the_current_open_lease(hw):
    import hashlib
    assert hw.status()['autonomous_command_guard'] == {'version':1,'lease_sha256':None}
    arm(hw, Board())
    assert hw.status()['autonomous_command_guard']['lease_sha256'] == hashlib.sha256(b'op').hexdigest()
    hw.lease='next'
    assert hw.status()['autonomous_command_guard']['lease_sha256'] == hashlib.sha256(b'next').hexdigest()
    hw.armed=False
    assert hw.status()['autonomous_command_guard']['lease_sha256'] is None


def test_legacy_limits_guard_the_real_command_entry_point(tmp_path, monkeypatch):
    from pathlib import Path
    from shutil import copyfile

    monkeypatch.setattr(agent, 'ROOT', tmp_path)
    config = tmp_path / 'configs/tank-limits.json'
    config.parent.mkdir()
    copyfile(Path(__file__).resolve().parents[1] / 'configs/tank-limits.json', config)
    hw = agent.Hardware()
    try:
        arm(hw, Board())
        active = hw.status()['limits']
        assert active['manual']['v'] == .2
        assert active['command_ttl_s'] == .35
        assert active['acceleration'] == {'v': .5, 'w': 2.}
        assert active['battery_stop_v'] == 6.9
        assert active['autonomous_stop_m'] >= .25

        def sensor_sample():
            stamp = time.monotonic_ns()
            hw.scan_front = hw.scan_rear = .6
            hw.scan_time = hw.depth_time = hw.imu_time = hw.battery_time = stamp
            hw.image_info = {'received_ns': stamp}
            hw.imu = [0., 0., 1., 0., 0., 0.]
            hw.battery = 7.4

        def command(number):
            hw.ramp.previous = (.2, 0.)
            return hw.command('op', number, .3, 0., autonomous_goal=True)

        sensor_sample()
        assert command(1)['action'] == [.1, 0.]
        sensor_sample()
        hw.imu_time -= 600_000_000
        assert command(2)['action'] == [0., 0.]
        sensor_sample()
        hw.imu = [.5, 0., .86, 0., 0., 0.]
        assert command(3)['action'] == [0., 0.]
        sensor_sample()
        hw.battery = 6.8
        assert command(4)['action'] == [0., 0.]
        sensor_sample()
        hw.scan_front = .21
        assert command(5)['action'] == [0., 0.]
        sensor_sample()
        assert command(6)['action'] == [.1, 0.]
        with hw.lock:
            hw.expires = time.monotonic() - .01
            with pytest.raises(PermissionError, match='Срок команды'):
                command(7)
        assert not hw.armed and hw.board.sent[-1] == 'STOP'
    finally:
        hw.done.set()
        hw.watchdog.join(timeout=1)
