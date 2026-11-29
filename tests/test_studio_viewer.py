"""CPU-only upstream message handling and fake sockets; no viewer is launched."""
import ast
import copy
from pathlib import Path
import socket
import subprocess
import threading
import mujoco
import numpy as np
import pytest
from mujoco.studio import messages,plugin,viewer_handle,viewer_protocol
from explorer4.sim import studio_viewer as adapter

XML = '''<mujoco><worldbody><body><joint name="j"/>
<geom type="box" size=".1 .1 .1"/></body></worldbody>
<actuator><motor joint="j"/></actuator><keyframe><key qpos=".2" ctrl=".1"/></keyframe></mujoco>'''


@pytest.fixture(autouse=True)
def no_acquisition(monkeypatch):
    def denied(*args,**kwargs):
        pytest.fail('No listeners, connections, renderer, subprocess, or viewer thread in these tests')
    for name in ('bind','listen','connect','connect_ex'):
        monkeypatch.setattr(socket.socket,name,denied)
    monkeypatch.setattr(socket,'create_connection',denied)
    monkeypatch.setattr(subprocess,'Popen',denied)
    monkeypatch.setattr(threading.Thread,'start',denied)
    monkeypatch.setattr(mujoco,'Renderer',denied)
    monkeypatch.setattr(mujoco,'mju_threadpool',denied)
    monkeypatch.setattr(adapter.upstream,'launch',denied)
    monkeypatch.setattr(adapter.web_server,'bind_public_socket',adapter._NATIVE_BIND)
    monkeypatch.setattr(viewer_handle.parser,'load',denied)


class Endpoint:
    def __init__(self):
        self.events,self.snapshots,self.sent = [],[],[]
        self.closed = False
    def send_to_viewer(self, message):
        self.sent.append(message)
    def get_viewer_events(self):
        values,self.events = self.events,[]
        return values
    def get_viewer_snapshots(self):
        values,self.snapshots = self.snapshots,[]
        return values
    def reclaim_to_viewer(self, kind):
        return None
    def close(self):
        self.closed = True


def handle_fixture(guarded=True,extra=()):
    model = mujoco.MjModel.from_xml_string(XML)
    data = mujoco.MjData(model)
    data.qpos[0],data.qvel[0],data.ctrl[0],data.time = .3,.4,.5,1.2
    plugins = [adapter.ReadOnlyWorld()] if guarded else []
    endpoint = Endpoint()
    handle = viewer_handle.ViewerHandle(endpoint,sim_plugins=[*plugins,*extra])
    handle.set_model(model,data=data)
    return handle,endpoint,model,data


def state_vector(model,value=.9):
    signature = int(mujoco.mjtState.mjSTATE_INTEGRATION)
    return np.full(mujoco.mj_stateSize(model,signature),value),signature


def mutation(name,model):
    state,signature = state_vector(model)
    options = copy.deepcopy(model.opt)
    options.gravity[:] = [1.,2.,3.]
    values = {'state':messages.StateEvent(state,signature),
        'perturb':messages.PerturbSnapshot(state,signature),
        'reset':messages.ResetEvent(),'load':messages.LoadModelEvent(path='/NEVER_LOAD.xml'),
        'model':messages.ModelEvent(mujoco.MjModel.from_xml_string(XML)),
        'options':messages.MjOptionSnapshot(options),
        'keyframe':messages.KeyframeEvent(0,np.full(mujoco.mj_stateSize(model,messages.KEYFRAME_STATE_SIG),.8)),
        'threadpool':messages.ThreadPoolEvent(3),'step':messages.SingleStepEvent(),
        'pause':messages.RequestPauseEvent(messages.StepControlSnapshot().pause_state),
        'hot_reload':messages.HotReloadEvent(()),'step_control':messages.StepControlSnapshot(),
        'state_snapshot':messages.StateSnapshot(state,signature)}
    return values[name]


class MutationObserver(plugin.SimPlugin):
    def __init__(self):
        self.seen = []
    @messages.handler
    def event(self, event: messages.Event):
        self.seen.append(type(event))
    @messages.handler
    def snapshot(self, snapshot: messages.Snapshot):
        self.seen.append(type(snapshot))


@pytest.mark.parametrize('kind',['state','perturb','reset','load','model','options','keyframe',
    'threadpool','step','pause','hot_reload','step_control','state_snapshot'])
def test_untrusted_viewer_messages_cannot_change_the_native_world(kind):
    observer = MutationObserver()
    handle,endpoint,model,data = handle_fixture(extra=[observer])
    observer.seen.clear()
    before = {name:getattr(data,name).copy() for name in ('qpos','qvel','ctrl')}
    old_time,old_opt = data.time,copy.deepcopy(model.opt)
    old_keys = model.key_qpos.copy(),model.key_ctrl.copy()
    event = mutation(kind,model)
    queue = endpoint.snapshots if isinstance(event,messages.Snapshot) else endpoint.events
    queue.append(event)
    handle.sync(model,data)
    assert handle.model is model and handle.data is data
    for name,value in before.items():
        np.testing.assert_array_equal(getattr(data,name),value)
    assert data.time==old_time and model.opt==old_opt
    np.testing.assert_array_equal(model.key_qpos,old_keys[0])
    np.testing.assert_array_equal(model.key_ctrl,old_keys[1])
    assert observer.seen==[messages.PreStepEvent,messages.StepEvent,messages.PostStepEvent]


def test_unfenced_upstream_state_event_really_mutates_cpu_data():
    handle,endpoint,model,data = handle_fixture(guarded=False)
    endpoint.events.append(mutation('state',model))
    handle.sync(model,data)
    assert data.qpos[0]==.9 and data.qvel[0]==.9 and data.ctrl[0]==.9 and data.time==.9


class Lifecycle(plugin.SimPlugin):
    def __init__(self):
        self.models = []
    @messages.handler
    def loaded(self, event: messages.PostModelEvent):
        self.models.append(event.model)


def test_trusted_owner_model_changes_and_native_exit_keep_their_lifecycle():
    observer = Lifecycle()
    handle,endpoint,model,data = handle_fixture(extra=[observer])
    assert observer.models==[model]
    replacement = mujoco.MjModel.from_xml_string(XML)
    fresh = mujoco.MjData(replacement)
    fresh.qpos[0] = -.25
    handle.set_model(replacement,data=fresh)
    assert handle.model is replacement and handle.data is fresh
    assert observer.models==[model,replacement]
    assert fresh.qpos[0]==-.25
    endpoint.events.append(messages.ExitEvent())
    handle.sync(replacement,fresh)
    assert not handle.is_running()
    handle.close()
    assert endpoint.closed


class FakeSocket:
    def __init__(self,family,kind):
        self.family,self.kind,self.options,self.address = family,kind,[],None
    def setsockopt(self,*values):
        self.options.append(values)
    def bind(self,address):
        assert address[0]=='127.0.0.1'
        self.address = address
    def close(self):
        pass


@pytest.mark.parametrize('host',['::','0.0.0.0','192.168.0.1','127.0.0.1'])
def test_loopback_delegation_uses_the_real_upstream_ipv4_family_without_opening_socket(monkeypatch,host):
    created = []
    def create(family,kind):
        sock = FakeSocket(family,kind)
        created.append(sock)
        return sock
    monkeypatch.setattr(socket,'socket',create)
    result = adapter.bind_loopback(host,8031)
    assert created==[result]
    assert result.family==socket.AF_INET and result.kind==socket.SOCK_STREAM
    assert result.address==('127.0.0.1',8031)
    assert not any(option[0]==socket.IPPROTO_IPV6 for option in result.options)


def test_launch_installs_a_persistent_hook_before_the_async_upstream_call(monkeypatch):
    seen,late = [],[]
    camera = plugin.ViewerPlugin()
    config = viewer_protocol.ViewerConfig(gfx='web',http_port=8031)
    def upstream(chosen,*,plugins):
        assert adapter.web_server.bind_public_socket is adapter.bind_loopback
        seen.append((chosen,plugins))
        late.append(adapter.web_server.bind_public_socket)
        return 'inert-handle'
    monkeypatch.setattr(adapter.upstream,'launch',upstream)
    assert adapter.launch(config,plugins=(camera,))=='inert-handle'
    assert adapter.launch(config,plugins=(camera,))=='inert-handle'
    assert adapter.web_server.bind_public_socket is adapter.bind_loopback
    assert all(call[0] is config for call in seen)
    assert all(call[1][0] is camera and isinstance(call[1][1],adapter.ReadOnlyWorld) for call in seen)
    assert late==[adapter.bind_loopback,adapter.bind_loopback]
    monkeypatch.setattr(socket,'socket',FakeSocket)
    assert [callback('::',8031).address for callback in late]==[('127.0.0.1',8031)]*2


@pytest.mark.parametrize('package',['mujoco-core','mujoco-studio','mujoco-studio-wasm'])
def test_version_mismatch_fails_before_any_launch_or_binding(monkeypatch,package):
    native = adapter.web_server.bind_public_socket
    monkeypatch.setattr(adapter.importlib.metadata,'version',lambda name:'4.0.2' if name==package else '4.0.1')
    with pytest.raises(RuntimeError,match='requires'):
        adapter.launch()
    assert adapter.web_server.bind_public_socket is native


def test_native_app_sim_plugins_hot_reload_and_foreign_bind_hook_are_rejected(monkeypatch):
    app_type = type('App',(plugin.ViewerPlugin,),{'__module__':'mujoco.studio.app.plugins'})
    for item in (app_type(),plugin.SimPlugin(),object()):
        with pytest.raises(ValueError):
            adapter.launch(plugins=[item])
    config = viewer_protocol.ViewerConfig(gfx='web',hot_reload='all')
    with pytest.raises(ValueError,match='reload'):
        adapter.launch(config)
    monkeypatch.setattr(adapter.web_server,'bind_public_socket',lambda host,port:None)
    with pytest.raises(RuntimeError,match='unknown adapter'):
        adapter.launch()


def test_worker_seams_expose_only_task_camera_through_the_fenced_native_adapter():
    root = Path(__file__).resolve().parents[1]
    for name in ('individual_worker.py','fleet_worker.py'):
        tree = ast.parse((root/'explorer4/sim'/name).read_text())
        seam = [node for node in tree.body if isinstance(node,ast.ImportFrom) and node.module is None]
        assert any(node.level==1 and any(item.name=='studio_viewer' and item.asname=='launch_web'
                                        for item in node.names) for node in seam)
        launches = [node for node in ast.walk(tree) if isinstance(node,ast.Call)
                    and isinstance(node.func,ast.Attribute) and isinstance(node.func.value,ast.Name)
                    and node.func.value.id=='launch_web' and node.func.attr=='launch']
        assert len(launches)==1
        plugins = next(item.value for item in launches[0].keywords if item.arg=='plugins')
        assert isinstance(plugins,ast.List) and len(plugins.elts)==1
        assert plugins.elts[0].func.id=='TaskCamera'
