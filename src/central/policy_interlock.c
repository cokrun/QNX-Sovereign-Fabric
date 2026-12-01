/* src/central/policy_interlock.c */
#include "policy_interlock.h"

#include <math.h>
#include <string.h>

void policy_interlock_load_fallback_policy(
    sovereign_control_policy_t      *policy,
    const sovereign_safety_bounds_t *bounds,
    sovereign_mode_t                 mode)
{
    if ((policy == NULL) || (bounds == NULL)) {
        return;
    }

    memset(policy, 0, sizeof(*policy));

    /* Verified normalized baseline weights: 0.30 + 0.20 + 0.20 + 0.30 = 1.0000 */
    policy->w_thermal   = 0.30;
    policy->w_memory    = 0.20;
    policy->w_cpu       = 0.20;
    policy->w_latency   = 0.30;
    policy->blend_alpha = SOVEREIGN_DEFAULT_BLEND_ALPHA;

    policy->kp = bounds->safe_hold_kp;
    policy->ki = bounds->safe_hold_ki;
    policy->kd = bounds->safe_hold_kd;

    switch (mode) {
    case SOVEREIGN_OPTIMAL:
        policy->noncritical_poll_interval_ns = INTERLOCK_POLL_OPTIMAL_NS;
        break;
    case PREEMPTIVE_BALANCING:
        policy->noncritical_poll_interval_ns = INTERLOCK_POLL_PREEMPTIVE_MIN_NS;
        break;
    case POLARITY_SHEDDING:
    case DETERMINISTIC_SAFE_HOLD:
    default:
        policy->noncritical_poll_interval_ns = INTERLOCK_POLL_SAFE_FALLBACK_NS;
        break;
    }

    if (policy->noncritical_poll_interval_ns < bounds->control_period_min_ns) {
        policy->noncritical_poll_interval_ns = bounds->control_period_min_ns;
    }
    if (policy->noncritical_poll_interval_ns > bounds->control_period_max_ns) {
        policy->noncritical_poll_interval_ns = bounds->control_period_max_ns;
    }

    policy->applied_proposal_id = 0ULL;
}

void policy_interlock_init(
    policy_interlock_state_t        *state,
    const sovereign_safety_bounds_t *bounds)
{
    if ((state == NULL) || (bounds == NULL)) {
        return;
    }

    memset(state, 0, sizeof(*state));
    state->active_mode    = SOVEREIGN_OPTIMAL;
    state->overrule_flags = SOVEREIGN_OVERRULE_NONE;
    policy_interlock_load_fallback_policy(&state->approved_policy, bounds, SOVEREIGN_OPTIMAL);
}

bool policy_interlock_validate_proposal(
    const sovereign_policy_proposal_t *proposal,
    const sovereign_safety_bounds_t   *bounds,
    uint32_t                          *out_flags)
{
    uint32_t flags = SOVEREIGN_OVERRULE_NONE;
    double   weight_sum;

    if ((proposal == NULL) || (bounds == NULL)) {
        if (out_flags != NULL) {
            *out_flags = SOVEREIGN_OVERRULE_NAN_OR_INF_DETECTED;
        }
        return false;
    }

    /* 1. Finite IEEE-754 floating-point sanity check */
    if (!isfinite(proposal->w_thermal) ||
        !isfinite(proposal->w_memory) ||
        !isfinite(proposal->w_cpu) ||
        !isfinite(proposal->w_latency) ||
        !isfinite(proposal->blend_alpha) ||
        !isfinite(proposal->kp) ||
        !isfinite(proposal->ki) ||
        !isfinite(proposal->kd) ||
        !isfinite(proposal->predicted_psi_critical) ||
        !isfinite(proposal->predicted_omega_global)) {
        flags |= SOVEREIGN_OVERRULE_NAN_OR_INF_DETECTED;
    }

    /* 2. Continuity Auditor rollback request check */
    if (proposal->rollback_requested != 0U) {
        flags |= SOVEREIGN_OVERRULE_AUDITOR_ROLLBACK;
    }

    /* 3. Physical PID gain & cycle period safety envelope check */
    if ((proposal->kp < bounds->kp_min) || (proposal->kp > bounds->kp_max) ||
        (proposal->ki < bounds->ki_min) || (proposal->ki > bounds->ki_max) ||
        (proposal->kd < bounds->kd_min) || (proposal->kd > bounds->kd_max) ||
        (proposal->recommended_poll_interval_ns < bounds->control_period_min_ns) ||
        (proposal->recommended_poll_interval_ns > bounds->control_period_max_ns)) {
        flags |= SOVEREIGN_OVERRULE_GAIN_OUT_OF_BOUNDS;
    }

    /* 4. Multi-variable weight bounds & normalization invariant (sum = 1.0 +/- 1e-4) */
    if ((proposal->w_thermal < bounds->weight_min) || (proposal->w_thermal > bounds->weight_max) ||
        (proposal->w_memory < bounds->weight_min) || (proposal->w_memory > bounds->weight_max) ||
        (proposal->w_cpu < bounds->weight_min) || (proposal->w_cpu > bounds->weight_max) ||
        (proposal->w_latency < bounds->weight_min) || (proposal->w_latency > bounds->weight_max) ||
        (proposal->blend_alpha < bounds->blend_alpha_min) ||
        (proposal->blend_alpha > bounds->blend_alpha_max)) {
        flags |= SOVEREIGN_OVERRULE_WEIGHT_INVALID;
    } else if ((flags & SOVEREIGN_OVERRULE_NAN_OR_INF_DETECTED) == 0U) {
        weight_sum = proposal->w_thermal +
                     proposal->w_memory +
                     proposal->w_cpu +
                     proposal->w_latency;
        if (fabs(weight_sum - 1.0) > bounds->weight_sum_tolerance) {
            flags |= SOVEREIGN_OVERRULE_WEIGHT_INVALID;
        }
    }

    if (out_flags != NULL) {
        *out_flags = flags;
    }
    return (flags == SOVEREIGN_OVERRULE_NONE);
}

static sovereign_mode_t evaluate_omega_mode_with_hysteresis(
    sovereign_mode_t current_mode,
    double           omega_global,
    bool             hard_thermal_breach,
    bool             lock_safe_hold)
{
    /* Immediate upward escalation on critical Omega_global or thermal cutoff */
    if (hard_thermal_breach || (omega_global >= SOVEREIGN_OMEGA_SAFE_HOLD_MIN) || lock_safe_hold) {
        return DETERMINISTIC_SAFE_HOLD;
    }

    /* Mode 3 recovery hysteresis: hold Mode 3 until Omega_global < 0.60 */
    if (current_mode == DETERMINISTIC_SAFE_HOLD) {
        if (omega_global >= SOVEREIGN_OMEGA_RECOVERY_MAX) {
            return DETERMINISTIC_SAFE_HOLD;
        }
        if (omega_global >= SOVEREIGN_OMEGA_PREEMPTIVE_MIN) {
            return PREEMPTIVE_BALANCING;
        }
        return SOVEREIGN_OPTIMAL;
    }

    /* Mode 2 (POLARITY_SHEDDING): enter >= 0.70, exit < 0.67 */
    if (omega_global >= SOVEREIGN_OMEGA_SHEDDING_MIN) {
        return POLARITY_SHEDDING;
    }
    if ((current_mode == POLARITY_SHEDDING) && (omega_global >= INTERLOCK_HYSTERESIS_SHEDDING_EXIT)) {
        return POLARITY_SHEDDING;
    }

    /* Mode 1 (PREEMPTIVE_BALANCING): enter >= 0.45, exit < 0.42 */
    if (omega_global >= SOVEREIGN_OMEGA_PREEMPTIVE_MIN) {
        return PREEMPTIVE_BALANCING;
    }
    if ((current_mode == PREEMPTIVE_BALANCING) &&
        (omega_global >= INTERLOCK_HYSTERESIS_PREEMPTIVE_EXIT)) {
        return PREEMPTIVE_BALANCING;
    }

    return SOVEREIGN_OPTIMAL;
}

void policy_interlock_step(
    policy_interlock_state_t        *state,
    const evaluator_snapshot_t      *eval_snap,
    const sovereign_safety_bounds_t *bounds)
{
    uint32_t     cycle_flags = SOVEREIGN_OVERRULE_NONE;
    double       omega;
    bool         cog_stalled_after_attach;
    const sovereign_policy_proposal_t *prop;
    bool         has_new_proposal;

    if ((state == NULL) || (eval_snap == NULL) || (bounds == NULL)) {
        return;
    }

    omega = eval_snap->omega_global;

    if (eval_snap->hard_thermal_breach) {
        cycle_flags |= SOVEREIGN_OVERRULE_THERMAL_HARD_LIMIT;
    }
    if (omega >= SOVEREIGN_OMEGA_SAFE_HOLD_MIN) {
        cycle_flags |= SOVEREIGN_OVERRULE_OMEGA_CRITICAL;
    }

    /* Detect torn/contended seqlock on Cognitive Cell slot */
    if (eval_snap->cognitive_state == EVALUATOR_CELL_SEQLOCK_CONTENDED) {
        cycle_flags |= SOVEREIGN_OVERRULE_AI_SEQLOCK_TORN;
    }

    /*
     * Law 4 Stalled/Crashed Cognitive Cell Interlock:
     * If Cognitive Cell previously attached and now misses its heartbeat window,
     * immediately latch Mode 3 Safe-Hold until it hot-recovers via HAM and Omega < 0.60.
     */
    cog_stalled_after_attach = eval_snap->cognitive_ever_seen &&
                               (eval_snap->cognitive_state == EVALUATOR_CELL_OFFLINE_STANDBY);
    if (cog_stalled_after_attach) {
        cycle_flags |= SOVEREIGN_OVERRULE_AI_HEARTBEAT_STALE;
        if (!state->ai_stall_latched) {
            state->ai_stall_latched = true;
            state->overrule_count  += 1ULL;
        }
    } else if (eval_snap->cognitive_state == EVALUATOR_CELL_ACTIVE) {
        state->ai_stall_latched = false;
    }

    /* Clear previous proposal fault latch once Omega < 0.60 and a new proposal arrives */
    prop             = &eval_snap->last_cognitive_payload.proposal;
    has_new_proposal = (eval_snap->cognitive_state == EVALUATOR_CELL_ACTIVE) &&
                       (prop->proposal_id != 0ULL) &&
                       (prop->proposal_id != state->last_seen_proposal_id);

    if (state->proposal_fault_latched &&
        (omega < SOVEREIGN_OMEGA_RECOVERY_MAX) &&
        has_new_proposal) {
        state->proposal_fault_latched = false;
    }

    /* Advance 4-mode state machine with hysteresis */
    state->active_mode = evaluate_omega_mode_with_hysteresis(
        state->active_mode,
        omega,
        eval_snap->hard_thermal_breach,
        state->ai_stall_latched || state->proposal_fault_latched);

    /*
     * Mode 2 (POLARITY_SHEDDING) & Mode 3 (DETERMINISTIC_SAFE_HOLD):
     * Reject incoming AI proposals and enforce verified deterministic fallback parameters.
     */
    if ((state->active_mode == DETERMINISTIC_SAFE_HOLD) ||
        (state->active_mode == POLARITY_SHEDDING)) {
        if (has_new_proposal) {
            uint32_t prop_flags = SOVEREIGN_OVERRULE_NONE;
            bool     prop_ok    = policy_interlock_validate_proposal(prop, bounds, &prop_flags);
            cycle_flags |= prop_flags;
            if (!prop_ok) {
                state->proposal_fault_latched = true;
                state->active_mode            = DETERMINISTIC_SAFE_HOLD;
            }
            state->last_seen_proposal_id = prop->proposal_id;
            state->overrule_count       += 1ULL;
        }
        policy_interlock_load_fallback_policy(
            &state->approved_policy,
            bounds,
            state->active_mode);
        state->overrule_flags = cycle_flags;
        return;
    }

    /*
     * Mode 0 (SOVEREIGN_OPTIMAL) & Mode 1 (PREEMPTIVE_BALANCING):
     * Validate new AI policy proposals against physical bounds and weight invariants.
     */
    if (has_new_proposal) {
        uint32_t prop_flags = SOVEREIGN_OVERRULE_NONE;
        bool     valid      = policy_interlock_validate_proposal(prop, bounds, &prop_flags);

        state->last_seen_proposal_id = prop->proposal_id;

        if (!valid) {
            /* Law 4: Immediate single-cycle overrule to Mode 3 Safe-Hold */
            cycle_flags                  |= prop_flags;
            state->proposal_fault_latched = true;
            state->overrule_count        += 1ULL;
            state->active_mode            = DETERMINISTIC_SAFE_HOLD;
            policy_interlock_load_fallback_policy(
                &state->approved_policy,
                bounds,
                DETERMINISTIC_SAFE_HOLD);
            state->overrule_flags = cycle_flags;
            return;
        }

        /* Proposal verified: commit adaptive gains and multi-variable weights */
        state->approved_policy.w_thermal           = prop->w_thermal;
        state->approved_policy.w_memory            = prop->w_memory;
        state->approved_policy.w_cpu               = prop->w_cpu;
        state->approved_policy.w_latency           = prop->w_latency;
        state->approved_policy.blend_alpha         = prop->blend_alpha;
        state->approved_policy.kp                  = prop->kp;
        state->approved_policy.ki                  = prop->ki;
        state->approved_policy.kd                  = prop->kd;
        state->approved_policy.applied_proposal_id = prop->proposal_id;

        if (state->active_mode == PREEMPTIVE_BALANCING) {
            uint64_t throttled_ns = prop->recommended_poll_interval_ns;
            if (throttled_ns < INTERLOCK_POLL_PREEMPTIVE_MIN_NS) {
                throttled_ns = INTERLOCK_POLL_PREEMPTIVE_MIN_NS;
            }
            if (throttled_ns > bounds->control_period_max_ns) {
                throttled_ns = bounds->control_period_max_ns;
            }
            state->approved_policy.noncritical_poll_interval_ns = throttled_ns;
        } else {
            state->approved_policy.noncritical_poll_interval_ns =
                prop->recommended_poll_interval_ns;
        }

        state->accepted_proposal_count += 1ULL;
    } else if (state->approved_policy.applied_proposal_id == 0ULL) {
        /* Keep baseline poll interval aligned with Mode 0 vs Mode 1 when running default policy */
        policy_interlock_load_fallback_policy(
            &state->approved_policy,
            bounds,
            state->active_mode);
    } else if ((state->active_mode == PREEMPTIVE_BALANCING) &&
               (state->approved_policy.noncritical_poll_interval_ns <
                INTERLOCK_POLL_PREEMPTIVE_MIN_NS)) {
        state->approved_policy.noncritical_poll_interval_ns = INTERLOCK_POLL_PREEMPTIVE_MIN_NS;
    }

    state->overrule_flags = cycle_flags;
}
