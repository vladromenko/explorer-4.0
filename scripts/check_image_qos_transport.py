"""Synthetic observations only. Domain 174; private topics; no robot imports."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

TOPICS = {key: '/homebrain_qos_fixture/' + key for key in ('rgb', 'depth')}
COUNT = 60
PERIOD = .5


def save(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2))
    temporary.replace(path)


def guard():
    assert os.environ['ROS_DOMAIN_ID'] == '174'
    assert os.environ['ROS_LOCALHOST_ONLY'] == '1'
    assert os.environ['ROS_DISTRO'] == 'jazzy'
    assert set(os.listdir('/sys/class/net')) == {'lo'}
    assert all(value.startswith('/homebrain_qos_fixture/') for value in TOPICS.values())


def profile(mode, publisher):
    from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
    if mode == 'best_effort' and not publisher:
        return qos_profile_sensor_data
    reliability = ReliabilityPolicy.RELIABLE if mode == 'reliable' else ReliabilityPolicy.BEST_EFFORT
    return QoSProfile(depth=2 if publisher else 5, reliability=reliability)


def image(key, sequence, stamp):
    from sensor_msgs.msg import Image
    msg = Image()
    msg.header.frame_id = 'synthetic_sequence_' + str(sequence)
    msg.header.stamp.sec, msg.header.stamp.nanosec = divmod(stamp, 10**9)
    msg.width, msg.height = 640, 480
    msg.encoding = 'rgb8' if key == 'rgb' else '16UC1'
    msg.is_bigendian = 0
    msg.step = msg.width * (3 if key == 'rgb' else 2)
    msg.data = bytes(msg.height * msg.step)
    return msg


def wait_matched(node, publishers):
    import rclpy
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not all(pub.get_subscription_count() for pub in publishers.values()):
        rclpy.spin_once(node, timeout_sec=.05)
    counts = {key: pub.get_subscription_count() for key, pub in publishers.items()}
    assert all(counts.values()), 'No matching subscribers: ' + str(counts)
    time.sleep(1)
    return counts


def publish(mode, output):
    import rclpy
    from sensor_msgs.msg import Image
    rclpy.init()
    node = rclpy.create_node('software_fixture_publisher')
    pubs = {key: node.create_publisher(Image, topic, profile(mode, True)) for key, topic in TOPICS.items()}
    matched = wait_matched(node, pubs)
    rows = []
    started = time.monotonic()
    for sequence in range(COUNT):
        time.sleep(max(0, started + sequence * PERIOD - time.monotonic()))
        for key, pub in pubs.items():
            stamp = time.time_ns()
            msg = image(key, sequence, stamp)
            before = time.monotonic_ns()
            pub.publish(msg)
            rows.append({'key': key, 'sequence': sequence, 'source_ns': stamp,
                         'publish_start_ns': before, 'publish_end_ns': time.monotonic_ns(), 'bytes': len(msg.data)})
    save(output / 'publisher.json', {'synthetic': True, 'mode': mode, 'domain': 174,
         'expected_per_topic': COUNT, 'period_s': PERIOD, 'matched': matched,
         'done_monotonic': time.monotonic(), 'rows': rows})
    time.sleep(5)
    node.destroy_node()
    rclpy.shutdown()


def writer_open(output):
    import rosbag2_py
    writer = rosbag2_py.SequentialWriter()
    writer.open(rosbag2_py.StorageOptions(uri=str(output / 'bag'), storage_id='mcap',
                max_bagfile_size=64 * 1024**2), rosbag2_py.ConverterOptions('cdr', 'cdr'))
    for index, topic in enumerate(TOPICS.values(), 1):
        writer.create_topic(rosbag2_py.TopicMetadata(id=index, name=topic,
                            type='sensor_msgs/msg/Image', serialization_format='cdr'))
    return writer


def receiver(writer, rows, key):
    from rclpy.serialization import serialize_message
    def receive(msg):
        now = time.time_ns()
        blob = serialize_message(msg)
        before = time.monotonic_ns()
        writer.write(TOPICS[key], blob, now)
        rows.append({'key': key, 'sequence': int(msg.header.frame_id.rsplit('_', 1)[1]),
                     'source_ns': msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec,
                     'received_ns': now, 'serialized_bytes': len(blob),
                     'writer_duration_ns': time.monotonic_ns() - before})
    return receive


def capture_loop(node, output):
    import rclpy
    deadline = time.monotonic() + 80
    completed = False
    while time.monotonic() < deadline and not completed:
        rclpy.spin_once(node, timeout_sec=.1)
        publisher = output / 'publisher.json'
        if publisher.exists():
            state = json.loads(publisher.read_text())
            completed = time.monotonic() - state['done_monotonic'] > 4
    assert completed, 'Publisher did not complete within bounded software fixture'


def capture(mode, output):
    import rclpy
    from sensor_msgs.msg import Image
    rclpy.init()
    node = rclpy.create_node('software_fixture_capture')
    writer = writer_open(output)
    rows = []
    subs = [node.create_subscription(Image, topic, receiver(writer, rows, key), profile(mode, False))
            for key, topic in TOPICS.items()]
    save(output / 'ready.json', {'synthetic': True, 'domain': 174, 'subscriptions': len(subs)})
    try:
        capture_loop(node, output)
    finally:
        node.destroy_node()
        rclpy.shutdown()
        del subs
        del writer
    save(output / 'subscriber.json', {'synthetic': True, 'mode': mode, 'rows': rows})


def readback(output):
    import rosbag2_py
    from rclpy.serialization import deserialize_message
    from sensor_msgs.msg import Image
    reader = rosbag2_py.SequentialReader()
    reader.open(rosbag2_py.StorageOptions(uri=str(output / 'bag'), storage_id='mcap'),
                rosbag2_py.ConverterOptions('cdr', 'cdr'))
    rows = []
    while reader.has_next():
        topic, blob, stamp = reader.read_next()
        msg = deserialize_message(blob, Image)
        rows.append({'topic': topic, 'sequence': int(msg.header.frame_id.rsplit('_', 1)[1]), 'received_ns': stamp})
    return rows


def summarize(output, mode):
    observed = json.loads((output / 'subscriber.json').read_text())['rows']
    saved = readback(output)
    result = {'mode': mode, 'synthetic': True, 'hardware_proof': False, 'streams': {}}
    for key, topic in TOPICS.items():
        seen = [row['sequence'] for row in observed if row['key'] == key]
        stored = [row['sequence'] for row in saved if row['topic'] == topic]
        assert seen == stored, 'Native MCAP readback differs from callback observations'
        result['streams'][key] = {'published': COUNT, 'callbacks': len(seen), 'mcap_readback': len(stored),
            'missing_sequences': sorted(set(range(COUNT)) - set(seen)), 'sequences': seen}
    save(output / 'result.json', result)
    print(json.dumps(result), flush=True)
    return result


def child(role, mode, output, profile_file):
    profile_path = Path(__file__).parents[1] / 'agents/ros2_hub' / profile_file
    env = {**os.environ, 'FASTRTPS_DEFAULT_PROFILES_FILE': str(profile_path)}
    log = (output / (role + '.log')).open('wb')
    proc = subprocess.Popen([sys.executable, __file__, role, mode, str(output)], env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    return proc, log


def run_case(mode, root):
    output = root / mode
    output.mkdir()
    sub, sublog = child('capture', mode, output, 'fastdds.xml')
    pub = None
    publog = None
    try:
        deadline = time.monotonic() + 15
        while not (output / 'ready.json').exists() and time.monotonic() < deadline and sub.poll() is None:
            time.sleep(.1)
        assert (output / 'ready.json').exists(), 'Capture did not initialize'
        pub, publog = child('publish', mode, output, 'fastdds-hub.xml')
        assert pub.wait(timeout=65) == 0, 'Publisher failed'
        assert sub.wait(timeout=15) == 0, 'Subscriber failed'
        return summarize(output, mode)
    finally:
        for proc in (pub, sub):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
        sublog.close()
        if publog is not None:
            publog.close()


def main():
    guard()
    role = sys.argv[1]
    if role == 'run':
        root = Path(sys.argv[2]).resolve()
        root.mkdir(parents=True, exist_ok=True)
        results = [run_case(mode, root) for mode in ('best_effort', 'reliable')]
        save(root / 'report.json', {'synthetic': True, 'domain': 174, 'hardware_proof': False,
             'network_isolation': 'Docker --network none; loopback UDP only', 'cases': results})
    else:
        mode, output = sys.argv[2], Path(sys.argv[3])
        assert mode in ('best_effort', 'reliable')
        {'capture': capture, 'publish': publish}[role](mode, output)


if __name__ == '__main__':
    main()
