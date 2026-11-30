"""Fixed read-only loopback observations; network writes never hold the physics guard."""
from . import sensor_cache,sensor_state


def get(handler,worker):
    if handler.path not in ('/observations/state','/observations/packet'):return False
    try:
        if handler.path.endswith('/state'):
            with worker.guard:value=sensor_state.state(worker)
            handler.respond(200,value)
        else:
            with worker.guard:
                payload=sensor_cache.request(worker)
                error=worker.observation_cache.error
            if payload is None:handler.respond(202,{'phase':'waiting_for_native_render_thread','error':error})
            else:
                handler.send_response(200);handler.send_header('Content-Type','application/x-npz')
                handler.send_header('Content-Length',str(len(payload)));handler.send_header('Cache-Control','no-store')
                handler.end_headers();handler.wfile.write(payload)
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as error:handler.respond(503,{'error':str(error)})
    return True
