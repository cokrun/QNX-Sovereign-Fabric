/* src/central/evaluator.h */
#ifndef SOVEREIGN_CENTRAL_EVALUATOR_H
#define SOVEREIGN_CENTRAL_EVALUATOR_H

#include "sovereign_shm.h"

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Default Cell Criticality Weights (beta_k in Omega_global = max_k(beta_k * Psi_k)) */
#define EVALUATOR_BETA_CENTRAL           1.00
#define EVALUATOR_BETA_CRITICAL          1.00
#define EVALUATOR_BETA_COGNITIVE         0.75

/* Critical Cell Liveness Window (25 ms default for 1 ms control loop) */
#define EVALUATOR_CRITICAL_TIMEOUT_NS    25000000ULL

typedef enum evaluator_cell_state {
    EVALUATOR_CELL_ACTIVE           = 0,
    EVALUATOR_CELL_OFFLINE_STANDBY  = 1,
    EVALUATOR_CELL_SEQLOCK_CONTENDED = 2,
    EVALUATOR_CELL_STALE_TIMEOUT    = 3
} evaluator_cell_state_t;

typedef struct evaluator_config {
    double   beta_weights[SOVEREIGN_MAX_CELLS];
    uint64_t critical_timeout_ns;
} evaluator_config_t;

typedef struct evaluator_snapshot {
    sovereign_cell_stress_t        cells[SOVEREIGN_MAX_CELLS];
    double                         omega_global;
    evaluator_cell_state_t         critical_state;
    evaluator_cell_state_t         cognitive_state;
    bool                           critical_ever_seen;
    bool                           cognitive_ever_seen;
    bool                           hard_thermal_breach;
    sovereign_critical_payload_t   last_critical_payload;
    sovereign_cognitive_payload_t  last_cognitive_payload;
    uint64_t                       last_critical_seq;
    uint64_t                       last_cognitive_seq;
} evaluator_snapshot_t;

/* Initialize evaluator configuration and state snapshot with deterministic defaults */
void evaluator_init(evaluator_config_t *cfg, evaluator_snapshot_t *snap);

/* Human-readable cell liveness label (e.g. "ACTIVE", "OFFLINE_STANDBY") */
const char *evaluator_cell_state_name(evaluator_cell_state_t state);

/*
 * Normalize a single cell's 4 telemetry dimensions into [0.0, 1.0] and compute
 * its non-linear Minkowski continuity stress index Psi_k and weighted_psi.
 */
void evaluator_compute_cell_stress(
    const sovereign_raw_telemetry_t  *raw,
    const sovereign_safety_bounds_t  *bounds,
    const sovereign_control_policy_t *policy,
    double                            beta_k,
    sovereign_cell_stress_t          *out_stress);

/*
 * Execute a full lock-free multi-variable evaluation pass across Zone 0 (Central),
 * Zone 1 (Critical Cell), and Zone 2-3 (Cognitive Cell), computing Psi_k for each
 * cell and Omega_global = max_k(beta_k * Psi_k).
 *
 * Offline/stale Cognitive Cell handling:
 *   If cognitive_slot has not updated within bounds->cognitive_heartbeat_timeout_ns,
 *   marks cognitive_state = EVALUATOR_CELL_OFFLINE_STANDBY without inflating Omega_global
 *   and without blocking Core 0.
 */
void evaluator_step(
    const sovereign_shm_t            *shm,
    const sovereign_raw_telemetry_t  *central_raw,
    const sovereign_control_policy_t *active_policy,
    const evaluator_config_t         *cfg,
    uint64_t                          now_ns,
    evaluator_snapshot_t             *io_snap);

#ifdef __cplusplus
}
#endif

#endif /* SOVEREIGN_CENTRAL_EVALUATOR_H */
