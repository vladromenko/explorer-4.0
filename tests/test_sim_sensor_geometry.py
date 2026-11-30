"""Native SDK geometry fixtures; no hardware, renderer, ROS writer or extra physics owner."""
import math
import mujoco
import numpy as np
import pytest
from explorer4.sim import sensor_geometry as geo


def fixture_world():
    xml='<mujoco><worldbody><body name="robot" pos="0 0 1"><joint name="robot/yaw" type="hinge"/><geom type="sphere" size=".1"/><camera name="optics" pos=".1 0 .2" fovy="60"/><body name="laser" pos="0 .2 0"/></body><geom name="wall" type="box" pos="3 0 1" size=".1 5 1"/><geom name="zero_alpha_proxy" type="box" pos="1 0 1" size=".1 5 1" rgba="0 0 0 0"/></worldbody></mujoco>'
    m=mujoco.MjModel.from_xml_string(xml);d=mujoco.MjData(m);mujoco.mj_forward(m,d);return m,d


def test_camera_optical_axes_and_fovy_projection_are_from_existing_data():
    m,d=fixture_world();c=geo.camera(m,d,'optics',640,480)
    assert c['k'][0]==pytest.approx(480/(2*math.tan(math.pi/6)))
    assert c['k'][2]==320 and c['k'][5]==240
    assert c['translation_m']==pytest.approx([.1,0,1.2])
    assert np.abs(c['quaternion_xyzw'])==pytest.approx([1,0,0,0])
    assert 'not_physical' in c['calibration']


def test_off_axis_native_sensor_projection_roundtrips_existing_tank_camera_convention():
    xml='<mujoco><worldbody><camera name="c" sensorsize=".0064 .004" resolution="640 400" focalpixel="415.2883 415.2883" principalpixel="-1.2 2.3"/></worldbody></mujoco>'
    m=mujoco.MjModel.from_xml_string(xml);d=mujoco.MjData(m);mujoco.mj_forward(m,d)
    c=geo.camera(m,d,'c',640,400);assert c['k'][0]==pytest.approx(415.2883,rel=1e-6)
    assert c['k'][2]==pytest.approx(321.2,abs=1e-4) and c['k'][5]==pytest.approx(197.7,abs=1e-4)


def test_range_queries_follow_upstream_visibility_filter_and_do_not_modify_physics_or_model():
    m,d=fixture_world();before=[v.copy() for v in (d.qpos,d.qvel,d.ctrl,m.geom_rgba,m.body_pos)]
    s=geo.planar_scan(m,d,'laser',count=3,angle_min=-.1,angle_increment=.1,range_min=.05,range_max=12)
    assert s['ranges'][1]==pytest.approx(2.9) and m.geom(int(s['geom_ids'][1])).name=='wall'
    assert s['layers']==1 and s['native_api']=='mj_multiRay'
    for a,b in zip(before,(d.qpos,d.qvel,d.ctrl,m.geom_rgba,m.body_pos)):assert np.array_equal(a,b)
    assert d.time==0


def test_joint_positions_are_actual_native_coordinates_and_body_twist_uses_local_axes():
    m,d=fixture_world();d.qpos[0]=math.pi/2;d.qvel[0]=.2;mujoco.mj_forward(m,d)
    state=geo.joints(m,d,'robot/');assert state['names']==['robot/yaw']
    assert state['position']==pytest.approx([math.pi/2]) and state['velocity']==pytest.approx([.2])
    assert state['units']==['radian'];pose=geo.body(m,d,'robot');assert pose['angular_velocity_rad_s']==pytest.approx([0,0,.2])


def test_odometry_twist_is_at_body_origin_not_an_offset_inertial_center():
    m=mujoco.MjModel.from_xml_string('<mujoco><worldbody><body name="r"><joint type="hinge"/><geom type="sphere" pos=".3 0 0" size=".1"/></body></worldbody></mujoco>')
    d=mujoco.MjData(m);d.qvel[0]=.2;mujoco.mj_forward(m,d);pose=geo.body(m,d,'r')
    assert pose['linear_velocity_m_s']==pytest.approx([0,0,0])
    assert pose['angular_velocity_rad_s']==pytest.approx([0,0,.2])


@pytest.mark.parametrize('free',[False,True])
def test_imu_matches_native_accelerometer_and_gyro_without_changing_integration_state(free):
    xml='<mujoco><worldbody><body name="imu" pos="0 0 1">'+('<freejoint/>' if free else '')+'<geom type="sphere" size=".1"/><site name="s"/></body></worldbody><sensor><accelerometer site="s"/><gyro site="s"/></sensor></mujoco>'
    m=mujoco.MjModel.from_xml_string(xml);d=mujoco.MjData(m);mujoco.mj_forward(m,d)
    spec=int(mujoco.mjtState.mjSTATE_INTEGRATION);before=np.empty(mujoco.mj_stateSize(m,spec));after=before.copy();mujoco.mj_getState(m,d,before,spec)
    value=geo.imu(m,d,'imu');mujoco.mj_getState(m,d,after,spec)
    assert value['specific_force_m_s2']==pytest.approx(d.sensordata[:3])
    assert value['angular_velocity_rad_s']==pytest.approx(d.sensordata[3:])
    assert value['specific_force_m_s2'][2]==pytest.approx(0 if free else 9.81)
    assert np.array_equal(before,after)


@pytest.mark.parametrize('values',[{'count':1},{'count':2049},{'range_min':-1},{'range_max':0}])
def test_invalid_scan_configuration_cannot_trigger_a_physics_step(values):
    m,d=fixture_world();configuration={'count':3,'angle_min':0,'angle_increment':.1,'range_min':.05,'range_max':12,**values}
    with pytest.raises(ValueError):geo.planar_scan(m,d,'laser',**configuration)
    assert d.time==0
