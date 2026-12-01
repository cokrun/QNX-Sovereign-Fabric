/* common/include/sovereign_shm.h */
#ifndef SOVEREIGN_SHM_H
#define SOVEREIGN_SHM_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * QNX 8.0 POSIX Shared Memory & Resource Manager Endpoints
 * Note: shm_open("/qnx_sovereign_shm", ...) materializes at
 * /dev/shmem/qnx_sovereign_shm on QNX Neutrino 8.0.
 */
#define SOVEREIGN_SHM_NAME               "/qnx_sovereign_shm"
#define SOVEREIGN_SHM_FS_PATH            "/dev/shmem/qnx_sovereign_shm"
#define SOVEREIGN_RESMGR_FABRIC_PATH     "/dev/sovereign/fabric"
#define SOVEREIGN_RESMGR_PLANT_PATH      "/dev/sovereign/plant"

/* Binary ABI Verification Constants */
#define SOVEREIGN_SHM_MAGIC              0x514E5853U /* 'QNXS' */
#define SOVEREIGN_SHM_VERSION            0x00010000U /* v1.0.0 */
#define SOVEREIGN_CACHELINE_BYTES        64U
#define SOVEREIGN_SEQLOCK_MAX_RETRIES    8U

/* Multi-Variable Continuity Thresholds (Omega_global) */
#define SOVEREIGN_OMEGA_PREEMPTIVE_MIN   0.45
#define SOVEREIGN_OMEGA_SHEDDING_MIN     0.70
#define SOVEREIGN_OMEGA_SAFE_HOLD_MIN    0.88
#define SOVEREIGN_OMEGA_RECOVERY_MAX     0.60

/* Minkowski Continuity Stress Defaults */
#define SOVEREIGN_DEFAULT_MINKOWSKI_P    4.0
#define SOVEREIGN_DEFAULT_BLEND_ALPHA    0.35

/* Telemetry Fault Injection Marker Flag (Zero-Camouflage Law 2) */
#define SOVEREIGN_FLAG_NONE              0x00000000U
#define SOVEREIGN_FLAG_CELL_ALIVE        0x00000001U
#define SOVEREIGN_FLAG_FAULT_INJECTION   0x00000002U
#define SOVEREIGN_FLAG_HAM_REGISTERED    0x00000004U

/* Cognitive Micro-Agent Pipeline Stage Bitmask */
#define SOVEREIGN_AGENT_NONE             0x00000000U
#define SOVEREIGN_AGENT_OBSERVER_OK      0x00000001U
#define SOVEREIGN_AGENT_SYNTHESIZER_OK   0x00000002U
#define SOVEREIGN_AGENT_AUDITOR_OK       0x00000004U

/* Polarized Cell Identifiers (Law 5) */
typedef enum sovereign_cell_id {
    SOVEREIGN_CELL_CENTRAL   = 0, /* Zone 0: Core 0, SCHED_FIFO Prio 60, mlockall */
    SOVEREIGN_CELL_CRITICAL  = 1, /* Zone 1: Core 1, SCHED_FIFO Prio 45, RLIMIT_AS */
    SOVEREIGN_CELL_COGNITIVE = 2, /* Zone 2-3: Cores 2-3, SCHED_OTHER Prio 15, RLIMIT_AS */
    SOVEREIGN_MAX_CELLS      = 3
} sovereign_cell_id_t;

/* Continuous Adaptive Operating Modes (Pillar 3) */
typedef enum sovereign_mode {
    SOVEREIGN_OPTIMAL       = 0, /* 0.00 <= Omega_global < 0.45 */
    PREEMPTIVE_BALANCING    = 1, /* 0.45 <= Omega_global < 0.70 */
    POLARITY_SHEDDING       = 2, /* 0.70 <= Omega_global < 0.88 */
    DETERMINISTIC_SAFE_HOLD = 3  /* Omega_global >= 0.88 or Deterministic Overrule */
} sovereign_mode_t;

/* Deterministic Overrule Reason Bitmask (Law 4: Post-AI Interlock) */
typedef enum sovereign_overrule_reason {
    SOVEREIGN_OVERRULE_NONE                = 0x00000000U,
    SOVEREIGN_OVERRULE_OMEGA_CRITICAL      = 0x00000001U,
    SOVEREIGN_OVERRULE_AI_HEARTBEAT_STALE  = 0x00000002U,
    SOVEREIGN_OVERRULE_AI_SEQLOCK_TORN     = 0x00000004U,
    SOVEREIGN_OVERRULE_GAIN_OUT_OF_BOUNDS  = 0x00000008U,
    SOVEREIGN_OVERRULE_WEIGHT_INVALID      = 0x00000010U,
    SOVEREIGN_OVERRULE_THERMAL_HARD_LIMIT  = 0x00000020U,
    SOVEREIGN_OVERRULE_NAN_OR_INF_DETECTED = 0x00000040U,
    SOVEREIGN_OVERRULE_AUDITOR_ROLLBACK    = 0x00000080U
} sovereign_overrule_reason_t;

/*
 * 4-Dimensional Normalized State Vector in [0.0, 1.0]:
 *   i_thermal (I_T): Thermal & thermal-gradient normalized index
 *   i_memory  (I_M): Polarized cell RAM pressure index (M_used / M_quota)
 *   i_cpu     (I_C): Polarized CPU core saturation index (U_cpu / 100.0)
 *   i_latency (I_L): Deterministic cycle jitter deviation index
 */
typedef struct sovereign_norm_vector {
    double i_thermal;
    double i_memory;
    double i_cpu;
    double i_latency;
} sovereign_norm_vector_t;

/* Raw Hardware & Microkernel Telemetry per Cell (Law 2: Zero Fake Metrics) */
typedef struct sovereign_raw_telemetry {
    uint64_t timestamp_ns;
    uint64_t cycle_count;
    uint64_t mem_used_bytes;
    uint64_t mem_quota_bytes;
    uint64_t cycle_actual_ns;
    uint64_t cycle_target_ns;
    uint64_t jitter_max_ns;
    double   temp_celsius;
    double   temp_gradient_c_per_s;
    double   cpu_utilization_pct;
    uint32_t status_flags;
    uint32_t reserved_pad;
} sovereign_raw_telemetry_t;

/* Non-Linear Continuity Stress Evaluation per Cell (Psi_k) */
typedef struct sovereign_cell_stress {
    sovereign_norm_vector_t norm;
    double                  weighted_linear_sum;
    double                  minkowski_lp_norm;
    double                  psi_k;
    double                  criticality_beta;
    double                  weighted_psi;
    double                  reserved_pad;
} sovereign_cell_stress_t;

/* Physical Safety Envelope Enforced by Central Core (Law 4 Deterministic Overrule) */
typedef struct sovereign_safety_bounds {
    double   temp_base_celsius;
    double   temp_max_celsius;
    double   temp_hard_cutoff_celsius;
    double   gamma_thermal_slope;
    double   kp_min;
    double   kp_max;
    double   ki_min;
    double   ki_max;
    double   kd_min;
    double   kd_max;
    double   weight_min;
    double   weight_max;
    double   weight_sum_tolerance;
    double   blend_alpha_min;
    double   blend_alpha_max;
    double   minkowski_p;
    double   safe_hold_kp;
    double   safe_hold_ki;
    double   safe_hold_kd;
    double   reserved_align;
    uint64_t control_period_min_ns;
    uint64_t control_period_max_ns;
    uint64_t cognitive_heartbeat_timeout_ns;
    uint64_t central_eval_period_ns;
} sovereign_safety_bounds_t;

/* Active Approved Control & Evaluation Policy */
typedef struct sovereign_control_policy {
    double   w_thermal;
    double   w_memory;
    double   w_cpu;
    double   w_latency;
    double   blend_alpha;
    double   kp;
    double   ki;
    double   kd;
    uint64_t noncritical_poll_interval_ns;
    uint64_t applied_proposal_id;
} sovereign_control_policy_t;

/* Asynchronous Policy Proposal from Python Cognitive Cell (Zone 2-3) */
typedef struct sovereign_policy_proposal {
    uint64_t proposal_id;
    uint64_t proposal_timestamp_ns;
    double   w_thermal;
    double   w_memory;
    double   w_cpu;
    double   w_latency;
    double   blend_alpha;
    double   kp;
    double   ki;
    double   kd;
    double   predicted_psi_critical;
    double   predicted_omega_global;
    uint64_t recommended_poll_interval_ns;
    uint32_t agent_stage_flags;
    uint32_t rollback_requested;
} sovereign_policy_proposal_t;

/*
 * Cache-Line Isolated Single-Writer Sequence Lock Slots:
 *   1. critical_slot   — Written exclusively by Core 1 (Critical Cell)
 *   2. governance_slot — Written exclusively by Core 0 (Central Core)
 *   3. cognitive_slot  — Written exclusively by Cores 2-3 (Cognitive Cell)
 *
 * Sequence Lock Protocol:
 *   - Even seq value : slot is quiescent and consistent.
 *   - Odd seq value  : single writer is actively mutating the payload.
 */
typedef struct sovereign_shm_header {
    _Alignas(SOVEREIGN_CACHELINE_BYTES)
    uint32_t                  magic;
    uint32_t                  version;
    uint64_t                  struct_size;
    uint64_t                  cycles_per_sec;
    uint64_t                  boot_timestamp_ns;
    _Atomic uint32_t          fabric_initialized;
    uint32_t                  active_domain_id;
    sovereign_safety_bounds_t safety_bounds;
} sovereign_shm_header_t;

typedef struct sovereign_critical_payload {
    sovereign_raw_telemetry_t telemetry;
    double                    actuator_setpoint;
    double                    actuator_measured;
    double                    control_output;
    double                    tracking_error;
} sovereign_critical_payload_t;

typedef struct sovereign_critical_slot {
    _Alignas(SOVEREIGN_CACHELINE_BYTES)
    _Atomic uint64_t             seq;
    uint64_t                     pad_seq[7];
    sovereign_critical_payload_t data;
} sovereign_critical_slot_t;

typedef struct sovereign_governance_payload {
    sovereign_raw_telemetry_t  central_telemetry;
    sovereign_cell_stress_t    cells[SOVEREIGN_MAX_CELLS];
    double                     omega_global;
    uint32_t                   active_mode;
    uint32_t                   overrule_flags;
    uint64_t                   overrule_count;
    uint64_t                   evaluation_count;
    uint64_t                   last_eval_timestamp_ns;
    sovereign_control_policy_t approved_policy;
} sovereign_governance_payload_t;

typedef struct sovereign_governance_slot {
    _Alignas(SOVEREIGN_CACHELINE_BYTES)
    _Atomic uint64_t               seq;
    uint64_t                       pad_seq[7];
    sovereign_governance_payload_t data;
} sovereign_governance_slot_t;

typedef struct sovereign_cognitive_payload {
    sovereign_raw_telemetry_t   telemetry;
    sovereign_policy_proposal_t proposal;
    uint64_t                    heartbeat_ns;
    uint64_t                    heartbeat_counter;
} sovereign_cognitive_payload_t;

typedef struct sovereign_cognitive_slot {
    _Alignas(SOVEREIGN_CACHELINE_BYTES)
    _Atomic uint64_t              seq;
    uint64_t                      pad_seq[7];
    sovereign_cognitive_payload_t data;
} sovereign_cognitive_slot_t;

/* Complete Lock-Free Shared Memory Fabric Layout */
typedef struct sovereign_shm {
    _Alignas(SOVEREIGN_CACHELINE_BYTES)
    sovereign_shm_header_t      header;
    sovereign_critical_slot_t   critical_slot;
    sovereign_governance_slot_t governance_slot;
    sovereign_cognitive_slot_t  cognitive_slot;
} sovereign_shm_t;

/* Compile-Time ABI & Alignment Verification */
_Static_assert(sizeof(_Atomic uint64_t) == 8U, "Atomic sequence counter must be 64-bit");
_Static_assert(sizeof(sovereign_norm_vector_t) == 32U, "Normalized vector must be 32 bytes");
_Static_assert((offsetof(sovereign_shm_t, critical_slot) % SOVEREIGN_CACHELINE_BYTES) == 0U,
               "critical_slot must be 64-byte cache-line aligned");
_Static_assert((offsetof(sovereign_shm_t, governance_slot) % SOVEREIGN_CACHELINE_BYTES) == 0U,
               "governance_slot must be 64-byte cache-line aligned");
_Static_assert((offsetof(sovereign_shm_t, cognitive_slot) % SOVEREIGN_CACHELINE_BYTES) == 0U,
               "cognitive_slot must be 64-byte cache-line aligned");

/*
 * Lock-Free Sequence Counter Primitives (C11 <stdatomic.h>)
 */
static inline uint64_t sovereign_seq_write_begin(_Atomic uint64_t *seq)
{
    uint64_t prev = atomic_fetch_add_explicit(seq, 1ULL, memory_order_acq_rel);
    atomic_thread_fence(memory_order_release);
    return prev + 1ULL;
}

static inline void sovereign_seq_write_end(_Atomic uint64_t *seq)
{
    atomic_thread_fence(memory_order_release);
    (void)atomic_fetch_add_explicit(seq, 1ULL, memory_order_release);
}

static inline uint64_t sovereign_seq_read_begin(const _Atomic uint64_t *seq)
{
    return atomic_load_explicit((_Atomic uint64_t *)seq, memory_order_acquire);
}

static inline bool sovereign_seq_read_retry(const _Atomic uint64_t *seq, uint64_t start_seq)
{
    uint64_t end_seq;
    if ((start_seq & 1ULL) != 0ULL) {
        return true;
    }
    atomic_thread_fence(memory_order_acquire);
    end_seq = atomic_load_explicit((_Atomic uint64_t *)seq, memory_order_acquire);
    return (end_seq != start_seq);
}

/*
 * Bounded Non-Blocking Snapshot Reader:
 * Copies payload_bytes from shared memory without ever blocking SCHED_FIFO threads.
 * Returns true if a tear-free consistent snapshot was captured within max_retries;
 * returns false immediately if a lower-priority writer was mid-mutation.
 */
static inline bool sovereign_seqlock_read_bounded(
    const _Atomic uint64_t *seq,
    const void             *shared_payload,
    void                   *local_snapshot,
    size_t                  payload_bytes,
    uint64_t               *out_seq)
{
    uint32_t attempt;

    if ((seq == NULL) || (shared_payload == NULL) || (local_snapshot == NULL)) {
        return false;
    }

    for (attempt = 0U; attempt < SOVEREIGN_SEQLOCK_MAX_RETRIES; ++attempt) {
        uint64_t s1 = sovereign_seq_read_begin(seq);
        if ((s1 & 1ULL) != 0ULL) {
            continue;
        }
        memcpy(local_snapshot, shared_payload, payload_bytes);
        if (!sovereign_seq_read_retry(seq, s1)) {
            if (out_seq != NULL) {
                *out_seq = s1;
            }
            return true;
        }
    }
    return false;
}

/* Human-Readable Mode Name Lookup */
static inline const char *sovereign_mode_name(sovereign_mode_t mode)
{
    switch (mode) {
    case SOVEREIGN_OPTIMAL:
        return "SOVEREIGN_OPTIMAL";
    case PREEMPTIVE_BALANCING:
        return "PREEMPTIVE_BALANCING";
    case POLARITY_SHEDDING:
        return "POLARITY_SHEDDING";
    case DETERMINISTIC_SAFE_HOLD:
        return "DETERMINISTIC_SAFE_HOLD";
    default:
        return "UNKNOWN_INVALID_MODE";
    }
}

/* Populate Verified Default Physical Safety Envelope */
static inline void sovereign_init_default_safety_bounds(sovereign_safety_bounds_t *bounds)
{
    if (bounds == NULL) {
        return;
    }
    memset(bounds, 0, sizeof(*bounds));
    bounds->temp_base_celsius              = 35.0;
    bounds->temp_max_celsius               = 80.0;
    bounds->temp_hard_cutoff_celsius       = 85.0;
    bounds->gamma_thermal_slope            = 0.08;
    bounds->kp_min                         = 0.10;
    bounds->kp_max                         = 12.00;
    bounds->ki_min                         = 0.00;
    bounds->ki_max                         = 5.00;
    bounds->kd_min                         = 0.00;
    bounds->kd_max                         = 3.00;
    bounds->weight_min                     = 0.05;
    bounds->weight_max                     = 0.70;
    bounds->weight_sum_tolerance           = 0.0001;
    bounds->blend_alpha_min                = 0.10;
    bounds->blend_alpha_max                = 0.90;
    bounds->minkowski_p                    = SOVEREIGN_DEFAULT_MINKOWSKI_P;
    bounds->safe_hold_kp                   = 1.25;
    bounds->safe_hold_ki                   = 0.15;
    bounds->safe_hold_kd                   = 0.05;
    bounds->control_period_min_ns          = 500000ULL;    /* 0.5 ms */
    bounds->control_period_max_ns          = 10000000ULL;  /* 10.0 ms */
    bounds->cognitive_heartbeat_timeout_ns = 250000000ULL; /* 250.0 ms */
    bounds->central_eval_period_ns         = 5000000ULL;   /* 5.0 ms */
}

#ifdef __cplusplus
}
#endif

#endif /* SOVEREIGN_SHM_H */
