"""One integrated MuJoCo world, separate task views and one human-control slot.

Local MjData objects are kinematic views for reused task/IK code, never stepped.
All dynamics, contacts and time advance in the single shared MjData. A common
solver (SO's elliptic cone/impratio, 0.5 ms) is explicit in the fleet manifest.
"""
import copy
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET
import mujoco
import numpy as np
from .factory import make,EXPERTS
from .mobile import model_xml,MobileDock
from .models import so101_model,rosmaster_arm_model
from .scene import laboratory
from .layout import placement
from .mobile_arm_model import PROFILE as MOBILE_ARM_PROFILE,model as mobile_arm_model,shared_floor

PROFILES={'so101':'so101_pick_place_sim','rosmaster':'rosmaster_pick_place_sim','tank':'tank_dock_sim'}
# Freeze one placement per worker: table, attached models and local task frames
# must never observe different revisions of a file edited during a session.
PLACEMENT=placement()
ZONES={'so101':np.array([0.,-1.1,PLACEMENT['effective_so101_height_m']]),'rosmaster':np.array([0.,0.,0.]),'tank':np.array([0.,1.1,0.])}
OPTIONS={'timestep':'.0005','integrator':'implicitfast','iterations':'100',
         'ls_iterations':'20','cone':'elliptic','impratio':'10'}


def world_root():
    root=ET.Element('mujoco',model='Explorer shared laboratory')
    ET.SubElement(root,'option',**OPTIONS)
    ET.SubElement(root,'statistic',center='.5 0 .15',extent='2.5')
    visual=ET.SubElement(root,'visual');ET.SubElement(visual,'global',offwidth='640',offheight='480')
    world=ET.SubElement(root,'worldbody')
    ET.SubElement(world,'geom',name='floor',type='plane',size='0 0 .05',solref='.001 1',solimp='.95 .99 .001 .5 2')
    ET.SubElement(world,'camera',name='overview',pos='2.1 -2.6 2.4',xyaxes='.8 .6 0 -.35 .47 .8')
    laboratory(root)
    return root


def build(scene='workshop', *, peer_dock=False,layout='historical'):
    from .room import furnish
    from . import private_room
    profiles(layout)
    root=world_root();frozen=None;support=PLACEMENT;zones=ZONES
    if scene in private_room.SCENES:
        frozen=private_room.freeze(scene);private_room.prepare_root(root,frozen)
        room=frozen['manifest'];support=room['physical_placement'];zones=frozen['placement']['zones']
    else:
        room=furnish(root,scene,layout=PLACEMENT)
    if layout=='mobile_arm_v1':frozen=shared_floor(root,frozen)
    parent=mujoco.MjSpec.from_string(ET.tostring(root,encoding='unicode'))
    if frozen is not None:private_room.attach(parent,frozen)
    builders={'so101':so101_model,'rosmaster':rosmaster_arm_model,'tank':lambda:(model_xml('tank')[0],None)}
    if layout=='mobile_arm_v1':builders['rosmaster']=mobile_arm_model
    for name,builder in builders.items():
        spec=robot_spec(name,builder,root.find('visual'),peer_dock,frozen is not None)
        parent.attach(spec,prefix=name+'/',frame=parent.worldbody.add_frame(pos=zones[name]))
    model=parent.compile();manifest=fleet_manifest(parent,room,support,zones)
    return model,layout_manifest(manifest,layout)


def profiles(layout):
    if layout not in {'historical','mobile_arm_v1'}:raise ValueError('Unknown versioned shared robot layout')
    return {**PROFILES,'rosmaster':MOBILE_ARM_PROFILE} if layout=='mobile_arm_v1' else PROFILES


def layout_manifest(value,layout):
    if layout=='historical':return value
    return {**value,'profile':'fleet_lab_mobile_arm_v1','world_layout':layout,'rosmaster_profile':MOBILE_ARM_PROFILE,
        'limitations':[x for x in value['limitations'] if x!='no whole-body ROSMASTER control']+
            ['ROSMASTER planar force-driven base and mounted arm; fixed CAD wheels; dynamics uncalibrated',
             'Planar robots do not use floor traction contacts; object/furniture/robot collisions remain active']}


def physics_hold(env):
    if getattr(env,'mobile_arm_version',None)==1:return env.prepare_action(env.neutral_action())
    return np.zeros(env.action_space.shape) if isinstance(env,MobileDock) else env.data.qpos[:6].copy()


def robot_spec(name,builder,visual,peer_dock,shared_assets=False):
    from .room import dock_frame
    child=ET.fromstring(builder()[0])
    if name=='tank':
        dock_frame(child)
        if peer_dock:
            from .peer_dock import instrument_dock
            instrument_dock(child)
            if peer_dock == 'screen':
                from .peer_screens import install_screen
                install_screen(child)
    child.find('option').attrib.clear();child.find('option').attrib.update(OPTIONS)
    body=child.find('worldbody')
    for element in list(body):
        if element.tag=='light' or element.get('name')=='floor':body.remove(element)
    for element in list(child):
        if element.tag in {'keyframe','visual','statistic'}:child.remove(element)
    asset=child.find('asset')
    for element in list(asset):
        if element.tag=='texture' and element.get('type')=='skybox':asset.remove(element)
    child.append(copy.deepcopy(visual))
    assets=robot_assets(child,name) if shared_assets else None
    return mujoco.MjSpec.from_string(ET.tostring(child,encoding='unicode'),assets=assets)


def robot_assets(child,name):
    """Freeze the existing authoritative robot files when composing with private VFS assets."""
    compiler=child.find('compiler');settings=compiler.attrib if compiler is not None else {}
    result={}
    for number,item in enumerate(child.find('asset')):
        filename=item.get('file')
        if filename is not None:
            source=Path(filename)
            directory=settings.get('meshdir' if item.tag=='mesh' else 'texturedir','')
            if not source.is_absolute():source=Path(directory)/source
            if item.get('name') is None:item.set('name',source.stem)
            key=f'robot_{name}_{number}'+source.suffix
            result[key]=source.read_bytes();item.set('file',key)
    if compiler is not None:
        for field in ('meshdir','texturedir','assetdir'):compiler.attrib.pop(field,None)
    identity=hashlib.sha256(b''.join(key.encode()+hashlib.sha256(raw).digest() for key,raw in sorted(result.items()))).hexdigest()
    custom=child.find('custom')
    if custom is None:custom=ET.SubElement(child,'custom')
    ET.SubElement(custom,'text',name='explorer_robot_assets_sha256',data=identity)
    return result


def fleet_manifest(parent,room,support,zones):
    return {'profile':'fleet_lab_sim','physics':'one MjModel / one integrated MjData',
        'solver':OPTIONS,'room':room,'physical_placement':copy.deepcopy(support),'zones':{k:np.asarray(v).tolist() for k,v in zones.items()},
        'rosmaster_profile':PROFILES['rosmaster'],'variation':'nominal only',
        'xml_sha256':hashlib.sha256(parent.to_xml().encode()).hexdigest(),
        'limitations':['Tank uses original package CAD on an uncalibrated planar surrogate','no whole-body ROSMASTER control',
                      'separate work zones, no object handover','not calibrated to hardware']}


class TaskView:
    def __init__(self,name,env,model,data,origin=None):
        self.name=name;self.env=env;self.model=model;self.data=data
        self.origin=np.array(ZONES[name] if origin is None else origin,dtype=float,copy=True)
        self.q=[];self.v=[];self.free=[]
        for j in range(env.model.njnt):
            source=env.model.joint(j);dest=model.joint(name+'/'+source.name)
            qsize=7 if env.model.jnt_type[j]==mujoco.mjtJoint.mjJNT_FREE else 4 if env.model.jnt_type[j]==mujoco.mjtJoint.mjJNT_BALL else 1
            vsize=6 if qsize==7 else 3 if qsize==4 else 1
            self.q.extend(range(int(dest.qposadr[0]),int(dest.qposadr[0])+qsize))
            self.v.extend(range(int(dest.dofadr[0]),int(dest.dofadr[0])+vsize))
            if qsize==7:self.free.append(int(source.qposadr[0]))
        self.q=np.array(self.q);self.v=np.array(self.v)
        self.u=np.array([model.actuator(name+'/'+env.model.actuator(i).name).id for i in range(env.model.nu)])
        self.epoch=0.;self.target=None;self.result=None;self.done=False;self.task_id=0

    def read(self,forward=False):
        e=self.env;e.data.qpos[:]=self.data.qpos[self.q];e.data.qvel[:]=self.data.qvel[self.v]
        for q in self.free:e.data.qpos[q:q+3]-=self.origin
        e.data.ctrl[:]=self.data.ctrl[self.u];e.data.time=self.data.time-self.epoch
        if forward:mujoco.mj_forward(e.model,e.data)

    def reset(self,seed):
        e=self.env;e.reset(seed=seed,options={'variation':'nominal'})
        q=e.data.qpos.copy()
        for start in self.free:q[start:start+3]+=self.origin
        self.data.qpos[self.q]=q;self.data.qvel[self.v]=e.data.qvel
        self.data.qacc_warmstart[self.v]=0.;self.data.qfrc_applied[self.v]=0.
        self.data.ctrl[self.u]=e.data.ctrl
        self.epoch=float(self.data.time);self.target=None;self.result=None;self.done=False;self.task_id+=1


class FleetWorld:
    fps=20
    profile='fleet_lab_sim'

    def __init__(self,seed=0,scene='workshop',*,peer_dock=False,layout='historical'):
        self.model,self.manifest=build(scene,peer_dock=peer_dock,layout=layout);self.data=mujoco.MjData(self.model)
        self.layout=layout;self.profile=self.manifest['profile']
        self.views={name:TaskView(name,make(profile),self.model,self.data,self.manifest['zones'][name]) for name,profile in profiles(layout).items()}
        self.manifest['tasks']={name:v.env.manifest for name,v in self.views.items()}
        self.renderer=None;self.agent_renderers={};self.operator=None;self.operator_switches=0
        self.controllers={};self.last_actions={};self.lease_state={};self.scheduler_state={}
        self.reset(seed)

    def reset(self,seed=0,agent=None):
        if agent is not None and agent not in self.views:raise ValueError('Unknown robot')
        names=list(self.views) if agent is None else [agent]
        if agent is None:mujoco.mj_resetData(self.model,self.data)
        for name in names:
            self.views[name].reset(seed+list(self.views).index(name))
            self.controllers.pop(name,None);self.last_actions.pop(name,None)
        mujoco.mj_forward(self.model,self.data)
        for view in self.views.values():view.read(forward=True)
        if self.operator in names:self.operator=None

    def assign_operator(self,name):
        if name is not None and name not in self.views:raise ValueError('Unknown robot')
        if self.operator is not None and name is not None and self.operator!=name:self.operator_switches+=1
        self.operator=name  # a single slot; never an array of concurrent owners

    def demonstrate(self):
        if not self.can_demonstrate():raise ValueError('No complete scripted expert is qualified for this world layout')
        self.controllers={name:EXPERTS[v.env.profile](v.env) for name,v in self.views.items() if not v.done}

    def can_demonstrate(self):return all(view.env.profile in EXPERTS for view in self.views.values() if not view.done)

    def stop(self):
        self.controllers.clear();self.operator=None
        for view in self.views.values():
            env=view.env
            hold=physics_hold(env)
            env.filtered=hold.copy();env.pending=hold.copy();view.target=None
        self.last_actions.clear()

    def step(self,actions=None,duration=.05,*,stop_at_control_boundary=False,ignore_task_boundaries=False):
        if not 0<duration<=1:raise ValueError('Finite step duration in (0,1] required')
        actions=actions or {}
        for name,action in actions.items():
            if name not in self.views:raise ValueError('Unknown robot')
            self.views[name].env.prepare_action(action)  # validate all before any physics
        end=self.data.time+duration;completed_boundary=False
        while self.data.time<end-1e-10 and not (stop_at_control_boundary and completed_boundary):
            for name,v in self.views.items():
                e=v.env;v.read()
                if not v.done and v.target is None:
                    v.read(forward=True)
                    action=actions.get(name)
                    if action is None:action=self.controllers[name].action() if name in self.controllers else e.neutral_action()
                    v.target=e.prepare_action(action);self.last_actions[name]=np.asarray(action).copy()
                e.physics_control(self.model.opt.timestep);self.data.ctrl[v.u]=e.data.ctrl
            mujoco.mj_step(self.model,self.data)
            completed_boundary=False
            for v in self.views.values():
                e=v.env
                if not v.done and self.data.time-v.epoch>=(e.steps+1)*e.dt-1e-10:
                    completed_boundary=True
                    v.read(forward=True);v.result=e.complete_step(v.target);v.target=None
                    v.done=bool(v.result[2] or v.result[3]) and not ignore_task_boundaries
                    if v.done:
                        self.controllers.pop(v.name,None)
                        hold=physics_hold(e)
                        e.pending=hold.copy();e.filtered=hold.copy()
            if not np.isfinite(self.data.qpos).all():raise RuntimeError('Non-finite fleet physics')
        for v in self.views.values():v.read(forward=True)
        return self.info()

    def info(self):
        return {'profile':self.profile,'time_s':float(self.data.time),'model':self.manifest,
            'operator':self.operator,'operator_switches':self.operator_switches,
            'robots':{name:{**v.env.info(),'done':v.done,'task_id':v.task_id,
                'outcome':v.result[4]['outcome'] if v.result else None,
                'controller':'scripted_expert' if name in self.controllers else 'manual_or_hold',
                'observation':v.env.observation()['state'].tolist(),
                'limits':[v.env.action_space.low.tolist(),v.env.action_space.high.tolist()]}
                for name,v in self.views.items()}}

    def agent_manifest(self,agent):
        source=self.views[agent].env.manifest
        identity={'world':self.manifest['xml_sha256'],'agent':agent,'camera':self.views[agent].env.camera_name}
        return {**copy.deepcopy(source),'source_model_sha256':source['xml_sha256'],
            'xml_sha256':hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest(),
            'shared_world_sha256':self.manifest['xml_sha256'],'physics':'shared nominal world','solver':OPTIONS}

    def hold_agent(self,name):
        view=self.views[name];env=view.env
        target=physics_hold(env)
        env.pending=target.copy();env.filtered=target.copy()
        if view.target is not None:view.target=target.copy()

    def render(self,agent=None):
        if agent is None:
            if self.renderer is None:self.renderer=mujoco.Renderer(self.model,height=480,width=640)
            renderer=self.renderer;camera='overview'
        else:
            if agent not in self.agent_renderers:
                self.agent_renderers[agent]=mujoco.Renderer(self.model,height=getattr(self.views[agent].env,'height',480),width=640)
            renderer=self.agent_renderers[agent];camera=agent+'/'+self.views[agent].env.camera_name
        renderer.update_scene(self.data,camera=camera)
        return renderer.render().copy()

    def snapshot(self):
        spec=mujoco.mjtState.mjSTATE_INTEGRATION
        state=np.empty(mujoco.mj_stateSize(self.model,spec));mujoco.mj_getState(self.model,self.data,state,spec)
        teachers={}
        for name,expert in self.controllers.items():
            teachers[name]={k:copy.deepcopy(v) for k,v in vars(expert).items() if k not in {'env','scratch','arm'}}
        return {'manifest':copy.deepcopy(self.manifest),'physics':state,
            'tasks':{name:{'env':v.env.snapshot(),**{k:copy.deepcopy(getattr(v,k)) for k in ('epoch','target','result','done','task_id')}} for name,v in self.views.items()},
            'teachers':teachers,'operator':self.operator,'operator_switches':self.operator_switches,
            'last_actions':copy.deepcopy(self.last_actions),'scheduler_state':copy.deepcopy(self.scheduler_state),
            'lease_state':copy.deepcopy(self.lease_state)}

    def restore(self,saved):
        if saved['manifest']!=self.manifest:raise ValueError('Fleet model mismatch')
        mujoco.mj_setState(self.model,self.data,saved['physics'],mujoco.mjtState.mjSTATE_INTEGRATION)
        for name,v in self.views.items():
            v.env.restore(saved['tasks'][name]['env'])
            for key in ('epoch','target','result','done','task_id'):setattr(v,key,copy.deepcopy(saved['tasks'][name][key]))
        mujoco.mj_forward(self.model,self.data)
        for view in self.views.values():view.read(forward=True)
        self.controllers={}
        for name,state in saved['teachers'].items():
            expert=EXPERTS[self.views[name].env.profile](self.views[name].env)
            for key,value in state.items():setattr(expert,key,copy.deepcopy(value))
            self.controllers[name]=expert
        for key in ('operator','operator_switches','last_actions','scheduler_state','lease_state'):setattr(self,key,copy.deepcopy(saved[key]))

    def close(self):
        if self.renderer is not None:self.renderer.close();self.renderer=None
        for renderer in self.agent_renderers.values():renderer.close()
        self.agent_renderers.clear()
        for view in self.views.values():view.env.close()
