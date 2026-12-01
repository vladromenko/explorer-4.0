"""Read-only native frames, with original source clock and conservative age."""
import json
import time
import threading
from fastapi import HTTPException
from fastapi.responses import Response


def response(result, robot, elapsed_ms):
    result.raise_for_status()
    camera = json.loads(result.headers['X-Explorer-Camera'])
    observation = json.loads(result.headers['X-Explorer-Observation'])
    now, received = observation.get('monotonic_ns'), camera.get('received_ns')
    if not isinstance(now,int) or not isinstance(received,int) or received>now:
        raise ValueError('No verified native source timestamp')
    age = (now-received)/1e6+elapsed_ms
    if age>500 or camera.get('available') is False:
        raise ValueError('Native '+robot+' camera is stale')
    return Response(result.content,media_type='image/jpeg',headers={
        'Cache-Control':'no-store','X-Frame-Age-Ms':str(age),'X-Frame-Robot':robot,
        'X-Frame-Sequence':str(camera.get('sequence','unknown')),
        'X-Frame-Clock':camera.get('source_clock','native_agent_monotonic'),
        'X-Frame-Metadata':json.dumps(camera)})


def observer_age(packet, robot):
    import math
    meta, info = packet['meta'], packet['meta']['streams']['rgb']
    clock = meta.get('clock_pair',{})
    if meta.get('robot') != robot or meta.get('read_only') is not True or meta.get('motion_commands_sent') != 0:
        raise ValueError('Camera packet does not belong to the authorized read-only robot observer')
    if not isinstance(meta.get('boot_id'),str) or not meta['boot_id'] or clock.get('use_sim_time') is not False:
        raise ValueError('Physical observer boot and clock identity are unavailable')
    values = [meta.get('monotonic_ns'),info.get('received_ns'),clock.get('ros_time_ns'),info.get('source_timestamp_ns')]
    if any(type(value) is not int or value <= 0 for value in values):
        raise ValueError('No verified native camera timestamps')
    now,received,ros_now,source = values
    if received > now or source > ros_now or info.get('source_clock') != robot+'_ros_time':
        raise ValueError('Native camera source clock is inconsistent')
    ages = [info.get('age_s'),(now-received)/1e9,(ros_now-source)/1e9,packet['request_elapsed_s']]
    if any(isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value < 0 for value in ages):
        raise ValueError('Native camera age is invalid')
    uncertainty = clock.get('uncertainty_ns',0)
    if type(uncertainty) is not int or uncertainty < 0:
        raise ValueError('Native observer clock uncertainty is invalid')
    local_age = (time.monotonic_ns()-packet['received_ns'])/1e9
    if local_age < 0:
        raise ValueError('Native observer receipt is in the future')
    return (max(ages[:3])+ages[3]+local_age)*1000+uncertainty/1e6


def observer_response(packet, robot, source):
    import cv2
    import numpy as np
    info = packet['meta']['streams']['rgb']
    rgb = packet['arrays']['rgb']
    if any(type(info[key]) is not int or not 0 < info[key] <= 2048 for key in ('height','width')):
        raise ValueError('Native observer RGB dimensions are invalid')
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape != (info['height'],info['width'],3):
        raise ValueError('Native observer RGB shape or encoding is invalid')
    if observer_age(packet,robot) > 500:
        raise ValueError('Native '+robot+' observer camera is stale')
    ok,jpeg = cv2.imencode('.jpg',cv2.cvtColor(rgb,cv2.COLOR_RGB2BGR),[cv2.IMWRITE_JPEG_QUALITY,85])
    if not ok:
        raise ValueError('Native observer preview encoding failed')
    age = observer_age(packet,robot)
    if age > 500:
        raise ValueError('Native '+robot+' observer camera expired during preview encoding')
    metadata = {**info,'boot_id':packet['meta']['boot_id'],'observer_source':source,
                'observer_source_sha256':packet['meta'].get('source_sha256'),
                'clock_pair':packet['meta'].get('clock_pair'),
                'read_only':True,'preview_encoding':'jpeg_quality_85; native recording unchanged'}
    return Response(jpeg.tobytes(),media_type='image/jpeg',headers={
        'Cache-Control':'no-store','X-Frame-Age-Ms':str(age),'X-Frame-Robot':robot,
        'X-Frame-Sequence':str(info['sequence']),'X-Frame-Clock':info['source_clock'],
        'X-Frame-Metadata':json.dumps(metadata)})


_OBSERVER_CLIENTS = {}
_OBSERVER_POOL_LOCK = threading.RLock()
_OBSERVER_POOL_CLOSED = False


def _observer_preview(robot, isolated):
    import httpx
    from .local_work import require_hardware_mode
    from .sensors import SensorClient
    with _OBSERVER_POOL_LOCK:
        if _OBSERVER_POOL_CLOSED:
            raise OSError('Passive preview pool is shutting down')
        entry = _OBSERVER_CLIENTS.setdefault((robot, isolated),
            {'lock': threading.RLock(), 'client': None, 'closed': False})
    with entry['lock']:
        try:
            if entry['closed'] or _OBSERVER_POOL_CLOSED:
                raise OSError('Passive preview reader is closed')
            require_hardware_mode(robot)
            if entry['client'] is None:
                entry['client'] = SensorClient(robot=robot, isolated=isolated)
                entry['client'].http.timeout = httpx.Timeout(.35, connect=.2)
            packet = entry['client'].snapshot(only=('rgb',))
            return observer_response(packet, robot,
                'isolated_observer' if isolated else 'native_observer')
        except (OSError, ValueError, KeyError, TypeError, httpx.HTTPError):
            client, entry['client'] = entry['client'], None
            if client:
                client.close()
            raise


def close_observer_clients():
    global _OBSERVER_POOL_CLOSED
    with _OBSERVER_POOL_LOCK:
        _OBSERVER_POOL_CLOSED = True
        entries = tuple(_OBSERVER_CLIENTS.values())
        _OBSERVER_CLIENTS.clear()
    errors = []
    for entry in entries:
        with entry['lock']:
            entry['closed'] = True
            client, entry['client'] = entry['client'], None
            if client:
                try:
                    client.close()
                except Exception as error:
                    errors.append(error)
    if errors:
        raise RuntimeError('Passive preview shutdown: ' + str(errors[0])) from errors[0]


def observer_frame(robot):
    import httpx
    for isolated in (False, True):
        try:
            return _observer_preview(robot, isolated)
        except (OSError, ValueError, KeyError, TypeError, httpx.HTTPError):
            pass
    raise ValueError('No fresh authorized '+robot+' observer camera')


def tank_frame():
    import httpx
    from .tank import client
    try:
        return observer_frame('tank')
    except (OSError,ValueError,KeyError,TypeError,httpx.HTTPError):
        try:
            started = time.monotonic()
            with client() as connection:
                result = connection.get('/frame.jpg',timeout=.35)
            return response(result,'tank',(time.monotonic()-started)*1000)
        except Exception as error:
            raise HTTPException(503,'No fresh authorized Tank frame') from error


def install(app):
    from .lab_lidar import install as install_lidar
    install_lidar(app)
    if hasattr(app, 'on_shutdown'):
        app.on_shutdown(close_observer_clients)
    else:
        app.router.add_event_handler('shutdown', close_observer_clients)
    @app.get('/api/lab/tank/frame.jpg')
    def tank():
        return tank_frame()

    @app.post('/api/lab/tank/preview')
    def tank_preview():
        import httpx
        from .tank import client,require_response
        try:
            with client() as connection:
                result=connection.post('/preview/start',timeout=5)
                require_response(result,'camera preview')
                return result.json()
        except RuntimeError as error:
            if 'Factory owns the native camera' not in str(error):raise HTTPException(409,str(error)) from error
            try:
                tank_frame()
                return {'connected':True,'active':True,'source':'existing_native_observer'}
            except Exception:raise HTTPException(409,str(error)) from error
        except (OSError,httpx.HTTPError) as error:raise HTTPException(503,'Native Tank camera preview is unavailable') from error

    @app.get('/api/lab/rosmaster/frame.jpg')
    async def rosmaster():
        from .rosmaster_monitor import fetch
        try:
            started=time.monotonic()
            result=await fetch('/frame.jpg')
            return response(result,'rosmaster',(time.monotonic()-started)*1000)
        except Exception as error:
            raise HTTPException(503,'No fresh authorized ROSMASTER frame: '+str(error)) from error
