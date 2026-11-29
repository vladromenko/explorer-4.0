"""Pinned upstream Studio rendering with no viewer ownership of world state."""
import importlib.metadata
import threading
from mujoco.studio import launch_web as upstream
from mujoco.studio import messages,plugin,viewer_protocol
from mujoco.studio.web import web_server

VERSION = '4.0.1'
_BIND_LOCK = threading.RLock()
_NATIVE_BIND = getattr(web_server.bind_public_socket,'_explorer4_original_bind',
                       web_server.bind_public_socket)


class ReadOnlyWorld(plugin.SimPlugin):
    @messages.handler(priority=messages.Priority.CRITICAL)
    def event(self, event: messages.Event):
        if isinstance(event,messages.ModelEvent):
            return event.model is not self.handle.model
        return isinstance(event,(messages.StateEvent,messages.ResetEvent,messages.LoadModelEvent,
            messages.KeyframeEvent,messages.ThreadPoolEvent,messages.SingleStepEvent,
            messages.RequestPauseEvent,messages.HotReloadEvent))

    @messages.handler(priority=messages.Priority.CRITICAL)
    def snapshot(self, snapshot: messages.Snapshot):
        return True


def bind_loopback(host, port=0):
    """Delegate to upstream with an IPv4 loopback host, selecting its IPv4 family."""
    return _NATIVE_BIND('127.0.0.1',port)


bind_loopback._explorer4_original_bind = _NATIVE_BIND


def install_loopback_bind():
    """Keep the hook for this worker's lifetime: launch binds asynchronously."""
    with _BIND_LOCK:
        current = web_server.bind_public_socket
        original = getattr(current,'_explorer4_original_bind',current)
        if original is not _NATIVE_BIND:
            raise RuntimeError('Studio socket binding has an unknown adapter')
        web_server.bind_public_socket = bind_loopback


def validate_plugins(plugins):
    for item in plugins:
        if not isinstance(item,plugin.ViewerPlugin):
            raise ValueError('Simulation plugins are owned by the existing native worker')
        if any(base.__module__=='mujoco.studio.app.plugins' and base.__name__=='App'
               for base in type(item).__mro__):
            raise ValueError('The native Studio App is disabled in the camera-only viewer')


def launch(config=None, *, plugins=None):
    for package in ('mujoco-core','mujoco-studio','mujoco-studio-wasm'):
        if importlib.metadata.version(package) != VERSION:
            raise RuntimeError(f'Camera-only Studio requires {package}=={VERSION}')
    chosen = list(plugins or ())
    validate_plugins(chosen)
    config = config or viewer_protocol.ViewerConfig(gfx='web')
    if config.hot_reload:
        raise ValueError('Camera-only Studio does not reload executable plugins')
    install_loopback_bind()
    return upstream.launch(config,plugins=[*chosen,ReadOnlyWorld()])
