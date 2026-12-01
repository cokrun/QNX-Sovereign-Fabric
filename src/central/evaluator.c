/* src/central/evaluator.c */
#include "evaluator.h"

#include <math.h>
#include <string.h>

static double clamp_unit(double value)
{
    if (!isfinite(value)) {
        return 1.0;
    }
    if (value < 0.0) {
        return 0.0;
    }
    if (value > 1.0) {
        return 1.0;
    }
    return value;
}

static uint64_t abs_diff_u64(uint64_t a, uint64_t b)
{
    return (a >= b) ? (a - b) : (b - a);
}

void evaluator_init(evaluator_config_t *cfg, evaluator_snapshot_t *snap)
{
    if (cfg != NULL) {
        memset(cfg, 0, sizeof(*cfg));
        cfg->beta_weights[SOVEREIGN_CELL_CENTRAL]   = EVALUATOR_BETA_CENTRAL;
        cfg->beta_weights[SOVEREIGN_CELL_CRITICAL]  = EVALUATOR_BETA_CRITICAL;
        cfg->beta_weights[SOVEREIGN_CELL_COGNITIVE] = EVALUATOR_BETA_COGNITIVE;
        cfg->critical_timeout_ns                    = EVALUATOR_CRITICAL_TIMEOUT_NS;
    }

    if (snap != NULL) {
        memset(snap, 0, sizeof(*snap));
        snap->critical_state  = EVALUATOR_CELL_OFFLINE_STANDBY;
        snap->cognitive_state = EVALUATOR_CELL_OFFLINE_STANDBY;
    }
}

const char *evaluator_cell_state_name(evaluator_cell_state_t state)
{
    switch (state) {
    case EVALUATOR_CELL_ACTIVE:
        return "ACTIVE";
    case EVALUATOR_CELL_OFFLINE_STANDBY:
        return "OFFLINE_STANDBY";
    case EVALUATOR_CELL_SEQLOCK_CONTENDED:
        return "SEQLOCK_CONTENDED";
    case EVALUATOR_CELL_STALE_TIMEOUT:
        return "STALE_TIMEOUT";
    default:
        return "UNKNOWN_CELL_STATE";
    }
}

void evaluator_compute_cell_stress(
    const sovereign_raw_telemetry_t  *raw,
    const sovereign_safety_bounds_t  *bounds,
    const sovereign_control_policy_t *policy,
    double                            beta_k,
    sovereign_cell_stress_t          *out_stress)
{
    double temp_span;
    double temp_base_term;
    double temp_slope_term;
    double i_t;
    double i_m;
    double i_c;
    double i_l;
    double p_exp;
    double alpha;
    double linear_sum;
    double lp_sum;
    double lp_norm;
    double psi_raw;

    if ((raw == NULL) || (bounds == NULL) || (policy == NULL) || (out_stress == NULL)) {
        return;
    }

    memset(out_stress, 0, sizeof(*out_stress));

    /*
     * 1. Thermal & Thermal-Gradient Index (I_T,k):
     *    clamp((T_k - T_base)/(T_max - T_base) + gamma_T * max(0, dT_k/dt), 0, 1)
     */
    temp_span = bounds->temp_max_celsius - bounds->temp_base_celsius;
    if (temp_span > 1e-6) {
        temp_base_term = (raw->temp_celsius - bounds->temp_base_celsius) / temp_span;
    } else {
        temp_base_term = (raw->temp_celsius >= bounds->temp_max_celsius) ? 1.0 : 0.0;
    }
    temp_slope_term = bounds->gamma_thermal_slope * fmax(0.0, raw->temp_gradient_c_per_s);
    i_t             = clamp_unit(temp_base_term + temp_slope_term);

    /*
     * 2. RAM Pressure Index (I_M,k):
     *    M_used,k / M_quota,k
     */
    if (raw->mem_quota_bytes > 0ULL) {
        i_m = clamp_unit((double)raw->mem_used_bytes / (double)raw->mem_quota_bytes);
    } else {
        i_m = (raw->mem_used_bytes == 0ULL) ? 0.0 : 1.0;
    }

    /*
     * 3. Polarized CPU Saturation Index (I_C,k):
     *    U_cpu,k / 100.0
     */
    i_c = clamp_unit(raw->cpu_utilization_pct / 100.0);

    /*
     * 4. Cycle Jitter / Latency Deviation Index (I_L,k):
     *    clamp(|dt_actual,k - dt_target,k| / J_max,k, 0, 1)
     */
    if (raw->jitter_max_ns > 0ULL) {
        uint64_t jitter_ns = abs_diff_u64(raw->cycle_actual_ns, raw->cycle_target_ns);
        i_l = clamp_unit((double)jitter_ns / (double)raw->jitter_max_ns);
    } else {
        i_l = 0.0;
    }

    out_stress->norm.i_thermal = i_t;
    out_stress->norm.i_memory  = i_m;
    out_stress->norm.i_cpu     = i_c;
    out_stress->norm.i_latency = i_l;

    /*
     * Non-Linear Continuity Stress Index (Psi_k):
     *   Psi_k = alpha * (w_T*I_T + w_M*I_M + w_C*I_C + w_L*I_L)
     *         + (1 - alpha) * (I_T^p + I_M^p + I_C^p + I_L^p)^(1/p)
     */
    p_exp = (isfinite(bounds->minkowski_p) && (bounds->minkowski_p >= 1.0))
                ? bounds->minkowski_p
                : SOVEREIGN_DEFAULT_MINKOWSKI_P;
    alpha = clamp_unit(policy->blend_alpha);

    linear_sum = (policy->w_thermal * i_t) +
                 (policy->w_memory * i_m) +
                 (policy->w_cpu * i_c) +
                 (policy->w_latency * i_l);

    lp_sum  = pow(i_t, p_exp) + pow(i_m, p_exp) + pow(i_c, p_exp) + pow(i_l, p_exp);
    lp_norm = pow(fmax(0.0, lp_sum), 1.0 / p_exp);

    psi_raw = (alpha * linear_sum) + ((1.0 - alpha) * lp_norm);

    out_stress->weighted_linear_sum = clamp_unit(linear_sum);
    out_stress->minkowski_lp_norm   = isfinite(lp_norm) ? lp_norm : 1.0;
    out_stress->psi_k               = clamp_unit(psi_raw);
    out_stress->criticality_beta    = fmax(0.0, beta_k);
    out_stress->weighted_psi        = clamp_unit(out_stress->criticality_beta * out_stress->psi_k);
}

void evaluator_step(
    const sovereign_shm_t            *shm,
    const sovereign_raw_telemetry_t  *central_raw,
    const sovereign_control_policy_t *active_policy,
    const evaluator_config_t         *cfg,
    uint64_t                          now_ns,
    evaluator_snapshot_t             *io_snap)
{
    const sovereign_safety_bounds_t *bounds;
    sovereign_critical_payload_t     crit_local;
    sovereign_cognitive_payload_t    cog_local;
    uint64_t                         crit_seq = 0ULL;
    uint64_t                         cog_seq  = 0ULL;
    bool                             crit_read_ok;
    bool                             cog_read_ok;
    double                           omega = 0.0;

    if ((shm == NULL) || (central_raw == NULL) || (active_policy == NULL) ||
        (cfg == NULL) || (io_snap == NULL)) {
        return;
    }

    bounds = &shm->header.safety_bounds;
    io_snap->hard_thermal_breach = false;

    /*
     * Cell 0: Zone 0 Central Core (always local and authoritative)
     */
    evaluator_compute_cell_stress(
        central_raw,
        bounds,
        active_policy,
        cfg->beta_weights[SOVEREIGN_CELL_CENTRAL],
        &io_snap->cells[SOVEREIGN_CELL_CENTRAL]);
    omega = fmax(omega, io_snap->cells[SOVEREIGN_CELL_CENTRAL].weighted_psi);

    if (central_raw->temp_celsius >= bounds->temp_hard_cutoff_celsius) {
        io_snap->hard_thermal_breach = true;
    }

    /*
     * Cell 1: Zone 1 Critical Cell (Core 1 lock-free snapshot)
     */
    memset(&crit_local, 0, sizeof(crit_local));
    crit_read_ok = sovereign_seqlock_read_bounded(
        &shm->critical_slot.seq,
        &shm->critical_slot.data,
        &crit_local,
        sizeof(crit_local),
        &crit_seq);

    if (!crit_read_ok) {
        io_snap->critical_state = EVALUATOR_CELL_SEQLOCK_CONTENDED;
        if (io_snap->critical_ever_seen) {
            evaluator_compute_cell_stress(
                &io_snap->last_critical_payload.telemetry,
                bounds,
                active_policy,
                cfg->beta_weights[SOVEREIGN_CELL_CRITICAL],
                &io_snap->cells[SOVEREIGN_CELL_CRITICAL]);
            omega = fmax(omega, io_snap->cells[SOVEREIGN_CELL_CRITICAL].weighted_psi);
        }
    } else if ((crit_seq == 0ULL) ||
               ((crit_local.telemetry.status_flags & SOVEREIGN_FLAG_CELL_ALIVE) == 0U)) {
        if (!io_snap->critical_ever_seen) {
            io_snap->critical_state = EVALUATOR_CELL_OFFLINE_STANDBY;
            memset(&io_snap->cells[SOVEREIGN_CELL_CRITICAL], 0, sizeof(sovereign_cell_stress_t));
        } else {
            /* Previously active Critical Cell stopped signaling alive: saturate stress */
            io_snap->critical_state = EVALUATOR_CELL_STALE_TIMEOUT;
            io_snap->cells[SOVEREIGN_CELL_CRITICAL].norm.i_latency   = 1.0;
            io_snap->cells[SOVEREIGN_CELL_CRITICAL].psi_k            = 1.0;
            io_snap->cells[SOVEREIGN_CELL_CRITICAL].criticality_beta =
                cfg->beta_weights[SOVEREIGN_CELL_CRITICAL];
            io_snap->cells[SOVEREIGN_CELL_CRITICAL].weighted_psi     =
                clamp_unit(cfg->beta_weights[SOVEREIGN_CELL_CRITICAL]);
            omega = fmax(omega, io_snap->cells[SOVEREIGN_CELL_CRITICAL].weighted_psi);
        }
    } else {
        uint64_t crit_age_ns = (now_ns >= crit_local.telemetry.timestamp_ns)
                                   ? (now_ns - crit_local.telemetry.timestamp_ns)
                                   : 0ULL;

        io_snap->critical_ever_seen    = true;
        io_snap->last_critical_payload = crit_local;
        io_snap->last_critical_seq     = crit_seq;

        if (crit_local.telemetry.temp_celsius >= bounds->temp_hard_cutoff_celsius) {
            io_snap->hard_thermal_breach = true;
        }

        if ((cfg->critical_timeout_ns > 0ULL) && (crit_age_ns > cfg->critical_timeout_ns)) {
            sovereign_raw_telemetry_t degraded_raw = crit_local.telemetry;
            degraded_raw.cycle_actual_ns =
                degraded_raw.cycle_target_ns + degraded_raw.jitter_max_ns;
            io_snap->critical_state = EVALUATOR_CELL_STALE_TIMEOUT;
            evaluator_compute_cell_stress(
                &degraded_raw,
                bounds,
                active_policy,
                cfg->beta_weights[SOVEREIGN_CELL_CRITICAL],
                &io_snap->cells[SOVEREIGN_CELL_CRITICAL]);
        } else {
            io_snap->critical_state = EVALUATOR_CELL_ACTIVE;
            evaluator_compute_cell_stress(
                &crit_local.telemetry,
                bounds,
                active_policy,
                cfg->beta_weights[SOVEREIGN_CELL_CRITICAL],
                &io_snap->cells[SOVEREIGN_CELL_CRITICAL]);
        }
        omega = fmax(omega, io_snap->cells[SOVEREIGN_CELL_CRITICAL].weighted_psi);
    }

    /*
     * Cell 2: Zone 2-3 Cognitive Python Cell (Cores 2-3 non-blocking read)
     * Stale/offline Cognitive Cell is marked OFFLINE_STANDBY without inflating Omega_global.
     */
    memset(&cog_local, 0, sizeof(cog_local));
    cog_read_ok = sovereign_seqlock_read_bounded(
        &shm->cognitive_slot.seq,
        &shm->cognitive_slot.data,
        &cog_local,
        sizeof(cog_local),
        &cog_seq);

    if (!cog_read_ok) {
        io_snap->cognitive_state = EVALUATOR_CELL_SEQLOCK_CONTENDED;
        memset(&io_snap->cells[SOVEREIGN_CELL_COGNITIVE], 0, sizeof(sovereign_cell_stress_t));
        io_snap->cells[SOVEREIGN_CELL_COGNITIVE].criticality_beta =
            cfg->beta_weights[SOVEREIGN_CELL_COGNITIVE];
    } else {
        uint64_t hb_ts      = (cog_local.heartbeat_ns > 0ULL)
                                  ? cog_local.heartbeat_ns
                                  : cog_local.telemetry.timestamp_ns;
        uint64_t cog_age_ns = (now_ns >= hb_ts) ? (now_ns - hb_ts) : 0ULL;
        bool     cog_alive  = (cog_seq > 0ULL) &&
                              ((cog_local.telemetry.status_flags & SOVEREIGN_FLAG_CELL_ALIVE) != 0U) &&
                              (hb_ts > 0ULL) &&
                              (cog_age_ns <= bounds->cognitive_heartbeat_timeout_ns);

        if (!cog_alive) {
            io_snap->cognitive_state = EVALUATOR_CELL_OFFLINE_STANDBY;
            memset(&io_snap->cells[SOVEREIGN_CELL_COGNITIVE], 0, sizeof(sovereign_cell_stress_t));
            io_snap->cells[SOVEREIGN_CELL_COGNITIVE].criticality_beta =
                cfg->beta_weights[SOVEREIGN_CELL_COGNITIVE];
        } else {
            io_snap->cognitive_ever_seen    = true;
            io_snap->cognitive_state        = EVALUATOR_CELL_ACTIVE;
            io_snap->last_cognitive_payload = cog_local;
            io_snap->last_cognitive_seq     = cog_seq;

            if (cog_local.telemetry.temp_celsius >= bounds->temp_hard_cutoff_celsius) {
                io_snap->hard_thermal_breach = true;
            }

            evaluator_compute_cell_stress(
                &cog_local.telemetry,
                bounds,
                active_policy,
                cfg->beta_weights[SOVEREIGN_CELL_COGNITIVE],
                &io_snap->cells[SOVEREIGN_CELL_COGNITIVE]);
            omega = fmax(omega, io_snap->cells[SOVEREIGN_CELL_COGNITIVE].weighted_psi);
        }
    }

    io_snap->omega_global = clamp_unit(omega);
}
