"""Request-driven lidar readback from existing observers; never acquires hardware."""
import json
import math
import threading
import time
import httpx
import numpy as np
from fastapi import HTTPException
from .sensors import SensorClient, stream_age

FRESH_SECONDS = 1.0  # Existing native lidar feature/guard freshness requirement.
STREAMS = {'tank': ('scan',), 'rosmaster': ('scan', 'scan_rear')}


def sensor_packet(robot, isolated=False):
    client = SensorClient(robot=robot, isolated=isolated)
    try:
        client.http.timeout = httpx.Timeout(.65, connect=.35)
        return client.snapshot(only=STREAMS[robot]), 'isolated_observer' if isolated else 'native_observer'
    finally:
        client.close()


def agent_packet(robot):
    from .paths import DATA
    from .local_work import require_hardware_mode
    from .fleet_map import native_scan_packet
    require_hardware_mode(robot)
    cfg = json.loads((DATA/'configs/rosmaster-agent.json').read_text())
    with httpx.Client(base_url=f"http://{cfg['host']}:{cfg['port']}",
            headers={'X-Explorer-Token': cfg['token']}, timeout=.65, trust_env=False) as client:
        return native_scan_packet(client), 'native_agent'


def describe(packet, name, source):
    info = packet['meta']['streams'][name]
    fields = {key: float(info[key]) for key in ('angle_min', 'angle_increment', 'range_min', 'range_max')}
    if not all(math.isfinite(value) for value in fields.values()) or fields['range_max'] <= fields['range_min'] or not fields['angle_increment']:
        raise ValueError('Invalid native lidar geometry')
    scan = np.asarray(packet['arrays'][name])
    if scan.ndim != 1 or not 0 < len(scan) <= 20000:
        raise ValueError('Invalid native lidar beam count')
    valid = np.isfinite(scan) & (scan >= fields['range_min']) & (scan <= fields['range_max'])
    step = max(1, math.ceil(len(scan)/1200))
    ranges = [float(value) if good else None for value, good in zip(scan[::step], valid[::step])]
    age = stream_age(packet, name)
    return {**fields, 'stream': name, 'frame_id': str(info.get('frame_id', 'unknown'))[:100],
            'source': source, 'sequence': info.get('sequence'), 'source_timestamp_ns': info.get('source_timestamp_ns'),
            'age_s': float(age) if math.isfinite(age) and age >= 0 else None, 'cached_at': time.monotonic(),
            'sample_count': len(scan), 'valid_count': int(valid.sum()), 'beam_stride': step,
            'ranges_m': ranges, 'nearest_m': float(scan[valid].min()) if valid.any() else None}


def current(scan, now):
    value = {key: item for key, item in scan.items() if key != 'cached_at'}
    age = scan['age_s']
    value['age_s'] = age + max(0, now-scan['cached_at']) if age is not None else None
    value['fresh'] = value['age_s'] is not None and value['age_s'] <= FRESH_SECONDS
    value['status'] = 'fresh' if value['fresh'] else 'stale'
    if not value['fresh']:
        value.update(ranges_m=[], nearest_m=None)
    return value


def fetch(robot):
    scans = {}
    readers = [lambda: sensor_packet(robot)]
    if robot == 'rosmaster':
        readers.append(lambda: agent_packet(robot))
    readers.append(lambda: sensor_packet(robot, True))
    for reader in readers:
        ready = all(name in scans and current(scans[name], time.monotonic())['fresh'] for name in STREAMS[robot])
        if not ready:
            try:
                packet, source = reader()
                for name in STREAMS[robot]:
                    if name in packet['arrays'] and name in packet['meta']['streams']:
                        scan = describe(packet, name, source)
                        old = current(scans[name], time.monotonic())['age_s'] if name in scans else None
                        if name not in scans or scan['age_s'] is not None and (old is None or scan['age_s'] < old):
                            scans[name] = scan
            except Exception:
                pass  # Transport/configuration details may contain private credentials.
    return scans


class LidarReadback:
    def __init__(self):
        self.locks = {robot: threading.Lock() for robot in STREAMS}
        self.scans = {robot: {} for robot in STREAMS}
        self.attempts = {robot: -math.inf for robot in STREAMS}
        self.refreshing = {robot: False for robot in STREAMS}

    def read(self, robot):
        with self.locks[robot]:
            refresh = not self.refreshing[robot] and time.monotonic()-self.attempts[robot] >= .5
            if refresh:
                self.refreshing[robot] = True
                self.attempts[robot] = time.monotonic()
        if refresh:
            try:
                scans = fetch(robot)
                with self.locks[robot]:
                    self.scans[robot].update(scans)
            finally:
                with self.locks[robot]:
                    self.refreshing[robot] = False
        with self.locks[robot]:
            scans = [current(self.scans[robot][name], time.monotonic()) if name in self.scans[robot]
                     else {'stream': name, 'status': 'unavailable', 'fresh': False, 'age_s': None,
                           'ranges_m': [], 'nearest_m': None} for name in STREAMS[robot]]
            return {'version': 'homebrain.lidar.v1', 'robot_id': robot, 'read_only': True,
                    'freshness_limit_s': FRESH_SECONDS, 'refreshing': self.refreshing[robot], 'scans': scans,
                    'coordinates': 'Sensor-local angles; no robot/world transform applied.'}


def install(app):
    readback = LidarReadback()
    @app.get('/api/lab/lidar/{robot}')
    def lidar(robot: str):
        if robot not in STREAMS:
            raise HTTPException(404)
        return readback.read(robot)
