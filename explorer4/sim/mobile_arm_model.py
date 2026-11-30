"""Versioned planar carrier for the existing complete Yahboom arm/robot model."""
import hashlib
import xml.etree.ElementTree as ET
from .models import rosmaster_arm_model

PROFILE='rosmaster_mobile_arm_v1_sim'


def model():
    xml,source=rosmaster_arm_model();root=ET.fromstring(xml)
    root.set('model','Explorer ROSMASTER mobile + arm v1')
    base=root.find(".//body[@name='base_link']")
    if base is None:raise ValueError('Original manufacturer base link is absent')
    motors=root.find('actuator')
    for index,(axis,vector,damping,maximum) in enumerate([
            ('x','1 0 0','.1',20),('y','0 1 0','.1',20),('yaw','0 0 1','.03',4)]):
        name='mobile_'+axis
        ET.SubElement(base,'joint',name=name,type='hinge' if axis=='yaw' else 'slide',
                      axis=vector,damping=damping,limited='false')
        motors.insert(index,ET.Element('motor',name=name,joint=name,ctrlrange=f'{-maximum} {maximum}'))
    planar_contacts(root,base)
    xml=ET.tostring(root,encoding='unicode')
    return xml,{**source,'profile':PROFILE,'source_model_sha256':source['xml_sha256'],
        'xml_sha256':hashlib.sha256(xml.encode()).hexdigest(),'mobile_arm_version':1,
        'base_dynamics':'Existing MobileDock planar force servo, fixed CAD wheels; no wheel/floor traction model',
        'calibration':'manufacturer_geometry_unverified_local_dynamics',
        'adaptations':[ *source.get('adaptations',[]),'3 planar base joints and existing force limits; original 6 arm actuators',
            'robot/floor contact masks follow planar docking; robot/object and robot/robot collisions retained'],
        'limitations':['Planar base approximation, uncalibrated traction, lag, mass and inertia',
            'No physical combined base/arm control qualification; not a measured digital twin']}


def planar_contacts(root,base):
    for geom in base.iter('geom'):
        if geom.get('contype')!='0':geom.set('contype','2');geom.set('conaffinity','2')
    world=root.find('worldbody')
    for name in ('task_cube','target_box'):
        for geom in world.find(f"body[@name='{name}']").iter('geom'):
            geom.set('contype','2');geom.set('conaffinity','3')


def shared_floor(root,frozen):
    """Match the existing height-constrained planar servo; objects still contact the floor."""
    floor=root.find("worldbody/geom[@name='floor']")
    if floor is not None:floor.set('contype','1');floor.set('conaffinity','1')
    if frozen is None:return None
    tree=ET.fromstring(frozen['xml']);found=False
    for geom in tree.iter('geom'):
        name=geom.get('name','')
        if name.startswith('source_Floor') and '_collision_' in name:
            geom.set('contype','1');geom.set('conaffinity','1');found=True
    if not found:raise ValueError('Private scene has no identified floor collider for the planar robot model')
    return {**frozen,'xml':ET.tostring(tree,encoding='unicode')}
