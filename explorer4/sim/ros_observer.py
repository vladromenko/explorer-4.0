"""Read-only Jazzy observation publisher; the existing native worker owns all physics."""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import sys
import threading
import time
from . import ros_messages as messages
from .ros_observer_source import Source

KEYS={'rgb','depth','rgb_info','depth_info','scan','scan_rear','imu','cloud_display',
      'ground_truth/joint_states','ground_truth/odometry'}


def status_file(value):
    text=json.dumps(value,allow_nan=False);path=Path('/state/status.json');temporary=path.with_suffix('.tmp')
    temporary.write_text(text);temporary.replace(path);return text


class Observer:
    def __init__(self,node,source):
        from rclpy.qos import QoSProfile,ReliabilityPolicy,DurabilityPolicy
        from rosgraph_msgs.msg import Clock
        from std_msgs.msg import String
        from tf2_ros import TransformBroadcaster
        self.node,self.source=node,source;world,timeline=source.identity
        self.root=f'homebrain_sim/{source.kind}/w_{world}/t_{timeline}'
        self.qos=QoSProfile(depth=2,reliability=ReliabilityPolicy.BEST_EFFORT)
        self.info_qos=QoSProfile(depth=1,reliability=ReliabilityPolicy.RELIABLE,durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.publishers={};self.counts={};self.tf=TransformBroadcaster(node)
        self.clock=node.create_publisher(Clock,'/clock',QoSProfile(depth=1,reliability=ReliabilityPolicy.RELIABLE))
        self.status=node.create_publisher(String,'/homebrain_sim/status',1)
        self.last_state=None;self.last_subscribers=-1;self.last_packet=None;self.last_packet_time=None;self.state_subscribers={}
        self.native_recording=None;self.last_state_sent=0.

    def emit(self,robot,key,value):
        if robot not in ('so101','rosmaster','tank') or key not in KEYS:raise ValueError('Only virtual observation topics are allowed')
        topic=f'/homebrain_sim/{self.source.kind}/{robot}/{key}'
        if topic not in self.publishers:self.publishers[topic]=self.node.create_publisher(type(value),topic,self.info_qos if key.endswith('_info') else self.qos)
        self.publishers[topic].publish(value);self.counts[topic]=self.counts.get(topic,0)+1

    def state(self,value):
        from rosgraph_msgs.msg import Clock
        self.native_recording=value.get('native_recording')
        stamp=value['simulation_time_ns'];clock=Clock();clock.clock.sec=stamp//10**9;clock.clock.nanosec=stamp%10**9;self.clock.publish(clock)
        subscribers=self.node.count_subscribers('/tf')
        topics=[f'/homebrain_sim/{self.source.kind}/{robot}/{key}' for robot,row in value['robots'].items()
            for key in ['ground_truth/joint_states']+(['ground_truth/odometry'] if robot!='so101' else [])+(['imu'] if row['imu'] else [])]
        states={topic:self.node.count_subscribers(topic) for topic in topics}
        joined=any(count>self.state_subscribers.get(topic,-1) for topic,count in states.items())
        now=time.monotonic()
        if stamp!=self.last_state or subscribers>self.last_subscribers or joined or now-self.last_state_sent>=1.:
            transforms=[]
            for robot,row in value['robots'].items():
                transforms.extend(messages.transforms(self.root,robot,row,stamp))
                self.emit(robot,'ground_truth/joint_states',messages.joint_state(self.root,robot,row,stamp))
                if robot!='so101':self.emit(robot,'ground_truth/odometry',messages.odometry(self.root,robot,row,stamp))
                if row['imu']:self.emit(robot,'imu',messages.imu(self.root,robot,row,stamp))
            self.tf.sendTransform(transforms);self.last_state=stamp;self.last_state_sent=now
        self.last_subscribers=subscribers;self.state_subscribers=states

    def packet(self):
        value=self.source.packet()
        if value is None:return
        meta,arrays=value['meta'],value['arrays'];sequence=meta['sampled_host_monotonic_ns'];stamp=meta['simulation_time_ns']
        if sequence==self.last_packet:return
        period=0. if self.last_packet_time is None else (stamp-self.last_packet_time)/1e9
        if period<0:raise ValueError('Simulation camera clock reversed within one observation session')
        for robot,row in meta['robots'].items():
            self.emit(robot,'rgb',messages.image(self.root,robot,row,arrays[robot+'__rgb'],stamp))
            self.emit(robot,'rgb_info',messages.camera_info(self.root,robot,row,stamp))
            if robot+'__depth' in arrays:
                depth=arrays[robot+'__depth'];self.emit(robot,'depth',messages.image(self.root,robot,row,depth,stamp,depth=True))
                self.emit(robot,'depth_info',messages.camera_info(self.root,robot,row,stamp))
                self.emit(robot,'cloud_display',messages.cloud(self.root,robot,row,depth,stamp))
            for key,info in row['scans'].items():self.emit(robot,key,messages.scan(self.root,robot,info,arrays[robot+'__'+key],stamp,period))
        self.last_packet=sequence;self.last_packet_time=stamp

    def report(self,phase,error=None):
        from std_msgs.msg import String
        age=None if self.last_packet is None else (time.monotonic_ns()-self.last_packet)/1e9
        value={'schema':'explorer.sim-ros-observer.v1','phase':phase,'error':error,'domain':'SIM','ros_domain':74,
            'kind':self.source.kind,'world_id':self.source.identity[0],'timeline_id':self.source.identity[1],
            'fixed_frame':self.root+'/world','simulation_time_ns':self.last_state,'packet_age_s':age,
            'source_error':self.source.error,'updated_at':time.time(),'use_sim_time':bool(self.node.get_parameter('use_sim_time').value),'physical_actuators':[],
            'native_recording':self.native_recording,
            'training_eligible':False,'ground_truth_pose_scope':'operator diagnostics, excluded from policy observations',
            'diagnostic_camera_max_wall_hz':2,'paused_state_heartbeat_wall_hz':1,'published':self.counts}
        text=status_file(value);self.status.publish(String(data=text))
        return value


def arguments():
    parser=argparse.ArgumentParser();parser.add_argument('--kind',choices=('individual','shared'),required=True)
    parser.add_argument('--world',required=True);parser.add_argument('--timeline',required=True);value=parser.parse_args()
    if not all(re.fullmatch('[a-f0-9]{32}',item) for item in (value.world,value.timeline)):raise ValueError('Exact native world and timeline identities are required')
    expected={'ROS_DISTRO':'jazzy','ROS_DOMAIN_ID':'74','ROS_LOCALHOST_ONLY':'1','EXPLORER4_CONTROL_BACKEND':'simulation'}
    if any(os.environ.get(key)!=item for key,item in expected.items()):raise RuntimeError('Observer requires Jazzy, SIM backend, domain74 and localhost-only discovery')
    if not Path('/state').is_dir():raise RuntimeError('Observer requires its managed private state directory')
    return value


def run():
    import rclpy
    from rclpy.parameter import Parameter
    from .isolation import TransportGuard
    args=arguments();source=Source(args.kind,args.world,args.timeline);source.state()
    sys.addaudithook(TransportGuard((source.port,)))
    rclpy.init(args=[]);node=rclpy.create_node('homebrain_sim_observer',namespace='/homebrain_sim/'+args.kind,
        enable_rosout=False,start_parameter_services=False,parameter_overrides=[Parameter('use_sim_time',value=True)])
    done=threading.Event();observer=None;failure=None
    for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,lambda *_:done.set())
    try:
        until=time.monotonic()+1
        while time.monotonic()<until:rclpy.spin_once(node,timeout_sec=.1)
        if node.count_publishers('/clock'):raise RuntimeError('Another simulation clock publisher is present; preserve it and use one source')
        observer=Observer(node,source);source.start();last_report=0
        while not done.is_set():
            started=time.monotonic();observer.state(source.state());observer.packet()
            if started-last_report>=1:
                if node.count_publishers('/clock')>1:raise RuntimeError('Multiple simulation clocks detected; this observer is stopping')
                observer.report('observing');last_report=started
            rclpy.spin_once(node,timeout_sec=0);done.wait(max(0,.05-(time.monotonic()-started)))
    except (OSError,ValueError,RuntimeError) as error:
        failure=str(error)
        if observer is None:status_file({'phase':'failed','error':failure,'domain':'SIM','world_id':args.world,'timeline_id':args.timeline,'physical_actuators':[]})
        raise
    finally:
        source.close()
        if observer:observer.report('failed' if failure else 'closed',failure)
        node.destroy_node()
        if rclpy.ok():rclpy.shutdown()


if __name__=='__main__':run()
