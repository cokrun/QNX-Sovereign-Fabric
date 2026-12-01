/* src/critical_cell/controller.c */
#include "controller.h"

#include <math.h>
#include <string.h>

#define PI_CONST                    3.14159265358979323846
#define REF_TRAJECTORY_FREQ_HZ      0.50
#define REF_TRAJECTORY_BASE         1.00
#define REF_TRAJECTORY_AMPLITUDE    0.35

/* Second-Order Actuator & Thermal Plant Physical Parameters */
#define PLANT_MOTOR_TORQUE_GAIN     4.20
#define PLANT_VISCOUS_DAMPING       1.85
#define PLANT_ROTOR_INERTIA         0.08
#define PLANT_NOMINAL_LOAD_TORQUE   0.12
#define PLANT_JOULE_HEATING_COEFF   0.14
#define PLANT_PASSIVE_COOLING_COEFF 0.18
#define PLANT_FAULT_THERMAL_TAU_SEC 0.25

static double clamp_range(double val, double lo, double hi)
{
    if (!isfinite(val)) {
        return lo;
    }
    if (val < lo) {
        return lo;
    }
    if (val > hi) {
        return hi;
    }
    return val;
}

static uint64_t abs_diff_u64(uint64_t a, uint64_t b)
{
    return (a >= b) ? (a - b) : (b - a);
}

void controller_init(
    critical_controller_state_t     *ctrl,
    const sovereign_safety_bounds_t *bounds)
{
    if (ctrl == NULL) {
        return;
    }

    memset(ctrl, 0, sizeof(*ctrl));
    ctrl->setpoint              = REF_TRAJECTORY_BASE;
    ctrl->position              = REF_TRAJECTORY_BASE;
    ctrl->velocity              = 0.0;
    ctrl->temp_celsius          = PLANT_AMBIENT_TEMP_CELSIUS;
    ctrl->temp_gradient_c_per_s = 0.0;
    ctrl->observed_mode         = SOVEREIGN_OPTIMAL;
    ctrl->central_online        = false;

    if (bounds != NULL) {
        ctrl->active_kp = bounds->safe_hold_kp;
        ctrl->active_ki = bounds->safe_hold_ki;
        ctrl->active_kd = bounds->safe_hold_kd;
    } else {
        ctrl->active_kp = 1.25;
        ctrl->active_ki = 0.15;
        ctrl->active_kd = 0.05;
    }
    ctrl->safe_hold_fallback_active = true;
    ctrl->jitter.last_period_ns     = CRITICAL_TARGET_PERIOD_NS;
}

void controller_apply_fault_command(
    critical_controller_state_t *ctrl,
    const plant_fault_command_t *cmd)
{
    if ((ctrl == NULL) || (cmd == NULL)) {
        return;
    }

    ctrl->active_fault = *cmd;
    if (ctrl->active_fault.thermal_fault_active) {
        ctrl->active_fault.injected_temp_celsius = clamp_range(
            ctrl->active_fault.injected_temp_celsius,
            0.0,
            150.0);
    }
    if (ctrl->active_fault.load_fault_active) {
        ctrl->active_fault.injected_load_torque = clamp_range(
            ctrl->active_fault.injected_load_torque,
            0.0,
            10.0);
    }
    if (ctrl->active_fault.manual_setpoint_active) {
        ctrl->active_fault.manual_setpoint = clamp_range(
            ctrl->active_fault.manual_setpoint,
            -10.0,
            10.0);
    }
}

void controller_record_cycle_timing(
    critical_controller_state_t *ctrl,
    uint64_t                     cycle_actual_ns,
    uint64_t                     cycle_target_ns)
{
    uint64_t jitter_ns;
    double   jitter_f;

    if (ctrl == NULL) {
        return;
    }

    jitter_ns = abs_diff_u64(cycle_actual_ns, cycle_target_ns);
    jitter_f  = (double)jitter_ns;

    ctrl->jitter.sample_count      += 1ULL;
    ctrl->jitter.last_period_ns     = cycle_actual_ns;
    ctrl->jitter.last_jitter_ns     = jitter_ns;
    if (jitter_ns > ctrl->jitter.max_jitter_ns) {
        ctrl->jitter.max_jitter_ns = jitter_ns;
    }
    ctrl->jitter.sum_sq_jitter_ns2 += (jitter_f * jitter_f);
    ctrl->jitter.rms_jitter_ns      = sqrt(
        ctrl->jitter.sum_sq_jitter_ns2 / (double)ctrl->jitter.sample_count);
}

bool controller_is_fault_injected(const critical_controller_state_t *ctrl)
{
    if (ctrl == NULL) {
        return false;
    }
    return ctrl->active_fault.thermal_fault_active || ctrl->active_fault.load_fault_active;
}

void controller_step(
    critical_controller_state_t          *ctrl,
    const sovereign_governance_payload_t *gov_snap,
    bool                                  gov_valid,
    uint64_t                              now_ns,
    uint64_t                              dt_ns,
    const sovereign_safety_bounds_t      *bounds)
{
    double   dt_sec;
    bool     central_fresh = false;
    double   error;
    double   derivative;
    double   raw_u;
    double   external_load;
    double   accel;
    double   joule_heating;
    double   passive_cooling;
    double   dtemp_dt;

    if ((ctrl == NULL) || (bounds == NULL)) {
        return;
    }

    /* Bound integration step around nominal 1 ms to preserve numerical stability */
    dt_sec = clamp_range((double)dt_ns * 1e-9, 0.0001, 0.0200);
    ctrl->elapsed_time_sec += dt_sec;

    /*
     * 1. Resolve Active PID Gains from Central Core Governance Slot:
     *    Switch immediately to verified safe-hold fallback gains if Central Core is
     *    offline/stale or reports DETERMINISTIC_SAFE_HOLD.
     */
    if (gov_valid && (gov_snap != NULL) && (gov_snap->evaluation_count > 0ULL)) {
        uint64_t gov_age_ns = (now_ns >= gov_snap->last_eval_timestamp_ns)
                                  ? (now_ns - gov_snap->last_eval_timestamp_ns)
                                  : 0ULL;
        central_fresh = (gov_age_ns <= CRITICAL_CENTRAL_TIMEOUT_NS);
    }

    ctrl->central_online = central_fresh;

    if (!central_fresh) {
        ctrl->observed_mode             = DETERMINISTIC_SAFE_HOLD;
        ctrl->safe_hold_fallback_active = true;
        ctrl->active_kp                 = bounds->safe_hold_kp;
        ctrl->active_ki                 = bounds->safe_hold_ki;
        ctrl->active_kd                 = bounds->safe_hold_kd;
    } else {
        ctrl->observed_mode = (sovereign_mode_t)gov_snap->active_mode;
        if (ctrl->observed_mode == DETERMINISTIC_SAFE_HOLD) {
            ctrl->safe_hold_fallback_active = true;
            ctrl->active_kp                 = bounds->safe_hold_kp;
            ctrl->active_ki                 = bounds->safe_hold_ki;
            ctrl->active_kd                 = bounds->safe_hold_kd;
        } else {
            ctrl->safe_hold_fallback_active = false;
            ctrl->active_kp = clamp_range(
                gov_snap->approved_policy.kp,
                bounds->kp_min,
                bounds->kp_max);
            ctrl->active_ki = clamp_range(
                gov_snap->approved_policy.ki,
                bounds->ki_min,
                bounds->ki_max);
            ctrl->active_kd = clamp_range(
                gov_snap->approved_policy.kd,
                bounds->kd_min,
                bounds->kd_max);
        }
    }

    /*
     * 2. Compute Deterministic Reference Trajectory (Zero PRNG)
     */
    if (ctrl->active_fault.manual_setpoint_active) {
        ctrl->setpoint = ctrl->active_fault.manual_setpoint;
    } else if (ctrl->safe_hold_fallback_active) {
        /* Hold stationary neutral posture in DETERMINISTIC_SAFE_HOLD */
        ctrl->setpoint = REF_TRAJECTORY_BASE;
    } else {
        ctrl->setpoint = REF_TRAJECTORY_BASE +
                         (REF_TRAJECTORY_AMPLITUDE *
                          sin(2.0 * PI_CONST * REF_TRAJECTORY_FREQ_HZ * ctrl->elapsed_time_sec));
    }

    /*
     * 3. Discrete-Time PID Control Law with Anti-Windup Clamping
     */
    error      = ctrl->setpoint - ctrl->position;
    derivative = (error - ctrl->prev_error) / dt_sec;

    ctrl->integral_accum = clamp_range(
        ctrl->integral_accum + (error * dt_sec),
        -PLANT_INTEGRAL_CLAMP,
        PLANT_INTEGRAL_CLAMP);

    raw_u = (ctrl->active_kp * error) +
            (ctrl->active_ki * ctrl->integral_accum) +
            (ctrl->active_kd * derivative);

    ctrl->control_output = clamp_range(raw_u, -PLANT_ACTUATOR_MAX_EFFORT, PLANT_ACTUATOR_MAX_EFFORT);
    ctrl->tracking_error = error;
    ctrl->prev_error     = error;

    /*
     * 4. Symplectic Semi-Implicit Euler Actuator Plant Integration
     */
    external_load = PLANT_NOMINAL_LOAD_TORQUE +
                    (ctrl->active_fault.load_fault_active
                         ? ctrl->active_fault.injected_load_torque
                         : 0.0);

    accel = ((PLANT_MOTOR_TORQUE_GAIN * ctrl->control_output) -
             (PLANT_VISCOUS_DAMPING * ctrl->velocity) -
             external_load) /
            PLANT_ROTOR_INERTIA;

    ctrl->velocity = clamp_range(ctrl->velocity + (accel * dt_sec), -50.0, 50.0);
    ctrl->position = clamp_range(ctrl->position + (ctrl->velocity * dt_sec), -20.0, 20.0);

    /*
     * 5. Deterministic Thermal Balance Model (dT/dt = P_dissipation - P_cooling + Fault)
     */
    joule_heating = PLANT_JOULE_HEATING_COEFF *
                    ((ctrl->control_output * ctrl->control_output) +
                     (6.0 * external_load * external_load));
    passive_cooling = PLANT_PASSIVE_COOLING_COEFF *
                      (ctrl->temp_celsius - PLANT_AMBIENT_TEMP_CELSIUS);

    dtemp_dt = joule_heating - passive_cooling;

    if (ctrl->active_fault.thermal_fault_active) {
        dtemp_dt += (ctrl->active_fault.injected_temp_celsius - ctrl->temp_celsius) /
                    PLANT_FAULT_THERMAL_TAU_SEC;
    }

    ctrl->temp_gradient_c_per_s = clamp_range(dtemp_dt, -50.0, 100.0);
    ctrl->temp_celsius          = clamp_range(
        ctrl->temp_celsius + (ctrl->temp_gradient_c_per_s * dt_sec),
        0.0,
        150.0);
}
