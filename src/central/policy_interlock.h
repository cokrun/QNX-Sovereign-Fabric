/* src/central/policy_interlock.h */
#ifndef SOVEREIGN_CENTRAL_POLICY_INTERLOCK_H
#define SOVEREIGN_CENTRAL_POLICY_INTERLOCK_H

#include "evaluator.h"
#include "sovereign_shm.h"

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Downward Hysteresis Margins to Prevent Mode Boundary Chatter */
#define INTERLOCK_HYSTERESIS_PREEMPTIVE_EXIT  0.42
#define INTERLOCK_HYSTERESIS_SHEDDING_EXIT    0.67

/* Deterministic Poll Intervals Across Operating Modes */
#define INTERLOCK_POLL_OPTIMAL_NS             1000000ULL  /* 1.0 ms */
#define INTERLOCK_POLL_PREEMPTIVE_MIN_NS      5000000ULL  /* 5.0 ms */
#define INTERLOCK_POLL_SAFE_FALLBACK_NS       10000000ULL /* 10.0 ms */

typedef struct policy_interlock_state {
    sovereign_mode_t           active_mode;
    uint32_t                   overrule_flags;
    uint64_t                   overrule_count;
    uint64_t                   accepted_proposal_count;
    uint64_t                   last_seen_proposal_id;
    bool                       ai_stall_latched;
    bool                       proposal_fault_latched;
    sovereign_control_policy_t approved_policy;
} policy_interlock_state_t;

/* Initialize interlock state and verified deterministic baseline policy */
void policy_interlock_init(
    policy_interlock_state_t        *state,
    const sovereign_safety_bounds_t *bounds);

/* Populate verified deterministic fallback control & weight parameters */
void policy_interlock_load_fallback_policy(
    sovereign_control_policy_t      *policy,
    const sovereign_safety_bounds_t *bounds,
    sovereign_mode_t                 mode);

/*
 * Validate an asynchronous Cognitive Cell policy proposal against physical
 * safety envelopes and weight normalization invariants (sum(w_i) = 1.0 +/- 1e-4).
 * Returns true if strictly valid; returns false and populates out_flags on violation.
 */
bool policy_interlock_validate_proposal(
    const sovereign_policy_proposal_t *proposal,
    const sovereign_safety_bounds_t   *bounds,
    uint32_t                          *out_flags);

/*
 * Advance the 4-Mode Continuous State Machine with hysteresis and execute the
 * Post-AI Deterministic Overrule Interlock in single-cycle deterministic time.
 */
void policy_interlock_step(
    policy_interlock_state_t        *state,
    const evaluator_snapshot_t      *eval_snap,
    const sovereign_safety_bounds_t *bounds);

#ifdef __cplusplus
}
#endif

#endif /* SOVEREIGN_CENTRAL_POLICY_INTERLOCK_H */
