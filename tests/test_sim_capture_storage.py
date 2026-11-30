"""Wrong disks and existing reserve thresholds are checked before creating a spool."""
import json
from types import SimpleNamespace
import pytest
from explorer4.sim import capture_storage as storage
from explorer4.data_safety import START_FREE,FINALIZE_RESERVE


@pytest.fixture
def configured(monkeypatch,tmp_path):
    (tmp_path/'configs').mkdir();(tmp_path/'checkpoints').mkdir();(tmp_path/'datasets/sim').mkdir(parents=True)
    policy={'schema':'native.simulation.storage.v1','spool_uuid':'external-fixture','output_uuid':'output-fixture'}
    (tmp_path/'configs/simulation-storage.json').write_text(json.dumps(policy));monkeypatch.setattr(storage,'DATA',tmp_path)
    def mount(arguments,**kwargs):
        path=arguments[arguments.index('--target')+1]
        uuid='external-fixture' if '/checkpoints' in path else 'output-fixture'
        return json.dumps({'filesystems':[{'uuid':uuid,'target':'/fixture-volume','fstype':'fixture'}]})
    monkeypatch.setattr(storage.subprocess,'check_output',mount)
    monkeypatch.setattr(storage.shutil,'disk_usage',lambda _:SimpleNamespace(free=10*1024**3))
    return tmp_path,policy


def test_prepared_spool_uses_the_existing_native_reserves_and_verified_volumes(configured):
    root,policy=configured;parent,receipt=storage.prepare()
    assert parent==root/'checkpoints/sim-staging' and parent.is_dir()
    assert receipt['start_reserve_bytes']==START_FREE==8*1024**3
    assert receipt['finalize_reserve_bytes']==FINALIZE_RESERVE==2*1024**3
    storage.capture(parent,receipt);storage.finalization({'storage_receipt':receipt})


def test_wrong_volume_fails_before_a_replacement_spool_directory_is_created(configured,monkeypatch):
    root,_=configured
    monkeypatch.setattr(storage.subprocess,'check_output',lambda *_,**__:json.dumps({'filesystems':[{'uuid':'unexpected'}]}))
    with pytest.raises(ValueError,match='identity'):storage.prepare()
    assert not (root/'checkpoints/sim-staging').exists()


def test_raw_capture_start_and_finalization_do_not_relax_the_native_reserves(configured,monkeypatch):
    root,_=configured
    monkeypatch.setattr(storage.shutil,'disk_usage',lambda _:SimpleNamespace(free=START_FREE-1))
    with pytest.raises(ValueError,match='reserve'):storage.prepare()
    monkeypatch.setattr(storage.shutil,'disk_usage',lambda _:SimpleNamespace(free=10*1024**3))
    parent,receipt=storage.prepare()
    monkeypatch.setattr(storage.shutil,'disk_usage',lambda _:SimpleNamespace(free=FINALIZE_RESERVE-1))
    with pytest.raises(ValueError,match='reserve'):storage.capture(parent,receipt)
    with pytest.raises(ValueError,match='reserve'):storage.finalization({'storage_receipt':receipt})


def test_legacy_simulation_receipts_do_not_acquire_fabricated_storage_provenance():
    assert storage.finalization({'domain':'sim'}) is None
