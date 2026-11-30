# RRC-Lite zero-at-rest correction — offline candidate

This patch targets the manufacturer source identified in `provenance.json`. It has not been installed or physically verified. The live MCU image has not yet been matched to this source archive.

The production motor loop retains `current_pulse` while adding each PID correction. Its serial speed-zero and STOP handlers only change the target. At zero measured speed and target, a residual PWM value can therefore remain indefinitely. Replaying the same serialized movement targets through the original factory channel also reproduced the audible symptom; this rules out a Homebrain-only trigger but does not identify the live firmware image.

`zero-at-rest.patch` clears residual PWM and PID error/output memory only when both the target and the existing filtered measured speed equal zero. It writes PWM zero through the original motor callback. Active braking while measured speed is nonzero and every nonzero-target calculation remain unchanged. The patch changes no limits, gains, model selection, mappings, encoder counters, calibration, timers or protocol.

The host C fixture compiles the original and patched production functions. It reproduces persistent positive and negative residual PWM for 20 simulated seconds, verifies zero-at-rest and signed zero on four separate motor objects, checks fresh restart, and compares 680 moving/nonzero states against the original, including 120 zero-target moving states and tiny nonzero measured speeds. GPIO access is replaced only by a callback that records the requested PWM; no robot or MCU is opened.

Run with the privately preserved, unmodified manufacturer archive:

```sh
python3 scripts/verify_tank_firmware.py --source-zip /path/to/RosRobotControllerLite_ros_250814.zip
RRCLITE_SOURCE_ZIP=/path/to/RosRobotControllerLite_ros_250814.zip .venv/bin/python -m pytest -q tests/test_tank_firmware_fixture.py
```

The verifier checks the archive and source hashes, normalizes CRLF only in a temporary directory, applies the patch without fuzz, and builds a temporary host executable. It downloads nothing, installs nothing and cannot flash firmware. The original source and archive remain unchanged. Manufacturer source and generated binaries are kept outside Git.

The original build project is `MDK-ARM/RosRobotControllerM4.uvprojx`, target `RosRobotControllerM4`, device `STM32F407VETx`, with 512 KiB flash and ARMCC V5.06 update 6 build 750. The host fixture is not a replacement for that target build.

Before a firmware deployment, confirm the physical MCU and installed firmware identity, preserve a readable restore image and existing configuration/calibration, and verify a recovery route for this exact board. Do not substitute firmware from the generic RRC board, send an unverified duty opcode, or assume changing the motor type resets PID memory. No flashing procedure is invoked by this change. A successful target build and subsequent attended hardware checks of movement, braking, release, STOP and audible idle are still required.
