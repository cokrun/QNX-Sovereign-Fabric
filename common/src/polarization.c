/* common/src/polarization.c */
#include "polarization.h"
#include "sovereign_shm.h"

#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef __QNXNTO__
#include <devctl.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <sys/mman.h>
#include <sys/neutrino.h>
#include <sys/procfs.h>
#include <sys/resource.h>
#include <sys/syspage.h>
#include <unistd.h>
#endif

#define NS_PER_SECOND_U64 1000000000ULL

void polarize_fail_loud(
    const char *component,
    const char *operation,
    int         err_code,
    const char *detail)
{
    const char *safe_comp   = (component != NULL) ? component : "polarization";
    const char *safe_op     = (operation != NULL) ? operation : "unknown_op";
    const char *safe_detail = (detail != NULL) ? detail : "no_additional_detail";
    const char *err_str     = (err_code != 0) ? strerror(err_code) : "EOK/unspecified";

    (void)fprintf(
        stderr,
        "[FAIL_LOUD] component=%s op=%s errno=%d (%s) detail=\"%s\"\n",
        safe_comp,
        safe_op,
        err_code,
        err_str,
        safe_detail);
    (void)fflush(stderr);
}

uint64_t polarize_cycles_to_ns(uint64_t cycles, uint64_t cycles_per_sec)
{
    uint64_t whole_seconds;
    uint64_t rem_cycles;

    if (cycles_per_sec == 0ULL) {
        polarize_fail_loud(
            "polarization",
            "polarize_cycles_to_ns",
            EINVAL,
            "cycles_per_sec is zero; refusing division by zero");
        return 0ULL;
    }

    /*
     * Overflow-safe 64-bit conversion:
     * Decompose cycles = whole_seconds * cps + rem_cycles (where rem_cycles < cps)
     * so rem_cycles * 1e9 never overflows uint64_t across multi-year uptimes.
     */
    whole_seconds = cycles / cycles_per_sec;
    rem_cycles    = cycles % cycles_per_sec;

    return (whole_seconds * NS_PER_SECOND_U64) +
           ((rem_cycles * NS_PER_SECOND_U64) / cycles_per_sec);
}

#ifdef __QNXNTO__

int polarize_bind_core_mask(uint32_t cpu_runmask, bool inherit_children)
{
    int rc;

    if (cpu_runmask == 0U) {
        polarize_fail_loud(
            "polarization",
            "ThreadCtl(_NTO_TCTL_RUNMASK)",
            EINVAL,
            "cpu_runmask must have at least one active CPU bit");
        errno = EINVAL;
        return -1;
    }

    errno = 0;
    rc = ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)cpu_runmask);
    if ((rc == -1) || (errno != 0)) {
        int err = (errno != 0) ? errno : EPERM;
        char msg[128];
        (void)snprintf(
            msg,
            sizeof(msg),
            "Failed to pin thread to CPU runmask 0x%08" PRIX32,
            cpu_runmask);
        polarize_fail_loud("polarization", "ThreadCtl(_NTO_TCTL_RUNMASK)", err, msg);
        errno = err;
        return -1;
    }

    if (inherit_children) {
        /*
         * Configure _NTO_TCTL_RUNMASK_GET_AND_SET_INHERIT for 1 word (up to 32 cores)
         * so child threads/processes spawned inside this polarized cell stay confined.
         */
        struct {
            int      size;
            uint32_t runmask;
            uint32_t inherit_mask;
        } mask_cfg;

        memset(&mask_cfg, 0, sizeof(mask_cfg));
        mask_cfg.size         = 1;
        mask_cfg.runmask      = cpu_runmask;
        mask_cfg.inherit_mask = cpu_runmask;

        errno = 0;
        rc = ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET_INHERIT, &mask_cfg);
        if ((rc == -1) || (errno != 0)) {
            int err = (errno != 0) ? errno : EPERM;
            char msg[128];
            (void)snprintf(
                msg,
                sizeof(msg),
                "Failed to set inherited CPU runmask 0x%08" PRIX32,
                cpu_runmask);
            polarize_fail_loud(
                "polarization",
                "ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET_INHERIT)",
                err,
                msg);
            errno = err;
            return -1;
        }
    }

    return 0;
}

int polarize_lock_all_memory(void)
{
    int rc;

    errno = 0;
    rc = mlockall(MCL_CURRENT | MCL_FUTURE);
    if ((rc == -1) || (errno != 0)) {
        int err = (errno != 0) ? errno : ENOMEM;
        polarize_fail_loud(
            "polarization",
            "mlockall(MCL_CURRENT|MCL_FUTURE)",
            err,
            "Zone 0 physical RAM page locking failed on QNX 8.0");
        errno = err;
        return -1;
    }

    return 0;
}

int polarize_limit_address_space(uint64_t max_bytes)
{
    struct rlimit rl;
    int           rc;

    if (max_bytes == 0ULL) {
        polarize_fail_loud(
            "polarization",
            "setrlimit(RLIMIT_AS)",
            EINVAL,
            "max_bytes quota must be strictly positive");
        errno = EINVAL;
        return -1;
    }

    memset(&rl, 0, sizeof(rl));
    rl.rlim_cur = (rlim_t)max_bytes;
    rl.rlim_max = (rlim_t)max_bytes;

    errno = 0;
    rc = setrlimit(RLIMIT_AS, &rl);
    if ((rc == -1) || (errno != 0)) {
        int err = (errno != 0) ? errno : EINVAL;
        char msg[128];
        (void)snprintf(
            msg,
            sizeof(msg),
            "Failed to cap cell RLIMIT_AS at %" PRIu64 " bytes",
            max_bytes);
        polarize_fail_loud("polarization", "setrlimit(RLIMIT_AS)", err, msg);
        errno = err;
        return -1;
    }

    return 0;
}

int polarize_set_scheduler(int sched_policy, int priority)
{
    struct sched_param param;
    int                status;

    memset(&param, 0, sizeof(param));
    param.sched_priority = priority;

    status = pthread_setschedparam(pthread_self(), sched_policy, &param);
    if (status != EOK) {
        char msg[128];
        (void)snprintf(
            msg,
            sizeof(msg),
            "Failed to set policy=%d priority=%d on QNX thread",
            sched_policy,
            priority);
        polarize_fail_loud("polarization", "pthread_setschedparam", status, msg);
        errno = status;
        return -1;
    }

    return 0;
}

int polarize_apply_zone(polarize_zone_t zone, uint64_t quota_bytes)
{
    uint32_t core_mask;
    int      sched_policy;
    int      priority;
    bool     lock_ram;
    uint64_t effective_quota;

    switch (zone) {
    case POLARIZE_ZONE_CENTRAL:
        core_mask       = POLARIZE_COREMASK_CENTRAL;
        sched_policy    = SCHED_FIFO;
        priority        = POLARIZE_PRIO_CENTRAL;
        lock_ram        = true;
        effective_quota = 0ULL;
        break;

    case POLARIZE_ZONE_CRITICAL:
        core_mask       = POLARIZE_COREMASK_CRITICAL;
        sched_policy    = SCHED_FIFO;
        priority        = POLARIZE_PRIO_CRITICAL;
        lock_ram        = false;
        effective_quota = (quota_bytes > 0ULL) ? quota_bytes : POLARIZE_DEFAULT_CRITICAL_QUOTA;
        break;

    case POLARIZE_ZONE_COGNITIVE:
        core_mask       = POLARIZE_COREMASK_COGNITIVE;
        sched_policy    = SCHED_OTHER;
        priority        = POLARIZE_PRIO_COGNITIVE;
        lock_ram        = false;
        effective_quota = (quota_bytes > 0ULL) ? quota_bytes : POLARIZE_DEFAULT_COGNITIVE_QUOTA;
        break;

    default:
        polarize_fail_loud(
            "polarization",
            "polarize_apply_zone",
            EINVAL,
            "Invalid hardware polarization zone identifier");
        errno = EINVAL;
        return -1;
    }

    if (polarize_bind_core_mask(core_mask, true) != 0) {
        return -1;
    }

    if (lock_ram) {
        if (polarize_lock_all_memory() != 0) {
            return -1;
        }
    } else {
        if (polarize_limit_address_space(effective_quota) != 0) {
            return -1;
        }
    }

    if (polarize_set_scheduler(sched_policy, priority) != 0) {
        return -1;
    }

    return 0;
}

uint64_t polarize_cycles_per_sec(void)
{
    uint64_t cps;

    if (_syspage_ptr == NULL) {
        polarize_fail_loud(
            "polarization",
            "SYSPAGE_ENTRY(qtime)",
            EFAULT,
            "QNX _syspage_ptr is NULL; qtime entry is inaccessible");
        return 0ULL;
    }

    cps = (uint64_t)SYSPAGE_ENTRY(qtime)->cycles_per_sec;
    if (cps == 0ULL) {
        polarize_fail_loud(
            "polarization",
            "SYSPAGE_ENTRY(qtime)->cycles_per_sec",
            ERANGE,
            "Hardware cycle frequency reported as zero by syspage");
        return 0ULL;
    }

    return cps;
}

uint64_t polarize_read_cycles(void)
{
    return (uint64_t)ClockCycles();
}

int polarize_timestamp_ns(uint64_t *out_timestamp_ns)
{
    uint64_t cps;
    uint64_t raw_cycles;

    if (out_timestamp_ns == NULL) {
        polarize_fail_loud(
            "polarization",
            "polarize_timestamp_ns",
            EINVAL,
            "out_timestamp_ns pointer is NULL");
        errno = EINVAL;
        return -1;
    }

    cps = polarize_cycles_per_sec();
    if (cps == 0ULL) {
        errno = EIO;
        return -1;
    }

    raw_cycles        = polarize_read_cycles();
    *out_timestamp_ns = polarize_cycles_to_ns(raw_cycles, cps);
    return 0;
}

int polarize_measure_elapsed_ns(
    uint64_t  start_cycles,
    uint64_t  end_cycles,
    uint64_t *out_elapsed_ns)
{
    uint64_t cps;
    uint64_t delta_cycles;

    if (out_elapsed_ns == NULL) {
        polarize_fail_loud(
            "polarization",
            "polarize_measure_elapsed_ns",
            EINVAL,
            "out_elapsed_ns pointer is NULL");
        errno = EINVAL;
        return -1;
    }

    cps = polarize_cycles_per_sec();
    if (cps == 0ULL) {
        errno = EIO;
        return -1;
    }

    delta_cycles    = (end_cycles >= start_cycles)
                          ? (end_cycles - start_cycles)
                          : ((UINT64_MAX - start_cycles) + 1ULL + end_cycles);
    *out_elapsed_ns = polarize_cycles_to_ns(delta_cycles, cps);
    return 0;
}

int polarize_query_process_memory(pid_t pid, polarize_mem_stats_t *out_stats)
{
    char           proc_path[64];
    int            fd;
    int            num_maps = 0;
    int            status;
    procfs_mapinfo stack_maps[128];
    procfs_mapinfo *maps_ptr = stack_maps;
    procfs_mapinfo *heap_maps = NULL;
    size_t         capacity = sizeof(stack_maps) / sizeof(stack_maps[0]);
    uint64_t       private_bytes = 0ULL;
    uint64_t       mapped_bytes  = 0ULL;
    struct rusage  ru;
    int            i;

    if (out_stats == NULL) {
        polarize_fail_loud(
            "polarization",
            "polarize_query_process_memory",
            EINVAL,
            "out_stats pointer is NULL");
        errno = EINVAL;
        return -1;
    }

    memset(out_stats, 0, sizeof(*out_stats));

    if (pid <= 0) {
        (void)snprintf(proc_path, sizeof(proc_path), "/proc/self/as");
    } else {
        (void)snprintf(proc_path, sizeof(proc_path), "/proc/%d/as", (int)pid);
    }

    errno = 0;
    fd = open(proc_path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        int err = (errno != 0) ? errno : EACCES;
        polarize_fail_loud("polarization", "open(/proc/as)", err, proc_path);
        errno = err;
        return -1;
    }

    /* Query active mapping count from QNX procnto address-space manager */
    status = devctl(fd, DCMD_PROC_MAPINFO, NULL, 0, &num_maps);
    if ((status != EOK) || (num_maps < 0)) {
        int err = (status != EOK) ? status : EIO;
        (void)close(fd);
        polarize_fail_loud(
            "polarization",
            "devctl(DCMD_PROC_MAPINFO count)",
            err,
            proc_path);
        errno = err;
        return -1;
    }

    if ((size_t)num_maps > capacity) {
        capacity  = (size_t)num_maps + 16U;
        heap_maps = (procfs_mapinfo *)calloc(capacity, sizeof(procfs_mapinfo));
        if (heap_maps == NULL) {
            int err = ENOMEM;
            (void)close(fd);
            polarize_fail_loud(
                "polarization",
                "calloc(procfs_mapinfo)",
                err,
                "Unable to allocate temporary buffer for /proc mapinfo table");
            errno = err;
            return -1;
        }
        maps_ptr = heap_maps;
    }

    /*
     * Prefer DCMD_PROC_PAGEDATA for page-level residency flags; fall back cleanly
     * to DCMD_PROC_MAPINFO if caller privileges only expose segment-level mapinfo.
     */
    status = devctl(
        fd,
        DCMD_PROC_PAGEDATA,
        maps_ptr,
        capacity * sizeof(procfs_mapinfo),
        &num_maps);
    if (status != EOK) {
        status = devctl(
            fd,
            DCMD_PROC_MAPINFO,
            maps_ptr,
            capacity * sizeof(procfs_mapinfo),
            &num_maps);
    }

    (void)close(fd);

    if ((status != EOK) || (num_maps < 0)) {
        int err = (status != EOK) ? status : EIO;
        free(heap_maps);
        polarize_fail_loud(
            "polarization",
            "devctl(DCMD_PROC_MAPINFO read)",
            err,
            proc_path);
        errno = err;
        return -1;
    }

    if ((size_t)num_maps > capacity) {
        num_maps = (int)capacity;
    }

    for (i = 0; i < num_maps; ++i) {
        uint64_t seg_size  = (uint64_t)maps_ptr[i].size;
        uint32_t seg_flags = (uint32_t)maps_ptr[i].flags;

        mapped_bytes += seg_size;
        if (((seg_flags & (uint32_t)PROT_WRITE) != 0U) &&
            ((seg_flags & (uint32_t)MAP_SHARED) == 0U)) {
            private_bytes += seg_size;
        }
    }

    free(heap_maps);

    memset(&ru, 0, sizeof(ru));
    if ((pid <= 0) && (getrusage(RUSAGE_SELF, &ru) == 0) && (ru.ru_maxrss > 0L)) {
        out_stats->max_rss_bytes = (uint64_t)ru.ru_maxrss * 1024ULL;
    } else {
        out_stats->max_rss_bytes = private_bytes;
    }

    out_stats->private_ram_bytes  = private_bytes;
    out_stats->total_mapped_bytes = mapped_bytes;
    out_stats->mapping_count      = (uint32_t)num_maps;

    return 0;
}

#else /* !__QNXNTO__ — Non-QNX Host Syntax-Verification Build Only (Law 1: Zero Synthetic Fallbacks) */

static int fail_non_qnx_runtime(const char *operation)
{
    polarize_fail_loud(
        "polarization",
        operation,
        ENOSYS,
        "Native QNX 8.0 microkernel (__QNXNTO__) is required; synthetic host fallback prohibited by Law 1");
    errno = ENOSYS;
    return -1;
}

int polarize_bind_core_mask(uint32_t cpu_runmask, bool inherit_children)
{
    (void)cpu_runmask;
    (void)inherit_children;
    return fail_non_qnx_runtime("ThreadCtl(_NTO_TCTL_RUNMASK)");
}

int polarize_lock_all_memory(void)
{
    return fail_non_qnx_runtime("mlockall(MCL_CURRENT|MCL_FUTURE)");
}

int polarize_limit_address_space(uint64_t max_bytes)
{
    (void)max_bytes;
    return fail_non_qnx_runtime("setrlimit(RLIMIT_AS)");
}

int polarize_set_scheduler(int sched_policy, int priority)
{
    (void)sched_policy;
    (void)priority;
    return fail_non_qnx_runtime("pthread_setschedparam");
}

int polarize_apply_zone(polarize_zone_t zone, uint64_t quota_bytes)
{
    (void)zone;
    (void)quota_bytes;
    return fail_non_qnx_runtime("polarize_apply_zone");
}

uint64_t polarize_cycles_per_sec(void)
{
    (void)fail_non_qnx_runtime("SYSPAGE_ENTRY(qtime)->cycles_per_sec");
    return 0ULL;
}

uint64_t polarize_read_cycles(void)
{
    (void)fail_non_qnx_runtime("ClockCycles");
    return 0ULL;
}

int polarize_timestamp_ns(uint64_t *out_timestamp_ns)
{
    (void)out_timestamp_ns;
    return fail_non_qnx_runtime("polarize_timestamp_ns");
}

int polarize_measure_elapsed_ns(
    uint64_t  start_cycles,
    uint64_t  end_cycles,
    uint64_t *out_elapsed_ns)
{
    (void)start_cycles;
    (void)end_cycles;
    (void)out_elapsed_ns;
    return fail_non_qnx_runtime("polarize_measure_elapsed_ns");
}

int polarize_query_process_memory(pid_t pid, polarize_mem_stats_t *out_stats)
{
    (void)pid;
    (void)out_stats;
    return fail_non_qnx_runtime("devctl(DCMD_PROC_MAPINFO)");
}

#endif /* __QNXNTO__ */
