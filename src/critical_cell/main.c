/* src/critical_cell/main.c */
#include "controller.h"
#include "polarization.h"
#include "sovereign_shm.h"

#include <ctype.h>
#include <errno.h>
#include <inttypes.h>
#include <math.h>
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

#define CRITICAL_RESMGR_THREAD_PRIO     20
#define CRITICAL_MEM_SAMPLE_STRIDE      100ULL /* Sample /proc/self/as every 100 ms */
#define CRITICAL_HAM_HEARTBEAT_STRIDE   100ULL /* Pulse HAM heartbeat every 100 ms */
#define CRITICAL_HAM_PERIOD_NS          250000000ULL
#define CRITICAL_SHM_WAIT_ATTEMPTS      50U
#define CRITICAL_SHM_WAIT_STEP_NS       20000000L
#define NS_PER_SEC_LONG                 1000000000L

typedef struct plant_status_snapshot {
    critical_controller_state_t ctrl;
    uint64_t                    cycle_count;
    uint64_t                    timestamp_ns;
    uint64_t                    mem_used_bytes;
    uint64_t                    mem_quota_bytes;
    double                      cpu_utilization_pct;
    bool                        ham_registered;
} plant_status_snapshot_t;

typedef struct plant_status_slot {
    _Alignas(SOVEREIGN_CACHELINE_BYTES)
    _Atomic uint64_t        seq;
    uint64_t                pad_seq[7];
    plant_status_snapshot_t data;
} plant_status_slot_t;

typedef struct plant_cmd_slot {
    _Alignas(SOVEREIGN_CACHELINE_BYTES)
    _Atomic uint64_t      seq;
    uint64_t              pad_seq[7];
    plant_fault_command_t data;
} plant_cmd_slot_t;

#ifndef SOVEREIGN_ENABLE_HAM
typedef void ham_entity_opaque_t;
typedef int (*ham_connect_fn_t)(unsigned flags);
typedef ham_entity_opaque_t *(*ham_attach_self_fn_t)(
    const char *ename,
    uint64_t    hpdl,
    int         hpdl_missed_low,
    int         hpdl_missed_high,
    unsigned    flags);
typedef int (*ham_heartbeat_fn_t)(void);
typedef int (*ham_detach_self_fn_t)(ham_entity_opaque_t *ehdl, unsigned flags);
typedef int (*ham_disconnect_fn_t)(unsigned flags);
#endif

typedef struct critical_runtime_ctx {
    sovereign_shm_t      *shm;
    int                   shm_fd;
    bool                  created_standalone_shm;
    uint64_t              quota_bytes;
    dispatch_t           *dpp;
    dispatch_context_t   *ctp;
    int                   resmgr_id;
    pthread_t             resmgr_tid;
    bool                  resmgr_thread_started;
    bool                  require_ham;
    bool                  ham_registered;
#ifdef SOVEREIGN_ENABLE_HAM
    ham_entity_t         *ham_entity;
#else
    void                 *ham_dl_handle;
    ham_entity_opaque_t  *ham_entity;
    ham_heartbeat_fn_t    fn_ham_heartbeat;
    ham_detach_self_fn_t  fn_ham_detach_self;
    ham_disconnect_fn_t   fn_ham_disconnect;
#endif
    plant_fault_command_t staged_cmd;
    plant_cmd_slot_t      cmd_slot;
    plant_status_slot_t   status_slot;
} critical_runtime_ctx_t;

static volatile sig_atomic_t g_shutdown_requested = 0;
static critical_runtime_ctx_t g_ctx;

static void critical_signal_handler(int signo)
{
    (void)signo;
    g_shutdown_requested = 1;
}

static int install_signal_handlers(void)
{
    struct sigaction sa;

    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = critical_signal_handler;
    (void)sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;

    if (sigaction(SIGINT, &sa, NULL) == -1) {
        int err = errno;
        polarize_fail_loud("critical_cell", "sigaction(SIGINT)", err, "Unable to bind SIGINT");
        return -1;
    }
    if (sigaction(SIGTERM, &sa, NULL) == -1) {
        int err = errno;
        polarize_fail_loud("critical_cell", "sigaction(SIGTERM)", err, "Unable to bind SIGTERM");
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

/*
 * Law 5 Zone 1 Hardware Polarization Enforcement:
 *   - Pin exclusively to Core 1 (runmask = 0x2 / POLARIZE_COREMASK_CRITICAL)
 *   - Enforce strict virtual address-space quota via setrlimit(RLIMIT_AS)
 *   - Elevate control thread to SCHED_FIFO priority 45 (POLARIZE_PRIO_CRITICAL)
 */
static int enforce_zone1_polarization(uint64_t quota_bytes)
{
    if (polarize_bind_core_mask(0x02U, true) != 0) {
        return -1;
    }
    if (polarize_limit_address_space(quota_bytes) != 0) {
        return -1;
    }
    if (polarize_set_scheduler(SCHED_FIFO, 45) != 0) {
        return -1;
    }
    return 0;
}

/*
 * Law 6 Native QNX High Availability Manager (libham) Registration:
 *   Connects to hamd, attaches self as a heartbeat-monitored entity, and emits
 *   explicit [FAIL_LOUD] diagnostics if hamd is not yet started on the target image.
 */
static int register_with_qnx_ham(critical_runtime_ctx_t *ctx)
{
#ifdef SOVEREIGN_ENABLE_HAM
    errno = 0;
    if (ham_connect(0) == -1) {
        int err = (errno != 0) ? errno : ENOENT;
        polarize_fail_loud(
            "critical_cell",
            "ham_connect",
            err,
            "QNX hamd guardian not started on target image; continuing in standalone polarized mode unless --require-ham is set");
        return ctx->require_ham ? -1 : 0;
    }

    errno = 0;
    ctx->ham_entity = ham_attach_self("critical_cell", CRITICAL_HAM_PERIOD_NS, 2, 4, 0);
    if (ctx->ham_entity == NULL) {
        int err = (errno != 0) ? errno : EEXIST;
        polarize_fail_loud(
            "critical_cell",
            "ham_attach_self(critical_cell)",
            err,
            "Unable to register self-attached HAM entity with hamd");
        (void)ham_disconnect(0);
        return ctx->require_ham ? -1 : 0;
    }

    ctx->ham_registered = true;
    return 0;
#else
    ham_connect_fn_t     fn_connect     = NULL;
    ham_attach_self_fn_t fn_attach_self = NULL;

    ctx->ham_dl_handle = dlopen("libham.so", RTLD_NOW);
    if (ctx->ham_dl_handle == NULL) {
        ctx->ham_dl_handle = dlopen("libham.so.2", RTLD_NOW);
    }
    if (ctx->ham_dl_handle == NULL) {
        polarize_fail_loud(
            "critical_cell",
            "dlopen(libham.so)",
            ELIBACC,
            dlerror());
        return ctx->require_ham ? -1 : 0;
    }

    *(void **)(&fn_connect)               = dlsym(ctx->ham_dl_handle, "ham_connect");
    *(void **)(&fn_attach_self)           = dlsym(ctx->ham_dl_handle, "ham_attach_self");
    *(void **)(&ctx->fn_ham_heartbeat)    = dlsym(ctx->ham_dl_handle, "ham_heartbeat");
    *(void **)(&ctx->fn_ham_detach_self)  = dlsym(ctx->ham_dl_handle, "ham_detach_self");
    *(void **)(&ctx->fn_ham_disconnect)   = dlsym(ctx->ham_dl_handle, "ham_disconnect");

    if ((fn_connect == NULL) || (fn_attach_self == NULL) || (ctx->fn_ham_heartbeat == NULL)) {
        polarize_fail_loud(
            "critical_cell",
            "dlsym(libham)",
            ENOSYS,
            "Required QNX HAM symbols missing from libham shared object");
        (void)dlclose(ctx->ham_dl_handle);
        ctx->ham_dl_handle = NULL;
        return ctx->require_ham ? -1 : 0;
    }

    errno = 0;
    if (fn_connect(0U) == -1) {
        int err = (errno != 0) ? errno : ENOENT;
        polarize_fail_loud(
            "critical_cell",
            "ham_connect",
            err,
            "QNX hamd guardian not started on target image; continuing in standalone polarized mode unless --require-ham is set");
        (void)dlclose(ctx->ham_dl_handle);
        ctx->ham_dl_handle = NULL;
        return ctx->require_ham ? -1 : 0;
    }

    errno = 0;
    ctx->ham_entity = fn_attach_self("critical_cell", CRITICAL_HAM_PERIOD_NS, 2, 4, 0U);
    if (ctx->ham_entity == NULL) {
        int err = (errno != 0) ? errno : EEXIST;
        polarize_fail_loud(
            "critical_cell",
            "ham_attach_self(critical_cell)",
            err,
            "Unable to attach critical_cell entity to QNX hamd");
        if (ctx->fn_ham_disconnect != NULL) {
            (void)ctx->fn_ham_disconnect(0U);
        }
        (void)dlclose(ctx->ham_dl_handle);
        ctx->ham_dl_handle = NULL;
        return ctx->require_ham ? -1 : 0;
    }

    ctx->ham_registered = true;
    return 0;
#endif
}

static void pulse_qnx_ham_heartbeat(critical_runtime_ctx_t *ctx)
{
    if (!ctx->ham_registered) {
        return;
    }
#ifdef SOVEREIGN_ENABLE_HAM
    errno = 0;
    if (ham_heartbeat() == -1) {
        polarize_fail_loud(
            "critical_cell",
            "ham_heartbeat",
            errno,
            "HAM heartbeat delivery failed");
    }
#else
    if (ctx->fn_ham_heartbeat != NULL) {
        errno = 0;
        if (ctx->fn_ham_heartbeat() == -1) {
            polarize_fail_loud(
                "critical_cell",
                "ham_heartbeat",
                errno,
                "HAM heartbeat delivery failed");
        }
    }
#endif
}

static void unregister_qnx_ham(critical_runtime_ctx_t *ctx)
{
#ifdef SOVEREIGN_ENABLE_HAM
    if (ctx->ham_registered) {
        if (ctx->ham_entity != NULL) {
            (void)ham_detach_self(ctx->ham_entity, 0);
            ctx->ham_entity = NULL;
        }
        (void)ham_disconnect(0);
        ctx->ham_registered = false;
    }
#else
    if (ctx->ham_registered) {
        if ((ctx->ham_entity != NULL) && (ctx->fn_ham_detach_self != NULL)) {
            (void)ctx->fn_ham_detach_self(ctx->ham_entity, 0U);
            ctx->ham_entity = NULL;
        }
        if (ctx->fn_ham_disconnect != NULL) {
            (void)ctx->fn_ham_disconnect(0U);
        }
        ctx->ham_registered = false;
    }
    if (ctx->ham_dl_handle != NULL) {
        (void)dlclose(ctx->ham_dl_handle);
        ctx->ham_dl_handle = NULL;
    }
#endif
}

/*
 * Native QNX Resource Manager Read Handler for /dev/sovereign/plant
 */
static int plant_io_read(resmgr_context_t *ctp, io_read_t *msg, RESMGR_OCB_T *ocb)
{
    int                     nonblock = 0;
    int                     status;
    plant_status_snapshot_t snap;
    uint64_t                snap_seq = 0ULL;
    bool                    snap_ok;
    bool                    fault_active;
    char                    report[2048];
    int                     written;
    size_t                  total_len;
    size_t                  avail;
    size_t                  nbytes;

    status = iofunc_read_verify(ctp, msg, ocb, &nonblock);
    if (status != EOK) {
        return status;
    }
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE) {
        return ENOSYS;
    }

    memset(&snap, 0, sizeof(snap));
    snap_ok = sovereign_seqlock_read_bounded(
        &g_ctx.status_slot.seq,
        &g_ctx.status_slot.data,
        &snap,
        sizeof(snap),
        &snap_seq);
    if (!snap_ok || (snap_seq == 0ULL)) {
        return EAGAIN;
    }

    fault_active = controller_is_fault_injected(&snap.ctrl);

    written = snprintf(
        report,
        sizeof(report),
        "========================================================================\n"
        "QNX SOVEREIGN CRITICAL CELL & PLANT — /dev/sovereign/plant\n"
        "========================================================================\n"
        "cycle_count        : %" PRIu64 "\n"
        "timestamp_ns       : %" PRIu64 "\n"
        "observed_mode      : %s (%s)\n"
        "ham_guardian       : %s\n"
        "fault_test_marker  : %s\n"
        "  thermal_fault    : %s (target=%.2f C)\n"
        "  load_fault       : %s (torque=%.3f)\n"
        "------------------------------------------------------------------------\n"
        "[ACTUATOR & THERMAL PLANT STATE]\n"
        "  setpoint         : %.4f\n"
        "  position         : %.4f\n"
        "  velocity         : %.4f\n"
        "  control_output   : %.4f\n"
        "  tracking_error   : %.4f\n"
        "  temp_celsius     : %.3f C\n"
        "  temp_slope       : %.3f C/s\n"
        "------------------------------------------------------------------------\n"
        "[ACTIVE PID GAINS & CORE 1 DETERMINISM (1 ms / 1,000,000 ns)]\n"
        "  Kp=%.4f  Ki=%.4f  Kd=%.4f  fallback_lock=%s\n"
        "  period_ns=%" PRIu64 "  last_jitter_ns=%" PRIu64 "  max_jitter_ns=%" PRIu64 "  rms_jitter_ns=%.2f\n"
        "  cpu_util=%.2f%%  ram_used=%" PRIu64 " / %" PRIu64 " bytes\n"
        "========================================================================\n",
        snap.cycle_count,
        snap.timestamp_ns,
        sovereign_mode_name(snap.ctrl.observed_mode),
        snap.ctrl.central_online ? "CENTRAL_ONLINE" : "CENTRAL_OFFLINE_SAFE_HOLD",
        snap.ham_registered ? "REGISTERED" : "STANDALONE",
        fault_active ? "FAULT_INJECTION_TEST" : "NOMINAL_OPERATION",
        snap.ctrl.active_fault.thermal_fault_active ? "ACTIVE" : "INACTIVE",
        snap.ctrl.active_fault.injected_temp_celsius,
        snap.ctrl.active_fault.load_fault_active ? "ACTIVE" : "INACTIVE",
        snap.ctrl.active_fault.injected_load_torque,
        snap.ctrl.setpoint,
        snap.ctrl.position,
        snap.ctrl.velocity,
        snap.ctrl.control_output,
        snap.ctrl.tracking_error,
        snap.ctrl.temp_celsius,
        snap.ctrl.temp_gradient_c_per_s,
        snap.ctrl.active_kp,
        snap.ctrl.active_ki,
        snap.ctrl.active_kd,
        snap.ctrl.safe_hold_fallback_active ? "TRUE" : "FALSE",
        snap.ctrl.jitter.last_period_ns,
        snap.ctrl.jitter.last_jitter_ns,
        snap.ctrl.jitter.max_jitter_ns,
        snap.ctrl.jitter.rms_jitter_ns,
        snap.cpu_utilization_pct,
        snap.mem_used_bytes,
        snap.mem_quota_bytes);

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
        polarize_fail_loud("critical_cell", "MsgReply(/dev/sovereign/plant)", err, "Read reply failed");
        return err;
    }

    ocb->offset += (off_t)nbytes;
    if (nbytes > 0U) {
        ocb->attr->flags |= IOFUNC_ATTR_ATIME;
    }
    return _RESMGR_NOREPLY;
}

static char *trim_whitespace(char *str)
{
    char *end;
    while ((*str != '\0') && isspace((unsigned char)*str)) {
        ++str;
    }
    if (*str == '\0') {
        return str;
    }
    end = str + strlen(str) - 1;
    while ((end > str) && isspace((unsigned char)*end)) {
        *end = '\0';
        --end;
    }
    return str;
}

static int apply_single_plant_token(const char *token, plant_fault_command_t *cmd)
{
    char  *endptr = NULL;
    double parsed_val;

    if (*token == '\0') {
        return 0;
    }

    if ((strcmp(token, "clear_fault") == 0) || (strcmp(token, "reset") == 0)) {
        cmd->thermal_fault_active   = false;
        cmd->load_fault_active      = false;
        cmd->manual_setpoint_active = false;
        cmd->injected_temp_celsius  = 0.0;
        cmd->injected_load_torque   = 0.0;
        cmd->manual_setpoint        = 0.0;
        (void)fprintf(
            stdout,
            "[CRITICAL_CELL] Fault injection cleared via /dev/sovereign/plant; returning to nominal operation\n");
        (void)fflush(stdout);
        return 0;
    }

    if (strncmp(token, "inject_thermal=", 15) == 0) {
        errno      = 0;
        parsed_val = strtod(token + 15, &endptr);
        if ((endptr == (token + 15)) || (*endptr != '\0') || (errno == ERANGE) ||
            !isfinite(parsed_val) || (parsed_val < 0.0) || (parsed_val > 150.0)) {
            return EINVAL;
        }
        cmd->thermal_fault_active  = true;
        cmd->injected_temp_celsius = parsed_val;
        (void)fprintf(
            stdout,
            "[CRITICAL_CELL] [FAULT_INJECTION_TEST] inject_thermal=%.2f C activated\n",
            parsed_val);
        (void)fflush(stdout);
        return 0;
    }

    if (strncmp(token, "inject_load=", 12) == 0) {
        errno      = 0;
        parsed_val = strtod(token + 12, &endptr);
        if ((endptr == (token + 12)) || (*endptr != '\0') || (errno == ERANGE) ||
            !isfinite(parsed_val) || (parsed_val < 0.0) || (parsed_val > 10.0)) {
            return EINVAL;
        }
        cmd->load_fault_active    = true;
        cmd->injected_load_torque = parsed_val;
        (void)fprintf(
            stdout,
            "[CRITICAL_CELL] [FAULT_INJECTION_TEST] inject_load=%.3f activated\n",
            parsed_val);
        (void)fflush(stdout);
        return 0;
    }

    if (strncmp(token, "setpoint=", 9) == 0) {
        errno      = 0;
        parsed_val = strtod(token + 9, &endptr);
        if ((endptr == (token + 9)) || (*endptr != '\0') || (errno == ERANGE) ||
            !isfinite(parsed_val) || (parsed_val < -10.0) || (parsed_val > 10.0)) {
            return EINVAL;
        }
        cmd->manual_setpoint_active = true;
        cmd->manual_setpoint        = parsed_val;
        (void)fprintf(
            stdout,
            "[CRITICAL_CELL] Manual deterministic setpoint=%.4f applied\n",
            parsed_val);
        (void)fflush(stdout);
        return 0;
    }

    return EINVAL;
}

/*
 * Native QNX Resource Manager Write Handler for /dev/sovereign/plant:
 * Supports live fault injection:
 *   echo "inject_thermal=82.5" > /dev/sovereign/plant
 *   echo "inject_load=0.90"    > /dev/sovereign/plant
 *   echo "clear_fault"         > /dev/sovereign/plant
 */
static int plant_io_write(resmgr_context_t *ctp, io_write_t *msg, RESMGR_OCB_T *ocb)
{
    int                   nonblock = 0;
    int                   status;
    size_t                nbytes;
    ssize_t               got;
    char                  cmd_buf[256];
    char                 *saveptr = NULL;
    char                 *tok;
    plant_fault_command_t next_cmd;

    status = iofunc_write_verify(ctp, msg, ocb, &nonblock);
    if (status != EOK) {
        return status;
    }
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE) {
        return ENOSYS;
    }

    nbytes = (size_t)msg->i.nbytes;
    if (nbytes == 0U) {
        _IO_SET_WRITE_NBYTES(ctp, 0);
        return EOK;
    }
    if (nbytes >= sizeof(cmd_buf)) {
        polarize_fail_loud(
            "critical_cell",
            "plant_io_write",
            EMSGSIZE,
            "Fault injection command exceeds 255 bytes");
        return EMSGSIZE;
    }

    got = resmgr_msgread(ctp, cmd_buf, nbytes, sizeof(msg->i));
    if (got < 0) {
        int err = errno;
        polarize_fail_loud(
            "critical_cell",
            "resmgr_msgread(/dev/sovereign/plant)",
            err,
            "Failed to read write payload from client");
        return err;
    }
    cmd_buf[(size_t)got] = '\0';

    next_cmd = g_ctx.staged_cmd;
    tok      = strtok_r(cmd_buf, ";\r\n", &saveptr);
    while (tok != NULL) {
        char *clean_tok = trim_whitespace(tok);
        int   parse_err = apply_single_plant_token(clean_tok, &next_cmd);
        if (parse_err != 0) {
            polarize_fail_loud(
                "critical_cell",
                "plant_io_write(parse)",
                parse_err,
                clean_tok);
            return parse_err;
        }
        tok = strtok_r(NULL, ";\r\n", &saveptr);
    }

    next_cmd.command_id = g_ctx.staged_cmd.command_id + 1ULL;
    g_ctx.staged_cmd    = next_cmd;

    (void)sovereign_seq_write_begin(&g_ctx.cmd_slot.seq);
    g_ctx.cmd_slot.data = g_ctx.staged_cmd;
    sovereign_seq_write_end(&g_ctx.cmd_slot.seq);

    ocb->attr->flags |= (IOFUNC_ATTR_MTIME | IOFUNC_ATTR_CTIME);
    _IO_SET_WRITE_NBYTES(ctp, (int)nbytes);
    return EOK;
}

static void *plant_resmgr_thread(void *arg)
{
    critical_runtime_ctx_t *ctx = (critical_runtime_ctx_t *)arg;

    /* Run /dev/sovereign/plant service thread on Core 1 at SCHED_FIFO prio 20 (< prio 45) */
    (void)polarize_set_scheduler(SCHED_FIFO, CRITICAL_RESMGR_THREAD_PRIO);

    while (!g_shutdown_requested) {
        dispatch_context_t *rc_ctp = dispatch_block(ctx->ctp);
        if (rc_ctp == NULL) {
            if (g_shutdown_requested || (errno == EINTR)) {
                break;
            }
            polarize_fail_loud(
                "critical_cell",
                "dispatch_block",
                errno,
                "Plant Resource Manager dispatch_block returned NULL");
            break;
        }
        (void)dispatch_handler(rc_ctp);
    }
    return NULL;
}

static resmgr_connect_funcs_t g_plant_connect_funcs;
static resmgr_io_funcs_t      g_plant_io_funcs;
static iofunc_attr_t          g_plant_io_attr;

static int start_plant_resmgr(critical_runtime_ctx_t *ctx)
{
    resmgr_attr_t rattr;
    int           th_status;

    errno = 0;
    ctx->dpp = dispatch_create();
    if (ctx->dpp == NULL) {
        int err = (errno != 0) ? errno : ENOMEM;
        polarize_fail_loud(
            "critical_cell",
            "dispatch_create",
            err,
            "Failed to allocate dispatch handle for /dev/sovereign/plant");
        return -1;
    }

    memset(&rattr, 0, sizeof(rattr));
    rattr.nparts_max   = 1;
    rattr.msg_max_size = 2048;

    iofunc_func_init(
        _RESMGR_CONNECT_NFUNCS,
        &g_plant_connect_funcs,
        _RESMGR_IO_NFUNCS,
        &g_plant_io_funcs);
    g_plant_io_funcs.read  = plant_io_read;
    g_plant_io_funcs.write = plant_io_write;

    iofunc_attr_init(&g_plant_io_attr, S_IFNAM | 0660, NULL, NULL);

    errno = 0;
    ctx->resmgr_id = resmgr_attach(
        ctx->dpp,
        &rattr,
        SOVEREIGN_RESMGR_PLANT_PATH,
        _FTYPE_ANY,
        0,
        &g_plant_connect_funcs,
        &g_plant_io_funcs,
        &g_plant_io_attr);
    if (ctx->resmgr_id == -1) {
        int err = (errno != 0) ? errno : EPERM;
        polarize_fail_loud(
            "critical_cell",
            "resmgr_attach(/dev/sovereign/plant)",
            err,
            SOVEREIGN_RESMGR_PLANT_PATH);
        return -1;
    }

    errno = 0;
    ctx->ctp = dispatch_context_alloc(ctx->dpp);
    if (ctx->ctp == NULL) {
        int err = (errno != 0) ? errno : ENOMEM;
        polarize_fail_loud(
            "critical_cell",
            "dispatch_context_alloc",
            err,
            "Failed to allocate dispatch context for /dev/sovereign/plant");
        return -1;
    }

    th_status = pthread_create(&ctx->resmgr_tid, NULL, plant_resmgr_thread, ctx);
    if (th_status != EOK) {
        polarize_fail_loud(
            "critical_cell",
            "pthread_create(plant_resmgr_thread)",
            th_status,
            "Failed to spawn /dev/sovereign/plant service thread");
        return -1;
    }

    ctx->resmgr_thread_started = true;
    return 0;
}

static int attach_shared_memory(critical_runtime_ctx_t *ctx, bool allow_create)
{
    uint32_t attempt;

    for (attempt = 0U; attempt < CRITICAL_SHM_WAIT_ATTEMPTS; ++attempt) {
        errno = 0;
        ctx->shm_fd = shm_open(SOVEREIGN_SHM_NAME, O_RDWR, 0660);
        if (ctx->shm_fd >= 0) {
            break;
        }
        if (allow_create && (errno == ENOENT)) {
            ctx->shm_fd = shm_open(SOVEREIGN_SHM_NAME, O_CREAT | O_RDWR, 0660);
            if (ctx->shm_fd >= 0) {
                ctx->created_standalone_shm = true;
                break;
            }
        }
        if ((errno != ENOENT) || g_shutdown_requested) {
            break;
        }
        {
            struct timespec wait_ts;
            wait_ts.tv_sec  = 0;
            wait_ts.tv_nsec = CRITICAL_SHM_WAIT_STEP_NS;
            (void)nanosleep(&wait_ts, NULL);
        }
    }

    if (ctx->shm_fd < 0) {
        int err = (errno != 0) ? errno : ENOENT;
        polarize_fail_loud(
            "critical_cell",
            "shm_open(/qnx_sovereign_shm)",
            err,
            "Shared memory fabric unavailable; start central_sovereign first or pass --standalone-shm");
        return -1;
    }

    if (ctx->created_standalone_shm) {
        if (ftruncate(ctx->shm_fd, (off_t)sizeof(sovereign_shm_t)) == -1) {
            int err = errno;
            polarize_fail_loud("critical_cell", "ftruncate(standalone_shm)", err, SOVEREIGN_SHM_FS_PATH);
            return -1;
        }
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
        polarize_fail_loud("critical_cell", "mmap(/qnx_sovereign_shm)", err, SOVEREIGN_SHM_FS_PATH);
        return -1;
    }

    if (ctx->created_standalone_shm) {
        memset(ctx->shm, 0, sizeof(sovereign_shm_t));
        ctx->shm->header.magic          = SOVEREIGN_SHM_MAGIC;
        ctx->shm->header.version        = SOVEREIGN_SHM_VERSION;
        ctx->shm->header.struct_size    = (uint64_t)sizeof(sovereign_shm_t);
        ctx->shm->header.cycles_per_sec = polarize_cycles_per_sec();
        sovereign_init_default_safety_bounds(&ctx->shm->header.safety_bounds);
        atomic_store_explicit(&ctx->shm->header.fabric_initialized, 1U, memory_order_release);
    } else {
        /* Wait briefly if Central Core is midway through header initialization */
        for (attempt = 0U; attempt < CRITICAL_SHM_WAIT_ATTEMPTS; ++attempt) {
            uint32_t ready = atomic_load_explicit(
                &ctx->shm->header.fabric_initialized,
                memory_order_acquire);
            if ((ready == 1U) && (ctx->shm->header.magic == SOVEREIGN_SHM_MAGIC)) {
                break;
            }
            {
                struct timespec wait_ts;
                wait_ts.tv_sec  = 0;
                wait_ts.tv_nsec = CRITICAL_SHM_WAIT_STEP_NS;
                (void)nanosleep(&wait_ts, NULL);
            }
        }
        if ((ctx->shm->header.magic != SOVEREIGN_SHM_MAGIC) ||
            (ctx->shm->header.version != SOVEREIGN_SHM_VERSION)) {
            polarize_fail_loud(
                "critical_cell",
                "shm_abi_verify",
                EPROTO,
                "Shared memory magic/version mismatch in /qnx_sovereign_shm");
            return -1;
        }
    }

    return 0;
}

static void cleanup_critical_runtime(critical_runtime_ctx_t *ctx)
{
    g_shutdown_requested = 1;

    if (ctx->resmgr_thread_started) {
        int wake_fd = open(SOVEREIGN_RESMGR_PLANT_PATH, O_RDONLY | O_NONBLOCK);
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
        /* Mark Critical Cell offline cleanly before unmapping */
        (void)sovereign_seq_write_begin(&ctx->shm->critical_slot.seq);
        ctx->shm->critical_slot.data.telemetry.status_flags = SOVEREIGN_FLAG_NONE;
        sovereign_seq_write_end(&ctx->shm->critical_slot.seq);

        (void)munmap(ctx->shm, sizeof(sovereign_shm_t));
        ctx->shm = NULL;
    }
    if (ctx->shm_fd >= 0) {
        (void)close(ctx->shm_fd);
        ctx->shm_fd = -1;
    }
    if (ctx->created_standalone_shm) {
        (void)shm_unlink(SOVEREIGN_SHM_NAME);
    }

    unregister_qnx_ham(ctx);
}

int main(int argc, char *argv[])
{
    uint64_t                       max_cycles       = 0ULL;
    bool                           allow_create_shm = false;
    int                            arg_i;
    critical_controller_state_t    ctrl;
    sovereign_safety_bounds_t      local_bounds;
    polarize_mem_stats_t           mem_stats;
    struct timespec                next_wakeup;
    uint64_t                       prev_wakeup_cycles = 0ULL;
    uint64_t                       prev_compute_ns    = 0ULL;
    uint64_t                       last_applied_cmd   = 0ULL;
    uint64_t                       cycle_counter      = 0ULL;

    memset(&g_ctx, 0, sizeof(g_ctx));
    g_ctx.shm_fd      = -1;
    g_ctx.resmgr_id   = -1;
    g_ctx.quota_bytes = POLARIZE_DEFAULT_CRITICAL_QUOTA;

    for (arg_i = 1; arg_i < argc; ++arg_i) {
        if ((strcmp(argv[arg_i], "--max-cycles") == 0) && ((arg_i + 1) < argc)) {
            max_cycles = strtoull(argv[++arg_i], NULL, 10);
        } else if ((strcmp(argv[arg_i], "--quota-mb") == 0) && ((arg_i + 1) < argc)) {
            uint64_t mb = strtoull(argv[++arg_i], NULL, 10);
            g_ctx.quota_bytes = mb * 1024ULL * 1024ULL;
        } else if (strcmp(argv[arg_i], "--require-ham") == 0) {
            g_ctx.require_ham = true;
        } else if (strcmp(argv[arg_i], "--standalone-shm") == 0) {
            allow_create_shm = true;
        } else {
            polarize_fail_loud("critical_cell", "cli_args", EINVAL, argv[arg_i]);
            return EXIT_FAILURE;
        }
    }

    if (install_signal_handlers() != 0) {
        return EXIT_FAILURE;
    }

    if (enforce_zone1_polarization(g_ctx.quota_bytes) != 0) {
        return EXIT_FAILURE;
    }

    if (register_with_qnx_ham(&g_ctx) != 0) {
        cleanup_critical_runtime(&g_ctx);
        return EXIT_FAILURE;
    }

    if (attach_shared_memory(&g_ctx, allow_create_shm) != 0) {
        cleanup_critical_runtime(&g_ctx);
        return EXIT_FAILURE;
    }

    local_bounds = g_ctx.shm->header.safety_bounds;
    controller_init(&ctrl, &local_bounds);

    if (start_plant_resmgr(&g_ctx) != 0) {
        cleanup_critical_runtime(&g_ctx);
        return EXIT_FAILURE;
    }

    memset(&mem_stats, 0, sizeof(mem_stats));
    if (polarize_query_process_memory(0, &mem_stats) != 0) {
        cleanup_critical_runtime(&g_ctx);
        return EXIT_FAILURE;
    }

    if (clock_gettime(CLOCK_MONOTONIC, &next_wakeup) == -1) {
        polarize_fail_loud("critical_cell", "clock_gettime(CLOCK_MONOTONIC)", errno, "Timer init failed");
        cleanup_critical_runtime(&g_ctx);
        return EXIT_FAILURE;
    }

    (void)fprintf(
        stdout,
        "[CRITICAL_CELL] Polarized on Core 1 (runmask=0x2, SCHED_FIFO prio 45, RLIMIT_AS=%" PRIu64 " MiB) | "
        "ResMgr=%s | HAM=%s | period=1000000 ns\n",
        (uint64_t)(g_ctx.quota_bytes / (1024ULL * 1024ULL)),
        SOVEREIGN_RESMGR_PLANT_PATH,
        g_ctx.ham_registered ? "REGISTERED" : "STANDALONE");
    (void)fflush(stdout);

    /*
     * Deterministic 1 ms (1,000,000 ns) Actuator Control & Plant Telemetry Loop
     */
    while (!g_shutdown_requested) {
        uint64_t                       cycle_start_cycles = polarize_read_cycles();
        uint64_t                       work_end_cycles;
        uint64_t                       now_ns             = 0ULL;
        uint64_t                       cycle_actual_ns    = CRITICAL_TARGET_PERIOD_NS;
        sovereign_governance_payload_t gov_snap;
        bool                           gov_valid;
        plant_fault_command_t          cmd_snap;
        uint64_t                       cmd_seq = 0ULL;
        double                         cpu_pct;
        uint32_t                       flags;

        if (polarize_timestamp_ns(&now_ns) != 0) {
            break;
        }

        if (cycle_counter > 0ULL) {
            if (polarize_measure_elapsed_ns(
                    prev_wakeup_cycles,
                    cycle_start_cycles,
                    &cycle_actual_ns) != 0) {
                break;
            }
        }
        prev_wakeup_cycles = cycle_start_cycles;

        controller_record_cycle_timing(&ctrl, cycle_actual_ns, CRITICAL_TARGET_PERIOD_NS);

        if ((cycle_counter % CRITICAL_MEM_SAMPLE_STRIDE) == 0ULL) {
            (void)polarize_query_process_memory(0, &mem_stats);
        }

        if ((cycle_counter % CRITICAL_HAM_HEARTBEAT_STRIDE) == 0ULL) {
            pulse_qnx_ham_heartbeat(&g_ctx);
        }

        /* Non-blocking lock-free read of operator fault-injection command slot */
        memset(&cmd_snap, 0, sizeof(cmd_snap));
        if (sovereign_seqlock_read_bounded(
                &g_ctx.cmd_slot.seq,
                &g_ctx.cmd_slot.data,
                &cmd_snap,
                sizeof(cmd_snap),
                &cmd_seq) &&
            (cmd_seq > 0ULL) &&
            (cmd_snap.command_id != last_applied_cmd)) {
            controller_apply_fault_command(&ctrl, &cmd_snap);
            last_applied_cmd = cmd_snap.command_id;
        }

        /* Non-blocking lock-free read of Central Core governance_slot */
        memset(&gov_snap, 0, sizeof(gov_snap));
        gov_valid = sovereign_seqlock_read_bounded(
            &g_ctx.shm->governance_slot.seq,
            &g_ctx.shm->governance_slot.data,
            &gov_snap,
            sizeof(gov_snap),
            NULL);

        controller_step(
            &ctrl,
            &gov_snap,
            gov_valid,
            now_ns,
            cycle_actual_ns,
            &local_bounds);

        cpu_pct = (100.0 * (double)prev_compute_ns) / (double)CRITICAL_TARGET_PERIOD_NS;
        flags   = SOVEREIGN_FLAG_CELL_ALIVE |
                  (g_ctx.ham_registered ? SOVEREIGN_FLAG_HAM_REGISTERED : 0U) |
                  (controller_is_fault_injected(&ctrl) ? SOVEREIGN_FLAG_FAULT_INJECTION : 0U);

        /* Publish lock-free Zone 1 telemetry into /qnx_sovereign_shm */
        (void)sovereign_seq_write_begin(&g_ctx.shm->critical_slot.seq);
        g_ctx.shm->critical_slot.data.telemetry.timestamp_ns          = now_ns;
        g_ctx.shm->critical_slot.data.telemetry.cycle_count           = cycle_counter + 1ULL;
        g_ctx.shm->critical_slot.data.telemetry.mem_used_bytes        = mem_stats.private_ram_bytes;
        g_ctx.shm->critical_slot.data.telemetry.mem_quota_bytes       = g_ctx.quota_bytes;
        g_ctx.shm->critical_slot.data.telemetry.cycle_actual_ns       = cycle_actual_ns;
        g_ctx.shm->critical_slot.data.telemetry.cycle_target_ns       = CRITICAL_TARGET_PERIOD_NS;
        g_ctx.shm->critical_slot.data.telemetry.jitter_max_ns         = CRITICAL_JITTER_MAX_NS;
        g_ctx.shm->critical_slot.data.telemetry.temp_celsius          = ctrl.temp_celsius;
        g_ctx.shm->critical_slot.data.telemetry.temp_gradient_c_per_s = ctrl.temp_gradient_c_per_s;
        g_ctx.shm->critical_slot.data.telemetry.cpu_utilization_pct   = cpu_pct;
        g_ctx.shm->critical_slot.data.telemetry.status_flags          = flags;
        g_ctx.shm->critical_slot.data.actuator_setpoint               = ctrl.setpoint;
        g_ctx.shm->critical_slot.data.actuator_measured               = ctrl.position;
        g_ctx.shm->critical_slot.data.control_output                  = ctrl.control_output;
        g_ctx.shm->critical_slot.data.tracking_error                  = ctrl.tracking_error;
        sovereign_seq_write_end(&g_ctx.shm->critical_slot.seq);

        /* Publish lock-free local snapshot for /dev/sovereign/plant reads */
        (void)sovereign_seq_write_begin(&g_ctx.status_slot.seq);
        g_ctx.status_slot.data.ctrl                = ctrl;
        g_ctx.status_slot.data.cycle_count         = cycle_counter + 1ULL;
        g_ctx.status_slot.data.timestamp_ns        = now_ns;
        g_ctx.status_slot.data.mem_used_bytes      = mem_stats.private_ram_bytes;
        g_ctx.status_slot.data.mem_quota_bytes     = g_ctx.quota_bytes;
        g_ctx.status_slot.data.cpu_utilization_pct = cpu_pct;
        g_ctx.status_slot.data.ham_registered      = g_ctx.ham_registered;
        sovereign_seq_write_end(&g_ctx.status_slot.seq);

        work_end_cycles = polarize_read_cycles();
        (void)polarize_measure_elapsed_ns(cycle_start_cycles, work_end_cycles, &prev_compute_ns);

        cycle_counter += 1ULL;
        if ((max_cycles > 0ULL) && (cycle_counter >= max_cycles)) {
            break;
        }

        timespec_add_ns(&next_wakeup, CRITICAL_TARGET_PERIOD_NS);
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
                    "critical_cell",
                    "clock_nanosleep",
                    sleep_rc,
                    "Deterministic 1 ms sleep interrupted");
            }
            break;
        }
    }

    (void)fprintf(
        stdout,
        "[CRITICAL_CELL] Clean shutdown after %" PRIu64 " cycles | max_jitter=%" PRIu64 " ns | rms_jitter=%.2f ns\n",
        cycle_counter,
        ctrl.jitter.max_jitter_ns,
        ctrl.jitter.rms_jitter_ns);
    (void)fflush(stdout);

    cleanup_critical_runtime(&g_ctx);
    return EXIT_SUCCESS;
}

#else /* !__QNXNTO__ — Non-QNX Host Syntax-Verification Build Only (Law 1: Zero Synthetic Fallbacks) */

int main(int argc, char *argv[])
{
    (void)argc;
    (void)argv;
    polarize_fail_loud(
        "critical_cell",
        "startup",
        ENOSYS,
        "Native QNX 8.0 microkernel (__QNXNTO__) is required to run critical_cell (/dev/sovereign/plant)");
    return EXIT_FAILURE;
}

#endif /* __QNXNTO__ */
