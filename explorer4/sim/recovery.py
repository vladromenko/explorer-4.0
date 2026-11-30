"""Explicit recovery of committed simulator frames; raw tails and actors stay intact."""
from contextlib import ExitStack
import fcntl
import hashlib
import json
import re
import subprocess
import time
from pathlib import Path
from explorer4.paths import DATA
from explorer4.fleet_config import atomic_write
from .capture_storage import volume,finalization
from .recording_intent import validate as validate_intent

SCHEMA='native.simulation.recovery.v1'
ACTORS={'unknown','human_operator','codex_agent'}


def idle():
    for name in ('worker','fleet_worker'):
        if subprocess.run(['pgrep','-f','^.*python.* -m explorer4.sim.'+name],capture_output=True).returncode==0:
            raise ValueError('Close all native simulations before recovering retained frames')


def request(review):
    if not isinstance(review,dict) or review.get('recovery_schema')!=SCHEMA or review.get('actor') not in ACTORS:
        raise ValueError('Explicit simulation recovery actor and boundary review are required')
    idle()


def location(kind,ident):
    if kind not in {'individual','shared'} or not re.fullmatch('[a-f0-9]{32}',ident):raise ValueError('Invalid native capture identity')
    parent=DATA/'checkpoints/sim-staging'
    root=parent/ident if kind=='individual' else parent/'shared-groups'/ident
    if not root.is_dir() or not root.resolve().is_relative_to(parent.resolve()):raise ValueError('Retained native capture is absent')
    return root.resolve()


def metadata(root):
    value=json.loads((root/'manifest.json').read_text());receipt=value.get('storage_receipt',{})
    if value.get('domain')!='sim' or receipt.get('schema')!='native.simulation.storage.v1':
        raise ValueError('Only approved simulation capture spools can be recovered here')
    if value.get('capture_class') not in {'TECHNICAL','HUMAN_DEMONSTRATION','SCRIPTED_EXPERT'}:
        raise ValueError('Explicit recording actor/class provenance is missing')
    if type(value.get('frames')) is not int or value['frames']<0:raise ValueError('Invalid committed frame count')
    if value.get('training_eligible') is not False:raise ValueError('Reviewed training data is not an interrupted capture')
    validate_intent(value);volume(root,receipt['spool_uuid'],0)
    return value


def prefix(root,count):
    if type(count) is not int or count<1:raise ValueError('No committed complete camera frame; raw files are retained for review')
    stamps=[];lines=0
    with (root/'samples.jsonl').open() as stream:
        for index,line in enumerate(stream):
            lines=index+1
            if index<count:
                row=json.loads(line);stamp=row['observation_timestamp_ns'];image=(root/row['image_path']).resolve()
                if type(stamp) is not int or stamps and stamp<=stamps[-1]:raise ValueError('Committed frame timestamps are invalid')
                if image.parent!=root or not image.is_file():raise ValueError('Committed native camera image is missing')
                stamps.append(stamp)
    if len(stamps)!=count:raise ValueError('Committed camera rows are incomplete; raw files are retained')
    return stamps,lines


def plan(root,meta,review,maximum=None):
    request(review);count=meta['frames'] if maximum is None else min(meta['frames'],maximum)
    stamps,lines=prefix(root,count)
    if meta.get('capture_state')!='incomplete' and count==meta['frames']:return meta,stamps
    before=(root/'manifest.json').read_bytes();checksum=hashlib.sha256(before).hexdigest()
    value={**meta,'frames':count,'capture_state':'closed','outcome':'aborted','task_outcome':'unknown',
           'training_eligible':False,'review_required':True,'termination_reason':'native_process_interrupted_recovered',
           'recovery_window':{'schema':SCHEMA,'start_frame':0,'stop_frame':count},
           'recovery':{'schema':SCHEMA,'actor':review['actor'],'actor_provenance':'explicit_recovery_caller',
               'source_manifest_sha256':checksum,'committed_frames':meta['frames'],'imported_prefix_frames':count,
               'raw_source_lines_retained':lines,'raw_unimported_tail_lines':lines-count,'time_unix_s':time.time()}}
    from .import_recovery import candidates,checked
    existing=candidates(value)
    if len(existing)>1:raise ValueError('Conflicting native saves retained for review')
    if existing:checked(existing[0],value)
    return value,stamps


def preserve(root,name):
    raw=(root/name).read_bytes();checksum=hashlib.sha256(raw).hexdigest()
    before=root/(Path(name).stem+'-before-recovery-'+checksum[:16]+'.json')
    if before.exists():
        if before.read_bytes()!=raw:raise ValueError('Retained recovery provenance conflicts')
    else:before.write_bytes(raw)
    return checksum


def apply(root,previous,value):
    if value==previous:return
    preserve(root,'manifest.json')
    atomic_write(root/'manifest.json',value)


def capture(root,meta,review):
    value,_=plan(root,meta,review,review.get('_group_committed_frames'))
    apply(root,meta,value)
    return value


def window(meta):
    value=meta.get('recovery_window')
    if value is None:return None
    if (value.get('schema')!=SCHEMA or value.get('start_frame')!=0 or value.get('stop_frame')!=meta['frames'] or
        meta.get('training_eligible') is not False or meta.get('recovery',{}).get('schema')!=SCHEMA):
        raise ValueError('Native recovery prefix provenance is invalid')
    return value['stop_frame']


def group(root,review):
    request(review);meta=json.loads((root/'group.json').read_text())
    if root!=location('shared',root.name) or meta.get('schema')!='native.shared.capture.v1' or meta.get('group_episode_id')!=root.name:
        raise ValueError('Retained shared group identity is invalid')
    if set(meta.get('agents',{}))!={'so101','rosmaster','tank'}:raise ValueError('Shared camera stream is absent; retain for review')
    paths={name:location('individual',entry['capture_id']) for name,entry in meta['agents'].items()}
    if len(set(paths.values()))!=3:raise ValueError('Shared camera capture identities must be distinct')
    with ExitStack() as stack:
        for path in sorted(paths.values()):
            lock=stack.enter_context((path/'.native-import.lock').open('a'))
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as error:raise ValueError('A native stream importer is still active; retain its save') from error
        values={name:metadata(path) for name,path in paths.items()};count=min(value['frames'] for value in values.values())
        for name,value in values.items():
            if (value.get('shared_world_episode_id')!=root.name or value.get('simulation_world_id')!=meta['simulation_world_id'] or
                value.get('timeline_id')!=meta['timeline_id'] or value['profile']!=meta['agents'][name]['profile'] or
                value.get('recording_actor')!=meta.get('recording_actor')):
                raise ValueError('Shared retained camera lineage/clock/actor mismatch: '+name)
        plans={name:plan(paths[name],value,review,count) for name,value in values.items()}
        if any(value[1]!=next(iter(plans.values()))[1] for value in plans.values()):raise ValueError('Shared committed camera clocks disagree; raw frames retained')
        original=preserve(root,'group.json')
        meta={**meta,'recovery_source_group_sha256':original}
        for name,(value,_) in plans.items():apply(paths[name],values[name],value)
        return import_group(root,meta,paths,count,review)


def import_group(root,meta,paths,count,review):
    from .import_episode import import_locked
    native=dict(meta.get('native_episodes',{}))
    try:
        for name,path in paths.items():
            result=import_locked(path,None)
            if result['readback']!='PASS':raise ValueError('Recovered native stream did not pass readback')
            native[name]=result['episode_id']
            atomic_write(root/'group.json',{**meta,'state':'saving','native_episodes':native})
        finalization(meta)
        value={**meta,'state':'saved','readback':'PASS','frames':count,'native_episodes':native,
            'agents':{name:{**entry,'frames':count} for name,entry in meta['agents'].items()},
            'training_eligible':False,'task_outcome':'unknown','recovery':{'schema':SCHEMA,'actor':review['actor'],
                'committed_prefix_frames':count,'raw_files_preserved':True,'time_unix_s':time.time()}}
        atomic_write(root/'group.json',value);output=DATA/'datasets/sim/groups';output.mkdir(exist_ok=True)
        atomic_write(output/(root.name+'.json'),value)
        return value
    except Exception as error:
        atomic_write(root/'group.json',{**meta,'state':'native_save_incomplete','native_episodes':native,'error':str(error)})
        raise
