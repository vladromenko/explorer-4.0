"""Existing shared MuJoCo worker, one operator and a selectable frozen scene."""
import argparse
import base64
import json
import signal
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import cv2
from mujoco.studio import viewer_protocol
from . import studio_viewer as launch_web
from .fleet import FleetWorld
from .ownership import OperatorLease,view_preparation,require_claim
from .room import scene_catalog
from .studio import TaskCamera
from .control_schema import schema as control_schema,active_channels,released_target
from .interaction import BOUNDED,PLAYGROUND,selected as interaction_mode
from .input_epoch import InputEpoch
from .isolation import policy as isolation_policy
from .shared_capture import SharedCapture
from .diagnostics import base_pose
from explorer4.profiles import profile
from explorer4.fleet_allocation import FleetAllocator


class FleetWorker:
    def __init__(self, viewer_port,*,world_layout='historical'):
        self.world_layout=world_layout;self.world=FleetWorld(layout=world_layout)
        self.lease=OperatorLease();self.guard=threading.RLock()
        self.alive=threading.Event();self.alive.set()
        self.state={'paused':True,'error':None,'rgb':None,'selected':'so101','snapshot_available':False,
                    'frames':0,'mode':'manual','controller':'manual','last_target':0.,'requested_scene':None,
                    'recording':False,'recording_frames':0,'finalizing':False,'shared_episode':None,
                    'interaction_mode':BOUNDED,'held_input':False,'saved_groups':[],'view_preparation_id':None,'view_preparation_owner':None}
        self.saved=None;self.manual=None;self.scene='workshop';self.last_render=0.;self.scene_request=None
        self.input=InputEpoch();self.capture=None;self.pending_save=None;self.saving=[];self.seed=0
        self.hold_targets={name:view.env.neutral_action() for name,view in self.world.views.items()}
        self.world_id=uuid.uuid4().hex;self.timeline_id=uuid.uuid4().hex
        self.state['rgb']=self.warm_cameras(self.world,self.state['selected']);self.last_render=time.monotonic()
        self.handle=launch_web.launch(viewer_protocol.ViewerConfig(title='Explorer · shared laboratory',
            gfx='web',http_port=viewer_port,open_browser=False),plugins=[TaskCamera()])
        self.handle.set_model(self.world.model,data=self.world.data)

    def pause(self,reason='operator_stop'):
        self.hold(reason);self.finish_capture(reason)
        self.state.update(paused=True,stop_reason=reason,requested_scene=None,view_preparation_id=None,view_preparation_owner=None)
        self.scene_request=None;self.lease.release(force=True)

    def hold(self,reason):
        scoped=reason in {'input_released','input_expired','selected_robot_changed'}
        channels=self.state.get('active_channels') if scoped else None
        if reason=='selected_robot_changed' and not self.state['held_input']:channels=[]
        targets=({name:released_target(view.env,channels if name==self.state['selected'] else [])
                  for name,view in self.world.views.items()} if scoped else None)
        self.input.reset();self.manual=None;self.world.stop()
        if targets is not None:
            for name,target in targets.items():
                env=self.world.views[name].env;env.pending=env.prepare_action(target);env.filtered=env.pending.copy()
        self.hold_targets=targets if targets is not None else {name:view.env.neutral_action() for name,view in self.world.views.items()}
        self.state.update(held_input=False,mode='manual',controller='manual',active_channels=None,
            input_receipt={'reason':reason,'accepted_monotonic_ns':time.monotonic_ns(),'clock':'host_monotonic_ns'})

    def status(self):
        env=self.world.views[self.state['selected']].env;cfg=profile(env.profile)
        return {**self.state,'owner':self.lease.owner,'world':self.world.info(),
                'scene':self.scene,'scenes':scene_catalog(),'world_id':self.world_id,'timeline_id':self.timeline_id,
                'snapshot_monotonic_ns':time.monotonic_ns(),'input_epoch':self.input.value,'isolation':isolation_policy(),
                'simulator_diagnostics':{name:base_pose(view.env) for name,view in self.world.views.items()},
                'observation':env.observation()['state'].tolist(),'limits':[env.action_space.low.tolist(),env.action_space.high.tolist()],
                'target':(self.manual or {}).get(self.state['selected'],self.hold_targets[self.state['selected']]),
                'applied_command':env.applied_command(),
                'control_schema':control_schema(cfg),'scripted_expert_available':self.world.can_demonstrate(),
                'save_retry_available':self.pending_save is not None and getattr(self.pending_save,'closed',False) and not self.state['finalizing'],
                'recording_frames':self.capture.frames if self.capture is not None else self.state['recording_frames']}

    def command(self,payload):
        name=payload['command'];token=payload.get('operator')
        if self.lease.expire():self.pause('operator_heartbeat_expired')
        handlers={'claim':self.claim,'heartbeat':self.heartbeat,'pause':self.stop,'release':self.release,
                  'select':self.select,'target':self.target,'demonstrate':self.demonstrate,
                  'scene':self.change_scene,'reset':self.reset,'snapshot':self.snapshot,
                  'restore':self.restore,'allocation_check':self.allocation_check,'input':self.protected_input,
                  'neutral':self.neutral,'mode':self.mode,'record':self.record,'finish':self.finish,'retry_save':self.retry_save}
        if name not in handlers:raise ValueError('Unknown fleet command')
        if name not in {'claim','pause','release'}:self.lease.require(token)
        if self.scene_request and name not in {'claim','heartbeat','pause','release'}:
            raise ValueError('Scene loading; wait for the native world to become ready')
        handlers[name](payload)
        return {'ok':True}

    def claim(self,payload):
        require_claim(payload,self.input.value,self.state['view_preparation_id'],self.state['view_preparation_owner'])
        if self.lease.expire():self.pause('operator_heartbeat_expired')
        previous=self.lease.owner;self.lease.claim(payload.get('operator'))
        if previous!=self.lease.owner:self.finish_capture('control_owner_changed');self.hold('fresh_owner')
        self.state.update(view_preparation_id=None,view_preparation_owner=None)
    def heartbeat(self,payload):pass
    def stop(self,payload):self.pause()

    def release(self,payload):
        if payload.get('operator') in (self.lease.owner,self.state['view_preparation_owner']):self.pause()

    def select(self,payload):
        name=payload['agent'];previous=self.state['selected']
        if name not in self.world.views:raise ValueError('Unknown robot')
        view=view_preparation(payload)
        if view is not None and self.capture is not None:raise ValueError('Finish the current recording before preparing another view')
        mode=interaction_mode(payload.get('interaction_mode',self.state['interaction_mode']))
        if mode!=self.state['interaction_mode']:self.mode({'interaction_mode':mode})
        self.hold('selected_robot_changed');self.state['paused']=self.capture is None
        if name!=previous:
            env=self.world.views[name].env;target=env.neutral_action();env.pending=env.prepare_action(target)
            env.filtered=env.pending.copy();self.hold_targets[name]=target
        self.world.assign_operator(name);self.state['selected']=name
        if view is not None:
            self.state.update(paused=True,view_preparation_id=view,view_preparation_owner=payload.get('operator'));self.lease.release(payload.get('operator'))

    def target(self,payload):
        name=self.state['selected']
        if self.state['mode']=='scripted_expert':raise ValueError('Stop the scripted demonstration first')
        if self.world.views[name].done:raise ValueError('Task finished; reset the selected robot')
        self.world.views[name].env.prepare_action(payload['target'])
        self.world.assign_operator(name);self.manual={name:payload['target']}
        self.state.update(paused=False,last_target=time.monotonic(),held_input=True,active_channels=None)

    def protected_input(self,payload):
        channels=active_channels(payload);receipt=self.input.accept(payload);self.target(payload)
        self.state['active_channels']=channels
        if channels is not None:receipt['active_channels']=channels
        self.state['input_receipt']=receipt

    def neutral(self,payload):
        if self.state['held_input']:self.hold('input_released')
        else:
            self.input.reset();self.state['input_receipt']={'reason':'input_already_released','target_changed':False,
                'accepted_monotonic_ns':time.monotonic_ns(),'clock':'host_monotonic_ns'}

    def mode(self,payload):
        selected=interaction_mode(payload.get('interaction_mode'))
        if selected==self.state['interaction_mode']:return
        self.finish_capture('interaction_mode_changed');self.hold('interaction_mode_changed')
        self.state.update(interaction_mode=selected,paused=True)
        if selected==PLAYGROUND:
            for view in self.world.views.values():
                if view.done:
                    view.env.steps=int((float(self.world.data.time)-view.epoch)/view.env.dt)
                    view.env.elapsed=float(self.world.data.time)-view.epoch
                    view.done=False;view.target=None

    def demonstrate(self,payload):
        if self.capture is not None or self.state['finalizing']:raise ValueError('Finish recording first')
        if not self.world.can_demonstrate():raise ValueError('No complete scripted expert is qualified for this world layout; use manual control')
        self.world.reset(int(payload.get('seed',0)));self.world.demonstrate();self.manual=None
        self.timeline_id=uuid.uuid4().hex;self.input.reset()
        self.state.update(paused=False,mode='scripted_expert',controller='scripted_expert',error=None,frames=0,interaction_mode=BOUNDED)
        self.handle.set_model(self.world.model,data=self.world.data)

    def change_scene(self,payload):
        name=payload.get('scene');entry=scene_catalog().get(name)
        if not entry or entry.get('available') is not True:
            raise ValueError(entry.get('reason','Unknown scene') if entry else 'Unknown scene')
        require_claim(payload,self.input.value,self.state['view_preparation_id'],self.state['view_preparation_owner'])
        view=view_preparation(payload)
        self.pause();self.lease.claim(payload.get('operator'))
        self.scene_request={'scene':name,'seed':int(payload.get('seed',0)),'operator':payload.get('operator'),'view_preparation_id':view}
        self.state['requested_scene']=name
        if view is not None:
            self.state.update(view_preparation_id=view,view_preparation_owner=payload.get('operator'))
            self.lease.release(payload.get('operator'))

    def scene_owner(self,request):
        view=request.get('view_preparation_id')
        if view is None:return self.lease.owner==request['operator']
        return (self.lease.owner is None and self.state['view_preparation_id']==view
                and self.state['view_preparation_owner']==request['operator'])

    def load_scene(self):
        with self.guard:
            request=self.scene_request;selected=self.state['selected']
            if request is None:return
            if not self.scene_owner(request):
                self.pause('scene_owner_lost');return
        replacement=None
        try:
            replacement=FleetWorld(request['seed'],request['scene'],layout=self.world_layout)
            preview=self.warm_cameras(replacement,selected)
            if not self.replace_scene(request,replacement,preview):replacement.close()
        except Exception as error:
            if replacement is not None and replacement is not self.world:replacement.close()
            with self.guard:
                self.pause('scene_load_failed');self.state['error']=str(error)

    def replace_scene(self,request,replacement,preview):
        with self.guard:
            self.lease.expire()
            if self.scene_request is not request or not self.scene_owner(request):
                return False
            previous=self.world;self.world=replacement;self.saved=None
            self.scene=request['scene'];self.scene_request=None;self.last_render=time.monotonic()
            self.world_id=uuid.uuid4().hex;self.timeline_id=uuid.uuid4().hex;self.seed=request['seed']
            self.hold('scene_loaded')
            self.state.update(error=None,snapshot_available=False,frames=0,rgb=preview,requested_scene=None)
            self.handle.set_model(self.world.model,data=self.world.data)
        previous.close()
        return True

    def preview(self,world,selected):
        ok,jpg=cv2.imencode('.jpg',cv2.cvtColor(world.render(selected),cv2.COLOR_RGB2BGR),[cv2.IMWRITE_JPEG_QUALITY,70])
        if not ok:raise RuntimeError('Native simulation camera encoding failed')
        return base64.b64encode(jpg).decode()

    def warm_cameras(self,world,selected):
        for name in world.views:
            if name!=selected:world.render(name)
        return self.preview(world,selected)

    def reset(self,payload):
        self.pause('scene_reset');self.lease.claim(payload.get('operator'))
        self.world.reset(int(payload.get('seed',0)),payload.get('agent'))
        self.hold('scene_reset')
        self.timeline_id=uuid.uuid4().hex;self.seed=int(payload.get('seed',0))
        self.state.update(error=None);self.handle.set_model(self.world.model,data=self.world.data)

    def snapshot(self,payload):
        self.world.lease_state={'owner':self.lease.owner,'selected':self.state['selected'],'mode':self.state['mode']}
        self.saved=self.world.snapshot();self.state['snapshot_available']=True

    def restore(self,payload):
        if self.saved is None:raise ValueError('Save a snapshot first')
        self.pause('snapshot_restored');self.world.restore(self.saved);self.world.stop()
        self.hold('snapshot_restored')
        self.timeline_id=uuid.uuid4().hex
        self.state['selected']=self.saved['lease_state']['selected']

    def allocation_check(self,payload):
        if not self.state['paused']:raise ValueError('Pause first')
        allocator=FleetAllocator(3,payload.get('method','fleet_thrifty'),seed=1000,min_steps=2)
        selected=allocator.allocate([.8,.9,.1],[.8,.7,.1])
        self.world.scheduler_state=allocator.snapshot()
        self.world.assign_operator(list(self.world.views)[selected] if selected is not None else None)
        self.state['allocation']={'assignment':self.world.operator,'simultaneous_requests':['so101','rosmaster'],
            'source':'declared numerical fixture, not calibrated risk','concurrent_operators':int(allocator.assignments.sum())}

    def advance(self):
        if not self.state['paused']:
            try:
                actions={**self.hold_targets,**(self.manual or {})} if self.state['mode']=='manual' else self.manual
                if self.capture is not None:self.capture.add(actions or {},self.state['selected'],self.state.get('input_receipt',{}),
                    held_agent=self.state['selected'] if self.state['held_input'] else None)
                info=self.world.step(actions,ignore_task_boundaries=self.state['interaction_mode']==PLAYGROUND);self.state['frames']+=1
                if all(value['done'] for value in info['robots'].values()):self.pause('native_task_boundary')
            except Exception as error:
                self.pause();self.state['error']=str(error)

    def tick(self,started):
        self.load_scene()
        with self.guard:
            if self.lease.expire():self.pause('operator_heartbeat_expired')
            if self.state['held_input'] and self.state['mode']=='manual' and started-self.state['last_target']>.75:
                self.hold('input_expired')
            self.advance()
            if started-self.last_render>.2 or self.state['rgb'] is None:
                self.state['rgb']=self.preview(self.world,self.state['selected'])
                self.last_render=started
            self.handle.sync(self.world.model,self.world.data)
            from .sensor_cache import sample_requested
            sample_requested(self)

    def close(self):
        from .sensor_cache import close as close_observations
        close_observations(self)
        with self.guard:
            self.pause();self.handle.close();self.world.close()
        for thread in self.saving:thread.join(timeout=60)

    def record(self,payload):
        if self.capture is not None or self.state['finalizing']:raise ValueError('Recording is active or saving')
        if self.pending_save is not None:raise ValueError('Resolve the retained shared native save before starting another capture')
        if self.state['mode']!='manual':raise ValueError('Interactive shared capture requires manual mode; expert collection uses existing FleetCorrections')
        capture=SharedCapture(self.world,self.lease.owner,payload,world_id=self.world_id,timeline_id=self.timeline_id,
            scene=self.scene,interaction_mode=self.state['interaction_mode'],controller=self.state['mode'],seed=self.seed)
        self.capture=capture;self.pending_save=None
        self.state.update(recording=True,recording_frames=0,shared_episode=None,
            recording_actor=capture.meta['recording_actor'],capture_class=capture.meta['capture_class'])
        if self.state['paused']:self.hold('recording_started_neutral');self.state['paused']=False

    def finish(self,payload):
        self.hold('recording_finished');self.state['paused']=True;self.finish_capture('operator_finished')

    def finish_capture(self,reason):
        if self.capture is None:return
        pending=self.capture;self.capture=None;self.pending_save=pending
        try:pending.finish(reason)
        except Exception as error:
            self.state.update(recording=False,error='Shared capture retained: '+str(error));return
        self.state.update(recording=False,recording_frames=pending.frames)
        self.begin_save(pending)

    def begin_save(self,pending):
        self.state.update(finalizing=True,error=None)
        thread=threading.Thread(target=self.save,args=(pending,),daemon=False);self.saving.append(thread);thread.start()

    def retry_save(self,payload):
        if self.pending_save is None or self.state['finalizing']:raise ValueError('No inactive shared native save to retry')
        if not self.pending_save.closed:raise ValueError('Interrupted shared boundary retained; reconcile its spool before import')
        self.begin_save(self.pending_save)

    def save(self,pending):
        try:
            receipt=pending.export()
            with self.guard:
                self.state['saved_groups'].append(receipt)
                if self.pending_save is pending:self.state['shared_episode']=receipt;self.pending_save=None
        except Exception as error:
            with self.guard:self.state['error']='Shared native save retained: '+str(error)
        finally:
            with self.guard:self.state['finalizing']=False


def handler(worker):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass

        def respond(self,code,value):
            body=json.dumps(value).encode();self.send_response(code)
            self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)))
            self.end_headers();self.wfile.write(body)

        def do_GET(self):
            from .sensor_http import get as observation
            if observation(self,worker):return
            with worker.guard:self.respond(200,worker.status())

        def do_POST(self):
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<10000:raise ValueError('Invalid request size')
                payload=json.loads(self.rfile.read(size))
                with worker.guard:result=worker.command(payload)
                self.respond(200,result)
            except (ValueError,KeyError,RuntimeError,OSError) as error:
                self.respond(400,{'error':str(error)})
    return Handler


def run(api_port,viewer_port,world_layout='mobile_arm_v1'):
    from .isolation import install
    install(api_port,viewer_port,'explorer4.sim.fleet_worker')
    worker=FleetWorker(viewer_port,world_layout=world_layout)
    signal.signal(signal.SIGTERM,lambda *_:worker.alive.clear())
    server=ThreadingHTTPServer(('127.0.0.1',api_port),handler(worker))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        while worker.alive.is_set() and worker.handle.is_running():
            started=time.monotonic();worker.tick(started)
            time.sleep(max(.001,.05-(time.monotonic()-started)))
    finally:
        worker.pause();server.shutdown();worker.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--api-port',type=int,default=8038)
    parser.add_argument('--viewer-port',type=int,default=8039)
    parser.add_argument('--world-layout',choices=('historical','mobile_arm_v1'),default='mobile_arm_v1')
    arguments=parser.parse_args();run(arguments.api_port,arguments.viewer_port,arguments.world_layout)
