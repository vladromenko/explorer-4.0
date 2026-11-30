"""Bounded read-only recordings of the common ROS observation bus."""
import json
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from .paths import DATA,ROOT

_lock=threading.Lock()
_active=None


def directory():
    path=DATA/'fleet-captures';path.mkdir(parents=True,exist_ok=True);return path


def entry(identifier):
    if len(identifier)!=32 or any(c not in '0123456789abcdef' for c in identifier):
        raise ValueError('Неверный номер записи')
    path=directory()/identifier
    if not path.is_dir():raise ValueError('Запись не найдена')
    return path


def records():
    from .fleet_capture_quality import stored
    result=[]
    for path in directory().glob('*/manifest.json'):
        try:
            value=json.loads(path.read_text())
            value['quality']=stored(path.parent)
            if value['phase']=='recording' and time.time()-value['created_at']>value.get('requested_seconds',60)+150:
                value={**value,'phase':'interrupted','error':'Процесс не подтвердил завершение записи'}
            result.append(value)
        except (OSError,ValueError):pass
    return sorted(result,key=lambda x:x['created_at'],reverse=True)[:50]


def command(identifier,seconds):
    path=entry(identifier)/'manifest.json';manifest=json.loads(path.read_text()) if path.is_file() else {}
    if manifest.get('domain')=='SIM':
        from .sim.ros_capture_contract import command as sim_command
        return sim_command(ROOT,entry(identifier),seconds)
    return ['docker','run','--rm','--name','explorer3-capture-'+identifier,
        '--network','host','--user','1000:1000','--read-only','--cap-drop','ALL',
        '--security-opt','no-new-privileges','--tmpfs','/tmp:rw,nosuid,nodev,size=64m',
        '-e','FASTRTPS_DEFAULT_PROFILES_FILE=/workspace/agents/ros2_hub/fastdds.xml',
        '--mount',f'type=bind,src={ROOT},dst=/workspace,readonly',
        '--mount',f'type=bind,src={entry(identifier)},dst=/capture',
        'explorer3-ros2-hub:jazzy','python3','scripts/capture_ros2_observations.py',
        '--seconds',str(seconds)]


def start(seconds=30,actor='unknown',simulation=None):
    global _active
    if actor not in ('unknown','human_operator','codex_agent'):raise ValueError('Unknown technical recording actor')
    if type(seconds) is not int or seconds not in (15,30,60):raise ValueError('Выберите 15, 30 или 60 секунд')
    hub=observation_source(simulation)
    with _lock:
        if _active or any(r['phase']=='recording' for r in records()):raise ValueError('Общая запись уже идёт')
        if shutil.disk_usage(directory()).free<1024**3:raise ValueError('Для записи нужен 1 ГБ свободного места')
        identifier=uuid.uuid4().hex;path=directory()/identifier;path.mkdir()
        manifest={'id':identifier,'created_at':time.time(),'requested_seconds':seconds,'phase':'recording',
            'kind':'diagnostic_rosbag','training_eligible':False,'motion_commands_sent':0,
            'common_map_calibrated':False,'initial_hub_status':hub}
        manifest.update(capture_class='TECHNICAL',outcome='unknown',recording_actor=actor,**provenance(hub,simulation))
        if simulation is not None:
            manifest['phase']='preparing';(path/'manifest.json').write_text(json.dumps(manifest,indent=2))
            try:
                from .sim.ros_capture_contract import save_visuals
                manifest['visual_description']=save_visuals(path,hub);manifest['phase']='recording'
            except Exception as error:
                manifest.update(phase='failed',error=str(error));(path/'manifest.json').write_text(json.dumps(manifest,indent=2));raise
        (path/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
        _active=identifier
        threading.Thread(target=_run,args=(identifier,seconds),daemon=True).start()
    return {'id':identifier,'phase':'recording','actor':actor,'capture_class':'TECHNICAL'}


def observation_source(simulation):
    if simulation is not None:
        from .sim.ros_capture_contract import prepare
        return prepare(simulation)
    from .fleet_live import read_hub_status
    hub=read_hub_status()
    if not hub.get('running'):raise ValueError('Общая шина пока не отвечает')
    if not any(not r.get('error') and r.get('ages_s',{}).get('rgb',99)<2 for r in hub.get('robots',{}).values()):
        raise ValueError('Нет свежих данных роботов для записи')
    return hub


def provenance(hub,simulation):
    if simulation is not None:
        return {'domain':'SIM','kind':'diagnostic_sim_rosbag','sim_observation_context':hub,
            'capture_intent':'technical_simulation_sensors','physical_actuators':[],
            'source_clock':'Recorded native /clock; bag log time is host receive UTC',
            'replay_clock':'Publish the recorded /clock; do not synthesize a second clock'}
    policy=charging_provenance()
    return {'domain':'REAL','motion_policy':policy,
        'capture_intent':'stationary_charging' if all(row['state']=='charging' for row in policy.values()) else 'diagnostic_observation'}


def charging_provenance():
    from .fleet_config import motion_policy
    return {robot:motion_policy(robot) for robot in ('tank','rosmaster')}


def _run(identifier,seconds):
    global _active
    path=entry(identifier)
    try:
        with (path/'capture.log').open('w') as log:
            process=subprocess.run(command(identifier,seconds),stdout=log,stderr=subprocess.STDOUT,timeout=seconds+90)
        if process.returncode:raise RuntimeError('Не удалось сохранить общую запись; журнал сохранён')
        manifest=json.loads((path/'manifest.json').read_text())
        if manifest.get('phase')!='complete':raise RuntimeError('Запись завершилась без отчёта')
    except Exception as exc:
        # Stop only this bounded diagnostic reader, never the hub or robot services.
        try:subprocess.run(['docker','stop','--time','3','explorer3-capture-'+identifier],capture_output=True,timeout=8)
        except (OSError,subprocess.TimeoutExpired):pass
        manifest=json.loads((path/'manifest.json').read_text())
        if manifest.get('phase')=='complete' and manifest.get('readback',{}).get('passed'):
            manifest['cleanup_warning']='Файл сохранён и прочитан; завершение процесса записи потребовало дополнительной остановки'
        else:
            message='Превышено время подготовки или сохранения записи' if isinstance(exc,subprocess.TimeoutExpired) else str(exc)
            manifest.update(phase='failed',error=message)
        (path/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    finally:
        with _lock:_active=None


def state():
    values=records()
    active=_active or next((r['id'] for r in values if r['phase']=='recording'),None)
    return {'active':active,'records':values}
