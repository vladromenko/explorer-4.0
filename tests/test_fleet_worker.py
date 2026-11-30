"""Scene changes preserve the existing single-owner, neutral-on-boundary contract."""
from types import SimpleNamespace
from unittest.mock import Mock
import numpy as np
import pytest
from explorer4.sim import fleet_worker as module
from explorer4.sim.ownership import OperatorLease


class World:
    def __init__(self,seed=0,scene='workshop',*,layout='historical'):
        self.layout=layout;self.scene=scene;self.model=object();self.data=SimpleNamespace(time=0.);self.operator=None
        self.views={name:SimpleNamespace(done=False,env=SimpleNamespace(prepare_action=Mock(),neutral_action=lambda:[0]*6))
                    for name in ('so101','rosmaster','tank')}
        self.stop=Mock(side_effect=lambda:setattr(self,'operator',None));self.close=Mock()
        self.info=Mock(return_value={'robots':{name:{'done':False} for name in self.views}})
        self.step=Mock(side_effect=lambda *_,**__:self.info());self.restore=Mock()
        self.snapshot=Mock(side_effect=lambda:{'lease_state':dict(self.lease_state)})
        self.render=Mock(return_value=np.zeros((16,16,3),dtype=np.uint8))

    def assign_operator(self,name):self.operator=name


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setattr(module,'FleetWorld',World)
    monkeypatch.setattr(module.launch_web,'launch',Mock(return_value=Mock()))
    monkeypatch.setattr(module,'scene_catalog',lambda:{'workshop':{'available':True},
        'my-room-baseline':{'available':True},'my-room-editable':{'available':False,'reason':'Private asset hash changed'}})
    value=module.FleetWorker(8039);value.clock=[0.]
    value.lease=OperatorLease(clock=lambda:value.clock[0]);value.claim({'operator':'first-operator'})
    value.world.stop.reset_mock()
    return value


def command(worker,name,**values):
    return worker.command({'command':name,'operator':'first-operator',**values})


def test_private_scene_selection_clears_held_input_and_snapshot_without_losing_owner(worker):
    previous=worker.world;worker.manual={'tank':[.1,0]};worker.saved={'old':True}
    worker.state.update(paused=False,snapshot_available=True)
    command(worker,'scene',scene='my-room-baseline')
    assert worker.world is previous and worker.state['requested_scene']=='my-room-baseline'
    previous.close.assert_not_called()
    worker.load_scene()
    assert worker.world.scene=='my-room-baseline' and worker.scene=='my-room-baseline'
    assert worker.state['paused'] and worker.manual is None and worker.saved is None
    assert worker.lease.owner=='first-operator' and not worker.state['snapshot_available']
    previous.stop.assert_called_once();previous.close.assert_called_once()
    worker.handle.set_model.assert_called_with(worker.world.model,data=worker.world.data)


def test_passive_scene_preparation_does_not_need_a_motion_lease_while_loading(worker):
    previous=worker.world
    command(worker,'scene',scene='my-room-baseline',view_only=True,view_preparation_id='room-view',expected_input_epoch=worker.input.value)
    assert worker.lease.owner is None and worker.state['paused']
    worker.clock[0]=30.;worker.load_scene()
    assert worker.scene=='my-room-baseline' and worker.state['paused'] and worker.lease.owner is None
    assert worker.state['view_preparation_id']=='room-view'
    previous.close.assert_called_once();worker.world.step.assert_not_called()
    command(worker,'claim',expected_input_epoch=worker.input.value,expected_view_id='room-view')
    assert worker.lease.owner=='first-operator' and worker.state['paused']
    worker.world.step.assert_not_called()


def test_stop_cancels_passive_scene_preparation_and_never_adopts_late_model(worker,monkeypatch):
    previous=worker.world
    command(worker,'scene',scene='my-room-baseline',view_only=True,view_preparation_id='stop-room')
    replacement=World(scene='my-room-baseline');monkeypatch.setattr(module,'FleetWorld',lambda *_,**__:replacement)
    original=worker.warm_cameras
    def stopped_preview(world,selected):
        image=original(world,selected);command(worker,'release');return image
    monkeypatch.setattr(worker,'warm_cameras',stopped_preview);worker.load_scene()
    assert worker.world is previous and worker.scene=='workshop' and worker.state['paused']
    assert worker.state['view_preparation_id'] is None and worker.lease.owner is None
    replacement.close.assert_called_once();previous.close.assert_not_called()


def test_stale_scene_command_cannot_replace_a_fresh_claim_after_stop(worker):
    old_epoch=worker.input.value;command(worker,'release');command(worker,'claim')
    previous=worker.world
    with pytest.raises(ValueError,match='stopped or changed'):
        command(worker,'scene',scene='my-room-baseline',view_only=True,view_preparation_id='obsolete',expected_input_epoch=old_epoch)
    assert worker.world is previous and worker.scene_request is None and worker.lease.owner=='first-operator'


def test_foreign_page_cannot_claim_another_pages_prepared_room(worker):
    command(worker,'scene',scene='my-room-baseline',view_only=True,view_preparation_id='owned-room')
    worker.load_scene()
    with pytest.raises(ValueError,match='another page'):
        worker.command({'command':'claim','operator':'another-operator','expected_input_epoch':worker.input.value,'expected_view_id':'owned-room'})
    assert worker.lease.owner is None and worker.state['paused']


@pytest.mark.parametrize('scene',['my-room-editable','physical-rosmaster','../../private'])
def test_unavailable_or_unknown_scene_preserves_current_world(worker,scene):
    previous=worker.world
    with pytest.raises(ValueError):command(worker,'scene',scene=scene)
    assert worker.world is previous and worker.lease.owner=='first-operator'
    previous.close.assert_not_called()


def test_robot_switch_discards_old_targets_and_retains_single_owner(worker):
    worker.manual={'so101':[1,2,3,4,5,6]};worker.state['paused']=False
    command(worker,'select',agent='tank')
    assert worker.manual is None and worker.state['paused'] and worker.world.operator=='tank'
    with pytest.raises(ValueError):worker.command({'command':'claim','operator':'another-operator'})
    command(worker,'release')
    assert worker.lease.owner is None and worker.manual is None
    with pytest.raises(ValueError):command(worker,'target',target=[.1,0])


def test_snapshot_restore_never_resumes_previous_controller_or_targets(worker):
    command(worker,'snapshot');worker.manual={'tank':[.1,0]};worker.state['paused']=False
    command(worker,'restore')
    assert worker.manual is None and worker.state['paused'] and worker.lease.owner is None
    worker.world.restore.assert_called_once()
    with pytest.raises(ValueError):command(worker,'heartbeat')


def test_expired_lease_clears_manual_target_before_any_physics(worker):
    worker.manual={'tank':[.1,0]};worker.state.update(paused=False,last_target=0,rgb='previous')
    worker.clock[0]=3.;worker.last_render=3.
    worker.tick(3.)
    worker.world.step.assert_not_called()
    assert worker.manual is None and worker.state['paused'] and worker.lease.owner is None
    assert worker.state['stop_reason']=='operator_heartbeat_expired'


def test_scene_renderer_close_occurs_on_worker_thread_not_http_thread(worker):
    import threading
    main=threading.get_ident();closed=[]
    worker.world.close=Mock(side_effect=lambda:closed.append(threading.get_ident()))
    thread=threading.Thread(target=lambda:command(worker,'scene',scene='my-room-baseline'))
    thread.start();thread.join()
    assert not closed
    worker.load_scene()
    assert closed==[main]


def test_release_cancels_queued_scene_and_prevents_delayed_replacement(worker):
    previous=worker.world;command(worker,'scene',scene='my-room-baseline')
    command(worker,'release');worker.load_scene()
    assert worker.world is previous and worker.scene_request is None
    previous.close.assert_not_called()


def test_commands_cannot_bind_targets_to_scene_being_replaced(worker):
    command(worker,'scene',scene='my-room-baseline')
    with pytest.raises(ValueError,match='Scene loading'):command(worker,'target',target=[1,2,3,4,5,6])
    assert worker.manual is None and worker.state['paused']


def test_heavy_scene_preparation_keeps_heartbeat_service_responsive(worker,monkeypatch):
    import threading
    errors=[]
    def heartbeat():
        try:
            for stamp in (1.,2.,3.):
                worker.clock[0]=stamp
                with worker.guard:command(worker,'heartbeat')
        except Exception as error:errors.append(str(error))
    def build(seed,scene,*,layout='historical'):
        thread=threading.Thread(target=heartbeat);thread.start();thread.join(timeout=.5)
        assert not thread.is_alive(),'Model preparation held the HTTP/heartbeat guard'
        return World(seed,scene,layout=layout)
    monkeypatch.setattr(module,'FleetWorld',build)
    command(worker,'scene',scene='my-room-baseline');worker.load_scene()
    assert not errors and worker.lease.owner=='first-operator' and worker.lease.timeout==2.
    assert worker.world.scene=='my-room-baseline'


def recording(worker):
    capture=SimpleNamespace(frames=2,finish=Mock(),add=Mock())
    worker.capture=capture;worker.begin_save=Mock();worker.state.update(recording=True,paused=False,held_input=True)
    return capture


def test_shared_neutral_and_robot_selection_keep_the_same_recording_owner(worker):
    capture=recording(worker);epoch=worker.input.value;worker.manual={'so101':[1,2,3,4,5,6]}
    command(worker,'neutral')
    assert worker.capture is capture and not worker.state['held_input'] and worker.input.value!=epoch
    assert worker.lease.owner=='first-operator' and not worker.state['paused']
    command(worker,'select',agent='tank')
    assert worker.capture is capture and worker.state['selected']=='tank' and not worker.state['paused']
    assert worker.manual is None and worker.lease.owner=='first-operator'
    capture.finish.assert_not_called()


def test_shared_input_expiry_holds_without_ending_the_capture_or_lease(worker):
    capture=recording(worker);worker.manual={'tank':[.1,0]};worker.state.update(last_target=0,rgb='fixture')
    worker.last_render=1.;worker.tick(1.)
    assert worker.capture is capture and worker.lease.owner=='first-operator' and not worker.state['held_input']
    assert worker.manual is None and not worker.state['paused']
    capture.finish.assert_not_called();worker.world.step.assert_called_once()


def test_expired_heartbeat_request_stops_and_closes_capture_before_any_next_tick(worker):
    capture=recording(worker);worker.clock[0]=3.;worker.manual={'tank':[.1,0]}
    with pytest.raises(ValueError):command(worker,'heartbeat')
    assert worker.capture is None and worker.state['paused'] and worker.lease.owner is None
    assert worker.manual is None and worker.state['stop_reason']=='operator_heartbeat_expired'
    capture.finish.assert_called_once_with('operator_heartbeat_expired');worker.begin_save.assert_called_once_with(capture)


def test_mode_change_is_an_explicit_shared_recording_boundary(worker):
    capture=recording(worker)
    with pytest.raises(ValueError):command(worker,'mode',interaction_mode='invalid')
    assert worker.capture is capture
    command(worker,'mode',interaction_mode='playground_v1')
    assert worker.capture is None and worker.state['paused'] and worker.lease.owner=='first-operator'
    capture.finish.assert_called_once_with('interaction_mode_changed')


def test_shared_hold_is_latched_instead_of_chasing_later_measurement_noise(worker):
    env=worker.world.views['so101'].env;env.neutral_action=lambda:[3.]*6
    worker.state.update(held_input=True,paused=False);command(worker,'neutral')
    env.neutral_action=lambda:[4.]*6;epoch=worker.input.value;command(worker,'neutral');worker.advance()
    assert worker.input.value!=epoch and worker.hold_targets['so101']==[3.]*6
    assert worker.world.step.call_args.args[0]['so101']==[3.]*6


def test_shared_view_load_is_unowned_and_requires_a_fresh_same_page_claim(worker):
    command(worker,'select',agent='tank',view_only=True,view_preparation_id='shared-view')
    assert worker.lease.owner is None and worker.state['paused'] and worker.state['view_preparation_owner']=='first-operator'
    epoch=worker.input.value
    with pytest.raises(ValueError):worker.command({'command':'claim','operator':'different-operator',
        'expected_input_epoch':epoch,'expected_view_id':'shared-view'})
    command(worker,'claim',expected_input_epoch=epoch,expected_view_id='shared-view')
    assert worker.state['paused'] and worker.lease.owner=='first-operator' and worker.state['view_preparation_id'] is None


def test_shared_stop_fences_late_post_load_claim_even_when_no_motion_lease_was_held(worker):
    command(worker,'select',agent='so101',view_only=True,view_preparation_id='shared-stop')
    epoch=worker.input.value;command(worker,'release')
    assert worker.state['view_preparation_id'] is None and worker.lease.owner is None
    with pytest.raises(ValueError):command(worker,'claim',expected_input_epoch=epoch,expected_view_id='shared-stop')


def test_shared_release_retains_other_agents_and_inactive_joint_goals(worker):
    for view in worker.world.views.values():
        env=view.env;env.pending=np.array([5.,7,0,0,0,0]);env.from_radians=lambda q:np.asarray(q)
        env.prepare_action=lambda target:np.asarray(target,dtype=float);env.neutral_action=lambda:[.25,2.,0,0,0,0]
    worker.world.views['tank'].env.pending=np.array([.1,.2])
    worker.world.views['tank'].env.neutral_action=lambda:[0.,0.]
    def stop():
        worker.world.operator=None
        for view in worker.world.views.values():view.env.pending=np.asarray(view.env.neutral_action())
    worker.world.stop.side_effect=stop
    worker.state.update(selected='rosmaster',active_channels=[0],held_input=True)
    worker.hold('input_released')
    assert worker.hold_targets['rosmaster'][:2]==[.25,7.]
    assert worker.hold_targets['so101'][:2]==[5.,7.]
    assert worker.hold_targets['tank']==[0.,0.]
    assert worker.world.views['so101'].env.pending[:2].tolist()==[5.,7.]
    assert worker.state['active_channels'] is None and not worker.state['held_input']


@pytest.mark.parametrize('was_held',[False,True])
def test_robot_selection_keeps_other_arm_goals_and_initializes_only_the_selected_robot(worker,was_held):
    for view in worker.world.views.values():
        env=view.env;env.pending=np.array([5.,7,0,0,0,0]);env.from_radians=lambda q:np.asarray(q)
        env.prepare_action=lambda target:np.asarray(target,dtype=float);env.neutral_action=lambda:[.25,2.,0,0,0,0]
    worker.world.views['tank'].env.pending=np.array([.1,.2])
    worker.world.views['tank'].env.neutral_action=lambda:[0.,0.]
    def stop():
        worker.world.operator=None
        for view in worker.world.views.values():view.env.pending=np.asarray(view.env.neutral_action())
    worker.world.stop.side_effect=stop
    worker.state.update(selected='so101',active_channels=[0] if was_held else None,held_input=was_held)
    command(worker,'select',agent='rosmaster')
    assert worker.hold_targets['so101'][:2]==([.25,7.] if was_held else [5.,7.])
    assert worker.hold_targets['rosmaster'][:2]==[.25,2.]
    assert worker.hold_targets['tank']==[0.,0.]
    assert worker.lease.owner=='first-operator' and not worker.state['held_input']


@pytest.mark.parametrize('action,reason',[('reset','scene_reset'),('restore','snapshot_restored')])
def test_reset_restore_close_capture_before_clock_reversal_with_the_actual_reason(worker,action,reason):
    command(worker,'snapshot');old_timeline=worker.timeline_id;worker.world.data.time=1.5
    capture=recording(worker);closed=[]
    capture.finish.side_effect=lambda why:closed.append((why,worker.timeline_id,worker.world.data.time))
    worker.world.reset=Mock(side_effect=lambda *_:setattr(worker.world.data,'time',0.))
    worker.world.restore.side_effect=lambda *_:setattr(worker.world.data,'time',0.)
    worker.manual={'so101':[1,2,3,4,5,6]};old_epoch=worker.input.value
    command(worker,action)
    assert closed==[(reason,old_timeline,1.5)]
    assert worker.capture is None and worker.pending_save is capture
    assert worker.timeline_id!=old_timeline and worker.world.data.time==0.
    assert worker.state['paused'] and not worker.state['held_input'] and worker.manual is None
    assert worker.input.value!=old_epoch
    assert worker.lease.owner==('first-operator' if action=='reset' else None)
