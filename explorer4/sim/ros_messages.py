"""Standard ROS messages for explicit SIM diagnostics; no controller or ROS subscriptions."""
import re
import numpy as np


def frame(root,robot,name):
    if robot not in ('so101','rosmaster','tank') or name.startswith('/') or '//' in name or not re.fullmatch('[A-Za-z0-9_/]+',name):raise ValueError('Invalid virtual robot frame')
    return root+'/'+(name if name.startswith(robot+'/') else robot+'/'+name)


def header(name,stamp):
    from std_msgs.msg import Header
    value=Header();value.frame_id=name;value.stamp.sec=stamp//10**9;value.stamp.nanosec=stamp%10**9
    return value


def vector(destination,values):destination.x,destination.y,destination.z=map(float,values)


def quaternion(destination,values):destination.x,destination.y,destination.z,destination.w=map(float,values)


def image(root,robot,row,array,stamp,*,depth=False):
    from sensor_msgs.msg import Image
    value=Image();value.header=header(frame(root,robot,row['camera']['name']+'_optical'),stamp)
    raster=np.ascontiguousarray(array,dtype='<f4' if depth else np.uint8)
    value.height,value.width=raster.shape[:2];value.encoding='32FC1' if depth else 'rgb8'
    value.is_bigendian=0;value.step=raster.strides[0];value.data=raster.tobytes()
    return value


def camera_info(root,robot,row,stamp):
    from sensor_msgs.msg import CameraInfo
    value=CameraInfo();value.header=header(frame(root,robot,row['camera']['name']+'_optical'),stamp)
    source=row['camera']['projection'];value.width=source['width'];value.height=source['height']
    value.k=source['k'];value.p=source['p'];value.r=[1.,0.,0.,0.,1.,0.,0.,0.,1.]
    value.d=source['d'];value.distortion_model=source['distortion_model'];return value


def scan(root,robot,info,array,stamp,period):
    from sensor_msgs.msg import LaserScan
    value=LaserScan();value.header=header(frame(root,robot,info['frame']),stamp)
    value.angle_min=info['angle_min'];value.angle_increment=info['angle_increment']
    value.angle_max=value.angle_min+value.angle_increment*(len(array)-1)
    value.range_min=info['range_min'];value.range_max=info['range_max'];value.scan_time=max(0.,float(period));value.time_increment=0.
    value.ranges=np.asarray(array,np.float32).tolist();return value


def joint_state(root,robot,row,stamp):
    from sensor_msgs.msg import JointState
    value=JointState();value.header=header(frame(root,robot,row['base_frame']),stamp)
    value.name=row['joints']['names'];value.position=row['joints']['position'];value.velocity=row['joints']['velocity']
    return value


def imu(root,robot,row,stamp):
    from sensor_msgs.msg import Imu
    info=row['imu'];source=info['observation'];value=Imu();value.header=header(frame(root,robot,info['frame']),stamp)
    vector(value.angular_velocity,source['angular_velocity_rad_s']);vector(value.linear_acceleration,source['specific_force_m_s2'])
    quaternion(value.orientation,source['quaternion_xyzw']);return value


def odometry(root,robot,row,stamp):
    from nav_msgs.msg import Odometry
    source=row['base'];value=Odometry();value.header=header(root+'/world',stamp);value.child_frame_id=frame(root,robot,row['base_frame'])
    vector(value.pose.pose.position,source['translation_m']);quaternion(value.pose.pose.orientation,source['quaternion_xyzw'])
    vector(value.twist.twist.linear,source['linear_velocity_m_s']);vector(value.twist.twist.angular,source['angular_velocity_rad_s'])
    return value


def transforms(root,robot,row,stamp):
    from geometry_msgs.msg import TransformStamped
    result=[];projection=row['camera']['projection']
    sources={**row['body_frames'],row['camera']['name']+'_optical':projection}
    for name,source in sources.items():
        value=TransformStamped();value.header=header(root+'/world',stamp);value.child_frame_id=frame(root,robot,name)
        vector(value.transform.translation,source['translation_m']);quaternion(value.transform.rotation,source['quaternion_xyzw']);result.append(value)
    return result


def cloud(root,robot,row,depth,stamp):
    from sensor_msgs_py.point_cloud2 import create_cloud_xyz32
    from explorer4.sensor_pages import display_cloud
    packet={'meta':{'streams':{'depth':{'unit':'m'},'depth_info':row['camera']['projection']}},'arrays':{'depth':depth}}
    points=display_cloud(packet)
    return create_cloud_xyz32(header(frame(root,robot,row['camera']['name']+'_optical'),stamp),points)
