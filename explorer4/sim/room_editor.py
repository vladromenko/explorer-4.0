"""Content-addressed private arrangement edits; loaded worlds and baseline stay frozen."""
import copy
import hashlib
import json
import os
import time
import uuid
from . import private_room,room_placement
from explorer4.resources import ResourceLease

SCENE='my-room-editable'


def context():
    root=private_room.asset_root();registry_path=private_room.contained(root,'registry.json')
    registry_raw=registry_path.read_bytes();registry=json.loads(registry_raw)
    if registry.get('schema')!='explorer.private-room-registry.v1':raise ValueError('Invalid private room registry')
    entry=registry['scenes'][SCENE];bundle=private_room.contained(root,entry['directory']);item=entry['arrangement']
    value=json.loads(private_room.verified(bundle,item['file'],item['sha256']))
    objects=room_placement.arrangement(value)
    return root,bundle,registry_path,registry_raw,registry,item,objects


def read():
    _,_,_,_,_,item,objects=context()
    return {'scene':SCENE,'arrangement_sha256':item['sha256'],'objects':objects,'units':'metres',
        'calibration_status':'simulation_assumptions','max_objects':64,
        'loaded_world_policy':'unchanged_until_explicit_scene_load','physical_world_transform_verified':False}


def immutable(path, raw):
    if path.is_symlink():raise ValueError('Preserve an existing private-cache symlink')
    path.parent.mkdir(parents=True,exist_ok=True)
    try:
        with path.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
        sync_directory(path.parent)
    except FileExistsError:
        if path.read_bytes()!=raw:raise ValueError('Preserve conflicting private-cache content')


def sync_directory(path):
    descriptor=os.open(path,os.O_DIRECTORY|os.O_RDONLY)
    try:os.fsync(descriptor)
    finally:os.close(descriptor)


def validate(objects):
    result=room_placement.arrangement({'schema':'explorer.room-arrangement.v1','units':'metres',
        'calibration_status':'simulation_assumptions','objects':objects})
    if any(abs(v)>10 for item in result for v in item['pos']):raise ValueError('Private room object positions must be within 10 metres of the room frame')
    if any(len(item['source'])>1200 for item in result):raise ValueError('Keep each arrangement source note within 1200 characters')
    return result


def publish(root,path,before,registry):
    immutable(root/'edit-history'/('registry-'+hashlib.sha256(before).hexdigest()+'.json'),before)
    raw=(json.dumps(registry,indent=2)+'\n').encode();temporary=path.with_name('registry-'+uuid.uuid4().hex+'.tmp')
    try:
        with temporary.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
        if path.read_bytes()!=before:raise ValueError('Private registry changed during save; reload the latest arrangement')
        temporary.replace(path);sync_directory(path.parent)
    finally:temporary.unlink(missing_ok=True)


def save(expected_sha256, objects, actor='unknown'):
    if actor not in ('unknown','human_operator','codex_agent'):raise ValueError('Unknown arrangement editor actor')
    values=validate(objects)
    with ResourceLease('private-room-assets'):
        root,bundle,path,before,registry,item,current=context()
        if expected_sha256!=item['sha256']:raise ValueError('Arrangement changed on another screen; reload before saving')
        if values==current:return {**read(),'unchanged':True,'reload_required':False,'actor':actor}
        document={'schema':'explorer.room-arrangement.v1','units':'metres','calibration_status':'simulation_assumptions',
            'source':'Editable unmeasured simulation arrangement; no physical calibration','objects':values}
        raw=(json.dumps(document,sort_keys=True,indent=2)+'\n').encode();digest=hashlib.sha256(raw).hexdigest()
        filename='arrangement-'+digest+'.json';immutable(bundle/filename,raw)
        changed=copy.deepcopy(registry);changed['scenes'][SCENE]['arrangement']={'file':filename,'sha256':digest}
        publish(root,path,before,changed)
        audit={'schema':'explorer.room-edit.v1','id':uuid.uuid4().hex,'actor':actor,'edited_at':time.time(),
            'previous_sha256':item['sha256'],'arrangement_sha256':digest,'baseline_entry_unchanged':changed['scenes']['my-room-baseline']==registry['scenes']['my-room-baseline'],
            'loaded_world_modified':False,'physical_commands':0}
        immutable(root/'edit-history'/(audit['id']+'.json'),json.dumps(audit,indent=2).encode())
        return {**read(),'unchanged':False,'reload_required':True,'actor':actor,'audit_id':audit['id']}
