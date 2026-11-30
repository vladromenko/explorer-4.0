"""SIM MCAP boundaries only; fixtures do not establish actual DDS/save/replay."""
import json
from types import SimpleNamespace
import numpy as np
import pytest
from explorer4.sim import ros_capture_contract as contract
from explorer4.sim.ros_capture_quality import SimQuality
from explorer4.sim.ros_capture import Recorder
from explorer4 import fleet_capture
from explorer4.fleet_replay import ReplayIndex
from test_fleet_capture_quality import image


def context():return {'kind':'shared','world_id':'a'*32,'timeline_id':'b'*32,'robots':['so101','rosmaster','tank']}


def test_sim_allowlist_has_no_control_topics_or_fabricated_so101_sensors(tmp_path):
    topics=contract.topics(context());assert len(topics)==25
    assert topics['/clock']=='rosgraph_msgs/msg/Clock'
    assert not any('cmd' in topic or topic.startswith('/explorer3/') or '/so101/depth' in topic or '/so101/scan' in topic for topic in topics)
    for value in ({'kind':'REAL','world_id':'a'*32,'timeline_id':'b'*32},{'kind':'shared','world_id':'../outside','timeline_id':'b'*32}):
        with pytest.raises(ValueError):contract.prepare(value)
    command=contract.command(tmp_path,tmp_path/('a'*32),15)
    assert 'ROS_DOMAIN_ID=74' in command and 'EXPLORER4_CONTROL_BACKEND=simulation' in command
    assert '--read-only' in command and not any('/dev/' in part or 'privileged' in part for part in command)


def test_sim_source_zero_and_wall_receive_time_are_kept_in_distinct_domains(tmp_path):
    replay=ReplayIndex(tmp_path,domain='SIM');replay.start=1_700_000_000_000_000_000
    replay.latest['so101','rgb']=(np.zeros((8,8,3),np.uint8),{'received_ns':replay.start,'source_timestamp_ns':0})
    replay.render(replay.start+100_000_000)
    view=replay.frames[0]['views']['so101/rgb'];assert view['source_timestamp_ns']==0 and view['age_s']==.1
    replay.render(replay.start+2_000_000_000);assert not replay.frames[-1]['views']
    replay.finish();saved=json.loads((tmp_path/'replay.json').read_text());assert saved['domain']=='SIM'
    assert saved['source_clock']=='simulation_monotonic_ns' and not saved['hardware_synchronized']


def test_sim_zero_clock_is_valid_but_paused_duplicates_and_frozen_images_still_need_review():
    quality=SimQuality();topic='/homebrain_sim/shared/so101/rgb'
    for index in range(3):quality.observe(topic,image(0,b'constant','homebrain_sim/shared/w_a/t_b/so101/wrist_optical'),10**18+index*500_000_000)
    value=quality.summary();codes={row['code'] for row in value['issues']}
    assert 'source_clock_unavailable' not in codes
    assert {'duplicate_source_timestamp','constant_image_payload_needs_review'}<=codes
    assert value['domain']=='SIM' and not value['training_eligible']


def test_capture_validation_rejects_foreign_real_frames_and_time_reversal():
    recorder=Recorder.__new__(Recorder);recorder.context=context();recorder.last_clock=10;recorder.clocks=[]
    with pytest.raises(ValueError,match='Foreign frame'):recorder.validate('/homebrain_sim/shared/tank/rgb',image(1,b'a','tank/rgb'))
    with pytest.raises(ValueError,match='reversed'):recorder.validate('/clock',SimpleNamespace(clock=SimpleNamespace(sec=0,nanosec=1)))
    with pytest.raises(ValueError,match='source changed'):recorder.validate('/homebrain_sim/status',SimpleNamespace(data=json.dumps({'domain':'REAL'})))


def test_sim_capture_uses_same_native_slot_and_never_changes_charging_policy(tmp_path,monkeypatch):
    from explorer4.sim import ros_capture_contract
    monkeypatch.setattr(fleet_capture,'DATA',tmp_path);monkeypatch.setattr(fleet_capture,'_active',None)
    monkeypatch.setattr(ros_capture_contract,'prepare',lambda _:context())
    monkeypatch.setattr(ros_capture_contract,'save_visuals',lambda *_:{'file':'fixture.zip','sha256':'fixture'})
    monkeypatch.setattr(fleet_capture.shutil,'disk_usage',lambda _:SimpleNamespace(free=2*1024**3))
    monkeypatch.setattr(fleet_capture.threading,'Thread',lambda **_:SimpleNamespace(start=lambda:None))
    monkeypatch.setattr(fleet_capture,'charging_provenance',lambda:pytest.fail('SIM cannot read/write a physical motion policy'))
    result=fleet_capture.start(15,'codex_agent',{k:context()[k] for k in ('kind','world_id','timeline_id')})
    manifest=json.loads((fleet_capture.entry(result['id'])/'manifest.json').read_text())
    assert manifest['domain']=='SIM' and manifest['recording_actor']=='codex_agent' and manifest['capture_class']=='TECHNICAL'
    assert not manifest['training_eligible'] and manifest['motion_commands_sent']==0
    assert 'explorer4.sim.ros_capture' in fleet_capture.command(result['id'],15)
    with pytest.raises(ValueError,match='уже'):fleet_capture.start(15,'codex_agent',{k:context()[k] for k in ('kind','world_id','timeline_id')})
