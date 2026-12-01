/* src/critical_cell/controller.h */
#ifndef SOVEREIGN_CRITICAL_CONTROLLER_H
#define SOVEREIGN_CRITICAL_CONTROLLER_H

#include "sovereign_shm.h"

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Deterministic 1 ms (1,000,000 ns) Control Loop Timing Constants */
#define CRITICAL_TARGET_PERIOD_NS         1000000ULL  /* 1.0 ms */
#define CRITICAL_JITTER_MAX_NS            250000ULL   /* 0.25 ms normalized jitter ceiling */
#define CRITICAL_CENTRAL_TIMEOUT_NS       25000000ULL /* 25.0 ms Central Core liveness window */

/* Physical Plant & Thermal Model Constants */
#define PLANT_AMBIENT_TEMP_CELSIUS        36.0
#define PLANT_ACTUATOR_MAX_EFFORT         10.0
#define PLANT_INTEGRAL_CLAMP              6.0

/* Operator Fault-Injection Command Payload (/dev/sovereign/plant write endpoint) */
typedef struct plant_fault_command {
    uint64_t command_id;
    bool     thermal_fault_active;
    bool     load_fault_active;
    bool     manual_setpoint_active;
    double   injected_temp_celsius;
    double   injected_load_torque;
    double   manual_setpoint;
} plant_fault_command_t;

/* Cycle Period & Jitter Telemetry Accumulator (ClockCycles-derived) */
typedef struct controller_jitter_stats {
    uint64_t sample_count;
    uint64_t last_period_ns;
    uint64_t last_jitter_ns;
    uint64_t max_jitter_ns;
    double   sum_sq_jitter_ns2;
    double   rms_jitter_ns;
} controller_jitter_stats_t;

/* Complete Discrete-Time PID + Physical/Thermal Plant State */
typedef struct critical_controller_state {
    /* Actuator mechanical states */
    double setpoint;
    double position;
    double velocity;
    double control_output;
    double tracking_error;
    double prev_error;
    double integral_accum;
    double elapsed_time_sec;

    /* Thermal state-space states */
    double temp_celsius;
    double temp_gradient_c_per_s;

    /* Applied PID gains and governance provenance */
    double           active_kp;
    double           active_ki;
    double           active_kd;
    sovereign_mode_t observed_mode;
    bool             central_online;
    bool             safe_hold_fallback_active;

    /* Active FAULT_INJECTION_TEST state (Zero-Camouflage Law 2) */
    plant_fault_command_t active_fault;

    /* Hardware cycle jitter statistics */
    controller_jitter_stats_t jitter;
} critical_controller_state_t;

/* Initialize discrete-time PID controller and physical plant state */
void controller_init(
    critical_controller_state_t     *ctrl,
    const sovereign_safety_bounds_t *bounds);

/* Apply a newly received fault-injection or clear_fault command */
void controller_apply_fault_command(
    critical_controller_state_t *ctrl,
    const plant_fault_command_t *cmd);

/* Update ClockCycles-derived cycle period, max jitter, and RMS jitter metrics */
void controller_record_cycle_timing(
    critical_controller_state_t *ctrl,
    uint64_t                     cycle_actual_ns,
    uint64_t                     cycle_target_ns);

/*
 * Advance 1 ms discrete-time PID control law and physical/thermal plant state-space model.
 * Automatically enforces verified safe-hold fallback gains if Central Core reports
 * DETERMINISTIC_SAFE_HOLD or if governance_slot heartbeat is stale/offline.
 */
void controller_step(
    critical_controller_state_t          *ctrl,
    const sovereign_governance_payload_t *gov_snap,
    bool                                  gov_valid,
    uint64_t                              now_ns,
    uint64_t                              dt_ns,
    const sovereign_safety_bounds_t      *bounds);

/* Return true when any explicit FAULT_INJECTION_TEST scenario is active */
bool controller_is_fault_injected(const critical_controller_state_t *ctrl);

#ifdef __cplusplus
}
#endif

#endif /* SOVEREIGN_CRITICAL_CONTROLLER_H */
