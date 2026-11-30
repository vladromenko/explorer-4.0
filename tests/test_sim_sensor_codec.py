"""Binary observations have a bounded explicit SIM identity, never a live hardware packet."""
import copy
import numpy as np
import pytest
from explorer4.sim import sensor_codec


def metadata():
    return {'schema':'explorer.sim-observation-packet.v1','domain':'SIM','world_id':'a'*32,'timeline_id':'b'*32,'simulation_time_ns':0,
        'robots':{'so101':{'camera':{'projection':{'width':6,'height':4}}},'tank':{'camera':{'projection':{'width':2,'height':2}},
            'scans':{'scan':{'count':2,'range_min':.05,'range_max':12}}}}}


def test_camera_transport_preserves_identity_dimensions_and_lossless_depth_and_range():
    rgb=np.full((4,6,3),120,np.uint8);depth=np.array([[.1,1.2],[3.4,5.6]],np.float32);ranges=np.array([1.,float('inf')],np.float32)
    packet=sensor_codec.decode(sensor_codec.encode(metadata(),{'so101__rgb':rgb,'tank__depth':depth,'tank__scan':ranges}))
    assert packet['meta']==metadata() and packet['arrays']['so101__rgb'].shape==rgb.shape
    assert np.array_equal(packet['arrays']['tank__depth'],depth) and np.array_equal(packet['arrays']['tank__scan'],ranges)


@pytest.mark.parametrize('patch',[{'domain':'REAL'},{'world_id':'foreign'},{'timeline_id':''},{'simulation_time_ns':-1},{'robots':{'hardware':{}}}])
def test_other_domains_missing_timeline_and_invalid_clock_are_rejected(patch):
    with pytest.raises(ValueError):sensor_codec.decode(sensor_codec.encode({**metadata(),**patch},{}))


def test_control_arrays_and_oversized_payloads_are_rejected():
    with pytest.raises(ValueError,match='Unknown observation array'):sensor_codec.decode(sensor_codec.encode(metadata(),{'actuator_command':np.zeros(6)}))
    with pytest.raises(ValueError,match='too large'):sensor_codec.decode(b'x'*(16*1024**2+1))


def test_camera_array_must_match_its_declared_identity_and_projection():
    with pytest.raises(ValueError,match='Invalid diagnostic RGB'):
        sensor_codec.decode(sensor_codec.encode(metadata(),{'so101__rgb':np.zeros((2,3,3),np.uint8)}))
    with pytest.raises(ValueError,match='Invalid native metric depth'):
        sensor_codec.decode(sensor_codec.encode(metadata(),{'so101__depth':np.ones((4,6),np.float32)}))
