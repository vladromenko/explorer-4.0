"""Renderer and encoding boundaries only; no camera device, controller or live worker."""
import io,json,time
from types import SimpleNamespace
from unittest.mock import Mock
import numpy as np
from explorer4.sim import sensor_cache,sensor_snapshot


def worker():return SimpleNamespace(world_id='a'*32,timeline_id='b'*32,state={})


def test_unrequested_observations_never_render_or_start_an_encoder(monkeypatch):
    value=worker();value.observation_cache=sensor_cache.Cache();sample=Mock();monkeypatch.setattr(sensor_snapshot,'sample',sample)
    sensor_cache.sample_requested(value);sample.assert_not_called();assert value.observation_cache.thread is None


def test_cached_packet_is_bound_to_world_timeline_and_has_explicit_simulation_metadata(monkeypatch):
    value=worker();meta={'domain':'SIM','world_id':value.world_id,'timeline_id':value.timeline_id}
    sample=Mock(return_value=(meta,{'scan':np.array([1.,float('inf')],np.float32)}));monkeypatch.setattr(sensor_snapshot,'sample',sample)
    assert sensor_cache.request(value) is None;sensor_cache.sample_requested(value);value.observation_cache.thread.join(3)
    payload=sensor_cache.request(value)
    with np.load(io.BytesIO(payload),allow_pickle=False) as data:
        assert json.loads(data['metadata'].tobytes())==meta and np.isinf(data['scan'][1])
    value.timeline_id='c'*32;assert sensor_cache.request(value) is None
    sensor_cache.close(value)


def test_depth_failure_always_restores_rgb_mode_for_native_recording():
    renderer=SimpleNamespace(enable_depth_rendering=Mock(),disable_depth_rendering=Mock(),update_scene=Mock(),render=Mock(side_effect=RuntimeError('Injected depth failure')))
    import pytest
    with pytest.raises(RuntimeError):sensor_snapshot.depth(renderer,None,None,'camera')
    renderer.disable_depth_rendering.assert_called_once()


def test_missing_client_and_inflight_encoder_cannot_accumulate_render_requests(monkeypatch):
    value=worker();value.observation_cache=sensor_cache.Cache();cache=value.observation_cache
    sample=Mock();monkeypatch.setattr(sensor_snapshot,'sample',sample)
    cache.until=time.monotonic()+1;cache.busy=True;sensor_cache.sample_requested(value)
    cache.busy=False;cache.until=0;sensor_cache.sample_requested(value);sample.assert_not_called()


def test_closed_cache_rejects_late_encoder_result():
    cache=sensor_cache.Cache();cache.close();cache.encode(('world','timeline'),time.monotonic(),{'domain':'SIM'},{'scan':np.ones(2)})
    assert cache.latest is None and cache.closed and not cache.busy
