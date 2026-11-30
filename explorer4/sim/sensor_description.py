"""Read-only RViz visuals from compiled robot geometry, never room/evaluator assets.

The URDF is a visualization tree, not a controller or dynamics replacement. Each
link receives its pose from the same native MjData TF stream. Compiled mesh
vertices and geom poses already include MuJoCo's mesh centering/alignment.
"""
import io
import json
import math
import zipfile
import xml.etree.ElementTree as ET
import mujoco
import numpy as np
from . import sensor_state


def numbers(value):return ' '.join(format(float(x),'.12g') for x in value)


def rpy(quaternion):
    matrix=np.empty(9);mujoco.mju_quat2Mat(matrix,quaternion);r=matrix.reshape(3,3)
    return [math.atan2(r[2,1],r[2,2]),math.atan2(-r[2,0],math.hypot(r[0,0],r[1,0])),math.atan2(r[1,0],r[0,0])]


def stl(vertices,faces):
    triangles=np.asarray(vertices,dtype=np.float32)[faces]
    normals=np.cross(triangles[:,1]-triangles[:,0],triangles[:,2]-triangles[:,0])
    lengths=np.linalg.norm(normals,axis=1);normals/=np.maximum(lengths[:,None],1e-30)
    rows=np.zeros(len(faces),dtype=[('normal','<f4',(3,)),('vertices','<f4',(3,3)),('attribute','<u2')])
    rows['normal']=normals;rows['vertices']=triangles
    return b'Homebrain native compiled visual'.ljust(80,b'\0')+len(faces).to_bytes(4,'little')+rows.tobytes()


def compiled_mesh(model,identifier,files):
    name=f'meshes/mesh-{identifier}.stl'
    if name not in files:
        start=model.mesh_vertadr[identifier];count=model.mesh_vertnum[identifier]
        face=model.mesh_faceadr[identifier];total=model.mesh_facenum[identifier]
        files[name]=stl(model.mesh_vert[start:start+count],model.mesh_face[face:face+total])
    return {'filename':'file:///view/models/'+name}


def shape(model,index,files):
    kind=int(model.geom_type[index]);size=model.geom_size[index];types=mujoco.mjtGeom
    if kind==types.mjGEOM_MESH:return 'mesh',compiled_mesh(model,int(model.geom_dataid[index]),files)
    if kind==types.mjGEOM_BOX:return 'box',{'size':numbers(2*size)}
    if kind==types.mjGEOM_SPHERE:return 'sphere',{'radius':str(size[0])}
    if kind in (types.mjGEOM_CYLINDER,types.mjGEOM_CAPSULE):return 'cylinder',{'radius':str(size[0]),'length':str(2*size[1])}
    raise ValueError('Unsupported native robot visual geometry: '+str(kind))


def visual(link,model,index,files):
    node=ET.SubElement(link,'visual',name='native-geom-'+str(index))
    ET.SubElement(node,'origin',xyz=numbers(model.geom_pos[index]),rpy=numbers(rpy(model.geom_quat[index])))
    geometry=ET.SubElement(node,'geometry');kind,attributes=shape(model,index,files);ET.SubElement(geometry,kind,**attributes)
    material=ET.SubElement(node,'material',name='native-material-'+str(index));mat=int(model.geom_matid[index])
    color=model.mat_rgba[mat] if mat>=0 else model.geom_rgba[index]
    ET.SubElement(material,'color',rgba=numbers(color))
    if int(model.geom_type[index])==mujoco.mjtGeom.mjGEOM_CAPSULE:
        rotation=np.empty(9);mujoco.mju_quat2Mat(rotation,model.geom_quat[index])
        for side in (-1,1):
            cap=ET.SubElement(link,'visual');position=model.geom_pos[index]+rotation.reshape(3,3)[:,2]*model.geom_size[index,1]*side
            ET.SubElement(cap,'origin',xyz=numbers(position));ET.SubElement(ET.SubElement(cap,'geometry'),'sphere',radius=str(model.geom_size[index,0]))
            ET.SubElement(ET.SubElement(cap,'material',name='native-cap-'+str(index)),'color',rgba=numbers(color))


def description(model,name,prefix,ids,files):
    robot=ET.Element('robot',name=name+'_native_visuals')
    for index in sorted(ids):
        body=model.body(index);link=ET.SubElement(robot,'link',name=body.name.removeprefix(prefix))
        for geom in range(int(model.body_geomadr[index]),int(model.body_geomadr[index]+model.body_geomnum[index])):
            mat=int(model.geom_matid[geom]);alpha=model.mat_rgba[mat,3] if mat>=0 else model.geom_rgba[geom,3]
            if alpha>0 and model.geom_group[geom]<=2:visual(link,model,geom,files)
        parent=int(model.body_parentid[index])
        if parent in ids:
            joint=ET.SubElement(robot,'joint',name='native-link-'+str(index),type='fixed')
            ET.SubElement(joint,'parent',link=model.body(parent).name.removeprefix(prefix));ET.SubElement(joint,'child',link=body.name.removeprefix(prefix))
            ET.SubElement(joint,'origin',xyz=numbers(model.body_pos[index]),rpy=numbers(rpy(model.body_quat[index])))
    return ET.tostring(robot,encoding='utf-8',xml_declaration=True)


def build(worker):
    model,data,manifest,robots=sensor_state.context(worker);files={}
    for name,row in robots.items():
        root=row['prefix']+sensor_state.ROOTS[name];ids=sensor_state.descendants(model,model.body(root).id)
        files[name+'.urdf']=description(model,name,row['prefix'],ids,files)
    provenance={'schema':'explorer.sim-visual-description.v1','domain':'SIM','world_id':worker.world_id,
        'model_sha256':manifest['xml_sha256'],'robots':list(robots),'scope':'RViz visualization only; native TF supplies every link pose',
        'textures':'native material colors; image textures omitted','visible_geom_groups':[0,1,2],
        'evaluator_or_room_geometry':False}
    files['manifest.json']=json.dumps(provenance).encode();output=io.BytesIO()
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        for name,raw in files.items():archive.writestr(name,raw)
    if len(output.getvalue())>32*1024**2:raise ValueError('Native robot visualization exceeds the bounded asset budget')
    return output.getvalue()
