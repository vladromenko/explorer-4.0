"""Bounded native NPZ observation transport; SIM identity cannot masquerade as REAL."""
import io
import json
import re
import zipfile
import cv2
import numpy as np


def encode(meta,arrays):
    values={}
    for name,value in arrays.items():
        if name.endswith('__rgb'):
            ok,jpeg=cv2.imencode('.jpg',cv2.cvtColor(value,cv2.COLOR_RGB2BGR),[cv2.IMWRITE_JPEG_QUALITY,85])
            if not ok:raise ValueError('Native diagnostic RGB encoding failed')
            values[name+'_jpeg']=jpeg
        else:values[name]=value
    values['metadata']=np.frombuffer(json.dumps(meta,allow_nan=False).encode(),np.uint8)
    output=io.BytesIO();np.savez_compressed(output,**values);payload=output.getvalue()
    if len(payload)>16*1024**2:raise ValueError('Diagnostic observation packet exceeds its size budget')
    return payload


def validate(meta):
    if meta.get('schema')!='explorer.sim-observation-packet.v1' or meta.get('domain')!='SIM':
        raise ValueError('Only explicit simulation observation packets are allowed')
    if any(not re.fullmatch('[a-f0-9]{32}',meta.get(key,'')) for key in ('world_id','timeline_id')):
        raise ValueError('Simulation world and timeline identities are required')
    if type(meta.get('simulation_time_ns')) is not int or meta['simulation_time_ns']<0:
        raise ValueError('Invalid native simulation clock')
    if not meta.get('robots') or set(meta['robots'])-{'so101','rosmaster','tank'}:
        raise ValueError('Unknown virtual robot observation')


def array_value(meta,name,value):
    match=re.fullmatch(r'(so101|rosmaster|tank)__(rgb_jpeg|depth|scan|scan_rear)',name)
    if not match or match[1] not in meta['robots']:raise ValueError('Unknown observation array or robot identity')
    robot,kind=match.groups();row=meta['robots'][robot];projection=row['camera']['projection']
    shape=(projection['height'],projection['width'])
    if kind=='rgb_jpeg':
        if value.dtype!=np.uint8 or value.ndim!=1:raise ValueError('Invalid native RGB encoding')
        image=cv2.imdecode(value,cv2.IMREAD_COLOR)
        if image is None or image.shape!=(*shape,3) or shape[0]>1080 or shape[1]>1920:raise ValueError('Invalid diagnostic RGB image')
        return name.removesuffix('_jpeg'),cv2.cvtColor(image,cv2.COLOR_BGR2RGB)
    if value.dtype!=np.float32:raise ValueError('Native metric depth and range require float32')
    if kind=='depth':
        if robot=='so101' or value.shape!=shape or np.isnan(value).any() or (value<0).any():raise ValueError('Invalid native metric depth')
    else:
        info=row.get('scans',{}).get(kind)
        if not info or value.shape!=(info['count'],) or not 2<=len(value)<=2048:raise ValueError('Native scan identity or shape mismatch')
        valid=np.isfinite(value)
        if np.isnan(value).any() or (value[valid]<info['range_min']).any() or (value[valid]>info['range_max']).any():raise ValueError('Invalid native range values')
    return name,value


def decode(payload):
    if len(payload)>16*1024**2:raise ValueError('Observation packet is too large')
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        if sum(item.file_size for item in archive.infolist())>32*1024**2:raise ValueError('Expanded observation packet is too large')
    with np.load(io.BytesIO(payload),allow_pickle=False) as data:
        meta=json.loads(data['metadata'].tobytes());validate(meta);arrays={}
        for name in data.files:
            if name!='metadata':
                key,value=array_value(meta,name,data[name].copy());arrays[key]=value
    return {'meta':meta,'arrays':arrays}
