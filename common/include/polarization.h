/* common/include/polarization.h */
#ifndef POLARIZATION_H
#define POLARIZATION_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Hardware Polarization Zone Assignments (Zero-Camouflage Law 5):
 *   Zone 0 (CENTRAL)   : Core 0       | SCHED_FIFO Prio 60  | mlockall(MCL_CURRENT | MCL_FUTURE)
 *   Zone 1 (CRITICAL)  : Core 1       | SCHED_FIFO Prio 45  | setrlimit(RLIMIT_AS)
 *   Zone 2-3 (COGNITIVE): Cores 2 & 3 | SCHED_OTHER Prio 15 | setrlimit(RLIMIT_AS)
 */
#define POLARIZE_COREMASK_CENTRAL        0x01U /* Bit 0: Core 0 exclusively */
#define POLARIZE_COREMASK_CRITICAL       0x02U /* Bit 1: Core 1 exclusively */
#define POLARIZE_COREMASK_COGNITIVE      0x0CU /* Bits 2-3: Cores 2 and 3 */

#define POLARIZE_PRIO_CENTRAL            60
#define POLARIZE_PRIO_CRITICAL           45
#define POLARIZE_PRIO_COGNITIVE          15

/* Default Address-Space Quotas for Bounded Zones */
#define POLARIZE_DEFAULT_CRITICAL_QUOTA  (64ULL * 1024ULL * 1024ULL)  /* 64 MiB */
#define POLARIZE_DEFAULT_COGNITIVE_QUOTA (256ULL * 1024ULL * 1024ULL) /* 256 MiB */

typedef enum polarize_zone {
    POLARIZE_ZONE_CENTRAL   = 0,
    POLARIZE_ZONE_CRITICAL  = 1,
    POLARIZE_ZONE_COGNITIVE = 2
} polarize_zone_t;

/* Real Process RAM Footprint Telemetry (Law 2: Zero Fake Metrics) */
typedef struct polarize_mem_stats {
    uint64_t private_ram_bytes;  /* Writable private/stack/heap bytes via DCMD_PROC_MAPINFO */
    uint64_t total_mapped_bytes; /* Total virtual mapped bytes across process segments */
    uint64_t max_rss_bytes;      /* Peak resident set size via getrusage(RUSAGE_SELF) */
    uint32_t mapping_count;      /* Number of active QNX /proc address-space mappings */
    uint32_t reserved_pad;
} polarize_mem_stats_t;

/*
 * Structured FAIL_LOUD Kernel Error Reporter (Zero-Camouflage Law 1):
 * Emits exact component, syscall/operation, numeric errno, strerror text, and context.
 */
void polarize_fail_loud(
    const char *component,
    const char *operation,
    int         err_code,
    const char *detail);

/*
 * Pin calling thread (and optionally inherited child threads/processes) to cpu_runmask
 * using native QNX 8.0 ThreadCtl(_NTO_TCTL_RUNMASK, ...).
 * Returns 0 on success, -1 on failure (after emitting FAIL_LOUD).
 */
int polarize_bind_core_mask(uint32_t cpu_runmask, bool inherit_children);

/*
 * Lock all current and future process pages into physical RAM via
 * mlockall(MCL_CURRENT | MCL_FUTURE) for Zone 0 (Central Core).
 * Returns 0 on success, -1 on failure (after emitting FAIL_LOUD).
 */
int polarize_lock_all_memory(void);

/*
 * Enforce strict virtual/heap address-space cap via setrlimit(RLIMIT_AS, ...)
 * for Zone 1 (Critical Cell) and Zone 2-3 (Cognitive Cell).
 * Returns 0 on success, -1 on failure (after emitting FAIL_LOUD).
 */
int polarize_limit_address_space(uint64_t max_bytes);

/*
 * Configure native scheduling policy (SCHED_FIFO / SCHED_OTHER) and priority.
 * Returns 0 on success, -1 on failure (after emitting FAIL_LOUD).
 */
int polarize_set_scheduler(int sched_policy, int priority);

/*
 * Apply complete Law 5 hardware polarization boundary for the specified zone:
 *   - Core pinning (_NTO_TCTL_RUNMASK)
 *   - Memory determinism (mlockall for Zone 0; RLIMIT_AS for Zone 1 & Zone 2-3)
 *   - Real-time scheduling class & priority
 * Pass quota_bytes == 0 to use zone default quota for Zone 1 or Zone 2-3.
 * Returns 0 on success, -1 on any step failure (after emitting FAIL_LOUD).
 */
int polarize_apply_zone(polarize_zone_t zone, uint64_t quota_bytes);

/*
 * Deterministic Hardware Cycle Timing via QNX ClockCycles() and
 * SYSPAGE_ENTRY(qtime)->cycles_per_sec.
 */
uint64_t polarize_cycles_per_sec(void);
uint64_t polarize_read_cycles(void);
uint64_t polarize_cycles_to_ns(uint64_t cycles, uint64_t cycles_per_sec);
int      polarize_timestamp_ns(uint64_t *out_timestamp_ns);
int      polarize_measure_elapsed_ns(
         uint64_t  start_cycles,
         uint64_t  end_cycles,
         uint64_t *out_elapsed_ns);

/*
 * Measure real process RAM usage via QNX /proc/<pid>/as (or /proc/self/as when pid <= 0)
 * using devctl(DCMD_PROC_PAGEDATA / DCMD_PROC_MAPINFO) and getrusage(RUSAGE_SELF).
 * Returns 0 on success, -1 on failure (after emitting FAIL_LOUD).
 */
int polarize_query_process_memory(pid_t pid, polarize_mem_stats_t *out_stats);

#ifdef __cplusplus
}
#endif

#endif /* POLARIZATION_H */
