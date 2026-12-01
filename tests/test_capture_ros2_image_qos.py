"""Only image subscriptions request reliable; all other capture policies stay native."""
import importlib.util
import unittest
from pathlib import Path

try:
    from rclpy.qos import ReliabilityPolicy,DurabilityPolicy,qos_profile_sensor_data
except ImportError:
    ReliabilityPolicy=None


def capture_module():
    path=Path(__file__).parents[1]/'scripts/capture_ros2_observations.py'
    spec=importlib.util.spec_from_file_location('capture_qos_contract',path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipIf(ReliabilityPolicy is None,'Run the QoS contract in the existing Jazzy image')
class CaptureQoSContract(unittest.TestCase):
    def test_images_change_only_reliability_without_mutating_sensor_default(self):
        target=capture_module()
        for robot in ('tank','rosmaster'):
            for key in ('rgb','depth','ir'):
                qos=target.subscription_qos('/explorer3/robots/'+robot+'/'+key)
                self.assertEqual(qos.reliability,ReliabilityPolicy.RELIABLE)
                self.assertIsNot(qos,qos_profile_sensor_data)
                for field in ('depth','history','durability','deadline','lifespan','liveliness','liveliness_lease_duration'):
                    self.assertEqual(getattr(qos,field),getattr(qos_profile_sensor_data,field))
        self.assertEqual(qos_profile_sensor_data.reliability,ReliabilityPolicy.BEST_EFFORT)

    def test_non_images_keep_original_sensor_profile(self):
        target=capture_module()
        for key in ('rgb_info','depth_info','scan','scan_rear','imu','mag','odometry','servo_feedback_rad','battery','cloud_display'):
            self.assertIs(target.subscription_qos('/explorer3/robots/rosmaster/'+key),qos_profile_sensor_data)
        self.assertIs(target.subscription_qos('/explorer3/fleet/status'),qos_profile_sensor_data)

    def test_static_transforms_keep_original_latched_profile(self):
        qos=capture_module().subscription_qos('/tf_static')
        self.assertEqual(qos.reliability,ReliabilityPolicy.RELIABLE)
        self.assertEqual(qos.durability,DurabilityPolicy.TRANSIENT_LOCAL)
        self.assertEqual(qos.depth,100)


if __name__=='__main__':
    unittest.main()
