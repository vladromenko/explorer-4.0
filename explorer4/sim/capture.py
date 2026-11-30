"""Temporary simulator transport into the existing official LeRobot writer.

The spool is not a training dataset. Only import_episode creates catalogued data.
"""
import hashlib
import marshal
import json
import uuid
import time
import os
from pathlib import Path
import cv2
from explorer4.paths import DATA
from .diagnostics import base_pose


class SimCapture:
    def __init__(self, env, seed, source='human', *, spool_parent=None):
        self.ident=uuid.uuid4().hex
        parent = Path(spool_parent) if spool_parent is not None else DATA/'staging/sim'
        allowed = ((DATA/'staging/sim').resolve(), (DATA/'checkpoints/sim-staging').resolve())
        if parent.resolve() not in allowed:
            raise ValueError('Unknown simulation capture directory')
        parent.mkdir(parents=True, exist_ok=True)
        self.root=parent/self.ident
        self.root.mkdir(parents=True)
        self.count=0
        self.finished=False
        self.storage_checked_at=0.
        self.checkpoint_at=0.
        self.rows=(self.root/'samples.jsonl').open('w')
        self.meta={'profile':env.profile,'camera':env.camera,'domain':'sim','seed':int(seed),'model':env.manifest,
                   'episode_parameters':env.episode_parameters,'task':getattr(env,'task_text',None),
                   'controller':{'name':'native_position_lag' if 'pick_place' in env.profile else 'planar_force_velocity_controller','lag_s':env.lag_s,'delay_frames':1},
                   'lineage':self.ident,'command_source':source,'session':self.ident,
                   'scene':f"{env.profile}-seed-{seed}-{env.manifest['xml_sha256']}",
                   'calibration':'uncalibrated','privileged_state_in_policy_observation':False,
                   'loaded_controller_sha256':hashlib.sha256(b''.join(marshal.dumps(getattr(env,name).__func__.__code__) for name in ('step','reset','observation','render'))).hexdigest()}
        if env.profile in {'so101_handover_sim','rosmaster_floor_pick_sim'}:
            from explorer4.alignment_lineage import configuration_record
            self.meta['model'] = {**env.manifest, 'alignment':configuration_record(env.cfg)}

    def add(self,env,action,*,annotations=None):
        if self.finished:raise RuntimeError('Capture already finished')
        if self.meta.get('storage_receipt') and time.monotonic()-self.storage_checked_at>.5:
            from .capture_storage import capture
            capture(self.root,self.meta['storage_receipt']);self.storage_checked_at=time.monotonic()
        timestamp=round(env.elapsed*1e9)+1
        image=env.render()
        filename=f'{self.count:06d}.png'
        if not cv2.imwrite(str(self.root/filename),cv2.cvtColor(image,cv2.COLOR_RGB2BGR)):
            raise OSError('Unable to save simulator camera')
        source_profile=getattr(env,'source_profile',env.profile)
        sample={'observation.state':env.observation()['state'].tolist(),'action':list(map(float,action)),
                'simulator_diagnostics':base_pose(env),
                'observation_timestamp_ns':timestamp,'action_send_start_ns':timestamp,
                'action_send_end_ns':timestamp,'action_available_ns':timestamp,'action_acknowledged':False,
                'action_time_kind':'simulation_control_submission',
                'measured_response_kind':('previous_command_estimate_no_wheel_feedback' if source_profile=='tank_dock_sim' else 'simulated_base_velocity' if source_profile=='rosmaster_dock_sim' else 'simulated_joint_position'),'state_valid':True,
                'command_source':self.meta['command_source'],'image_path':filename,
                'camera':{'timestamp_ns':timestamp,'source_timestamp_ns':timestamp,'sequence':self.count},
                'applied_command':env.applied_command(),
                'task_phase':env.phase,'seed':self.meta['seed'],'lineage':self.meta['lineage']}
        if annotations:
            if set(annotations)-{'expert_action','noise_sigma','noise_delta','training_label','input_receipt'}:raise ValueError('Unknown expert annotation')
            sample.update(annotations)
        self.rows.write(json.dumps(sample)+'\n')
        self.count+=1
        if self.meta.get('storage_receipt') and time.monotonic()-self.checkpoint_at>1:self.checkpoint()

    def checkpoint(self):
        from explorer4.fleet_config import atomic_write
        self.rows.flush();os.fsync(self.rows.fileno())
        atomic_write(self.root/'manifest.json',{**self.meta,'frames':self.count,'outcome':'aborted',
            'capture_state':'incomplete','termination_reason':'capture_interrupted_before_finish'})
        self.checkpoint_at=time.monotonic()

    def finish(self,outcome,reason):
        if self.finished:return self.root
        if outcome not in {'success','failure','aborted'}:raise ValueError('Unknown capture outcome')
        try:self.rows.flush()
        finally:self.rows.close()
        self.meta.update(outcome=outcome,termination_reason=reason,frames=self.count,capture_state='closed')
        temporary=self.root/'manifest.json.tmp'
        temporary.write_text(json.dumps(self.meta,indent=2))
        temporary.replace(self.root/'manifest.json')
        self.finished=True
        return self.root
