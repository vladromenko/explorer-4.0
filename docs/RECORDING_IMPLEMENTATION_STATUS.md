# Preparation for Recording — Implementing R0–R9

## Charging interlock — source verification, deployment remains separate

Physical Tank and ROSMASTER motion is fail-closed unless their existing
`configs/fleet.json` entry explicitly contains `motion_state: "released"`.
`charging`, missing or invalid values inhibit motion. The existing `enabled`
field still controls read admission; toggling it does not release charging.
`GET /api/lab/motion-policy` reports the `homebrain.motion-policy.v1` contract.
Normal control/record/acquire/handoff/preset/leader and policy commands are
rejected while charging. Independent native STOP and read-only observations
remain available. Simulation worker/viewer APIs do not use this physical gate.

The native agent policy uses the same field in ROSMASTER
`/home/vlad/explorer3/config/agent.json` and in the current Tank container's
`/home/ubuntu/explorer3/config.json`. Both agents reread it at each authenticated
write. Native startup is gated before driver/serial construction. Cached
Explorer HTTP clients recheck policy before writes and release their existing
owner on inhibition. ROSMASTER's leased core clears obsolete targets and permits
only native STOP packets while charging. Tank's final serial wrapper rejects
non-neutral packets, including servo/configuration writes. Its automatic USB
recovery does not defer a driver restart until a later reconnection/release.
The original native STOP bodies, controller limits and calibration are unchanged.

Stationary recording reuses `fleet_capture` and its observation-only, domain-73
MCAP subscriber. It never constructs `TankSource`, acquires a native runtime or
starts an actuator session. `POST /api/lab/observation/capture` accepts
`seconds: 15|30|60` and `actor: unknown|human_operator|codex_agent` (default
`unknown`). The manifest keeps `recording_actor`, `capture_class: TECHNICAL`,
`domain: REAL`, `capture_intent: stationary_charging` when both mobile policies
are charging, unknown outcome, `training_eligible: false` and
`motion_commands_sent: 0`. An ordinary mobile LeRobot demonstration is not used
as a stationary recording: it acquires actuators, and ROSMASTER's old
`check=True` route still requires `/sample.jpg` from an acquired native runtime.

Deployment must first preserve the installed uncommitted source/configuration
and confirm that all physical controllers/writers are idle. The integration
owner can install the common/Explorer guard and merge `motion_state: charging`
into the existing policy, then stage onboard source and private configuration
without restarting services. Source on disk is not proof that a resident agent
has loaded it: retain separate staged hashes and the resident `/health`
`software` readback. Never overwrite credentials, calibration or unrelated local
changes. The ROSMASTER payload adds `charging_policy.py`; Tank retains its
existing policy/driver modules and includes `serial_guard.py` in its receipt.

Do not restart the onboard HTTP agents merely to load this guard while charging.
Tank's lifespan/ExecStopPost closes marked driver/camera/lidar processes and its
startup starts a lidar keeper. ROSMASTER recreates its observer and its
ExecStopPost handoff can restore saved bridge/control/camera services. A safe
reload therefore requires a separately reviewed owner/sensor lifecycle; do not
restart the serial bridge or construct a driver to obtain observations.
ROSMASTER health reads remain passive: `ensure_agent()` checks charging only
after health transport failure and before any SSH service start. Tank has no
matching Explorer agent auto-start; its handoff fallback and native driver
startup are guarded, and charging cancels automatic USB recovery.

The resident original CubeBot `robotio` bridge remains a distinct boundary:
`RosBridge` directly subscribes to `/cmd_vel`, `/arm6_joints` and `/arm_joint`
through plain `BridgeCore`, outside the new agent policy. Explorer's ROS hub
publishes observation/status/TF topics only. The task must never start original
CubeBot controller/publisher services. The integration guard is not a universal
raw-DDS interlock, and staging code does not alter that resident bridge. Any
future bridge reload/physical release requires its own explicit review; no such
restart or physical qualification is claimed here.

Verification: 117 focused policy/transport/STOP/recording-contract regressions
passed with physical serial and outbound connections fenced. The separate three
synthetic ROSMASTER writer cases also passed save/reopen/validation using a
task-private temporary directory on the existing external disk, UUID
`b9a62cc2-2d20-48e3-be98-49749df92c53`. Their native DATA/resource locks and
caches stayed inside that temporary root; live DATA was not moved. The child
fence rejected devices, outbound connections and writes outside the temporary
root. Native 8 GiB start/2 GiB finalization reserves and the observation
capture's separate 1 GiB reserve remain unchanged. These are software fixtures,
not a stationary hardware recording or physical motion qualification.

Guidance: [RECORDING_READINESS_PROMPT.md](handoffs/RECORDING_READINESS_PROMPT.md).
Research expansion and training are postponed until the dateset is collected.
Old systems:8020 and:8090 are not changed. The agent does not send traffic.

| Package| Status| Audited result|
|---|---|---|
| R0 - Single start of checks| PASS | `scripts/run_all_tests.sh`, an isolated catalogue, JUNIT and JSON|
| R1 is a single fleet.json| PASS; migration applied| Archives/reverse migration, one source of clearance|
| R2 — Tank | PASS software checks| Local limits, USB validation latch, sensors, installation|
| R3 — ROSMASTER | PASS | Scene/scenes are transferred; fairy and native checks;:8030 is updated in plain|
| R4 — SO-101 | PASS on Fairies| Accompanied transfer of service, owner and return with HTTP check; not physically launched|
| R5 - Ready| installed; unit /browser PASS| /recording/readiness, the causes and actions measured, the observers are updated|
| R6 — Collection of the dataset| PASS software tests| /recording/collect, four profiles, automatic readback and deletion of problematic entries|
| R7 - Safety| PASS; local copy checked| SQLite backup API, manifest SHA, external incremental copi, disk reserve and recovery|
| R8 Hardware readiness wizard| unit/browser PASS | step-by-step read-only master; actual steps not yet covered by the operator|
| R9 - Transfer| Programme delivery completed| Record day instruction, status, test results and Git|

Physical PASS is not released from successful command dispatch.
Zero command may not reach the fee; re-establish communication and accept zeros
The operator must be confirmed after the failure.
