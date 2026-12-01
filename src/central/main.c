/* src/central/main.c */
#include "evaluator.h"
#include "polarization.h"
#include "policy_interlock.h"
#include "sovereign_shm.h"

#include <errno.h>
#include <inttypes.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef __QNXNTO__
#include <dlfcn.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
/* QNX Neutrino mandate: <sys/iofunc.h> must precede <sys/dispatch.h> for OCB/ATTR types */
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/mman.h>
#include <sys/neutrino.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#ifdef SOVEREIGN_ENABLE_HAM
#include <ha/ham.h>
#endif

#define CENTRAL_RESMGR_THREAD_PRIO      25
#define CENTRAL_MEM_SAMPLE_STRIDE       20ULL
#define CENTRAL_DEFAULT_JITTER_MAX_NS   500000ULL /* 0.5 ms jitter ceiling for 5 ms loop */
#define CENTRAL_NOMINAL_TEMP_CELSIUS    42.0
#define NS_PER_SEC_LONG                 1000000000L

typedef struct central_runtime_ctx {
    sovereign_shm_t    *shm;
    int                 shm_fd;
    dispatch_t         *dpp;
    dispatch_context_t *ctp;
    int                 resmgr_id;
    pthread_t          resmgr_tid;
    bool               resmgr_thread_started;
    bool               keep_shm_on_exit;
    bool               ham_enabled;
    void              *ham_dl_handle;
    _Atomic uint32_t   critical_cell_state;
    _Atomic uint32_t   cognitive_cell_state;
    _Atomic uint64_t   accepted_proposals;
} central_runtime_ctx_t;

static volatile sig_atomic_t g_shutdown_requested = 0;
static central_runtime_ctx_t g_ctx;

static void central_signal_handler(int signo)
{
    (void)signo;
    g_shutdown_requested = 1;
}

static int install_signal_handlers(void)
{
    struct sigaction sa;

    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = central_signal_handler;
    (void)sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;

    if (sigaction(SIGINT, &sa, NULL) == -1) {
        int err = errno;
        polarize_fail_loud("central_sovereign", "sigaction(SIGINT)", err, "Unable to bind SIGINT");
        return -1;
    }
    if (sigaction(SIGTERM, &sa, NULL) == -1) {
        int err = errno;
        polarize_fail_loud("central_sovereign", "sigaction(SIGTERM)", err, "Unable to bind SIGTERM");
        return -1;
    }
    return 0;
}

static void timespec_add_ns(struct timespec *ts, uint64_t delta_ns)
{
    uint64_t total_nsec = (uint64_t)ts->tv_nsec + delta_ns;
    ts->tv_sec  += (time_t)(total_nsec / (uint64_t)NS_PER_SEC_LONG);
    ts->tv_nsec  = (long)(total_nsec % (uint64_t)NS_PER_SEC_LONG);
}

static int connect_ham_optional(central_runtime_ctx_t *ctx)
{
    if (!ctx->ham_enabled) {
        return 0;
    }

#ifdef SOVEREIGN_ENABLE_HAM
    errno = 0;
    if (ham_connect(0) == -1) {
        int err = (errno != 0) ? errno : ENOENT;
        polarize_fail_loud(
            "central_sovereign",
            "ham_connect",
            err,
            "QNX High Availability Manager (hamd) connection failed");
        return -1;
    }
    return 0;
#else
    typedef int (*ham_connect_fn_t)(unsigned flags);
    ham_connect_fn_t fn_connect = NULL;

    ctx->ham_dl_handle = dlopen("libham.so", RTLD_NOW);
    if (ctx->ham_dl_handle == NULL) {
        ctx->ham_dl_handle = dlopen("libham.so.2", RTLD_NOW);
    }
    if (ctx->ham_dl_handle == NULL) {
        polarize_fail_loud(
            "central_sovereign",
            "dlopen(libham.so)",
            ELIBACC,
            dlerror());
        return -1;
    }

    *(void **)(&fn_connect) = dlsym(ctx->ham_dl_handle, "ham_connect");
    if (fn_connect == NULL) {
        polarize_fail_loud(
            "central_sovereign",
            "dlsym(ham_connect)",
            ENOSYS,
            "Unable to resolve ham_connect symbol in libham");
        return -1;
    }

    errno = 0;
    if (fn_connect(0U) == -1) {
        int err = (errno != 0) ? errno : ENOENT;
        polarize_fail_loud(
            "central_sovereign",
            "ham_connect(runtime)",
            err,
            "Failed to attach to QNX hamd guardian");
        return -1;
    }
    return 0;
#endif
}

static void disconnect_ham_optional(central_runtime_ctx_t *ctx)
{
    if (!ctx->ham_enabled) {
        return;
    }
#ifdef SOVEREIGN_ENABLE_HAM
    (void)ham_disconnect(0);
#else
    if (ctx->ham_dl_handle != NULL) {
        typedef int (*ham_disconnect_fn_t)(unsigned flags);
        ham_disconnect_fn_t fn_disc = NULL;
        *(void **)(&fn_disc) = dlsym(ctx->ham_dl_handle, "ham_disconnect");
        if (fn_disc != NULL) {
            (void)fn_disc(0U);
        }
        (void)dlclose(ctx->ham_dl_handle);
        ctx->ham_dl_handle = NULL;
    }
#endif
}

/*
 * Native QNX Resource Manager Read Handler for /dev/sovereign/fabric:
 * Allows live operator inspection (`cat /dev/sovereign/fabric`) with zero blocking
 * of Core 0's priority-60 evaluation loop via bounded lock-free seqlock reads.
 */
static int fabric_io_read(resmgr_context_t *ctp, io_read_t *msg, RESMGR_OCB_T *ocb)
{
    int                            nonblock = 0;
    int                            status;
    sovereign_governance_payload_t gov;
    uint64_t                       gov_seq = 0ULL;
    bool                           snap_ok;
    evaluator_cell_state_t         crit_st;
    evaluator_cell_state_t         cog_st;
    uint64_t                       accepted_cnt;
    uint64_t                       core0_jitter_ns;
    char                           report[2048];
    int                            written;
    size_t                         total_len;
    size_t                         avail;
    size_t                         nbytes;

    status = iofunc_read_verify(ctp, msg, ocb, &nonblock);
    if (status != EOK) {
        return status;
    }

    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE) {
        return ENOSYS;
    }

    if (g_ctx.shm == NULL) {
        return EAGAIN;
    }

    memset(&gov, 0, sizeof(gov));
    snap_ok = sovereign_seqlock_read_bounded(
        &g_ctx.shm->governance_slot.seq,
        &g_ctx.shm->governance_slot.data,
        &gov,
        sizeof(gov),
        &gov_seq);

    if (!snap_ok) {
        return EAGAIN;
    }

    crit_st = (evaluator_cell_state_t)atomic_load_explicit(
        &g_ctx.critical_cell_state,
        memory_order_acquire);
    cog_st = (evaluator_cell_state_t)atomic_load_explicit(
        &g_ctx.cognitive_cell_state,
        memory_order_acquire);
    accepted_cnt = atomic_load_explicit(&g_ctx.accepted_proposals, memory_order_acquire);

    core0_jitter_ns = (gov.central_telemetry.cycle_actual_ns >= gov.central_telemetry.cycle_target_ns)
                          ? (gov.central_telemetry.cycle_actual_ns - gov.central_telemetry.cycle_target_ns)
                          : (gov.central_telemetry.cycle_target_ns - gov.central_telemetry.cycle_actual_ns);

    written = snprintf(
        report,
        sizeof(report),
        "========================================================================\n"
        "QNX SOVEREIGN MULTI-VARIABLE FABRIC — /dev/sovereign/fabric\n"
        "========================================================================\n"
        "seqlock_gen        : %" PRIu64 "\n"
        "evaluation_cycles  : %" PRIu64 "\n"
        "timestamp_ns       : %" PRIu64 "\n"
        "active_mode        : %s (%u)\n"
        "omega_global       : %.4f\n"
        "overrule_flags     : 0x%08" PRIX32 "\n"
        "overrule_count     : %" PRIu64 "\n"
        "accepted_proposals : %" PRIu64 " (active_proposal_id=%" PRIu64 ")\n"
        "------------------------------------------------------------------------\n"
        "[ZONE 0: CENTRAL CORE   | Core 0   | SCHED_FIFO 60 | mlockall]\n"
        "  psi_0=%.4f  I_T=%.3f  I_M=%.3f  I_C=%.3f  I_L=%.3f\n"
        "  cycle_actual_ns=%" PRIu64 "  target_ns=%" PRIu64 "  jitter_ns=%" PRIu64 "  ram_bytes=%" PRIu64 "\n"
        "[ZONE 1: CRITICAL CELL  | Core 1   | SCHED_FIFO 45 | state=%s]\n"
        "  psi_1=%.4f  I_T=%.3f  I_M=%.3f  I_C=%.3f  I_L=%.3f\n"
        "[ZONE 2: COGNITIVE CELL | Core 2-3 | SCHED_OTHER 15| state=%s]\n"
        "  psi_2=%.4f  I_T=%.3f  I_M=%.3f  I_C=%.3f  I_L=%.3f\n"
        "------------------------------------------------------------------------\n"
        "[APPROVED POLICY]\n"
        "  Kp=%.4f  Ki=%.4f  Kd=%.4f  poll_interval_ns=%" PRIu64 "\n"
        "  w_T=%.4f  w_M=%.4f  w_C=%.4f  w_L=%.4f  alpha=%.4f\n"
        "========================================================================\n",
        gov_seq,
        gov.evaluation_count,
        gov.last_eval_timestamp_ns,
        sovereign_mode_name((sovereign_mode_t)gov.active_mode),
        gov.active_mode,
        gov.omega_global,
        gov.overrule_flags,
        gov.overrule_count,
        accepted_cnt,
        gov.approved_policy.applied_proposal_id,
        gov.cells[SOVEREIGN_CELL_CENTRAL].psi_k,
        gov.cells[SOVEREIGN_CELL_CENTRAL].norm.i_thermal,
        gov.cells[SOVEREIGN_CELL_CENTRAL].norm.i_memory,
        gov.cells[SOVEREIGN_CELL_CENTRAL].norm.i_cpu,
        gov.cells[SOVEREIGN_CELL_CENTRAL].norm.i_latency,
        gov.central_telemetry.cycle_actual_ns,
        gov.central_telemetry.cycle_target_ns,
        core0_jitter_ns,
        gov.central_telemetry.mem_used_bytes,
        evaluator_cell_state_name(crit_st),
        gov.cells[SOVEREIGN_CELL_CRITICAL].psi_k,
        gov.cells[SOVEREIGN_CELL_CRITICAL].norm.i_thermal,
        gov.cells[SOVEREIGN_CELL_CRITICAL].norm.i_memory,
        gov.cells[SOVEREIGN_CELL_CRITICAL].norm.i_cpu,
        gov.cells[SOVEREIGN_CELL_CRITICAL].norm.i_latency,
        evaluator_cell_state_name(cog_st),
        gov.cells[SOVEREIGN_CELL_COGNITIVE].psi_k,
        gov.cells[SOVEREIGN_CELL_COGNITIVE].norm.i_thermal,
        gov.cells[SOVEREIGN_CELL_COGNITIVE].norm.i_memory,
        gov.cells[SOVEREIGN_CELL_COGNITIVE].norm.i_cpu,
        gov.cells[SOVEREIGN_CELL_COGNITIVE].norm.i_latency,
        gov.approved_policy.kp,
        gov.approved_policy.ki,
        gov.approved_policy.kd,
        gov.approved_policy.noncritical_poll_interval_ns,
        gov.approved_policy.w_thermal,
        gov.approved_policy.w_memory,
        gov.approved_policy.w_cpu,
        gov.approved_policy.w_latency,
        gov.approved_policy.blend_alpha);

    if (written <= 0) {
        return EIO;
    }
    total_len = ((size_t)written < sizeof(report)) ? (size_t)written : (sizeof(report) - 1U);

    if ((ocb->offset < 0) || ((size_t)ocb->offset >= total_len)) {
        _IO_SET_READ_NBYTES(ctp, 0);
        return _RESMGR_NPARTS(0);
    }

    avail  = total_len - (size_t)ocb->offset;
    nbytes = ((size_t)msg->i.nbytes < avail) ? (size_t)msg->i.nbytes : avail;

    if (MsgReply(ctp->rcvid, (long)nbytes, report + (size_t)ocb->offset, nbytes) == -1) {
        int err = errno;
        polarize_fail_loud("central_sovereign", "MsgReply(/dev/sovereign/fabric)", err, "Read reply failed");
        return err;
    }

    ocb->offset += (off_t)nbytes;
    if (nbytes > 0U) {
        ocb->attr->flags |= IOFUNC_ATTR_ATIME;
    }
    return _RESMGR_NOREPLY;
}

static void *resmgr_service_thread(void *arg)
{
    central_runtime_ctx_t *ctx = (central_runtime_ctx_t *)arg;

    /* Run Resource Manager below priority 60 so operator reads never delay 5 ms evaluator */
    (void)polarize_set_scheduler(SCHED_FIFO, CENTRAL_RESMGR_THREAD_PRIO);

    while (!g_shutdown_requested) {
        dispatch_context_t *rc_ctp = dispatch_block(ctx->ctp);
        if (rc_ctp == NULL) {
            if (g_shutdown_requested || (errno == EINTR)) {
                break;
            }
            polarize_fail_loud(
                "central_sovereign",
                "dispatch_block",
                errno,
                "Resource Manager dispatch_block returned NULL");
            break;
        }
        (void)dispatch_handler(rc_ctp);
    }

    return NULL;
}

static resmgr_connect_funcs_t g_connect_funcs;
static resmgr_io_funcs_t      g_io_funcs;
static iofunc_attr_t          g_io_attr;

static int start_fabric_resmgr(central_runtime_ctx_t *ctx)
{
    resmgr_attr_t rattr;
    int           th_status;

    errno = 0;
    ctx->dpp = dispatch_create();
    if (ctx->dpp == NULL) {
        int err = (errno != 0) ? errno : ENOMEM;
        polarize_fail_loud(
            "central_sovereign",
            "dispatch_create",
            err,
            "Failed to allocate QNX Resource Manager dispatch handle");
        return -1;
    }

    memset(&rattr, 0, sizeof(rattr));
    rattr.nparts_max   = 1;
    rattr.msg_max_size = 2048;

    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &g_connect_funcs, _RESMGR_IO_NFUNCS, &g_io_funcs);
    g_io_funcs.read = fabric_io_read;

    iofunc_attr_init(&g_io_attr, S_IFNAM | 0444, NULL, NULL);

    errno = 0;
    ctx->resmgr_id = resmgr_attach(
        ctx->dpp,
        &rattr,
        SOVEREIGN_RESMGR_FABRIC_PATH,
        _FTYPE_ANY,
        0,
        &g_connect_funcs,
        &g_io_funcs,
        &g_io_attr);
    if (ctx->resmgr_id == -1) {
        int err = (errno != 0) ? errno : EPERM;
        polarize_fail_loud(
            "central_sovereign",
            "resmgr_attach(/dev/sovereign/fabric)",
            err,
            SOVEREIGN_RESMGR_FABRIC_PATH);
        return -1;
    }

    errno = 0;
    ctx->ctp = dispatch_context_alloc(ctx->dpp);
    if (ctx->ctp == NULL) {
        int err = (errno != 0) ? errno : ENOMEM;
        polarize_fail_loud(
            "central_sovereign",
            "dispatch_context_alloc",
            err,
            "Failed to allocate dispatch context for /dev/sovereign/fabric");
        return -1;
    }

    th_status = pthread_create(&ctx->resmgr_tid, NULL, resmgr_service_thread, ctx);
    if (th_status != EOK) {
        polarize_fail_loud(
            "central_sovereign",
            "pthread_create(resmgr_service_thread)",
            th_status,
            "Failed to spawn Resource Manager service thread");
        return -1;
    }
    ctx->resmgr_thread_started = true;
    return 0;
}

static int init_shared_memory(central_runtime_ctx_t *ctx)
{
    uint64_t cps;
    uint64_t boot_ns = 0ULL;

    errno = 0;
    ctx->shm_fd = shm_open(SOVEREIGN_SHM_NAME, O_CREAT | O_RDWR, 0660);
    if (ctx->shm_fd == -1) {
        int err = (errno != 0) ? errno : EACCES;
        polarize_fail_loud("central_sovereign", "shm_open", err, SOVEREIGN_SHM_FS_PATH);
        return -1;
    }

    errno = 0;
    if (ftruncate(ctx->shm_fd, (off_t)sizeof(sovereign_shm_t)) == -1) {
        int err = (errno != 0) ? errno : ENOSPC;
        polarize_fail_loud("central_sovereign", "ftruncate(sovereign_shm)", err, SOVEREIGN_SHM_FS_PATH);
        return -1;
    }

    errno = 0;
    ctx->shm = (sovereign_shm_t *)mmap(
        NULL,
        sizeof(sovereign_shm_t),
        PROT_READ | PROT_WRITE,
        MAP_SHARED,
        ctx->shm_fd,
        0);
    if (ctx->shm == MAP_FAILED) {
        int err = (errno != 0) ? errno : ENOMEM;
        ctx->shm = NULL;
        polarize_fail_loud("central_sovereign", "mmap(sovereign_shm)", err, SOVEREIGN_SHM_FS_PATH);
        return -1;
    }

    cps = polarize_cycles_per_sec();
    if ((cps == 0ULL) || (polarize_timestamp_ns(&boot_ns) != 0)) {
        return -1;
    }

    memset(ctx->shm, 0, sizeof(sovereign_shm_t));
    ctx->shm->header.magic             = SOVEREIGN_SHM_MAGIC;
    ctx->shm->header.version           = SOVEREIGN_SHM_VERSION;
    ctx->shm->header.struct_size       = (uint64_t)sizeof(sovereign_shm_t);
    ctx->shm->header.cycles_per_sec    = cps;
    ctx->shm->header.boot_timestamp_ns = boot_ns;
    ctx->shm->header.active_domain_id  = 0U;
    sovereign_init_default_safety_bounds(&ctx->shm->header.safety_bounds);

    atomic_store_explicit(&ctx->shm->critical_slot.seq, 0ULL, memory_order_relaxed);
    atomic_store_explicit(&ctx->shm->governance_slot.seq, 0ULL, memory_order_relaxed);
    atomic_store_explicit(&ctx->shm->cognitive_slot.seq, 0ULL, memory_order_relaxed);
    atomic_store_explicit(&ctx->shm->header.fabric_initialized, 1U, memory_order_release);

    return 0;
}

static void cleanup_runtime(central_runtime_ctx_t *ctx)
{
    g_shutdown_requested = 1;

    if (ctx->resmgr_thread_started) {
        /* Trigger non-blocking wakeup on /dev/sovereign/fabric so dispatch_block exits cleanly */
        int wake_fd = open(SOVEREIGN_RESMGR_FABRIC_PATH, O_RDONLY | O_NONBLOCK);
        if (wake_fd >= 0) {
            (void)close(wake_fd);
        } else {
            (void)pthread_kill(ctx->resmgr_tid, SIGTERM);
        }
        (void)pthread_join(ctx->resmgr_tid, NULL);
        ctx->resmgr_thread_started = false;
    }

    if ((ctx->dpp != NULL) && (ctx->resmgr_id != -1)) {
        (void)resmgr_detach(ctx->dpp, ctx->resmgr_id, _RESMGR_DETACH_ALL);
        ctx->resmgr_id = -1;
    }
    if (ctx->ctp != NULL) {
        dispatch_context_free(ctx->ctp);
        ctx->ctp = NULL;
    }
    if (ctx->dpp != NULL) {
        (void)dispatch_destroy(ctx->dpp);
        ctx->dpp = NULL;
    }

    if (ctx->shm != NULL) {
        atomic_store_explicit(&ctx->shm->header.fabric_initialized, 0U, memory_order_release);
        (void)munmap(ctx->shm, sizeof(sovereign_shm_t));
        ctx->shm = NULL;
    }
    if (ctx->shm_fd >= 0) {
        (void)close(ctx->shm_fd);
        ctx->shm_fd = -1;
    }
    if (!ctx->keep_shm_on_exit) {
        (void)shm_unlink(SOVEREIGN_SHM_NAME);
    }

    disconnect_ham_optional(ctx);
}

int main(int argc, char *argv[])
{
    uint64_t                 max_cycles = 0ULL;
    int                      arg_i;
    evaluator_config_t       eval_cfg;
    evaluator_snapshot_t     eval_snap;
    policy_interlock_state_t interlock_state;
    polarize_mem_stats_t     mem_stats;
    sovereign_raw_telemetry_t central_raw;
    struct timespec          next_wakeup;
    uint64_t                 eval_period_ns;
    uint64_t                 prev_wakeup_cycles = 0ULL;
    uint64_t                 prev_compute_ns    = 0ULL;
    uint64_t                 eval_counter       = 0ULL;

    memset(&g_ctx, 0, sizeof(g_ctx));
    g_ctx.shm_fd    = -1;
    g_ctx.resmgr_id = -1;
    atomic_store_explicit(
        &g_ctx.critical_cell_state,
        (uint32_t)EVALUATOR_CELL_OFFLINE_STANDBY,
        memory_order_relaxed);
    atomic_store_explicit(
        &g_ctx.cognitive_cell_state,
        (uint32_t)EVALUATOR_CELL_OFFLINE_STANDBY,
        memory_order_relaxed);

    for (arg_i = 1; arg_i < argc; ++arg_i) {
        if ((strcmp(argv[arg_i], "--max-cycles") == 0) && ((arg_i + 1) < argc)) {
            max_cycles = strtoull(argv[++arg_i], NULL, 10);
        } else if (strcmp(argv[arg_i], "--keep-shm") == 0) {
            g_ctx.keep_shm_on_exit = true;
        } else if (strcmp(argv[arg_i], "--enable-ham") == 0) {
            g_ctx.ham_enabled = true;
        } else {
            polarize_fail_loud(
                "central_sovereign",
                "cli_args",
                EINVAL,
                argv[arg_i]);
            return EXIT_FAILURE;
        }
    }

    if (install_signal_handlers() != 0) {
        return EXIT_FAILURE;
    }

    /*
     * Law 5 Zone 0 Hardware Polarization Enforcement:
     *   Core 0 exclusively (_NTO_TCTL_RUNMASK = 0x1),
     *   Physical RAM page lock (mlockall MCL_CURRENT | MCL_FUTURE),
     *   Deterministic real-time scheduler (SCHED_FIFO Priority 60).
     */
    if (polarize_apply_zone(POLARIZE_ZONE_CENTRAL, 0ULL) != 0) {
        return EXIT_FAILURE;
    }

    if (connect_ham_optional(&g_ctx) != 0) {
        cleanup_runtime(&g_ctx);
        return EXIT_FAILURE;
    }

    if (init_shared_memory(&g_ctx) != 0) {
        cleanup_runtime(&g_ctx);
        return EXIT_FAILURE;
    }

    if (start_fabric_resmgr(&g_ctx) != 0) {
        cleanup_runtime(&g_ctx);
        return EXIT_FAILURE;
    }

    evaluator_init(&eval_cfg, &eval_snap);
    policy_interlock_init(&interlock_state, &g_ctx.shm->header.safety_bounds);

    memset(&mem_stats, 0, sizeof(mem_stats));
    if (polarize_query_process_memory(0, &mem_stats) != 0) {
        cleanup_runtime(&g_ctx);
        return EXIT_FAILURE;
    }

    eval_period_ns = g_ctx.shm->header.safety_bounds.central_eval_period_ns;
    memset(&central_raw, 0, sizeof(central_raw));
    central_raw.mem_quota_bytes = POLARIZE_DEFAULT_CRITICAL_QUOTA;
    central_raw.cycle_target_ns = eval_period_ns;
    central_raw.jitter_max_ns   = CENTRAL_DEFAULT_JITTER_MAX_NS;
    central_raw.temp_celsius    = CENTRAL_NOMINAL_TEMP_CELSIUS;
    central_raw.status_flags    = SOVEREIGN_FLAG_CELL_ALIVE |
                                  (g_ctx.ham_enabled ? SOVEREIGN_FLAG_HAM_REGISTERED : 0U);

    if (clock_gettime(CLOCK_MONOTONIC, &next_wakeup) == -1) {
        polarize_fail_loud("central_sovereign", "clock_gettime(CLOCK_MONOTONIC)", errno, "Timer init failed");
        cleanup_runtime(&g_ctx);
        return EXIT_FAILURE;
    }

    (void)fprintf(
        stdout,
        "[CENTRAL_CORE] Polarized on Core 0 (SCHED_FIFO prio 60, mlockall active) | "
        "SHM=%s | ResMgr=%s | period=%" PRIu64 " ns\n",
        SOVEREIGN_SHM_FS_PATH,
        SOVEREIGN_RESMGR_FABRIC_PATH,
        eval_period_ns);
    (void)fflush(stdout);

    /*
     * Deterministic 5 ms Multi-Variable Evaluation & Governance Loop
     */
    while (!g_shutdown_requested) {
        uint64_t cycle_start_cycles = polarize_read_cycles();
        uint64_t work_end_cycles;
        uint64_t now_ns             = 0ULL;
        uint64_t cycle_actual_ns    = eval_period_ns;

        if (polarize_timestamp_ns(&now_ns) != 0) {
            break;
        }

        if (eval_counter > 0ULL) {
            if (polarize_measure_elapsed_ns(
                    prev_wakeup_cycles,
                    cycle_start_cycles,
                    &cycle_actual_ns) != 0) {
                break;
            }
        }
        prev_wakeup_cycles = cycle_start_cycles;

        /* Refresh real QNX /proc/self/as RAM measurement at deterministic stride */
        if ((eval_counter % CENTRAL_MEM_SAMPLE_STRIDE) == 0ULL) {
            (void)polarize_query_process_memory(0, &mem_stats);
        }

        central_raw.timestamp_ns        = now_ns;
        central_raw.cycle_count         = eval_counter + 1ULL;
        central_raw.mem_used_bytes      = mem_stats.private_ram_bytes;
        central_raw.cycle_actual_ns     = cycle_actual_ns;
        central_raw.cpu_utilization_pct = (eval_period_ns > 0ULL)
                                              ? ((100.0 * (double)prev_compute_ns) / (double)eval_period_ns)
                                              : 0.0;

        /* Mirror thermal sensor reading from Critical Cell plant interface when active */
        if (eval_snap.critical_state == EVALUATOR_CELL_ACTIVE) {
            central_raw.temp_celsius          = eval_snap.last_critical_payload.telemetry.temp_celsius;
            central_raw.temp_gradient_c_per_s = eval_snap.last_critical_payload.telemetry.temp_gradient_c_per_s;
        }

        evaluator_step(
            g_ctx.shm,
            &central_raw,
            &interlock_state.approved_policy,
            &eval_cfg,
            now_ns,
            &eval_snap);

        policy_interlock_step(
            &interlock_state,
            &eval_snap,
            &g_ctx.shm->header.safety_bounds);

        /* Publish lock-free governance state to shared memory */
        (void)sovereign_seq_write_begin(&g_ctx.shm->governance_slot.seq);
        g_ctx.shm->governance_slot.data.central_telemetry = central_raw;
        memcpy(
            g_ctx.shm->governance_slot.data.cells,
            eval_snap.cells,
            sizeof(eval_snap.cells));
        g_ctx.shm->governance_slot.data.omega_global           = eval_snap.omega_global;
        g_ctx.shm->governance_slot.data.active_mode            = (uint32_t)interlock_state.active_mode;
        g_ctx.shm->governance_slot.data.overrule_flags         = interlock_state.overrule_flags;
        g_ctx.shm->governance_slot.data.overrule_count         = interlock_state.overrule_count;
        g_ctx.shm->governance_slot.data.evaluation_count       = eval_counter + 1ULL;
        g_ctx.shm->governance_slot.data.last_eval_timestamp_ns = now_ns;
        g_ctx.shm->governance_slot.data.approved_policy        = interlock_state.approved_policy;
        sovereign_seq_write_end(&g_ctx.shm->governance_slot.seq);

        atomic_store_explicit(
            &g_ctx.critical_cell_state,
            (uint32_t)eval_snap.critical_state,
            memory_order_release);
        atomic_store_explicit(
            &g_ctx.cognitive_cell_state,
            (uint32_t)eval_snap.cognitive_state,
            memory_order_release);
        atomic_store_explicit(
            &g_ctx.accepted_proposals,
            interlock_state.accepted_proposal_count,
            memory_order_release);

        work_end_cycles = polarize_read_cycles();
        (void)polarize_measure_elapsed_ns(cycle_start_cycles, work_end_cycles, &prev_compute_ns);

        eval_counter += 1ULL;
        if ((max_cycles > 0ULL) && (eval_counter >= max_cycles)) {
            break;
        }

        timespec_add_ns(&next_wakeup, eval_period_ns);
        for (;;) {
            int sleep_rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next_wakeup, NULL);
            if (sleep_rc == 0) {
                break;
            }
            if ((sleep_rc == EINTR) && !g_shutdown_requested) {
                continue;
            }
            if (!g_shutdown_requested) {
                polarize_fail_loud(
                    "central_sovereign",
                    "clock_nanosleep",
                    sleep_rc,
                    "Deterministic timer sleep interrupted");
            }
            break;
        }
    }

    (void)fprintf(
        stdout,
        "[CENTRAL_CORE] Clean shutdown after %" PRIu64 " cycles | final_mode=%s | omega=%.4f\n",
        eval_counter,
        sovereign_mode_name(interlock_state.active_mode),
        eval_snap.omega_global);
    (void)fflush(stdout);

    cleanup_runtime(&g_ctx);
    return EXIT_SUCCESS;
}

#else /* !__QNXNTO__ — Non-QNX Host Syntax-Verification Build Only (Law 1: Zero Synthetic Fallbacks) */

int main(int argc, char *argv[])
{
    (void)argc;
    (void)argv;
    polarize_fail_loud(
        "central_sovereign",
        "startup",
        ENOSYS,
        "Native QNX 8.0 microkernel (__QNXNTO__) is required to run central_sovereign (/dev/sovereign/fabric)");
    return EXIT_FAILURE;
}

#endif /* __QNXNTO__ */
