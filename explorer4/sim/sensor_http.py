"""Fixed read-only loopback observations; network writes never hold the physics guard."""
from . import sensor_cache,sensor_state


def get(handler,worker):
    if handler.path not in ('/observations/state','/observations/packet','/observations/description'):return False
    try:
        if handler.path.endswith('/description'):
            payload=description(worker)
            binary(handler,payload,'application/zip')
        elif handler.path.endswith('/state'):
            with worker.guard:value=sensor_state.state(worker)
            handler.respond(200,value)
        else:
            with worker.guard:
                payload=sensor_cache.request(worker)
                error=worker.observation_cache.error
            if payload is None:handler.respond(202,{'phase':'waiting_for_native_render_thread','error':error})
            else:
                binary(handler,payload,'application/x-npz')
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as error:handler.respond(503,{'error':str(error)})
    return True


def binary(handler,payload,kind):
    handler.send_response(200);handler.send_header('Content-Type',kind)
    handler.send_header('Content-Length',str(len(payload)));handler.send_header('Cache-Control','no-store')
    handler.end_headers();handler.wfile.write(payload)


def description(worker):
    import threading
    from types import SimpleNamespace
    from .sensor_description import build
    with worker.guard:
        if not hasattr(worker,'description_lock'):worker.description_lock=threading.Lock()
    with worker.description_lock:
        with worker.guard:
            cached=getattr(worker,'observation_description',None);world=worker.world_id
            if cached is not None and cached[0]==world:return cached[1]
            source=SimpleNamespace(world_id=world)
            if hasattr(worker,'world'):source.world=worker.world
            else:source.env=worker.env
        payload=build(source)
        with worker.guard:
            if worker.world_id!=world:raise ValueError('Native world changed while preparing its visualization')
            worker.observation_description=(world,payload)
        return payload
