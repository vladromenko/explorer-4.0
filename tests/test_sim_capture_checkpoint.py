"""A process interruption retains actual spool rows with an explicit incomplete boundary."""
import json
import numpy as np
import pytest
from explorer4.sim import capture as module,import_episode as importer,capture_storage


class Env:
    profile='so101_pick_place_sim';camera='wrist';phase='fixture';lag_s=.1;elapsed=0.
    manifest={'xml_sha256':'fixture'};episode_parameters={}
    def step(self,action):pass
    def reset(self):pass
    def observation(self):return {'state':np.zeros(6)}
    def render(self):return np.zeros((16,16,3),dtype=np.uint8)
    def applied_command(self):return [0.]*6


def test_guarded_capture_checkpoints_do_not_masquerade_as_finished_episodes(monkeypatch,tmp_path):
    monkeypatch.setattr(module,'DATA',tmp_path);monkeypatch.setattr(importer,'DATA',tmp_path)
    monkeypatch.setattr(capture_storage,'capture',lambda *_:None)
    env=Env();cap=module.SimCapture(env,1,'technical_agent');cap.meta['storage_receipt']={'fixture':True}
    cap.checkpoint();assert json.loads((cap.root/'manifest.json').read_text())['frames']==0
    cap.add(env,[0.]*6);cap.checkpoint()
    interrupted=json.loads((cap.root/'manifest.json').read_text())
    assert interrupted['capture_state']=='incomplete' and interrupted['frames']==1
    assert interrupted['outcome']=='aborted' and interrupted['termination_reason']=='capture_interrupted_before_finish'
    assert len((cap.root/'samples.jsonl').read_text().splitlines())==1
    with pytest.raises(ValueError,match='Interrupted'):importer.ingest(cap.root)
    cap.finish('aborted','explicit_stop')
    closed=json.loads((cap.root/'manifest.json').read_text())
    assert closed['capture_state']=='closed' and closed['termination_reason']=='explicit_stop'


def test_tank_shared_profile_keeps_its_honest_feedback_limit(monkeypatch,tmp_path):
    monkeypatch.setattr(module,'DATA',tmp_path)
    env=Env();env.source_profile='tank_dock_sim';env.profile='tank_dock_sim_shared_interactive_v1'
    cap=module.SimCapture(env,1,'technical_agent');cap.add(env,[0.]*6);cap.finish('aborted','fixture')
    row=json.loads((cap.root/'samples.jsonl').read_text())
    assert row['measured_response_kind']=='previous_command_estimate_no_wheel_feedback'
