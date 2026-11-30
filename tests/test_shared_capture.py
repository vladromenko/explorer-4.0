"""Software fixtures keep shared camera clocks, partial native saves and actors explicit."""
import copy
import json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from explorer4.sim import shared_capture as module
from explorer4.profiles import profile


class Capture:
    serial=0
    def __init__(self,view,seed,source,*,spool_parent):
        Capture.serial+=1;self.ident=f'{Capture.serial:032x}';self.count=0;self.samples=[]
        self.root=spool_parent/self.ident;self.root.mkdir()
        self.meta={'profile':view.profile,'command_source':source};self.checkpoint=Mock()
    def add(self,view,action,*,annotations):
        self.samples.append({'time':view.elapsed,'action':action,'annotations':annotations});self.count+=1
    def finish(self,outcome,reason):self.meta.update(outcome=outcome,termination_reason=reason)


@pytest.fixture
def group(monkeypatch,tmp_path):
    monkeypatch.setattr(module,'DATA',tmp_path);spool=tmp_path/'spool';spool.mkdir()
    monkeypatch.setattr(module,'prepare',lambda:(spool,{'schema':'storage-fixture'}))
    monkeypatch.setattr(module,'SimCapture',Capture);monkeypatch.setattr(module,'finalization',Mock())
    monkeypatch.setattr(module,'offline_environment',lambda:{})
    profiles={'so101':'so101_pick_place_sim','rosmaster':'rosmaster_pick_place_sim','tank':'tank_dock_sim'}
    world=SimpleNamespace(data=SimpleNamespace(time=.05),fps=20,manifest={'xml_sha256':'one-world',
        'room':{'layout_sha256':'layout-a','arrangement':[{'id':'fixture_box','pos':[0,0,.1]}]}},views={})
    for name,source in profiles.items():
        env=SimpleNamespace(profile=source,camera_name='camera_'+name,elapsed=.0335,neutral_action=lambda:[0])
        world.views[name]=SimpleNamespace(env=env,result=None)
    value=module.SharedCapture(world,'one-owner',{'actor':'codex_agent'},world_id='world',timeline_id='clock',
        scene='software-fixture',interaction_mode='playground_v1')
    (tmp_path/'datasets/sim').mkdir(parents=True)
    return value


def test_shared_robot_camera_samples_use_world_clock_and_new_20fps_profiles(group):
    group.add({'so101':[1]},'so101',{'accepted_monotonic_ns':123},held_agent='so101')
    assert group.frames==1 and {sample['time'] for cap in group.captures.values() for sample in cap.samples}=={.05}
    for name,view in group.views.items():
        assert profile(view.profile)['fps']==20 and profile(view.source_profile)['fps'] in {20,30}
        assert group.captures[name].meta['fixed_robot_camera']==name+'/camera_'+name
        assert group.captures[name].meta['simulation_world_id']=='world'
        assert group.captures[name].meta['timeline_id']=='clock'
    inputs={name:cap.samples[0]['annotations']['input_receipt']['agent_input_kind'] for name,cap in group.captures.items()}
    assert inputs=={'so101':'selected_manual_target','rosmaster':'native_neutral_hold','tank':'native_neutral_hold'}


def test_clock_reversal_requires_an_explicit_episode_boundary_and_keeps_original_rows(group):
    group.add({},'so101',{});group.world.data.time=.01
    with pytest.raises(ValueError,match='timeline'):group.add({},'tank',{})
    assert all(cap.count==1 for cap in group.captures.values())
    receipt=group.finish('scene_reset')
    assert receipt['termination_reason']=='scene_reset'
    assert all(cap.meta['outcome']=='aborted' for cap in group.captures.values())


def native_exports(monkeypatch,group,*,fail_second=False):
    calls=[]
    def run(arguments,**kwargs):
        cap=next(cap for cap in group.captures.values() if str(cap.root)==arguments[-1]);calls.append(cap.ident)
        if fail_second and len(calls)==2:raise OSError('Injected native export failure')
        (cap.root/'imported.json').write_text(json.dumps({'episode_id':cap.ident,'readback':'PASS'}))
    monkeypatch.setattr(module.subprocess,'run',run)
    return calls


def test_group_is_authoritative_only_after_every_existing_native_export_validates(group,monkeypatch,tmp_path):
    group.add({},'so101',{});group.finish('technical_check_finished');calls=native_exports(monkeypatch,group)
    result=group.export()
    assert len(calls)==3 and result['state']=='saved' and len(result['native_episodes'])==3
    assert result['training_eligible'] is False and result['task_outcome']=='unknown'
    assert result['recording_actor']=='codex_agent' and result['capture_class']=='TECHNICAL'
    assert result['termination_reason']=='technical_check_finished'
    assert (tmp_path/'datasets/sim/groups'/(group.ident+'.json')).is_file()


def test_partial_native_save_retains_the_saved_ids_and_can_resume_with_the_same_group(group,monkeypatch,tmp_path):
    group.add({},'so101',{});group.finish('operator_heartbeat_expired');native_exports(monkeypatch,group,fail_second=True)
    with pytest.raises(OSError):group.export()
    retained=json.loads((group.root/'group.json').read_text())
    assert retained['state']=='native_save_incomplete' and list(retained['native_episodes'])==['so101']
    assert retained['termination_reason']=='operator_heartbeat_expired'
    assert not (tmp_path/'datasets/sim/groups'/(group.ident+'.json')).exists()
    saved=retained['native_episodes']['so101'];native_exports(monkeypatch,group)
    result=group.export();assert result['native_episodes']['so101']==saved
    assert result['termination_reason']=='operator_heartbeat_expired'


def test_mismatched_partial_camera_counts_are_retained_instead_of_reported_as_complete(group,monkeypatch):
    group.add({},'so101',{});group.captures['tank'].count=0;group.finish('camera_error')
    run=Mock();monkeypatch.setattr(module.subprocess,'run',run)
    with pytest.raises(ValueError,match='partial'):group.export()
    run.assert_not_called();assert all(cap.root.is_dir() for cap in group.captures.values())


def test_recording_freezes_exact_scene_provenance_separately_from_policy_observations(group,monkeypatch,tmp_path):
    before=copy.deepcopy(group.world.manifest)
    group.world.manifest['room']['arrangement'][0]['pos'][0]=9
    group.world.manifest['room']['layout_sha256']='layout-b'
    group.add({},'so101',{});group.finish('technical_check_finished');native_exports(monkeypatch,group)
    result=group.export();saved=json.loads((tmp_path/'datasets/sim/groups'/(group.ident+'.json')).read_text())
    assert result['shared_world_manifest']==saved['shared_world_manifest']==before
    assert result['shared_world_manifest_scope']=='provenance_only_not_policy_observation'
    for capture in group.captures.values():
        assert capture.meta['shared_world_manifest']==before
        assert 'shared_world_manifest' not in capture.samples[0]['annotations']
