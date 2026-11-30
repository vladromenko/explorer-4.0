"""Fault injection after native save never opens a second writer for that capture."""
import fcntl
import json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from explorer4.sim import import_episode as importer,import_recovery as recovery
from explorer4.sim.recording_intent import intent


@pytest.fixture
def retained(monkeypatch,tmp_path):
    root=tmp_path/'staging/sim'/'capture';root.mkdir(parents=True)
    meta={**intent({'actor':'codex_agent'}),'domain':'sim','frames':2,'profile':'so101_pick_place_sim',
          'session':'capture','scene':'technical-fixture','model':{'xml_sha256':'fixture'},'lineage':'capture',
          'outcome':'aborted','simulation_world_id':'virtual-world','timeline_id':'virtual-clock'}
    (root/'manifest.json').write_text(json.dumps(meta));rows=[];ident='a'*32
    monkeypatch.setattr(importer,'DATA',tmp_path);monkeypatch.setattr(recovery,'DATA',tmp_path)
    monkeypatch.setattr(recovery,'candidates',lambda _:rows)
    def finish(*_):
        destination=tmp_path/'datasets/sim'/meta['profile']/ident;destination.mkdir(parents=True)
        (destination/'provenance.json').write_text(json.dumps({'domain':'sim','hardware':meta}))
        rows.append({'id':ident,'dataset':str(destination),**{k:meta[k] for k in ('profile','session','scene','frames')}})
        return ident
    writer=Mock(return_value=SimpleNamespace(finish=finish));monkeypatch.setattr(importer,'EpisodeWriter',writer)
    monkeypatch.setattr(importer,'add_samples',Mock())
    validate=Mock(return_value={'episode_id':ident,'readback':'PASS'});monkeypatch.setattr(importer,'validate',validate)
    return SimpleNamespace(root=root,meta=meta,rows=rows,ident=ident,writer=writer,validate=validate,finish=finish)


def test_validation_failure_after_authoritative_save_is_retried_without_a_second_export(retained):
    r=retained;r.validate.side_effect=[ValueError('Injected readback failure'),{'episode_id':r.ident,'readback':'PASS'}]
    with pytest.raises(ValueError,match='Injected'):importer.ingest(r.root)
    assert (r.root/'native-saved.json').exists() and not (r.root/'imported.json').exists()
    result=importer.ingest(r.root)
    assert result['episode_id']==r.ident and result['readback']=='PASS'
    assert r.writer.call_count==1 and r.validate.call_count==2 and len(r.rows)==1


def test_restart_between_catalog_commit_and_receipt_write_recovers_the_same_native_id(retained):
    r=retained;r.finish()
    assert not (r.root/'native-saved.json').exists()
    assert importer.ingest(r.root)['episode_id']==r.ident
    r.writer.assert_not_called();assert len(r.rows)==1


def test_cached_receipt_is_revalidated_and_conflicting_identity_is_preserved_for_review(retained):
    r=retained;importer.ingest(r.root);assert importer.ingest(r.root)['episode_id']==r.ident
    assert r.validate.call_count==2 and r.writer.call_count==1
    (r.root/'native-saved.json').write_text(json.dumps({'episode_id':'b'*32}))
    with pytest.raises(ValueError,match='Conflicting'):importer.ingest(r.root)
    assert r.writer.call_count==1 and (r.root/'native-saved.json').exists()


def test_two_concurrent_importers_cannot_both_start_writers(retained):
    r=retained
    with (r.root/'.native-import.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with pytest.raises(ValueError,match='already has'):importer.ingest(r.root)
    r.writer.assert_not_called()


@pytest.mark.parametrize('change',['model','actor','outside_storage','duplicate'])
def test_ambiguous_or_incompatible_saved_data_is_retained_without_reexport(retained,change,tmp_path):
    r=retained;r.finish();path=tmp_path/'datasets/sim'/r.meta['profile']/r.ident/'provenance.json'
    raw=json.loads(path.read_text())
    if change=='model':raw['hardware']['model']={'xml_sha256':'different'}
    if change=='actor':raw['hardware']['recording_actor']='human_operator'
    path.write_text(json.dumps(raw))
    if change=='outside_storage':r.rows[0]['dataset']=str(tmp_path/'unexpected')
    if change=='duplicate':r.rows.append(dict(r.rows[0]))
    with pytest.raises(ValueError):importer.ingest(r.root)
    r.writer.assert_not_called();assert path.exists()
