"""Manual-only transport to the unmodified factory ROS controller.

Publishing proves local ROS delivery only; it is never a motor acknowledgement.
No serial, acquisition, motor geometry, firmware or factory-service ownership.
"""
import math
import os
import threading
import time
import uuid
from pathlib import Path
import json

TOPIC = '/cmd_vel'  # Factory app callback clamps .2/.5, then calls cmd_vel_callback.


class FactoryManual:
    factory_owned = True

    def __init__(self, node, twist_type=None):
        if twist_type is None:
            from geometry_msgs.msg import Twist
            twist_type = Twist
        self.node = node
        self.twist_type = twist_type
        self.lock = threading.RLock()
        self.publisher = node.create_publisher(twist_type, TOPIC, 1)
        self.failed = False
        self.closed = False
        self.reason = None
        self.battery = None
        self.battery_time = None
        self.imu = None
        self.imu_time = None
        self.last_publish = None

    def subscribe_sensors(self):
        from std_msgs.msg import UInt16
        from sensor_msgs.msg import Imu
        self.battery_subscription = self.node.create_subscription(
            UInt16, '/ros_robot_controller/battery', self.receive_battery, 1)
        self.imu_subscription = self.node.create_subscription(
            Imu, '/ros_robot_controller/imu_raw', self.receive_imu, 1)

    def receive_battery(self, message):
        self.battery = message.data / 1000.
        self.battery_time = time.monotonic_ns()

    def receive_imu(self, message):
        a, g = message.linear_acceleration, message.angular_velocity
        self.imu = [a.x / 9.80665, a.y / 9.80665, a.z / 9.80665,
                    math.degrees(g.x), math.degrees(g.y), math.degrees(g.z)]
        self.imu_time = time.monotonic_ns()

    def command(self, v, w):
        with self.lock:
            if self.closed or self.failed:
                raise RuntimeError(self.reason or 'Factory manual transport closed')
            if not all(math.isfinite(x) for x in (v, w)):
                raise ValueError('Nonfinite factory command')
            if abs(v) > .2 or abs(w) > .5:
                raise ValueError('Factory manual command exceeds existing limits')
            try:
                if self.publisher.get_subscription_count() < 1:
                    raise RuntimeError('Factory controller subscriber unavailable')
                message = self.twist_type()
                message.linear.x, message.angular.z = v, w
                started = time.monotonic_ns()
                self.publisher.publish(message)
                ended = time.monotonic_ns()
                self.last_publish = ended
                if not (v or w):
                    self.await_zero_delivery()
                return {'action': [v, w], 'send_start_ns': started,
                        'send_end_ns': ended, 'transport': 'factory_ros_cmd_vel',
                        'topic': TOPIC, 'motor_acknowledged': False,
                        'dds_transport_acknowledged': not bool(v or w)}
            except Exception as exc:
                self.failed, self.reason = True, str(exc)
                raise

    def stop(self):
        with self.lock:
            # Even a failed transport gets one zero attempt. No nonzero can resume.
            failed, reason = self.failed, self.reason
            self.failed = False
            try:
                return self.command(0., 0.)
            finally:
                self.failed = failed or self.failed
                self.reason = reason or self.reason

    def await_zero_delivery(self):
        try:
            from rclpy.duration import Duration
            if not self.publisher.wait_for_all_acked(Duration(seconds=.1)):
                raise RuntimeError('Factory ROS zero delivery not acknowledged by DDS')
        except Exception as exc:
            self.failed, self.reason = True, str(exc)
            raise

    def status(self):
        with self.lock:
            if not self.closed and self.publisher.get_subscription_count() < 1:
                self.failed, self.reason = True, 'Factory controller subscriber lost'
            return {'battery_voltage': self.battery,
                    'battery_received_ns': self.battery_time, 'imu': self.imu,
                    'imu_received_ns': self.imu_time, 'latched': self.failed,
                    'reason': self.reason}

    def close(self):
        with self.lock:
            if self.closed:
                return
            try:
                self.stop()
            finally:
                self.closed = True


def start_manual(hardware):
    hardware.mode = 'manual'
    hardware.fault = None
    hardware.sensor_errors = {}
    hardware.scan_time = hardware.scan_front = hardware.scan_rear = None
    hardware.depth_front = hardware.depth_time = None
    hardware.depth_floor = False
    try:
        hardware.start_camera(factory_owned=True)
        driver = FactoryManual(hardware.node)
        driver.subscribe_sensors()
        deadline = time.monotonic() + 1.
        while driver.publisher.get_subscription_count() < 1 and time.monotonic() < deadline:
            if hardware.cancel_start.wait(.02):
                raise RuntimeError('STOP during factory manual startup')
        driver.stop()  # Fresh explicit session begins with zero; never replay a target.
        with hardware.lock:
            if hardware.cancel_start.is_set():
                raise RuntimeError('STOP during factory manual startup')
            hardware.lease = uuid.uuid4().hex
            hardware.last_sequence = -1
            hardware.expires = time.monotonic() + hardware.limits['command_ttl_s']
            hardware.board = driver
            hardware.armed, hardware.reason = True, None
            hardware.motion_paused = False
            hardware.ramp.reset()
            hardware.requested_action = hardware.last_action = [0., 0.]
            hardware.limit_events, hardware.guard_reason = 0, None
            hardware.initial_battery = hardware.minimum_battery = hardware.battery
            hardware.minimum_load_battery = None
            return {'lease': hardware.lease, **hardware.status()}
    except Exception as exc:
        raise startup_failure(hardware, exc) from exc


def startup_failure(hardware, error):
    with hardware.lock:
        hardware.armed = False
        hardware.lease = None
        hardware.expires = 0.
    errors = []
    hardware._close(errors)
    message = "Factory manual startup failed before any nonzero command: " + str(error)
    if errors:
        message += "; cleanup: " + "; ".join(errors)
    hardware.reason = message
    return RuntimeError(message)


def owns_factory_transport(hardware):
    return bool(getattr(hardware.board, 'factory_owned', False))


def transport_status(hardware):
    factory = owns_factory_transport(hardware)
    return {'control_transport': 'factory_ros_cmd_vel' if factory else 'native_driver',
            'control_topic': TOPIC if factory else None,
            'hardware_owner': 'factory_ros' if factory else 'native_driver' if hardware.board else None,
            'serial_open_by_adapter': False if factory else hardware.board is not None,
            'control_session_open': hardware.board is not None,
            'neutral_written_scope': 'local_ros_publish' if factory else 'native_driver_transport',
            'transport_delivery_is_motor_ack': False}


def handoff_active(root):
    marker = root / 'handoff-active.json'
    try:
        return json.loads(marker.read_text()).get('boot_id') == Path(
            '/proc/sys/kernel/random/boot_id').read_text().strip()
    except (OSError, ValueError):
        return False


def close_factory(hardware, errors):
    if not owns_factory_transport(hardware):
        return
    try:
        hardware.board.close()
    except Exception as exc:
        errors.append('Factory ROS zero delivery unconfirmed: ' + str(exc))
    finally:
        hardware.board = None


def init_ros(factory_owned, initialize):
    if not factory_owned:
        return initialize()
    # Installed factory nodes use non-local DDS discovery; legacy agent uses 1.
    previous = os.environ.get('ROS_LOCALHOST_ONLY')
    os.environ['ROS_LOCALHOST_ONLY'] = '0'
    try:
        return initialize()
    finally:
        if previous is None:
            os.environ.pop('ROS_LOCALHOST_ONLY', None)
        else:
            os.environ['ROS_LOCALHOST_ONLY'] = previous
