"""Fixed SIM observation types and native identity for the existing MCAP owner."""
import os
import hashlib
import io
import json
import re
import urllib.request
import zipfile
from .ros_observer_source import Source

IMAGE='sha256:e8a8404d72482acb26d106086c038e88b95750d8208afa02b7152d246625c9ae'
TYPES={'rgb':'sensor_msgs/msg/Image','rgb_info':'sensor_msgs/msg/CameraInfo',
    'depth':'sensor_msgs/msg/Image','depth_info':'sensor_msgs/msg/CameraInfo',
    'scan':'sensor_msgs/msg/LaserScan','scan_rear':'sensor_msgs/msg/LaserScan',
    'imu':'sensor_msgs/msg/Imu','cloud_display':'sensor_msgs/msg/PointCloud2',
    'ground_truth/joint_states':'sensor_msgs/msg/JointState','ground_truth/odometry':'nav_msgs/msg/Odometry'}


def prepare(value):
    if set(value)!= {'kind','world_id','timeline_id'}:raise ValueError('Exact native simulation kind, world and timeline are required')
    if value['kind'] not in ('individual','shared') or not all(re.fullmatch('[a-f0-9]{32}',str(value[key])) for key in ('world_id','timeline_id')):
        raise ValueError('Invalid native simulation capture identity')
    source=Source(value['kind'],value['world_id'],value['timeline_id']);state=source.state()
    return {**value,'initial_native_state':state,'model_sha256':state['model_sha256'],
        'robots':list(state['robots']),'fixed_frame':frame(value)+'/world',
        'native_capture_timestamp_offset_ns':1,'scope':'Same native simulation; no physical clock alignment or policy observation change'}


def frame(value):return f"homebrain_sim/{value['kind']}/w_{value['world_id']}/t_{value['timeline_id']}"


def save_visuals(folder,context):
    from .ros_observer_source import PORTS
    with urllib.request.urlopen(f"http://127.0.0.1:{PORTS[context['kind']]}/observations/description",timeout=20) as response:raw=response.read(32*1024**2+1)
    if len(raw)>32*1024**2:raise ValueError('Native robot visualization exceeds the bounded capture asset budget')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if len(archive.infolist())>128 or sum(row.file_size for row in archive.infolist())>128*1024**2:raise ValueError('Native robot visualization archive is oversized')
        value=json.loads(archive.read('manifest.json'))
    if (value.get('schema'),value.get('domain'),value.get('world_id'),value.get('model_sha256'))!=('explorer.sim-visual-description.v1','SIM',context['world_id'],context['model_sha256']):
        raise ValueError('Native robot visualization does not match the recorded world/model')
    name='robot-visuals.zip';temporary=folder/(name+'.tmp')
    with temporary.open('wb') as handle:handle.write(raw);handle.flush();os.fsync(handle.fileno())
    temporary.replace(folder/name)
    return {'file':name,'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),'scope':'Immutable compiled robot visuals; room/evaluator meshes excluded'}


def topics(value):
    result={'/clock':'rosgraph_msgs/msg/Clock','/tf':'tf2_msgs/msg/TFMessage','/homebrain_sim/status':'std_msgs/msg/String'}
    for robot in value['robots']:
        if robot not in ('so101','rosmaster','tank'):raise ValueError('Invalid native SIM robot')
        keys=['rgb','rgb_info','ground_truth/joint_states']
        if robot!='so101':keys+=['depth','depth_info','scan','imu','cloud_display','ground_truth/odometry']
        if robot=='rosmaster':keys+=['scan_rear']
        result.update({f"/homebrain_sim/{value['kind']}/{robot}/{key}":TYPES[key] for key in keys})
    return result


def command(root,folder,seconds):
    return ['docker','run','--rm','--name','explorer3-capture-'+folder.name,'--network','host',
        '--user',f'{os.getuid()}:{os.getgid()}','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges',
        '--cpus','1','--memory','512m','--pids-limit','64','--tmpfs','/tmp:rw,nosuid,nodev,size=64m',
        '-e','PYTHONPATH=/workspace','-e','ROS_DOMAIN_ID=74','-e','ROS_LOCALHOST_ONLY=1',
        '-e','ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST','-e','EXPLORER4_CONTROL_BACKEND=simulation',
        '-e','FASTRTPS_DEFAULT_PROFILES_FILE=/workspace/agents/ros2_hub/fastdds.xml',
        '--mount',f'type=bind,src={root},dst=/workspace,readonly','--mount',f'type=bind,src={folder},dst=/capture',
        IMAGE,'python3','-m','explorer4.sim.ros_capture','--seconds',str(seconds)]
