import ast
import os
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch
import factory_manual as factory
duration=types.ModuleType("rclpy.duration")
duration.Duration=lambda **kwargs: kwargs
sys.modules["rclpy.duration"]=duration

class Twist:
    def __init__(self):
        self.linear=types.SimpleNamespace(x=0.,y=0.,z=0.)
        self.angular=types.SimpleNamespace(x=0.,y=0.,z=0.)

class Publisher:
    def __init__(self):
        self.messages=[];self.count=1;self.fail=False;self.acked=True;self.owner=None
        self.entered=None;self.release=None
    def get_subscription_count(self):return self.count
    def wait_for_all_acked(self,duration):return self.acked
    def publish(self,m):
        if self.owner and self.owner.destroyed:raise RuntimeError("ROS node destroyed")
        if self.fail:raise RuntimeError('transport failed')
        if self.entered and m.linear.x:
            self.entered.set();self.release.wait(2)
        self.messages.append([m.linear.x,m.linear.y,m.linear.z,m.angular.x,m.angular.y,m.angular.z])

class Node:
    def __init__(self):
        self.publisher=Publisher();self.destroyed=False;self.publisher.owner=self
    def create_publisher(self,kind,topic,depth):
        self.topic=topic;self.depth=depth;return self.publisher
    def create_subscription(self,*args):return args
    def destroy_node(self):self.destroyed=True

def driver():
    node=Node();return factory.FactoryManual(node,Twist),node.publisher

class TransportTests(unittest.TestCase):
    def test_exact_native_topic_fields(self):
        b,p=driver();r=b.command(.2,-.5)
        self.assertEqual((b.node.topic,b.node.depth),('/cmd_vel',1))
        self.assertEqual(p.messages,[[.2,0.,0.,0.,0.,-.5]])
        self.assertFalse(r['motor_acknowledged'])
    def test_dds_zero_failure_not_motor_ack(self):
        b,p=driver();p.acked=False
        with self.assertRaises(RuntimeError):b.stop()
        self.assertTrue(b.failed)
        self.assertEqual(p.messages[-1],[0.]*6)
    def test_existing_caps(self):
        b,p=driver()
        for v,w in ((.201,0),(0,.501),(float('nan'),0)):
            with self.assertRaises(ValueError):b.command(v,w)
        self.assertEqual(p.messages,[])
    def test_failure_no_auto_resume_zero_on_reconnect(self):
        b,p=driver();b.command(.1,0);p.count=0
        with self.assertRaises(RuntimeError):b.command(.1,0)
        p.count=1;b.stop()
        with self.assertRaises(RuntimeError):b.command(.1,0)
        self.assertEqual(p.messages[-1],[0.]*6)
    def test_zero_failure_honest(self):
        b,p=driver();p.fail=True
        with self.assertRaises(RuntimeError):b.stop()
        self.assertTrue(b.failed)
    def test_blocked_nonzero_then_stop(self):
        b,p=driver();p.entered=threading.Event();p.release=threading.Event()
        send=threading.Thread(target=lambda:b.command(.1,0));send.start()
        self.assertTrue(p.entered.wait(1))
        stop=threading.Thread(target=b.stop);stop.start();p.release.set()
        send.join(1);stop.join(1)
        self.assertEqual(p.messages[-1],[0.]*6)
    def test_close_idempotent(self):
        b,p=driver();b.close();b.close();self.assertEqual(p.messages,[[0.]*6])
    def test_sensor_actual_receipt(self):
        b,p=driver();before=time.monotonic_ns()
        b.receive_battery(types.SimpleNamespace(data=7500))
        self.assertEqual(b.status()['battery_voltage'],7.5)
        self.assertGreaterEqual(b.battery_time,before);self.assertIsNone(b.imu_time)
    def test_function_shape_and_no_device_owners(self):
        tree=ast.parse(Path(factory.__file__).read_text())
        for n in ast.walk(tree):
            if isinstance(n,ast.FunctionDef):self.assertLessEqual(n.end_lineno-n.lineno+1,40,n.name)
            if isinstance(n,ast.Call):
                self.assertFalse(any(x in ast.unparse(n.func) for x in ('NativeDriver','Popen','Serial')))
        self.assertFalse(any(isinstance(n,(ast.Break,ast.Continue)) for n in ast.walk(tree)))

class HardwareTests(unittest.TestCase):
    def setUp(self):
        import agent
        self.agent=agent;self.h=agent.Hardware();self.h.done.set();self.h.watchdog.join(1)
        self.n=Node();self.h.start_camera=lambda factory_owned=False:setattr(self.h,'node',self.n)
        geom=types.ModuleType('geometry_msgs.msg');geom.Twist=Twist
        std=types.ModuleType('std_msgs.msg');std.UInt16=object
        sensor=types.ModuleType('sensor_msgs.msg');sensor.Imu=object
        self.mods=patch.dict(sys.modules,{'geometry_msgs.msg':geom,'std_msgs.msg':std,'sensor_msgs.msg':sensor})
        self.mods.start();self.addCleanup(self.mods.stop)
    def start(self):
        with patch.object(self.agent,'NativeDriver',side_effect=AssertionError('serial owner')):
            return self.h.start('manual')
    def test_manual_no_driver_handoff_or_ramp(self):
        o=self.start();self.assertEqual(o['hardware_owner'],'factory_ros')
        self.assertFalse(o['serial_open_by_adapter']);self.assertEqual(o['control_topic'],'/cmd_vel')
        with patch.object(self.h.ramp,'apply',side_effect=AssertionError('copied ramp')):
            r=self.h.command(o['lease'],0,.2,-.5)
        self.assertEqual(r['action'],[.2,-.5]);self.assertEqual(self.n.publisher.messages[0],[0.]*6)
    def test_stop_stale_lease(self):
        o=self.start();self.h.command(o['lease'],0,.1,0);self.h.stop('release')
        with self.assertRaises(PermissionError):self.h.command(o['lease'],1,.1,0)
        self.assertIsNone(self.h.lease);self.assertEqual(self.n.publisher.messages[-1],[0.]*6)
    def test_ttl_and_fault_no_serial_recovery(self):
        o=self.start();self.h.command(o['lease'],0,.1,0);self.h.expires=time.monotonic()-1
        self.h.done.clear();worker=threading.Thread(target=self.h.watch);worker.start()
        time.sleep(.06);self.h.done.set();worker.join(1)
        self.assertEqual(self.n.publisher.messages[-1],[0.]*6)
        with patch.object(self.agent.threading,'Thread',side_effect=AssertionError('serial recovery')):
            self.h.latch_fault('factory unavailable')
        self.assertFalse(self.h.armed);self.assertFalse(self.h.recovery_needed)
        self.assertFalse(self.h.recover_link())
    def test_close_before_node_destroy(self):
        self.start();ros=types.ModuleType('rclpy');ros.shutdown=lambda:None
        with patch.dict(sys.modules,{'rclpy':ros}):self.h.close()
        self.assertTrue(self.n.destroyed);self.assertIsNone(self.h.board)
    def test_delayed_discovery_not_exposed_to_watchdog(self):
        calls=[]
        def discovery():
            calls.append(self.h.board)
            if len(calls)<3:
                self.assertIsNone(self.h.board)
                return 0
            return 1
        self.n.publisher.get_subscription_count=discovery
        o=self.start()
        self.assertTrue(o['armed']);self.assertFalse(self.h.board.failed)
        self.assertEqual(self.n.publisher.messages,[[0.]*6])
    def test_unavailable_start_no_poweroff_or_serial_fault(self):
        self.n.publisher.count=0
        ros=types.ModuleType('rclpy');ros.shutdown=lambda:None
        with patch.dict(sys.modules,{'rclpy':ros}),patch.object(factory.time,'monotonic',side_effect=[0,2]):
            with self.assertRaisesRegex(RuntimeError,'before any nonzero command'):
                self.start()
        self.assertIsNone(self.h.board);self.assertIsNone(self.h.fault)
        self.assertNotIn('Выключите',self.h.reason)
        self.assertFalse(self.h.recovery_needed)
    def test_policy_original_handoff_required(self):
        with self.assertRaises(PermissionError):self.h.start('policy')
    def test_autonomous_not_manual_factory(self):
        o=self.start()
        with self.assertRaises(PermissionError):self.h.command(o['lease'],0,.1,0,autonomous_goal=True)



def original_factory_controller():
    messages=types.ModuleType('ros_robot_controller_msgs.msg')
    messages.MotorState=type('MotorState',(),{})
    messages.MotorsState=type('MotorsState',(),{})
    namespace={}
    with patch.dict(sys.modules,{'ros_robot_controller_msgs.msg':messages}):
        exec(compile(Path('native/controller/mecanum.py').read_text(),'original-mecanum','exec'),namespace)
    source=ast.parse(Path('native/controller/odom_publisher_node.py').read_text())
    cls=next(n for n in source.body if isinstance(n,ast.ClassDef))
    methods=[n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name in ('app_cmd_vel_callback','cmd_vel_callback')]
    native=ast.ClassDef(name='OriginalController',bases=[],keywords=[],body=methods,decorator_list=[])
    module=ast.fix_missing_locations(ast.Module(body=[native],type_ignores=[]))
    exec(compile(module,'original-factory-callbacks','exec'),namespace)
    controller=namespace['OriginalController']()
    construction=next(n for n in ast.walk(cls) if isinstance(n,ast.Call) and ast.unparse(n.func)=='mecanum.MecanumChassis')
    namespace['mecanum']=types.SimpleNamespace(MecanumChassis=namespace['MecanumChassis'])
    controller.mecanum=eval(compile(ast.Expression(construction),'original-geometry','eval'),namespace)
    controller.machine_type='MentorPi_Tank'
    controller.left_correction=controller.right_correction=1.
    controller.motor_pub=types.SimpleNamespace(messages=[])
    controller.motor_pub.publish=lambda m:controller.motor_pub.messages.append(m)
    return controller


class OriginalFactoryTests(unittest.TestCase):
    def test_exact_native_callbacks_wheel_directions_and_zero(self):
        controller=original_factory_controller()
        for v,w,signs in ((.2,0,[-1,-1,1,1]),(-.2,0,[1,1,-1,-1]),
                          (0,.5,[1,1,1,1]),(0,-.5,[-1,-1,-1,-1]),(0,0,[0,0,0,0])):
            message=Twist();message.linear.x=v;message.angular.z=w
            controller.app_cmd_vel_callback(message)
            result=controller.motor_pub.messages[-1].data
            self.assertEqual([m.id for m in result],[1,2,3,4])
            self.assertEqual([(m.rps>0)-(m.rps<0) for m in result],signs)
            self.assertTrue(all(abs(m.rps)<=1.2 for m in result))
    def test_factory_native_clamp_and_combined_cap(self):
        controller=original_factory_controller();message=Twist()
        message.linear.x=99;message.angular.z=-99
        controller.app_cmd_vel_callback(message)
        self.assertEqual((message.linear.x,message.angular.z),(.2,-.5))
        self.assertTrue(all(abs(m.rps)<=1.2 for m in controller.motor_pub.messages[-1].data))
        self.assertEqual(controller.mecanum.wheel_diameter,.075)


class PassiveCameraTests(unittest.TestCase):
    def test_existing_factory_rgb_no_acquisition_process(self):
        import agent
        hardware=agent.Hardware();hardware.done.set();hardware.watchdog.join(1)
        node=Node();ros=types.ModuleType('rclpy');ros.init=lambda:None
        ros.spin_once=lambda *a,**k:hardware.ros_stop.wait(.01)
        nodes=types.ModuleType('rclpy.node');nodes.Node=lambda *a,**k:node
        qos=types.ModuleType('rclpy.qos');qos.QoSProfile=lambda **k:k
        qos.ReliabilityPolicy=types.SimpleNamespace(BEST_EFFORT='best_effort')
        sensor=types.ModuleType('sensor_msgs.msg')
        sensor.Image=sensor.LaserScan=sensor.PointCloud2=object
        modules={'rclpy':ros,'rclpy.node':nodes,'rclpy.qos':qos,'sensor_msgs.msg':sensor}
        with patch.dict(sys.modules,modules),patch.object(agent.subprocess,'Popen',side_effect=AssertionError('camera acquisition')):
            hardware.start_camera(factory_owned=True)
            self.assertEqual(hardware.subscription[1],'/ascamera/camera_publisher/rgb0/image')
            stamp=types.SimpleNamespace(sec=123,nanosec=456)
            message=types.SimpleNamespace(encoding='rgb8',height=2,width=2,step=6,
                data=bytes([0]*12),header=types.SimpleNamespace(stamp=stamp))
            before=time.monotonic_ns();hardware.subscription[2](message)
            self.assertGreaterEqual(hardware.image_info['received_ns'],before)
            self.assertEqual(hardware.image_info['source_timestamp_ns'],123000000456)
            self.assertTrue(hardware.image.startswith(bytes([255,216])))
            self.assertIsNone(hardware.camera)
            hardware.ros_stop.set();hardware.ros_thread.join(1)

class DiscoveryEnvironmentTests(unittest.TestCase):
    def test_manual_factory_context_joins_factory_then_restores_environment(self):
        seen=[]
        with patch.dict(os.environ, {'ROS_LOCALHOST_ONLY':'1'}):
            factory.init_ros(True,lambda:seen.append(os.environ['ROS_LOCALHOST_ONLY']))
            self.assertEqual(os.environ['ROS_LOCALHOST_ONLY'],'1')
        self.assertEqual(seen,['0'])
    def test_policy_context_keeps_original_environment(self):
        seen=[]
        with patch.dict(os.environ, {'ROS_LOCALHOST_ONLY':'1'}):
            factory.init_ros(False,lambda:seen.append(os.environ['ROS_LOCALHOST_ONLY']))
            self.assertEqual(os.environ['ROS_LOCALHOST_ONLY'],'1')
        self.assertEqual(seen,['1'])
    def test_failed_init_restores_environment(self):
        with patch.dict(os.environ, {'ROS_LOCALHOST_ONLY':'1'}):
            with self.assertRaises(RuntimeError):
                factory.init_ros(True,lambda:(_ for _ in ()).throw(RuntimeError('init failed')))
            self.assertEqual(os.environ['ROS_LOCALHOST_ONLY'],'1')

if __name__=='__main__':unittest.main()
