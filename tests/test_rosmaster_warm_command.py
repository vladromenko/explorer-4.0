"""Real HTTPX MockTransport; cold channel delay, no network/device or motion."""
import socket
import threading
import time

import httpx
import pytest

from explorer4 import rosmaster_control as rc


class Station:
    def __init__(self):
        self.armed = False;self.last_command = None;self.reason = None
        self.sessions = [];self.commands = [];self.clients = [];self.on_warm = None
        self.reject = False

    def handle(self, channel, request):
        path = request.url.path
        if path == '/health':
            if self.on_warm:
                callback, self.on_warm = self.on_warm, None
                callback()
            return httpx.Response(200, json={'status': {'reason': self.reason}})
        if path == '/session':
            self.sessions.append(channel)
            if self.reject:return httpx.Response(409, json={'detail': 'rejected fixture'})
            self.armed = True;self.last_command = time.monotonic()
            return httpx.Response(200, json={'lease': 'fixture-lease'})
        if path == '/stop':
            self.armed = False
            return httpx.Response(200, json={'armed': False})
        assert path == '/command'
        if not self.armed or time.monotonic()-self.last_command > .4:
            self.armed = False;self.reason = 'Operator heartbeat expired'
            return httpx.Response(409, json={'detail': self.reason})
        self.commands.append(channel);self.last_command = time.monotonic()
        return httpx.Response(200, json={'armed': True, 'reason': None})

    def connection(self, timeout=2):
        time.sleep(.5)  # Native watchdog must not run while a new channel is cold.
        number = len(self.clients)
        client = httpx.Client(base_url='http://fixture', timeout=timeout,
            transport=httpx.MockTransport(lambda request: self.handle(number, request)))
        self.clients.append(client)
        return client


class Activity:
    active = 0

    def __init__(self, *args, **kwargs):pass
    def __enter__(self):Activity.active += 1;return self
    def __exit__(self, *args):Activity.active -= 1


@pytest.fixture
def station(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):raise AssertionError('No outbound network or hardware')
    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    value = Station();Activity.active = 0
    monkeypatch.setattr(rc, 'DATA', tmp_path)
    monkeypatch.setattr(rc, 'connection', value.connection)
    monkeypatch.setattr(rc, '_connection', value.connection)
    monkeypatch.setattr(rc, 'enabled', lambda: True)
    monkeypatch.setattr('explorer4.local_work.hardware_allowed', lambda *_: True)
    monkeypatch.setattr('explorer4.local_work.require_motion_mode', lambda *_: None)
    monkeypatch.setattr('explorer4.resources.ResourceLease', Activity)
    operator = rc.Operator();operator.agent_reason = lambda: value.reason
    yield operator, value
    operator.done.set();operator.thread.join(3)
    for client in value.clients:client.close()
    if operator.activity:operator.activity.__exit__(None,None,None);operator.activity = None


def focused(operator):
    done = threading.Event()
    def feed():
        while not done.wait(.01):operator.input('browser', rc.ZERO.copy())
    operator.input('browser', rc.ZERO.copy())
    thread = threading.Thread(target=feed);thread.start()
    return done, thread


def wait_for(predicate, seconds=2):
    end = time.monotonic()+seconds
    while not predicate() and time.monotonic() < end:time.sleep(.01)
    assert predicate()


def test_first_command_reuses_warm_session_channel_before_native_watchdog(station):
    operator, value = station;done, thread = focused(operator)
    try:
        operator.enable('browser','rosmaster_dock','joint',True)
        wait_for(lambda: len(value.commands) >= 3)
        assert operator.lease == 'fixture-lease' and value.armed
        assert set(value.commands) == {value.sessions[0]}
        assert len(value.clients) == 1
        assert operator.COMMAND_TIMEOUT_S == .25 and operator.COMMAND_LOST_S == .8
        assert operator.INPUT_HOLD_S == .25 and operator.BROWSER_LOST_S == 3.
    finally:done.set();thread.join(1)


def test_warmup_does_not_authorize_expired_browser_input(station):
    operator, value = station;operator.input('browser',rc.ZERO.copy())
    with pytest.raises(RuntimeError,match='активную вкладку'):
        operator.enable('browser','rosmaster_dock','joint',True)
    assert not value.sessions and operator.lease is None
    assert all(client.is_closed for client in value.clients) and Activity.active == 0


@pytest.mark.parametrize('change',['stop','nonneutral','revoked'])
def test_changed_authority_during_warmup_never_arms(station, monkeypatch, change):
    operator, value = station;done, thread = focused(operator)
    def mutate():
        if change == 'stop':operator.stop('fixture STOP during warmup')
        elif change == 'revoked':monkeypatch.setattr(rc,'enabled',lambda:False)
        else:
            done.set();thread.join(1)
            operator.input('browser',{**rc.ZERO,'drive':[1,0,0]})
    value.on_warm = mutate
    try:
        with pytest.raises((RuntimeError,PermissionError)):
            operator.enable('browser','rosmaster_dock','joint',True,expected_generation=0)
        assert not value.sessions and operator.lease is None
        assert all(client.is_closed for client in value.clients) and Activity.active == 0
    finally:done.set();thread.join(1)


def test_rejected_native_enable_closes_prepared_channel(station):
    operator, value = station;done, thread = focused(operator);value.reject = True
    try:
        with pytest.raises(RuntimeError,match='rejected fixture'):
            operator.enable('browser','rosmaster_dock','joint',True)
        assert len(value.sessions) == 1 and not value.commands and operator.lease is None
        assert all(client.is_closed for client in value.clients) and Activity.active == 0
    finally:done.set();thread.join(1)
