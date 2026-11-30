"""One dynamic MjData; existing arm and planar servos receive views of its controls."""
from types import SimpleNamespace
import gymnasium as gym
import mujoco
import numpy as np
from .environment import SO101PickPlace
from .mobile import MobileDock
from .mobile_arm_model import PROFILE,model
from .rosmaster_arm import RosmasterPickPlace
from .variation import EpisodeVariation


class RosmasterMobileArm(RosmasterPickPlace):
    profile=PROFILE
    mobile_arm_version=1

    def __init__(self,*,images=False,deadline_s=20.,render_mode=None,variation='nominal'):
        xml,self.manifest=model();self.model=mujoco.MjModel.from_xml_string(xml);self.data=mujoco.MjData(self.model)
        self.variation=EpisodeVariation(self.model,self.camera_name);self.variation_mode=variation
        self.images=images;self.render_mode=render_mode;self.renderer=None;self.physics_observer=None
        self.dt=1/self.fps;self.deadline_s=deadline_s;self.ranges=self.model.actuator_ctrlrange[3:].copy()
        self.mass=float(self.model.body_subtreemass[self.model.body('base_link').id])
        low,high=self.from_radians(self.ranges[:,0]),self.from_radians(self.ranges[:,1])
        self.action_space=gym.spaces.Box(np.r_[[-.3,-.25,-.8],np.minimum(low,high)].astype(np.float32),
                                        np.r_[[.3,.25,.8],np.maximum(low,high)].astype(np.float32))
        features={'state':gym.spaces.Box(-np.inf,np.inf,(9,),dtype=np.float32)}
        if images:features['rgb']=gym.spaces.Box(0,255,(480,640,3),dtype=np.uint8)
        self.observation_space=gym.spaces.Dict(features)
        self.base=SimpleNamespace(robot='rosmaster',mass=self.mass,
            model=SimpleNamespace(actuator_ctrlrange=self.model.actuator_ctrlrange[:3]),
            data=SimpleNamespace(qpos=self.data.qpos[:3],qvel=self.data.qvel[:3],ctrl=self.data.ctrl[:3]))
        self.arm=SimpleNamespace(data=SimpleNamespace(ctrl=self.data.ctrl[3:]))
        self.reset(seed=0)

    def reset(self,*,seed=None,options=None):
        gym.Env.reset(self,seed=seed);mujoco.mj_resetData(self.model,self.data)
        self.data.qpos[3:9]=self.to_radians(self.home_native)
        self.data.qpos[9:14]=self.data.qpos[8]*np.array([1,1,-1,-1,1])
        free=int(self.model.joint('cube_free').qposadr[0])
        self.data.qpos[free:free+3]=[self.np_random.uniform(.22,.26),self.np_random.uniform(-.08,-.04),.018]
        self.data.qpos[free+3:free+7]=[1,0,0,0]
        self.data.ctrl[:3]=0.;self.data.ctrl[3:]=self.data.qpos[3:9]
        self.filtered=np.r_[np.zeros(3),self.data.qpos[3:9]];self.pending=self.filtered.copy()
        self.elapsed=0.;self.stable=0.;self.phase='approach';self.steps=0
        self.lag_s=float(self.np_random.uniform(.025,.06));self.base_lag_s=float(self.np_random.uniform(.06,.14))
        self.slip=float(self.np_random.uniform(.85,1.));self.policy_state={'chunk':[],'index':0};self.sensor_queue=[]
        self.variation_mode=(options or {}).get('variation',self.variation_mode)
        self.episode_parameters=self.variation.apply(int(self.np_random.integers(0,2**31)),self.variation_mode)
        mujoco.mj_forward(self.model,self.data)
        return self.observation(),self.info()

    def observation(self):
        state=np.r_[MobileDock.body_velocity(self.base),self.from_radians(self.data.qpos[3:9])]
        result={'state':state.astype(np.float32)}
        if self.images:result['rgb']=self.render()
        return result

    def neutral_action(self):return np.r_[np.zeros(3),self.from_radians(self.data.qpos[3:9])].tolist()

    def applied_command(self):return np.r_[self.filtered[:3],self.from_radians(self.data.ctrl[3:])].tolist()

    def gripper_is_open(self):return self.data.qpos[8]>.5*self.manifest['gripper_closed_rad']

    def prepare_action(self,action):
        values=np.asarray(action,dtype=float)
        if values.shape!=(9,) or not np.isfinite(values).all():raise ValueError('Three finite base velocities and six arm targets required')
        values=np.clip(values,self.action_space.low,self.action_space.high)
        return np.r_[values[:3],self.to_radians(values[3:])]

    def physics_control(self,timestep):
        self.base.filtered=self.filtered[:3];self.base.pending=self.pending[:3]
        self.base.lag_s=self.base_lag_s;self.base.slip=self.slip
        MobileDock.physics_control(self.base,timestep)
        self.arm.filtered=self.filtered[3:];self.arm.pending=self.pending[3:];self.arm.lag_s=self.lag_s
        SO101PickPlace.physics_control(self.arm,timestep)

    def info(self):
        result=super().info();result.update(mobile_arm_version=1,
            state_provenance='Measured MjData body velocity and arm joints; no object coordinates in policy state')
        return result

    def snapshot(self):
        result=super().snapshot();result.update(base_lag_s=self.base_lag_s,slip=self.slip);return result

    def restore(self,snapshot):
        super().restore(snapshot);self.base_lag_s=snapshot['base_lag_s'];self.slip=snapshot['slip']
