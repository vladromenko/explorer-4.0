"""Scene changes preserve the existing single-owner, neutral-on-boundary contract."""
from types import SimpleNamespace
from unittest.mock import Mock
import numpy as np
import pytest
from explorer4.sim import fleet_worker as module
from explorer4.sim.ownership import OperatorLease


class World:
    def __init__(self,seed=0,scene='workshop'):
        self.scene=scene;self.model=object();self.data=object();self.operator=None
        self.views={name:SimpleNamespace(done=False,env=SimpleNamespace(prepare_action=Mock()))
                    for name in ('so101','rosmaster','tank')}
        self.stop=Mock(side_effect=lambda:setattr(self,'operator',None));self.close=Mock()
        self.info=Mock(return_value={'robots':{name:{'done':False} for name in self.views}})
        self.step=Mock(side_effect=lambda *_:self.info());self.restore=Mock()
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
    def build(seed,scene):
        thread=threading.Thread(target=heartbeat);thread.start();thread.join(timeout=.5)
        assert not thread.is_alive(),'Model preparation held the HTTP/heartbeat guard'
        return World(seed,scene)
    monkeypatch.setattr(module,'FleetWorld',build)
    command(worker,'scene',scene='my-room-baseline');worker.load_scene()
    assert not errors and worker.lease.owner=='first-operator' and worker.lease.timeout==2.
    assert worker.world.scene=='my-room-baseline'
