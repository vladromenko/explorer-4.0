"""Finite read-only SIM MCAP on the existing native capture owner and ROS messages."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import threading
import time
from .ros_capture_contract import topics,frame
from .ros_observer_source import Source

LIMIT=512*1024**2


class Recorder:
    def __init__(self,root,manifest):
        import rclpy
        import rosbag2_py
        from rclpy.qos import QoSProfile,ReliabilityPolicy,DurabilityPolicy
        from rclpy.parameter import Parameter
        from rosidl_runtime_py.utilities import get_message
        self.root,self.manifest=root,manifest;self.context=manifest['sim_observation_context']
        self.types=topics(self.context);self.stats={};self.total=0;self.statuses=[];self.clocks=[];self.contexts={}
        self.done=threading.Event();self.reason=None;self.last_clock=None;self.started=time.monotonic()
        self.writer=rosbag2_py.SequentialWriter()
        self.writer.open(rosbag2_py.StorageOptions(uri=str(root/'bag'),storage_id='mcap',max_bagfile_size=64*1024**2),rosbag2_py.ConverterOptions('cdr','cdr'))
        self.node=rclpy.create_node('homebrain_sim_observation_capture',namespace='/homebrain_sim/'+self.context['kind'],
            enable_rosout=False,start_parameter_services=False,parameter_overrides=[Parameter('use_sim_time',value=True)])
        self.use_sim_time=bool(self.node.get_parameter('use_sim_time').value)
        for index,(topic,kind) in enumerate(self.types.items(),1):
            self.writer.create_topic(rosbag2_py.TopicMetadata(id=index,name=topic,type=kind,serialization_format='cdr'))
            qos=QoSProfile(depth=2,reliability=ReliabilityPolicy.BEST_EFFORT)
            if topic.endswith('_info'):qos=QoSProfile(depth=1,reliability=ReliabilityPolicy.RELIABLE,durability=DurabilityPolicy.TRANSIENT_LOCAL)
            self.node.create_subscription(get_message(kind),topic,lambda msg,t=topic:self.receive(t,msg),qos)

    def validate(self,topic,message):
        if hasattr(message,'header'):
            if not message.header.frame_id.startswith(frame(self.context)+'/'):raise ValueError('Foreign frame in native SIM capture')
            if message.header.stamp.sec<0:raise ValueError('Invalid negative native SIM timestamp')
        if topic=='/tf':
            if any(not t.header.frame_id.startswith(frame(self.context)+'/') or not t.child_frame_id.startswith(frame(self.context)+'/') for t in message.transforms):raise ValueError('Foreign TF in native SIM capture')
        if topic=='/homebrain_sim/status':
            value=json.loads(message.data)
            if value.get('domain')!='SIM' or (value.get('world_id'),value.get('timeline_id'))!=(self.context['world_id'],self.context['timeline_id']):raise ValueError('Native simulation source changed during capture')
            if len(self.statuses)<600:self.statuses.append(value)
            recording=value.get('native_recording') or {}
            if recording.get('active'):self.contexts[json.dumps(recording,sort_keys=True)]=recording
            if value.get('phase')!='observing':self.reason='native_observer_'+str(value.get('phase'));self.done.set()
        if topic=='/clock':
            stamp=message.clock.sec*10**9+message.clock.nanosec
            if stamp<0 or self.last_clock is not None and stamp<self.last_clock:raise ValueError('Native simulation clock reversed')
            self.last_clock=stamp
            if len(self.clocks)<5000:self.clocks.append({'received_ns':time.time_ns(),'simulation_time_ns':stamp})

    def receive(self,topic,message):
        from rclpy.serialization import serialize_message
        self.validate(topic,message);raw=serialize_message(message)
        if self.total+len(raw)>LIMIT:self.reason='bounded_capture_byte_limit';self.done.set();return
        now=time.time_ns();self.writer.write(topic,raw,now);self.total+=len(raw)
        row=self.stats.setdefault(topic,{'count':0,'first_received_ns':now,'type':self.types[topic]})
        row.update(count=row['count']+1,last_received_ns=now)
        if hasattr(message,'header'):row.update(frame_id=message.header.frame_id,last_source_ns=message.header.stamp.sec*10**9+message.header.stamp.nanosec)

    def record(self,seconds):
        import rclpy
        for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,self.interrupt)
        try:
            while not self.done.is_set() and time.monotonic()-self.started<seconds and self.total<LIMIT-8*1024**2:rclpy.spin_once(self.node,timeout_sec=.1)
        finally:
            self.node.destroy_node();self.writer=None
        if self.total>=LIMIT-8*1024**2 and self.reason is None:self.reason='bounded_capture_byte_limit'
        return time.monotonic()-self.started

    def interrupt(self,signum,_frame):
        self.reason='native_capture_signal_'+str(signum);self.done.set()

    def readback(self):
        import rosbag2_py
        from rclpy.serialization import deserialize_message
        from rosidl_runtime_py.utilities import get_message
        from explorer4.fleet_replay import ReplayIndex
        reader=rosbag2_py.SequentialReader();reader.open(rosbag2_py.StorageOptions(uri=str(self.root/'bag'),storage_id='mcap'),rosbag2_py.ConverterOptions('cdr','cdr'))
        counts={};replay=ReplayIndex(self.root,domain='SIM')
        while reader.has_next():
            topic,raw,received=reader.read_next()
            if topic not in self.types:raise ValueError('Unexpected native SIM capture topic')
            counts[topic]=counts.get(topic,0)+1;replay.observe(topic,deserialize_message(raw,get_message(self.types[topic])),received)
        assert counts=={key:row['count'] for key,row in self.stats.items()},'Native SIM MCAP readback count mismatch'
        if set(counts)!=set(self.types):raise ValueError('Native SIM observation topics missing: '+str(sorted(set(self.types)-set(counts))))
        if not self.statuses or not self.clocks:raise ValueError('Native SIM observer identity/clock was not received')
        return {'passed':True,'counts':counts,'clock':'Recorded /clock payloads; bag log time is host receive UTC','frames':{t:s.get('frame_id') for t,s in self.stats.items()}},replay.finish()

    def finish(self,duration):
        readback,frames=self.readback();value={**self.manifest,'phase':'complete','duration_s':round(duration,3),
            'finished_at':time.time(),'bytes_serialized':self.total,'streams':self.stats,'readback':readback,'replay_frames':frames,
            'observed_robots':self.context['robots'],'termination_reason':self.reason or 'bounded_duration_finished',
            'use_sim_time':self.use_sim_time,
            'bag_files':bag_files(self.root/'bag'),
            'native_recording_contexts':list(self.contexts.values()),'limit_reached':self.total>=LIMIT-8*1024**2}
        (self.root/'clock-status.json').write_text(json.dumps({'domain':'SIM','clock':self.clocks,'observer':self.statuses}))
        if self.reason:
            quality=json.loads((self.root/'quality.json').read_text());quality['issues'].append({'code':'producer_boundary','reason':self.reason});quality['status']='needs_review'
            temporary=self.root/'quality.tmp';temporary.write_text(json.dumps(quality,indent=2));temporary.replace(self.root/'quality.json')
        temporary=self.root/'manifest.tmp';temporary.write_text(json.dumps(value,indent=2));temporary.replace(self.root/'manifest.json')
        print(json.dumps({'id':value['id'],'readback':'PASS','messages':sum(readback['counts'].values()),'domain':'SIM'}),flush=True)


def bag_files(folder):
    result={}
    for path in sorted(folder.iterdir()):
        if path.name=='metadata.yaml' or path.suffix=='.mcap':
            with path.open('rb') as handle:digest=hashlib.file_digest(handle,'sha256').hexdigest()
            result[path.name]={'sha256':digest,'bytes':path.stat().st_size}
    return result


def main():
    expected={'ROS_DISTRO':'jazzy','ROS_DOMAIN_ID':'74','ROS_LOCALHOST_ONLY':'1','EXPLORER4_CONTROL_BACKEND':'simulation'}
    if any(os.environ.get(k)!=v for k,v in expected.items()):raise RuntimeError('Native SIM capture requires isolated Jazzy/domain74/localhost')
    parser=argparse.ArgumentParser();parser.add_argument('--seconds',type=int,choices=(15,30,60),required=True);args=parser.parse_args()
    root=Path('/capture');manifest=json.loads((root/'manifest.json').read_text());context=manifest['sim_observation_context']
    if manifest['domain']!='SIM' or manifest['capture_class']!='TECHNICAL' or manifest['training_eligible'] is not False:raise ValueError('SIM capture requires native technical provenance')
    source=Source(context['kind'],context['world_id'],context['timeline_id']);source.state()
    from .isolation import TransportGuard
    sys.addaudithook(TransportGuard((source.port,)))
    import rclpy
    rclpy.init(args=[])
    try:
        recorder=Recorder(root,manifest);duration=recorder.record(args.seconds);recorder.finish(duration)
    finally:
        if rclpy.ok():rclpy.shutdown()


if __name__=='__main__':main()
