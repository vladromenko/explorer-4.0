# Offline OEM-preserving candidate — not flashed

This alternative avoids rebuilding the complete OEM firmware with a different compiler. It prepares a four-byte branch and a 34-byte Thumb routine while preserving every other byte of a submitted full-flash backup. It contains no UART, deployment or flashing implementation.

No live backup or live firmware identity has been established. The demonstrated artifacts use a deliberately synthetic test backup and must never be treated as hardware readback or a deployable live candidate. The earlier ROM-entry attempt did not produce a backup; no firmware write was performed.

The manufacturer archive and HEX are hash-pinned. The OEM TIM7 vector identifies the control loop, whose only direct call to `encoder_motor_control` is at `0x0800498E`. The motor function starts at `0x080062B8`. Its first four bytes are two position-independent instructions; the fallback routine replays them and continues at `0x080062BC`. The routine uses integer tests for IEEE-754 positive or negative zero, preserves the period in `s0`, and calls the existing per-motor PWM callback. It introduces no threshold, gain, mapping or speed-limit change.

The generator rejects any of the following before publishing artifacts:

- A missing regular-file backup, a length other than 512 KiB, or a mismatch with the independently recorded readback SHA256.
- Any active-image difference from the exact OEM HEX, an unexpected motor-function signature, or an unidentified non-erased byte in the remaining part of flash sector 3.
- A non-erased 256-byte candidate area at `0x0800CA00` or assembler output different from the audited instructions.
- Any change outside the exact four-byte entry and 34-byte routine, or any failed Cortex-M4 instruction/ABI emulation.

The instruction fixture executes the actual OEM binary and the patched binary using privately installed Unicorn 2.1.4. It checks 2,304 cases across four motor callbacks and four FPSCR modes, including signed zeros, tiny normal and subnormal numbers, NaNs and infinities. Moving/nonzero paths must remain bit-for-bit equivalent, including motor state and floating-point results. Stack, callee-saved integer/VFP registers and the period argument are checked. Residual positive and negative PWM is reproduced for 2,000 ticks each, and eight fresh restarts are checked. Only the GPIO callback is intercepted; this does not verify physical PWM, braking distance, startup or hardware recovery.

With an independently verified real backup and its separately recorded SHA256, the offline command is:

```sh
PYTHONPATH=/path/to/private/unicorn python3 scripts/prepare_tank_oem_stop.py \
  --source-zip /private/RosRobotControllerLite_ros_250814.zip \
  --backup /private/full-512KiB-readback.bin \
  --expected-backup-sha256 SHA256_FROM_THE_INDEPENDENT_TWO_READ_RECEIPT \
  --tool-prefix /private/toolchain/usr/bin/arm-none-eabi- \
  --output /private/reviewed-candidate-NOT-FLASHED
```

The required input archive, toolchain, emulator package, backups and generated images remain outside Git. There is no emulation bypass. Existing output paths are not overwritten. The report identifies only sectors 1 and 3; both original sector images are retained alongside candidates, and all other bytes, including opaque configuration data, are preserved. Generating these files neither verifies their physical origin nor authorizes programming them. A verified device identity, two identical full live reads, option-byte/recovery review and attended hardware acceptance remain necessary before a separate deployment decision.
