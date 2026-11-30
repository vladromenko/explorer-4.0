"""One shared-clock capture group using existing robot cameras and native exporters."""
import copy
import json
import subprocess
import uuid
from types import SimpleNamespace
from explorer4.paths import DATA,ROOT,offline_environment
from explorer4.fleet_config import atomic_write
from .capture import SimCapture
from .capture_storage import prepare,finalization
from .fleet_capture import AgentRecordingView
from .recording_intent import intent


class SharedAgentView(AgentRecordingView):
    def __init__(self,world,name):
        super().__init__(SimpleNamespace(world=world),name)
        self.source_profile=self.env.profile
        self.profile=self.source_profile+'_shared_interactive_v1'

    @property
    def elapsed(self):return float(self.runner.world.data.time)


class SharedCapture:
    def __init__(self,world,owner,payload,*,world_id,timeline_id,scene,interaction_mode,controller='manual',seed=0):
        provenance=intent(payload,controller);parent,storage=prepare()
        self.ident=uuid.uuid4().hex;self.world=world;self.captures={};self.views={};self.native={};self.last_time=None;self.closed=False
        self.root=parent/'shared-groups'/self.ident;self.root.mkdir(parents=True,exist_ok=False)
        self.meta={**provenance,'schema':'native.shared.capture.v1','domain':'sim','group_episode_id':self.ident,
            'simulation_world_id':world_id,'timeline_id':timeline_id,'scene':scene,'interaction_mode':interaction_mode,
            'control_owner':owner,'clock':'simulation_monotonic_ns','fps':world.fps,
            'start_world_time_ns':round(float(world.data.time)*1e9),'shared_world_sha256':world.manifest['xml_sha256'],
            'shared_world_manifest':copy.deepcopy(world.manifest),'shared_world_manifest_scope':'provenance_only_not_policy_observation',
            'synchronization':'All robot cameras/state/actions sample the same paused MjData before its next shared step',
            'storage_receipt':storage,'physical_clock_alignment_claimed':False}
        try:
            for index,name in enumerate(world.views):
                view=SharedAgentView(world,name);capture=SimCapture(view,seed+index,provenance['command_source'],spool_parent=parent)
                self.views[name]=view;self.captures[name]=capture
                capture.meta.update(self.meta,agent=name,shared_world_episode_id=self.ident,
                    fixed_robot_camera=name+'/'+view.camera_name,episode_start_simulation_ns=self.meta['start_world_time_ns'])
                capture.checkpoint()
            self.write('recording')
        except Exception as error:
            for capture in self.captures.values():capture.finish('aborted','shared_capture_preparation_failed')
            self.write('incomplete',error=str(error));raise

    @property
    def frames(self):return min((capture.count for capture in self.captures.values()),default=0)

    def write(self,state,**extra):
        receipt={**self.meta,'state':state,'frames':self.frames,'native_episodes':dict(self.native),
            'agents':{name:{'capture_id':cap.ident,'profile':self.views[name].profile,'frames':cap.count,
                            'camera':cap.meta['fixed_robot_camera']} for name,cap in self.captures.items()},**extra}
        atomic_write(self.root/'group.json',receipt)
        return receipt

    def add(self,actions,selected,input_receipt,*,held_agent=None):
        stamp=round(float(self.world.data.time)*1e9)
        if self.last_time is not None and stamp<=self.last_time:raise ValueError('Shared capture timeline must advance; close the episode before reset/restore')
        for name,capture in self.captures.items():
            view=self.views[name];action=actions.get(name,view.neutral_action())
            receipt={**input_receipt,'selected_agent':selected,'group_frame':self.frames,'world_time_ns':stamp,
                     'agent_input_kind':'selected_manual_target' if name==held_agent else 'native_neutral_hold'}
            capture.add(view,action,annotations={'input_receipt':receipt})
        self.last_time=stamp

    def finish(self,reason):
        self.meta.update(end_world_time_ns=round(float(self.world.data.time)*1e9),termination_reason=reason)
        for name,capture in self.captures.items():
            capture.meta.update(end_world_time_ns=self.meta['end_world_time_ns'],
                native_task_observation=self.world.views[name].result[4] if self.world.views[name].result else None)
            capture.finish('aborted',reason)
        self.closed=True
        return self.write('awaiting_native_save',termination_reason=reason)

    def export(self):
        if not self.closed:raise ValueError('Close the shared capture boundary before native export')
        counts={capture.count for capture in self.captures.values()}
        if len(counts)!=1 or self.frames<1:
            message='Shared partial frame group retained for review; native import is not complete'
            self.write('native_save_incomplete',error=message);raise ValueError(message)
        try:
            for name,capture in self.captures.items():
                with (capture.root/'import.log').open('a') as log:
                    subprocess.run([str(ROOT/'.venv/bin/python'),'-m','explorer4.sim.import_episode',str(capture.root)],
                        env=offline_environment(),stdout=log,stderr=subprocess.STDOUT,check=True)
                saved=json.loads((capture.root/'imported.json').read_text())
                if saved['readback']!='PASS':raise ValueError('Native robot stream failed readback: '+name)
                self.native[name]=saved['episode_id'];self.write('saving')
            finalization(self.meta)
            receipt=self.write('saved',readback='PASS',training_eligible=False,task_outcome='unknown')
            output=DATA/'datasets/sim/groups';output.mkdir(exist_ok=True)
            atomic_write(output/(self.ident+'.json'),receipt)
            return receipt
        except Exception as error:
            self.write('native_save_incomplete',error=str(error));raise
