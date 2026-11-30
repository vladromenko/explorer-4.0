/* Host-only execution of the original and patched manufacturer functions. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "encoder_motor.h"
#include "motors_param.h"

void patched_control(EncoderMotorObjectTypeDef *, float);
static int observed_pwm;
static unsigned rest_cases, unchanged_cases, moving_zero_cases, restart_cases;

static void observe_pwm(EncoderMotorObjectTypeDef *motor, int pwm)
{
    (void)motor;
    observed_pwm = pwm;
}

static EncoderMotorObjectTypeDef motor_state(int index, int pulse, float rps, float target)
{
    EncoderMotorObjectTypeDef motor;
    memset(&motor, 0, sizeof motor);
    encoder_motor_object_init(&motor);
    motor.ticks_per_circle = MOTOR_JGB37_TICKS_PER_CIRCLE;
    motor.rps_limit = MOTOR_JGB37_RPS_LIMIT;
    motor.pid_controller.kp = MOTOR_JGB37_PID_KP;
    motor.pid_controller.ki = MOTOR_JGB37_PID_KI;
    motor.pid_controller.kd = MOTOR_JGB37_PID_KD;
    motor.set_pulse = observe_pwm;
    motor.counter = 777 + index;
    motor.current_pulse = pulse;
    motor.rps = rps;
    motor.pid_controller.set_point = target;
    return motor;
}

static void stopped_residual_and_restart(int index, float target)
{
    const int pulses[] = {345, -456, 567, -678};
    EncoderMotorObjectTypeDef original = motor_state(index, pulses[index], 0, target);
    EncoderMotorObjectTypeDef fixed, fresh = motor_state(index, 0, 0, 0);
    memcpy(&fixed, &original, sizeof fixed);
    for (int tick = 0; tick < 2000; ++tick) {
        encoder_motor_control(&original, .01f);
        assert(observed_pwm == pulses[index]);
        patched_control(&fixed, .01f);
        assert(observed_pwm == 0 && fixed.current_pulse == 0);
    }
    assert(fixed.pid_controller.previous_0_err == 0 && fixed.pid_controller.previous_1_err == 0);
    assert(fixed.pid_controller.output == 0 && fixed.counter == 777 + index);
    assert(fixed.pid_controller.kp == MOTOR_JGB37_PID_KP && fixed.pid_controller.ki == MOTOR_JGB37_PID_KI);
    assert(fixed.pid_controller.kd == MOTOR_JGB37_PID_KD && fixed.rps_limit == MOTOR_JGB37_RPS_LIMIT);
    assert(fixed.ticks_per_circle == MOTOR_JGB37_TICKS_PER_CIRCLE);
    encoder_motor_set_speed(&fresh, .3f);
    encoder_motor_set_speed(&fixed, .3f);
    encoder_motor_control(&fresh, .01f);
    const int fresh_pwm = observed_pwm;
    patched_control(&fixed, .01f);
    assert(observed_pwm == fresh_pwm && fixed.current_pulse == fresh.current_pulse);
    assert(memcmp(&fixed.pid_controller, &fresh.pid_controller, sizeof fresh.pid_controller) == 0);
    ++rest_cases;
    ++restart_cases;
}

static void preserve_original_control(int index, int pulse, float rps, float target)
{
    EncoderMotorObjectTypeDef original = motor_state(index, pulse, rps, target), fixed;
    original.pid_controller.previous_0_err = .1f;
    original.pid_controller.previous_1_err = -.2f;
    memcpy(&fixed, &original, sizeof fixed);
    for (int tick = 0; tick < 50; ++tick) {
        encoder_motor_control(&original, .01f);
        const int expected_pwm = observed_pwm;
        patched_control(&fixed, .01f);
        assert(observed_pwm == expected_pwm);
        assert(memcmp(&original, &fixed, sizeof fixed) == 0);
    }
    ++unchanged_cases;
    if (target == 0) ++moving_zero_cases;
}

static void clear_history_and_signed_rest(int index, float actual)
{
    EncoderMotorObjectTypeDef motor = motor_state(index, 499, actual, -0.0f);
    motor.pid_controller.previous_0_err = .7f;
    motor.pid_controller.previous_1_err = -.4f;
    motor.pid_controller.output = 800;
    patched_control(&motor, .01f);
    assert(observed_pwm == 0 && motor.current_pulse == 0);
    assert(motor.pid_controller.previous_0_err == 0 && motor.pid_controller.previous_1_err == 0);
    assert(motor.pid_controller.output == 0);
    ++rest_cases;
}

int main(void)
{
    const int pulses[] = {-900, -300, 0, 300, 900};
    const float speeds[] = {-.7f, -.02f, -1e-30f, 0, 1e-30f, .02f, .7f};
    const float targets[] = {-.8f, -.05f, 0, .05f, .8f};
    for (int motor = 0; motor < 4; ++motor) {
        stopped_residual_and_restart(motor, 0.0f);
        stopped_residual_and_restart(motor, -0.0f);
        clear_history_and_signed_rest(motor, 0.0f);
        clear_history_and_signed_rest(motor, -0.0f);
        for (int p = 0; p < 5; ++p)
            for (int r = 0; r < 7; ++r)
                for (int t = 0; t < 5; ++t)
                    if (targets[t] != 0 || speeds[r] != 0)
                        preserve_original_control(motor, pulses[p], speeds[r], targets[t]);
    }
    printf("{\"status\":\"PASS_OFFLINE_PRODUCTION_FUNCTIONS\",\"rest_cases\":%u,"
           "\"unchanged_cases\":%u,\"moving_zero_cases\":%u,\"restart_cases\":%u,"
           "\"hardware_opened\":false,\"firmware_flashed\":false}\n",
           rest_cases, unchanged_cases, moving_zero_cases, restart_cases);
    return 0;
}
