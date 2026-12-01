# Installed Tank manual adapter source

This snapshot contains the **complete deployed `agent.py` and `factory_manual.py`**,
their installed nonsecret movement limits, and the 23 boundary tests. File hashes
are in `manifest.json`. Unchanged agent modules come from commit `89bba`. Original factory callback and
geometry source fixtures are included separately; installed ROS/vendor hardware
dependencies remain native. This is
not an operating-system image or an automatic deployment package.

The deployed agent is based on the earlier installed revision. It is intentionally
preserved separately from `agents/tank/agent.py`, which has newer charging and
camera-preview overlays. Commit `d689080` contains the host consumer correction,
the matching helper and its consumer tests; that commit alone is **not** the full
source of this installed agent variant.

`from-live89.patch` reproduces the full changed agent, helper and boundary tests
from the actual baseline. It changes no motor SDK, kinematics or firmware. Manual
Twist commands enter the existing factory `/cmd_vel` callback, retaining its
native clamp. The factory still owns serial, cameras and lidar. Policy/replay
retain the earlier driver path; manual factory sessions reject autonomous goals.

To reproduce the software tests without contacting hardware, use a Python
environment with the repository's existing dependencies and run from its root:

```sh
tank_source_root="$PWD"
tank_snapshot="$tank_source_root/deployments/tank-installed/2026-12-01-native-factory"
tank_review_root=$(mktemp -d)
git archive 89bba agents/tank | tar -x -C "$tank_review_root"
git -C "$tank_review_root" apply "$tank_snapshot/from-live89.patch"
mkdir -p "$tank_review_root/agents/tank/configs" "$tank_review_root/agents/tank/native/controller"
cp "$tank_snapshot/fixtures/controller/"*.py "$tank_review_root/agents/tank/native/controller/"
cp "$tank_snapshot/limits.installed.json" "$tank_review_root/agents/tank/configs/tank-limits.json"
(cd "$tank_review_root/agents/tank" && python -m unittest -v test_factory_manual.py)
```

The test fixtures do not open serial ports, acquire sensors, start control
sessions, publish to a real ROS graph or move a robot. The separately preserved
host consumer regressions run with `python -m pytest -q
tests/test_factory_tank_consumer.py tests/test_tank_source.py`.

See the [incident report](../../../docs/incidents/TANK_NATIVE_FACTORY_2026-12-01.md)
for verification limits and the remaining work. No device credentials, captured
media, operating-system configuration or firmware payload is included.
