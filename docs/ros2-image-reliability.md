# Preserve published ROS images in observation captures

The observation gateway published images that never reached the capture
subscription. In the motivating live capture, status metadata established at
least 51 publications per image stream, while capture saved 34 RGB and 37 depth
messages. The status metadata also had gaps, so those publication counts are
lower bounds, not exact totals.

An isolated Jazzy software reproduction sent exactly 60 RGB and 60 depth images
at 2 Hz, each 640 × 480. Separate publisher and subscriber processes used the
existing loopback UDP profiles in a container with no external network, domain
174 and private `/homebrain_qos_fixture/` topics. No robots, device mounts,
acquisition APIs, traffic shaping or injected receiver sleeps were involved.

| Policy pair | RGB callbacks / MCAP | Depth callbacks / MCAP |
| --- | ---: | ---: |
| Best Effort publisher and SensorData subscriber | 45 / 45 | 46 / 46 |
| Reliable publisher and Reliable subscriber | 60 / 60 | 60 / 60 |

The official MCAP reader returned exactly the callback sequence numbers. Thus,
this reproduction lost images before the capture callback, rather than while
saving accepted callback messages. Reliable RGB latency had a median of 4.6 ms,
95th percentile of 29.4 ms and one 524.7 ms outlier. Reliable depth latency peaked
at 19.6 ms. These are software results, not hardware acceptance or scientific
admission evidence. A second run of the standalone reproducer returned 55 RGB
and 56 depth messages with Best Effort, and all 60 of each with Reliable. Best
Effort loss counts can vary between runs.

## Coordinated source changes

The authoritative gateway change is in
[`explorer-3.0` commit be06c037ad38fa867853578a3c1e06e8f579ea51](https://github.com/vladromenko/explorer-3.0/commit/be06c037ad38fa867853578a3c1e06e8f579ea51),
based on `38366ddfa86b4860cf3a37b5b79a0c7673ff47a3`. It offers Reliable QoS only
for RGB, depth and IR, retaining publisher depth 2. This repository's capture
counterpart is based on `99b2babf4cb2f547fdbf85e6579a578bcf7824e4`: it copies
the existing sensor profile and changes only image reliability, preserving depth
5 and the other policy fields. Other sensors, status and static-transform
policies remain unchanged.

Both ends must agree: a Reliable subscription cannot connect to a Best Effort
publisher. A Reliable publisher remains compatible with an existing Best Effort
subscriber. Consequently, the gateway publisher must be updated before the
capture subscription. These commits do not replace the recorder, acquisition
backend, controllers, ownership or watchdogs.

## Reproduce without hardware

Use the existing `explorer3-ros2-hub:jazzy` image. From this checkout:

```bash
fixture_output=$(mktemp -d)
docker run --rm --name ros-image-qos-software-check --network none \
  --read-only --cap-drop ALL --security-opt no-new-privileges \
  --user "$(id -u):$(id -g)" \
  --env ROS_DOMAIN_ID=174 --env ROS_LOCALHOST_ONLY=1 \
  --env RMW_IMPLEMENTATION=rmw_fastrtps_cpp --env ROS_LOG_DIR=/tmp/roslog \
  --tmpfs /tmp:rw,nosuid,nodev,size=256m \
  --mount "type=bind,src=$PWD,dst=/workspace,readonly" \
  --mount "type=bind,src=$fixture_output,dst=/results" \
  explorer3-ros2-hub:jazzy \
  python3 /workspace/scripts/check_image_qos_transport.py run /results
```

The reproducer rejects any domain other than 174 and any network namespace
containing interfaces other than loopback. It records exact publication,
callback and MCAP sequences, retaining all outputs in the selected directory.
It uses synthetic zero-filled image payloads. Its output is never a hardware
dataset or eligible demonstration. `--rm` removes its container after completion.

Five focused QoS contract checks accompany the two commits: two gateway checks
in `explorer-3.0`, and three capture checks in this repository. They verify image
selection, retained queue depths, unchanged non-image/static/status policies,
publisher reuse and that the shared SensorData profile is not mutated. Run them
inside Jazzy; a host without `rclpy` explicitly skips these contracts.

## References

- [Official Jazzy QoS documentation](https://raw.githubusercontent.com/ros2/ros2_documentation/jazzy/source/Concepts/Intermediate/About-Quality-of-Service-Settings.rst)
  describes SensorData loss tradeoffs and publisher/subscriber compatibility.
- [Fast DDS UDP transport](https://fast-dds.docs.eprosima.com/en/2.14.x/fastdds/transport/udp/udp.html)
  describes the existing UDP transport. This change does not alter its profiles.
