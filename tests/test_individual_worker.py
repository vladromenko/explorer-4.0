"""Actor, owner and native save boundaries without devices, renderers or child exporters."""
import json
from types import SimpleNamespace
from unittest.mock import Mock
import numpy as np
import pytest
from explorer4.sim import individual_worker as module
from explorer4.sim.ownership import OperatorLease


class Env:
    def __init__(self,profile='so101_pick_place_sim',**kwargs):
        self.profile=profile;self.variation_mode='nominal';self.model=object();self.data=object()
        self.q=np.zeros(6);self.pending=self.q.copy();self.filtered=self.q.copy();self.elapsed=0.
        self.action_space=SimpleNamespace(low=np.full(6,-100.),high=np.full(6,100.),shape=(6,))
        self.close=Mock();self.step=Mock();self.manifest={};self.episode_parameters={}
    def neutral_action(self):return self.q.tolist()
    def prepare_action(self,target):return np.asarray(target,dtype=float)
    def observation(self):return {'state':self.q.copy()}
    def info(self):return {'success':False}


class Capture:
    def __init__(self,env,seed,source,**kwargs):
        self.ident='capture-fixture';self.count=0;self.meta={'profile':env.profile,'command_source':source}
        self.finish=Mock(return_value=None)
        self.checkpoint=Mock()


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setattr(module,'make',lambda name,**kwargs:Env(name,**kwargs))
    monkeypatch.setattr(module.launch_web,'launch',Mock(return_value=Mock()))
    monkeypatch.setattr(module,'SimCapture',Capture)
    monkeypatch.setattr(module,'prepare_storage',lambda:(None,{}))
    monkeypatch.setattr(module.IndividualWorker,'preview',Mock(return_value='jpeg'))
    value=module.IndividualWorker(8036);value.clock=[0.]
    value.lease=OperatorLease(clock=lambda:value.clock[0]);value.save=Mock();value.preview=Mock(return_value='jpeg')
    value.claim({'operator':'first-operator'})
    return value


def test_native_camera_is_initialized_before_the_worker_accepts_a_control_owner(worker):
    assert worker.state['rgb']=='jpeg' and worker.last_render>0
    assert worker.state['frames']==0 and worker.state['paused']


def command(worker,name,**values):
    return worker.command({'command':name,'operator':'first-operator',**values})


def test_recording_reuses_the_current_input_owner_and_names_technical_automation(worker):
    command(worker,'target',target=[1,0,0,0,0,0]);owner=worker.lease.owner
    command(worker,'record',actor='codex_agent',capture_class='TECHNICAL')
    assert worker.lease.owner==owner and worker.state['target'][0]==1
    assert worker.capture.meta['recording_actor']=='codex_agent'
    assert worker.capture.meta['command_source']=='technical_agent'
    assert worker.capture.meta['training_eligible'] is False
    assert worker.capture.meta['control_owner']==owner
    with pytest.raises(ValueError):command(worker,'record',actor='codex_agent')


def test_unknown_default_never_becomes_a_human_demonstration(worker):
    command(worker,'record')
    assert worker.capture.meta['recording_actor']=='unknown' and worker.capture.meta['capture_class']=='TECHNICAL'
    assert not worker.state['paused'] and not worker.state['held_input']


def test_neutral_latches_the_measured_pose_and_clears_the_obsolete_filtered_target(worker):
    command(worker,'target',target=[5,0,0,0,0,0]);worker.env.q[0]=.25
    command(worker,'neutral')
    assert worker.state['target'][0]==.25 and worker.env.pending[0]==.25 and worker.env.filtered[0]==.25
    worker.env.q[0]=.3;command(worker,'heartbeat')
    assert worker.state['target'][0]==.25


def test_duplicate_release_invalidates_old_input_without_chasing_measurement_noise(worker):
    command(worker,'target',target=[5,0,0,0,0,0]);worker.env.q[0]=.25
    command(worker,'neutral');epoch=worker.input.value
    worker.env.q[0]=.3;command(worker,'neutral')
    assert worker.state['target'][0]==.25 and worker.env.pending[0]==.25 and worker.env.filtered[0]==.25
    assert worker.input.value!=epoch and worker.state['input_receipt']['target_changed'] is False


def test_released_old_epoch_and_reordered_inputs_cannot_reapply_an_obsolete_target(worker):
    import time
    packet={'target':[1,0,0,0,0,0],'input_epoch':worker.input.value,'sequence':1,
            'snapshot_monotonic_ns':time.monotonic_ns()}
    command(worker,'input',**packet)
    with pytest.raises(ValueError,match='reordered'):command(worker,'input',**packet)
    command(worker,'neutral');held=worker.state['target'].copy()
    with pytest.raises(ValueError,match='ownership'):command(worker,'input',**{**packet,'sequence':2})
    assert worker.state['target']==held and not worker.state['held_input']


def test_expiry_then_same_token_claim_cannot_resume_old_targets_or_keep_a_writer(worker):
    command(worker,'record',actor='codex_agent');pending=worker.capture
    command(worker,'target',target=[5,0,0,0,0,0]);worker.clock[0]=3.
    command(worker,'claim')
    assert worker.capture is None and worker.state['paused'] and not worker.state['held_input']
    assert worker.state['target']==worker.env.neutral_action()
    assert pending.finish.call_args.args==('aborted','operator_heartbeat_expired')
    assert pending.meta['task_outcome']=='unknown'


def test_late_duplicate_finish_is_read_only_after_another_control_owner_started(worker):
    worker.lease.release(force=True);worker.lease.claim('second-operator')
    worker.state.update(paused=False,target=[2,0,0,0,0,0])
    command(worker,'finish')
    assert worker.lease.owner=='second-operator' and not worker.state['paused']
    assert worker.state['target'][0]==2


def test_same_profile_reclaim_preserves_world_and_cancelled_loading_does_not_retry(worker):
    previous=worker.env;command(worker,'profile',profile=previous.profile)
    assert worker.env is previous and worker.request is None
    command(worker,'profile',profile='rosmaster_dock_sim');command(worker,'release');worker.load_profile()
    assert worker.env is previous and worker.request is None
    previous.close.assert_not_called()


def test_completed_old_export_keeps_its_identity_without_rebinding_the_new_view(worker,monkeypatch,tmp_path):
    pending=SimpleNamespace(ident='old-capture',meta={'profile':'so101_pick_place_sim',
        'simulation_world_id':'old-world','capture_class':'TECHNICAL'})
    (tmp_path/'imported.json').write_text(json.dumps({'episode_id':'old-native-episode'}))
    monkeypatch.setattr(module.subprocess,'run',Mock())
    worker.last_capture_id='new-capture';worker.state['episode']='new-native-episode'
    module.IndividualWorker.save(worker,pending,tmp_path)
    assert worker.state['episode']=='new-native-episode'
    assert worker.state['saved_episodes'][-1]['world_id']=='old-world'


def test_playground_keeps_the_original_physics_running_after_task_termination(worker):
    command(worker,'mode',interaction_mode='playground_v1')
    worker.env.step.return_value=({},0.,False,True,{'outcome':'failure','termination_reason':'task_deadline'})
    command(worker,'target',target=[1,0,0,0,0,0])
    for _ in range(3):worker.advance()
    assert worker.state['frames']==3 and not worker.state['paused'] and worker.state['outcome'] is None
    assert worker.state['native_task_observation']['reason']=='task_deadline'
    assert worker.env.step.call_count==3


def test_original_bounded_behavior_still_stops_at_the_native_task_boundary(worker):
    worker.env.step.return_value=({},0.,False,True,{'outcome':'failure','termination_reason':'task_deadline'})
    command(worker,'target',target=[1,0,0,0,0,0]);worker.advance()
    assert worker.state['paused'] and worker.state['outcome']=='failure'
    assert worker.state['interaction_mode']=='bounded_task_v1'


def test_changing_mode_is_a_recording_boundary_and_invalid_mode_preserves_the_capture(worker):
    command(worker,'record',actor='codex_agent');pending=worker.capture;epoch=worker.input.value
    with pytest.raises(ValueError):command(worker,'mode',interaction_mode='unversioned_mode')
    assert worker.capture is pending
    command(worker,'mode',interaction_mode='playground_v1')
    assert worker.capture is None and worker.state['paused'] and worker.input.value!=epoch
    assert pending.finish.call_args.args==('aborted','interaction_mode_changed')
    assert pending.meta['interaction_mode']=='bounded_task_v1' and pending.meta['training_eligible'] is False


def test_expired_heartbeat_request_closes_capture_before_another_tick_can_advance(worker):
    command(worker,'record',actor='codex_agent');pending=worker.capture;worker.clock[0]=3.
    with pytest.raises(ValueError):command(worker,'heartbeat')
    assert worker.capture is None and worker.state['paused'] and worker.lease.owner is None
    assert worker.state['stop_reason']=='operator_heartbeat_expired'
    pending.finish.assert_called_once_with('aborted','operator_heartbeat_expired')


def test_passive_model_preparation_survives_loading_without_a_motion_lease(worker):
    command(worker,'profile',profile='tank_dock_sim',view_only=True,view_preparation_id='view-one')
    assert worker.lease.owner is None and worker.state['paused'] and worker.state['view_preparation_id']=='view-one'
    worker.clock[0]=5.;worker.load_profile()
    assert worker.env.profile=='tank_dock_sim' and worker.lease.owner is None and worker.state['paused']
    epoch=worker.input.value
    command(worker,'claim',expected_input_epoch=epoch,expected_view_id='view-one')
    assert worker.lease.owner=='first-operator' and worker.state['view_preparation_id'] is None
    assert worker.state['paused'] and not worker.state['held_input']


def test_stop_cancels_passive_view_and_fences_its_delayed_claim(worker):
    command(worker,'profile',profile='tank_dock_sim',view_only=True,view_preparation_id='view-stop')
    epoch=worker.input.value;command(worker,'release');worker.load_profile()
    assert worker.env.profile=='so101_pick_place_sim' and worker.state['view_preparation_id'] is None
    with pytest.raises(ValueError):command(worker,'claim',expected_input_epoch=epoch,expected_view_id='view-stop')
    assert worker.lease.owner is None


def test_release_uses_protected_active_channels_to_discard_only_the_held_goal(worker):
    worker.env.from_radians=lambda values:np.asarray(values)
    command(worker,'input',target=[5,7,0,0,0,0],active_channels=[0],input_epoch=worker.input.value,
            sequence=0,snapshot_monotonic_ns=module.time.monotonic_ns())
    worker.env.pending=np.array([5.,7,0,0,0,0]);worker.env.q[:2]=[.25,2.]
    assert worker.state['input_receipt']['active_channels']==[0]
    command(worker,'neutral')
    assert worker.state['target'][:2]==[.25,7.]
    assert worker.env.pending[:2].tolist()==[.25,7.] and worker.state['active_channels'] is None
