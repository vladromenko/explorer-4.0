"""Saved-stream quality review is independent of save completion and robot admission."""
from types import SimpleNamespace
from explorer4.fleet_capture_quality import Quality,stored


def image(stamp, payload, frame='tank/rgb_camera_link'):
    return SimpleNamespace(header=SimpleNamespace(stamp=SimpleNamespace(sec=int(stamp),nanosec=round(stamp%1*10**9)),frame_id=frame),data=payload)


def test_sparse_constant_payload_and_clock_regression_require_review(tmp_path):
    quality=Quality();topic='/explorer3/robots/tank/rgb'
    for stamp in (10.,10.5,14.5,14.4):quality.observe(topic,image(stamp,b'unchanged'),round(stamp*10**9))
    receipt=quality.save(tmp_path);assert receipt==stored(tmp_path)
    assert receipt['status']=='needs_review' and not receipt['training_eligible']
    codes={row['code'] for row in receipt['issues']}
    assert {'message_gap','timestamp_regression','constant_image_payload_needs_review'}<=codes
    assert receipt['streams'][topic]['source_max_gap_ns']==4_000_000_000
    assert receipt['cause']=='not_inferred'


def test_continuous_unique_observations_remain_technical_not_demonstrations(tmp_path):
    quality=Quality();topic='/explorer3/robots/tank/depth'
    for index in range(5):quality.observe(topic,image(100+index*.5,bytes([index])),100_000_000_000+index*500_000_000)
    value=quality.save(tmp_path)
    assert value['status']=='accepted_technical' and value['issues']==[] and not value['training_eligible']
    assert value['streams'][topic]['distinct_image_payloads']==5
    assert not value['hardware_synchronized']


def test_missing_history_is_not_silently_quality_accepted(tmp_path):
    assert stored(tmp_path)['status']=='not_checked'
    (tmp_path/'quality.json').write_text('{')
    assert stored(tmp_path)['status']=='not_checked'
    assert Quality().summary()['status']=='needs_review'


def test_missing_clock_and_changed_frame_do_not_claim_native_camera_failure():
    quality=Quality();topic='/explorer3/robots/tank/rgb'
    quality.observe(topic,image(0,b'a'),100)
    quality.observe(topic,image(1,b'b','another/frame'),200)
    value=quality.summary();codes={row['code'] for row in value['issues']}
    assert {'source_clock_unavailable','source_frame_changed'}<=codes
    assert value['cause']=='not_inferred'


def test_repeated_source_snapshot_is_not_new_temporal_evidence():
    quality=Quality();topic='/explorer3/robots/tank/rgb'
    quality.observe(topic,image(5,[1]),100)
    quality.observe(topic,image(5,[2]),200)
    value=quality.summary()
    assert value['status']=='needs_review'
    assert value['streams'][topic]['distinct_image_payloads']==2
    assert any(row['code']=='duplicate_source_timestamp' for row in value['issues'])
