"""Observation requests cannot claim inputs, render on HTTP threads or block physics on I/O."""
from types import SimpleNamespace
from unittest.mock import Mock
from explorer4.sim import sensor_http


class Guard:
    held=False
    def __enter__(self):self.held=True
    def __exit__(self,*_):self.held=False


def fixture(path):
    guard=Guard();worker=SimpleNamespace(guard=guard,command=Mock(),observation_cache=SimpleNamespace(error=None))
    def write(_value):assert not guard.held,'A slow observer must not hold the physics lock'
    handler=SimpleNamespace(path=path,respond=Mock(side_effect=lambda *_:write(None)),send_response=Mock(),send_header=Mock(),end_headers=Mock(),wfile=SimpleNamespace(write=Mock(side_effect=write)))
    return handler,worker


def test_state_request_only_reads_and_sends_outside_physics_guard(monkeypatch):
    handler,worker=fixture('/observations/state');value={'domain':'SIM','world_id':'a'*32}
    read=Mock(return_value=value);monkeypatch.setattr(sensor_http.sensor_state,'state',read)
    assert sensor_http.get(handler,worker);handler.respond.assert_called_once_with(200,value)
    worker.command.assert_not_called();assert not hasattr(worker,'lease')


def test_cached_packet_network_write_does_not_hold_worker_lock_or_send_commands(monkeypatch):
    handler,worker=fixture('/observations/packet');read=Mock(return_value=b'bounded-packet')
    monkeypatch.setattr(sensor_http.sensor_cache,'request',read)
    assert sensor_http.get(handler,worker);handler.wfile.write.assert_called_once_with(b'bounded-packet')
    worker.command.assert_not_called();handler.send_response.assert_called_once_with(200)


def test_pending_cache_does_not_render_or_start_a_controller(monkeypatch):
    handler,worker=fixture('/observations/packet');monkeypatch.setattr(sensor_http.sensor_cache,'request',lambda _:None)
    assert sensor_http.get(handler,worker);handler.respond.assert_called_once_with(202,{'phase':'waiting_for_native_render_thread','error':None})
    worker.command.assert_not_called()


def test_bad_observation_is_reported_without_changing_motion_ownership(monkeypatch):
    handler,worker=fixture('/observations/state');monkeypatch.setattr(sensor_http.sensor_state,'state',Mock(side_effect=ValueError('Invalid native data')))
    assert sensor_http.get(handler,worker);handler.respond.assert_called_once_with(503,{'error':'Invalid native data'})
    worker.command.assert_not_called()


def test_foreign_paths_do_not_create_observers(monkeypatch):
    handler,worker=fixture('/actuate');read=Mock();monkeypatch.setattr(sensor_http.sensor_cache,'request',read)
    assert sensor_http.get(handler,worker) is False;read.assert_not_called();worker.command.assert_not_called()
