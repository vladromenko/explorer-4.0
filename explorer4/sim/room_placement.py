"""Validated provisional room frames; never a physical calibration or TF."""
import copy
import math
import re
import xml.etree.ElementTree as ET

ROBOTS = ('so101','rosmaster','tank')


def vector(value, length):
    if (not isinstance(value,list) or len(value)!=length
            or any(isinstance(item,bool) or not isinstance(item,(int,float)) or not math.isfinite(item) for item in value)):
        raise ValueError('Room coordinates must be explicit finite numeric vectors')
    return [float(item) for item in value]


def descriptor(value):
    if (value.get('schema')!='explorer.room-placement.v1' or value.get('units')!='metres'
            or value.get('calibration_status')!='provisional_reconstruction'
            or value.get('physical_world_transform_verified') is not False):
        raise ValueError('My Room needs an explicit provisional simulation placement, not a physical transform')
    result = copy.deepcopy(value)
    if set(result['zones'])!=set(ROBOTS):
        raise ValueError('My Room must place exactly the three existing simulation robots')
    result['zones'] = {name:vector(result['zones'][name],3) for name in ROBOTS}
    height = result['zones']['so101'][2]
    if not .2<=height<=1.5 or any(result['zones'][name][2]!=0. for name in ('rosmaster','tank')):
        raise ValueError('My Room requires tabletop SO101 support and both mobile robots on the floor')
    if set(result['cameras'])!={'overview','room_top','room_inside'}:
        raise ValueError('My Room needs its explicit overview, top and inside cameras')
    result['cameras'] = {name:camera(camera_value) for name,camera_value in result['cameras'].items()}
    result['viewer'] = viewer(result['viewer'])
    return result


def camera(value):
    position,axes = vector(value['pos'],3),vector(value['xyaxes'],6)
    cross = [axes[1]*axes[5]-axes[2]*axes[4],axes[2]*axes[3]-axes[0]*axes[5],axes[0]*axes[4]-axes[1]*axes[3]]
    if sum(item*item for item in cross)<1e-12:
        raise ValueError('Room camera axes must define a frame')
    return {'pos':position,'xyaxes':axes}


def viewer(value):
    result = {'lookat':vector(value['lookat'],3)}
    for name in ('distance','azimuth','elevation'):
        result[name] = vector([value[name]],1)[0]
    if not 0<result['distance']<=100 or not -90<=result['elevation']<=90:
        raise ValueError('Invalid My Room simulation viewer framing')
    return result


def default_view(root,value):
    """Use native model defaults as well: spectator cameras do not follow the host plugin."""
    framing=viewer(value)
    from .room import vec
    statistic=root.find('statistic')
    if statistic is None:statistic=ET.SubElement(root,'statistic')
    statistic.set('center',vec(framing['lookat']))
    statistic.set('extent',str(framing['distance']/1.5))
    visual=root.find('visual')
    if visual is None:visual=ET.SubElement(root,'visual')
    global_=visual.find('global')
    if global_ is None:global_=ET.SubElement(visual,'global')
    for name in ('azimuth','elevation'):global_.set(name,str(framing[name]))


def support(value):
    height = value['zones']['so101'][2]
    return {'version':1,'source':'private room reconstruction; simulation placement only',
            'world_calibration_status':'not_measured','common_world_transform_verified':False,
            'effective_so101_height_m':height,'so101_height_status':'reconstructed_for_simulation',
            'so101_support':{'kind':'table','measured_height_m':None,'measurement_source':None,
                             'nominal_simulation_height_m':height},
            'rosmaster_support':{'kind':'floor','height_m':0.},'tank_support':{'kind':'floor','height_m':0.},
            'cross_platform_object_handover':'not_admitted: private scene has no measured physical registration'}


def arrangement(value):
    if (value.get('schema')!='explorer.room-arrangement.v1' or value.get('units')!='metres'
            or value.get('calibration_status')!='simulation_assumptions' or not isinstance(value.get('objects'),list)
            or len(value['objects'])>64):
        raise ValueError('Editable My Room needs an explicit bounded simulation arrangement')
    objects = [clutter(item) for item in value['objects']]
    if len({item['id'] for item in objects})!=len(objects):
        raise ValueError('Editable room object identities must be distinct')
    return objects


def clutter(item):
    if (not re.fullmatch(r'[a-z][a-z0-9_]{0,47}',item.get('id','')) or item.get('measured') is not False
            or not isinstance(item.get('movable'),bool) or not isinstance(item.get('source'),str) or not item['source']):
        raise ValueError('Clutter requires a named, explicitly assumed simulation object')
    lengths = {'box':3,'sphere':1,'capsule':2}
    if item.get('type') not in lengths:
        raise ValueError('Editable clutter supports the existing box, sphere and capsule primitives')
    result = copy.deepcopy(item)
    result['pos'] = vector(item['pos'],3);result['size'] = vector(item['size'],lengths[item['type']])
    result['rgba'] = vector(item['rgba'],4);result['mass'] = vector([item['mass']],1)[0]
    if (any(not 0<size<=2 for size in result['size']) or any(not 0<=color<=1 for color in result['rgba'])
            or not 0<=result['mass']<=100 or (item['movable'] and result['mass']==0)):
        raise ValueError('Invalid explicit clutter dimensions, appearance or mass')
    return result


def add_clutter(root, objects):
    from .room import geom,vec
    for item in objects:
        body = ET.SubElement(root.find('worldbody'),'body',name='clutter_'+item['id'],pos=vec(item['pos']))
        if item['movable']:
            ET.SubElement(body,'freejoint',name='clutter_'+item['id']+'_free')
        geom(body,'clutter_'+item['id']+'_geom',item['type'],size=item['size'],rgba=item['rgba'],mass=item['mass'])
