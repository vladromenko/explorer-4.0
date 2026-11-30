"""The existing individual simulator and native recorder, with explicit capture actors."""
import base64
import json
import subprocess
import threading
import time
import uuid
import cv2
import numpy as np
from mujoco.studio import viewer_protocol
from . import studio_viewer as launch_web
from .capture import SimCapture
from .factory import make,ENVIRONMENTS,EXPERTS
from .ownership import OperatorLease,view_preparation,require_claim
from .recording_intent import intent
from .input_epoch import InputEpoch
from .isolation import policy as isolation_policy
from .interaction import BOUNDED,PLAYGROUND,selected as interaction_mode
from .capture_storage import prepare as prepare_storage
from .diagnostics import base_pose
from .studio import TaskCamera
from .control_schema import schema as control_schema,active_channels,released_target
from explorer4.paths import ROOT,offline_environment
from explorer4.profiles import profile as profile_contract


class IndividualWorker:
    def __init__(self,viewer_port):
        self.env=make('so101_pick_place_sim');self.guard=threading.RLock();self.lease=OperatorLease()
        self.alive=threading.Event();self.alive.set()
        self.state={'paused':True,'error':None,'target':self.env.neutral_action(),'last_input':0.,
            'seed':0,'rgb':None,'frames':0,'outcome':None,'recording':False,'recording_frames':0,
            'finalizing':False,'episode':None,'profile':self.env.profile,'controller':'manual',
            'requested_profile':None,'limits':self.limits(),'held_input':False,'saved_episodes':[],
            'interaction_mode':BOUNDED,'native_task_observation':None,'view_preparation_id':None,'view_preparation_owner':None}
        self.capture=None;self.teacher=None;self.saving=[];self.last_render=0.;self.request=None;self.input=InputEpoch()
        self.world_id=uuid.uuid4().hex;self.timeline_id=uuid.uuid4().hex;self.last_capture_id=None
        self.state['rgb']=self.preview(self.env);self.last_render=time.monotonic()
        self.handle=launch_web.launch(viewer_protocol.ViewerConfig(title='Explorer · MuJoCo',
            gfx='web',http_port=viewer_port,open_browser=False),plugins=[TaskCamera()])
        self.handle.set_model(self.env.model,data=self.env.data)

    def limits(self):return [self.env.action_space.low.tolist(),self.env.action_space.high.tolist()]

    def status(self):
        cfg=profile_contract(self.env.profile)
        return {**self.state,'owner':self.lease.owner,'observation':self.env.observation()['state'].tolist(),'isolation':isolation_policy(),
                'task':self.env.info(),'world_id':self.world_id,'timeline_id':self.timeline_id,
                'simulator_diagnostics':base_pose(self.env),
                'control_schema':control_schema(cfg),'scripted_expert_available':self.env.profile in EXPERTS,
                'snapshot_monotonic_ns':time.monotonic_ns(),'input_epoch':self.input.value,
                'recording_frames':self.capture.count if self.capture is not None else self.state['recording_frames']}

    def command(self,payload):
        name=payload['command'];token=payload.get('operator')
        if self.lease.expire():self.pause('operator_heartbeat_expired')
        handlers={'claim':self.claim,'heartbeat':self.heartbeat,'release':self.release,'pause':self.pause_command,
            'profile':self.profile,'demonstrate':self.demonstrate,'record':self.record,'finish':self.finish,
            'reset':self.reset,'target':self.target,'neutral':self.neutral,'input':self.protected_input,'mode':self.mode}
        if name not in handlers:raise ValueError('Unknown simulation command')
        if name=='finish' and self.capture is None:return {'ok':True,'paused':self.state['paused']}
        if name not in {'claim','pause','release'}:self.lease.require(token)
        if self.request is not None and name not in {'claim','pause','release','heartbeat'}:
            raise ValueError('Model loading; wait for the native scene')
        handlers[name](payload)
        return {'ok':True,'paused':self.state['paused']}

    def claim(self,payload):
        require_claim(payload,self.input.value,self.state['view_preparation_id'],self.state['view_preparation_owner'])
        if self.request is not None and self.request.get('view_id'):
            if 'expected_view_id' in payload:raise ValueError('Wait for the selected native model')
            self.pause('view_preparation_superseded')
        if self.lease.expire():self.pause('operator_heartbeat_expired')
        previous=self.lease.owner;self.lease.claim(payload.get('operator'))
        if previous!=self.lease.owner:
            self.finish_capture('aborted','control_owner_changed');self.hold('fresh_owner')
        self.state.update(view_preparation_id=None,view_preparation_owner=None)

    def heartbeat(self,payload):pass
    def pause_command(self,payload):self.pause('explicit_pause')

    def release(self,payload):
        if payload.get('operator') in (self.lease.owner,self.state['view_preparation_owner']):self.pause('control_owner_released')

    def hold(self,reason):
        self.input.reset()
        channels=self.state.get('active_channels') if reason in {'input_released','input_expired'} else None
        target=released_target(self.env,channels);prepared=self.env.prepare_action(target)
        self.env.pending=np.array(prepared,copy=True);self.env.filtered=np.array(prepared,copy=True)
        self.state.update(target=list(target),held_input=False,active_channels=None,last_input=time.monotonic(),
            input_receipt={'reason':reason,'accepted_monotonic_ns':time.monotonic_ns(),'clock':'host_monotonic_ns'})

    def neutral(self,payload):
        if self.state['held_input']:self.hold('input_released')
        else:
            self.input.reset()
            self.state['input_receipt']={'reason':'input_already_released','target_changed':False,
                'accepted_monotonic_ns':time.monotonic_ns(),'clock':'host_monotonic_ns'}

    def pause(self,reason):
        self.hold(reason);self.state.update(paused=True,controller='manual',stop_reason=reason,requested_profile=None,view_preparation_id=None,view_preparation_owner=None)
        self.teacher=None;self.request=None;self.lease.release(force=True)
        self.finish_capture('aborted',reason)

    def profile(self,payload):
        name=payload['profile']
        if name not in ENVIRONMENTS:raise ValueError('Unsupported simulation profile')
        mode=interaction_mode(payload.get('interaction_mode',self.state['interaction_mode']))
        view=view_preparation(payload)
        if name==self.env.profile:
            self.mode({'interaction_mode':mode})
            if view is not None:
                self.pause('view_preparation');self.state.update(view_preparation_id=view,view_preparation_owner=payload.get('operator'))
            return
        self.pause('profile_changed')
        if view is None:self.lease.claim(payload.get('operator'))
        self.state.update(view_preparation_id=view,view_preparation_owner=payload.get('operator') if view is not None else None)
        self.request={'profile':name,'operator':payload.get('operator'),'variation':self.env.variation_mode,'interaction_mode':mode,'view_id':view}
        self.state['requested_profile']=name

    def mode(self,payload):
        mode=interaction_mode(payload.get('interaction_mode'))
        if mode==self.state['interaction_mode']:return
        self.finish_capture('aborted','interaction_mode_changed');self.teacher=None
        self.state.update(interaction_mode=mode,paused=True,outcome=None,controller='manual',native_task_observation=None)
        self.hold('interaction_mode_changed')

    def load_profile(self):
        with self.guard:request=self.request
        if request is None:return
        replacement=None
        try:
            replacement=make(request['profile'],variation=request['variation'])
            preview=self.preview(replacement)
            with self.guard:
                self.lease.expire()
                owner_ok=(self.lease.owner==request['operator'] if request.get('view_id') is None else
                          self.lease.owner is None and self.state['view_preparation_id']==request['view_id'])
                accepted=self.request is request and owner_ok
                if accepted:
                    previous=self.env;self.env=replacement;self.request=None;self.last_capture_id=None
                    self.world_id=uuid.uuid4().hex;self.timeline_id=uuid.uuid4().hex
                    self.state.update(profile=replacement.profile,requested_profile=None,interaction_mode=request['interaction_mode'],target=replacement.neutral_action(),
                        limits=self.limits(),frames=0,rgb=preview,outcome=None,episode=None)
                    self.last_render=time.monotonic();self.handle.set_model(replacement.model,data=replacement.data)
                elif self.request is request:
                    self.request=None;self.state.update(requested_profile=None,error='Profile loading cancelled: control owner lost')
            if accepted:previous.close()
            else:replacement.close()
        except Exception as error:
            if replacement is not None and replacement is not self.env:replacement.close()
            with self.guard:self.pause('profile_load_failed');self.state['error']=str(error)

    def demonstrate(self,payload):
        if self.capture is not None or self.state['finalizing']:raise ValueError('Finish recording first')
        if self.env.profile not in EXPERTS:raise ValueError('No scripted expert is qualified for this simulation profile; use manual control')
        self.state['interaction_mode']=BOUNDED
        self.reset(payload);self.teacher=EXPERTS[self.env.profile](self.env)
        self.state.update(paused=False,controller='scripted_expert',last_input=time.monotonic())

    def reset(self,payload):
        self.finish_capture('aborted','scene_reset');self.teacher=None
        seed=int(payload.get('seed',0))
        self.env.reset(seed=seed,options={'variation':payload.get('variation',self.env.variation_mode)})
        self.timeline_id=uuid.uuid4().hex;self.last_capture_id=None
        self.state.update(seed=seed,paused=True,controller='manual',error=None,outcome=None,frames=0,episode=None)
        self.hold('scene_reset');self.handle.set_model(self.env.model,data=self.env.data)

    def target(self,payload):
        if self.teacher is not None:raise ValueError('Stop the scripted demonstration first')
        target=np.asarray(payload['target'],dtype=float)
        if target.shape!=self.env.action_space.shape or not np.isfinite(target).all():
            raise ValueError('Invalid finite simulation action vector')
        if self.state['outcome']:raise ValueError('Task finished; reset the scene')
        self.state.update(target=np.clip(target,self.env.action_space.low,self.env.action_space.high).tolist(),
            last_input=time.monotonic(),paused=False,held_input=True,active_channels=None,
            input_receipt={'accepted_monotonic_ns':time.monotonic_ns(),'clock':'host_monotonic_ns','protocol':'legacy_target'})

    def protected_input(self,payload):
        channels=active_channels(payload);receipt=self.input.accept(payload)
        self.target(payload);self.state['active_channels']=channels
        if channels is not None:receipt['active_channels']=channels
        self.state['input_receipt']=receipt

    def record(self,payload):
        if self.capture is not None or self.state['finalizing']:raise ValueError('Recording is active or saving')
        provenance=intent(payload,self.state['controller'])
        parent,storage=prepare_storage()
        capture=SimCapture(self.env,self.state['seed'],provenance['command_source'],spool_parent=parent)
        capture.meta.update(provenance,control_owner=self.lease.owner,simulation_world_id=self.world_id,
            timeline_id=self.timeline_id,storage_receipt=storage,interaction_mode=self.state['interaction_mode'],episode_start_simulation_ns=round(self.env.elapsed*1e9))
        try:capture.checkpoint()
        except Exception:
            capture.finish('aborted','capture_preparation_failed');raise
        self.capture=capture;self.last_capture_id=capture.ident
        self.state.update(recording=True,recording_frames=0,episode=None,capture_class=provenance['capture_class'],
                          recording_actor=provenance['recording_actor'])
        if self.state['paused']:self.hold('recording_started_neutral');self.state['paused']=False

    def finish(self,payload):
        technical=self.state['interaction_mode']==PLAYGROUND or self.capture is not None and self.capture.meta.get('capture_class')=='TECHNICAL'
        outcome='aborted' if technical else 'success' if self.env.info()['success'] else 'failure'
        reason='playground_finished' if self.state['interaction_mode']==PLAYGROUND else 'technical_check_finished' if technical else 'operator_finished'
        self.finish_capture(outcome,reason)
        self.state.update(paused=True,controller='manual');self.teacher=None;self.hold('recording_finished')

    def finish_capture(self,outcome,reason):
        if self.capture is None:return
        pending=self.capture;self.capture=None
        try:
            if pending.meta.get('capture_class')=='TECHNICAL' or pending.meta.get('interaction_mode')==PLAYGROUND:
                pending.meta['native_task_observation']=outcome;outcome='aborted'
            else:pending.meta['task_outcome']=outcome
            root=pending.finish(outcome,reason)
        except Exception as error:
            self.state.update(recording=False,finalizing=False,paused=True,error='Capture retained: '+str(error));return
        self.state.update(recording=False,recording_frames=pending.count,finalizing=True)
        thread=threading.Thread(target=self.save,args=(pending,root),daemon=False)
        self.saving.append(thread);thread.start()

    def save(self,pending,root):
        try:
            with (root/'import.log').open('w') as log:
                subprocess.run([str(ROOT/'.venv/bin/python'),'-m','explorer4.sim.import_episode',str(root)],
                    env=offline_environment(),stdout=log,stderr=subprocess.STDOUT,check=True)
            result=json.loads((root/'imported.json').read_text())
            with self.guard:
                entry={'episode_id':result['episode_id'],'capture_id':pending.ident,'profile':pending.meta['profile'],
                       'world_id':pending.meta['simulation_world_id'],'capture_class':pending.meta['capture_class']}
                self.state['saved_episodes'].append(entry)
                if self.last_capture_id==pending.ident:self.state['episode']=result['episode_id']
        except Exception as error:
            with self.guard:self.state['error']=str(error)+'; '+str(root/'import.log')
        finally:
            with self.guard:self.state['finalizing']=False

    def advance(self):
        if self.state['paused']:return
        try:
            if self.teacher is not None:self.state['target']=self.teacher.action().tolist()
            if self.capture is not None:self.capture.add(self.env,self.state['target'],annotations={'input_receipt':self.state.get('input_receipt',{})})
            _,_,terminated,truncated,info=self.env.step(self.state['target']);self.state['frames']+=1
            if (terminated or truncated) and self.state['interaction_mode']==PLAYGROUND:
                self.state['native_task_observation']={'outcome':info['outcome'],'reason':info['termination_reason'],'simulation_time_s':self.env.elapsed}
            elif terminated or truncated:
                technical=self.capture is not None and self.capture.meta.get('capture_class')=='TECHNICAL'
                self.state.update(paused=True,outcome='technical_check_finished' if technical else info['outcome'],controller='manual');self.teacher=None
                self.finish_capture(info['outcome'],info['termination_reason'])
        except Exception as error:
            self.pause('technical_error');self.state.update(outcome='aborted',error=str(error))

    def preview(self,env):
        ok,jpg=cv2.imencode('.jpg',cv2.cvtColor(env.render(),cv2.COLOR_RGB2BGR),[cv2.IMWRITE_JPEG_QUALITY,75])
        if not ok:raise RuntimeError('Camera encoding failed')
        return base64.b64encode(jpg).decode()

    def tick(self,started):
        self.load_profile()
        with self.guard:
            if self.lease.expire():self.pause('operator_heartbeat_expired')
            if self.teacher is None and self.state['held_input'] and started-self.state['last_input']>.75:
                self.hold('input_expired')
            self.advance()
            if started-self.last_render>.15 or self.state['rgb'] is None:
                self.state['rgb']=self.preview(self.env);self.last_render=started
            self.handle.sync(self.env.model,self.env.data)
            from .sensor_cache import sample_requested
            sample_requested(self)

    def close(self):
        from .sensor_cache import close as close_observations
        close_observations(self)
        with self.guard:self.pause('worker_shutdown')
        self.handle.close();self.env.close()
        for thread in self.saving:thread.join(timeout=60)
