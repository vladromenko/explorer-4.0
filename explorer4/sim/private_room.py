"""Hash-pinned private room registration using the existing local asset-cache policy.

EXPLORER4_ROOM_ASSETS overrides DATA/cache/source/private-rooms. Its registry.json
uses schema explorer.private-room-registry.v1 and scenes keyed by SCENES below.
Each entry has a relative directory, provenance_sha256, placement {file,sha256},
and (for the editable scene) arrangement {file,sha256}. Personal MJCF/OBJ/layout
files stay in that private cache. Only an explicit scene load consumes updates;
loaded assets and frames are frozen. No physical calibration or motion is granted.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from explorer4.paths import DATA
from . import room_placement

SCENES = {'my-room-baseline':('My Room · baseline','room_baseline.xml'),
          'my-room-editable':('My Room · editable arrangement','room_photo_corrected.xml')}


def asset_root():
    return Path(os.environ.get('EXPLORER4_ROOM_ASSETS',str(DATA/'cache/source/private-rooms'))).resolve()


def contained(root, name):
    if not isinstance(name,str) or Path(name).is_absolute():
        raise ValueError('Private room assets require relative paths inside the configured cache')
    path = (root/name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError('Private room asset path escapes its registered directory')
    return path


def verified(root, name, expected):
    if not isinstance(expected,str) or not re.fullmatch(r'[a-f0-9]{64}',expected):
        raise ValueError('Private room asset needs its exact SHA256')
    path = contained(root,name)
    if path.stat().st_size>16*1024**2:
        raise ValueError('Private room asset exceeds the bounded scene-file allowance')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=expected:
        raise ValueError('Private room asset hash changed: '+name)
    return raw


def registration(scene):
    if scene not in SCENES:
        raise ValueError('Unknown private room scene')
    root = asset_root();path = contained(root,'registry.json')
    if not path.is_file():
        raise ValueError('My Room private assets are not registered: '+str(path))
    value = json.loads(path.read_text())
    if value.get('schema')!='explorer.private-room-registry.v1' or scene not in value.get('scenes',{}):
        raise ValueError('My Room scene has no valid private asset registration')
    entry = copy.deepcopy(value['scenes'][scene]);bundle = contained(root,entry['directory'])
    return bundle,entry


def geometry(bundle, entry, scene):
    raw = verified(bundle,'provenance.json',entry['provenance_sha256']);proof = json.loads(raw)
    frame = proof.get('frame',{})
    if (proof.get('schema')!='homebrain.private-room-candidate.v1' or frame.get('units')!='metres'
            or frame.get('room_up')!='Z' or type(frame.get('up_axis_conversion_count')) is not int
            or frame.get('up_axis_conversion_count')!=1
            or frame.get('section_transform_applied_to_meshes') is not False):
        raise ValueError('My Room needs the reviewed single-conversion room-frame provenance')
    row, = [row for row in proof['scene_assets'] if row['file']==SCENES[scene][1]]
    tree = ET.fromstring(verified(bundle,row['file'],row['sha256']))
    assets = {item['file']:verified(bundle,item['file'],item['sha256']) for item in proof['visual_assets'].values()}
    return tree,assets,proof,row


def static_xml(tree, assets):
    if (tree.tag!='mujoco' or any(child.tag not in ('compiler','option','asset','worldbody') for child in tree)
            or tree.find('worldbody') is None or tree.find('asset') is None):
        raise ValueError('Private room bundle must contain only the reviewed static MJCF scene')
    if any(child.tag!='geom' for child in tree.find('worldbody')):
        raise ValueError('Imported room geometry must be static; editable clutter uses its separate data interface')
    if any(element.tag in ('include','plugin','extension','attach','model','texture','skin','hfield') for element in tree.iter()):
        raise ValueError('Private room assets must be self-contained static meshes and primitives')
    if any(list(geom) for geom in tree.find('worldbody')):
        raise ValueError('Private room geometry cannot contain nested extensions')
    compiler = tree.find('compiler')
    if compiler is not None:
        compiler.attrib.clear();compiler.attrib.update(angle='radian',autolimits='true')
    frozen = {}
    for number,mesh in enumerate(tree.find('asset')):
        if mesh.tag!='mesh' or 'meshes/'+mesh.get('file','') not in assets:
            raise ValueError('Private room MJCF references an unregistered asset')
        key = f'room_mesh_{number}.obj';frozen[key] = assets['meshes/'+mesh.get('file')]
        mesh.set('file',key)
    return tree,frozen


def freeze(scene):
    try:
        return frozen_scene(scene)
    except (KeyError,TypeError,AttributeError,ET.ParseError) as error:
        raise ValueError('My Room private registration is incomplete or invalid: '+str(error)) from error


def frozen_scene(scene):
    bundle,entry = registration(scene)
    tree,assets,proof,row = geometry(bundle,entry,scene)
    tree,assets = static_xml(tree,assets)
    placement_raw = verified(bundle,entry['placement']['file'],entry['placement']['sha256'])
    placement = room_placement.descriptor(json.loads(placement_raw))
    objects = []
    if scene=='my-room-editable':
        item = entry['arrangement']
        objects = room_placement.arrangement(json.loads(verified(bundle,item['file'],item['sha256'])))
        room_placement.add_clutter(tree,objects)
    identity = hashlib.sha256(json.dumps({'scene':scene,'registration':entry},sort_keys=True).encode()).hexdigest()
    manifest = {'id':scene,'label':SCENES[scene][0],'units':'metres, kilograms, seconds',
                'physical_placement':room_placement.support(placement),'source_assets':proof,
                'layout_sha256':identity,'placement_sha256':entry['placement']['sha256'],
                'scene_sha256':row['sha256'],'arrangement':copy.deepcopy(objects),
                'calibration_status':'provisional_reconstruction_not_physical_registration'}
    return {'xml':ET.tostring(tree,encoding='unicode'),'assets':assets,'placement':placement,'manifest':manifest}


def catalog():
    if not (asset_root()/'registry.json').is_file():
        return {}
    return {scene:catalog_entry(scene) for scene in SCENES}


def catalog_entry(scene):
    try:
        frozen = freeze(scene)
        return {'label':SCENES[scene][0],'available':True,'scope':'operator_private_scene',
                'layout_sha256':frozen['manifest']['layout_sha256'],'calibration_status':'provisional'}
    except (OSError,ValueError,KeyError,TypeError,ET.ParseError) as error:
        return {'label':SCENES[scene][0],'available':False,'scope':'operator_private_scene','reason':str(error)}


def prepare_root(root, frozen):
    from .room import vec
    room_placement.default_view(root,frozen['placement']['viewer'])
    world = root.find('worldbody')
    world.remove(world.find("geom[@name='floor']"))
    world.remove(world.find("camera[@name='overview']"))
    for name,value in frozen['placement']['cameras'].items():
        ET.SubElement(world,'camera',name=name,**{key:vec(vector) for key,vector in value.items()})
    custom = root.find('custom')
    if custom is None:
        custom = ET.SubElement(root,'custom')
    ET.SubElement(custom,'text',name='explorer_room_viewer',data=json.dumps(frozen['placement']['viewer'],sort_keys=True))
    ET.SubElement(custom,'text',name='explorer_room_identity',data=frozen['manifest']['layout_sha256'])


def attach(parent, frozen):
    import mujoco
    child = mujoco.MjSpec.from_string(frozen['xml'],assets=frozen['assets'])
    parent.attach(child,prefix='room/',frame=parent.worldbody.add_frame())
