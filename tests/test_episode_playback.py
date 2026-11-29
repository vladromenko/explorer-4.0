"""Native readback uses finalized catalog entries and bounded sidecar windows."""
import json
import pytest
from fastapi import HTTPException
from explorer4 import episode_playback as playback


def test_receipt_and_windows_keep_native_identity_and_actual_actor(monkeypatch,tmp_path):
    ident='a'*32;root=tmp_path/'dataset';root.mkdir()
    provenance={'domain':'sim','hardware':{'recording_actor':'codex_agent','training_eligible':False}}
    (root/'provenance.json').write_text(json.dumps(provenance))
    rows=[{'frame_index':i,'action':[i],'observation.state':[i-.5],'applied_command':[i-.25]} for i in range(5)]
    (root/'research.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))
    monkeypatch.setattr(playback,'files',lambda value:({'id':value,'frames':5},root));monkeypatch.setattr(playback,'DATA',tmp_path)
    result=playback.receipt(ident)
    assert result['read_only'] is True and result['provenance']==provenance
    assert result['validation']['readback']=='not_available'
    window=playback.samples(ident,2,2)
    assert window['episode_id']==ident and window['total']==5 and window['samples']==rows[2:4]
    for offset,limit in ((-1,2),(0,0),(0,241)):
        with pytest.raises(HTTPException):playback.samples(ident,offset,limit)


@pytest.mark.parametrize('ident',['../private','a'*31,'g'*32])
def test_native_paths_are_never_selected_by_the_browser(ident):
    with pytest.raises(HTTPException):playback.files(ident)
