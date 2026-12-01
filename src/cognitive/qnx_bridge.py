# src/cognitive/qnx_bridge.py
"""
QNX Sovereign Multi-Variable Fabric — Native QNX 8.0 ctypes Bridge (Zone 2-3).

Binds Python 3 on QNX SDP 8.0 directly to:
  - libc.so: ThreadCtl (_NTO_TCTL_RUNMASK = 0x0C for Cores 2-3), shm_open, ClockCycles
  - Python resource/mmap: setrlimit(RLIMIT_AS, 128 MiB), POSIX shared memory mmap
  - libham.so: ham_connect, ham_attach_self, ham_heartbeat, ham_detach_self, ham_disconnect

Maintains exact binary ABI parity (including 64-byte cache-line alignment) with
C11 structs defined in common/include/sovereign_shm.h.
"""

from __future__ import annotations

import ctypes
import errno
import mmap
import os
import sys
import time
from typing import Optional, Tuple

try:
    import numpy as np  # type: ignore[import-not-found]

    HAS_NUMPY = True
except ImportError:
    np = None  # type: ignore[assignment]
    HAS_NUMPY = False

try:
    import resource

    HAS_RESOURCE = True
except ImportError:
    resource = None  # type: ignore[assignment]
    HAS_RESOURCE = False


# ============================================================================
# Protocol & Hardware Polarization Constants (matching common/include/*.h)
# ============================================================================
SOVEREIGN_SHM_NAME = "/qnx_sovereign_shm"
SOVEREIGN_SHM_FS_PATH = "/dev/shmem/qnx_sovereign_shm"
SOVEREIGN_SHM_MAGIC = 0x514E5853
SOVEREIGN_SHM_VERSION = 0x00010000
SOVEREIGN_CACHELINE_BYTES = 64
SOVEREIGN_SEQLOCK_MAX_RETRIES = 8

SOVEREIGN_CELL_CENTRAL = 0
SOVEREIGN_CELL_CRITICAL = 1
SOVEREIGN_CELL_COGNITIVE = 2
SOVEREIGN_MAX_CELLS = 3

SOVEREIGN_OPTIMAL = 0
PREEMPTIVE_BALANCING = 1
POLARITY_SHEDDING = 2
DETERMINISTIC_SAFE_HOLD = 3

SOVEREIGN_FLAG_NONE = 0x00000000
SOVEREIGN_FLAG_CELL_ALIVE = 0x00000001
SOVEREIGN_FLAG_FAULT_INJECTION = 0x00000002
SOVEREIGN_FLAG_HAM_REGISTERED = 0x00000004

SOVEREIGN_AGENT_NONE = 0x00000000
SOVEREIGN_AGENT_OBSERVER_OK = 0x00000001
SOVEREIGN_AGENT_SYNTHESIZER_OK = 0x00000002
SOVEREIGN_AGENT_AUDITOR_OK = 0x00000004

# QNX Neutrino <sys/neutrino.h> ThreadCtl commands & Zone 2-3 boundaries
NTO_TCTL_RUNMASK = 4
NTO_TCTL_RUNMASK_GET_AND_SET_INHERIT = 10
POLARIZE_COREMASK_COGNITIVE = 0x0C  # Bits 2 and 3 -> Cores 2 and 3 exclusively
POLARIZE_COREMASK_COGNITIVE_SINGLE_CORE = 0x04  # QNX 8.0 single-core runmask constraint -> Core 2 exclusively
POLARIZE_COGNITIVE_RLIMIT_BYTES = 128 * 1024 * 1024  # 128 MiB strict heap/AS cap
POLARIZE_COGNITIVE_NICE_DELTA = 10
COGNITIVE_HAM_PERIOD_NS = 250_000_000  # 250 ms HAM heartbeat expectation


class QnxBridgeError(RuntimeError):
    """Raised after emitting a structured [FAIL_LOUD] diagnostic on kernel/ABI errors."""


def fail_loud(component: str, operation: str, err_code: int, detail: str) -> None:
    """Emit structured Law 1 [FAIL_LOUD] kernel diagnostic to stderr."""
    try:
        err_str = os.strerror(err_code) if err_code > 0 else "unspecified"
    except ValueError:
        err_str = f"errno_{err_code}"
    sys.stderr.write(
        f'[FAIL_LOUD] component={component} op={operation} errno={err_code} ({err_str}) detail="{detail}"\n'
    )
    sys.stderr.flush()


def mode_name(mode_val: int) -> str:
    """Return canonical operating mode label matching sovereign_mode_name()."""
    mapping = {
        SOVEREIGN_OPTIMAL: "SOVEREIGN_OPTIMAL",
        PREEMPTIVE_BALANCING: "PREEMPTIVE_BALANCING",
        POLARITY_SHEDDING: "POLARITY_SHEDDING",
        DETERMINISTIC_SAFE_HOLD: "DETERMINISTIC_SAFE_HOLD",
    }
    return mapping.get(mode_val, f"UNKNOWN_MODE_{mode_val}")


# ============================================================================
# Binary-Exact ctypes.Structure Definitions (common/include/sovereign_shm.h)
# ============================================================================
class SovereignNormVector(ctypes.Structure):
    _fields_ = [
        ("i_thermal", ctypes.c_double),
        ("i_memory", ctypes.c_double),
        ("i_cpu", ctypes.c_double),
        ("i_latency", ctypes.c_double),
    ]


class SovereignRawTelemetry(ctypes.Structure):
    _fields_ = [
        ("timestamp_ns", ctypes.c_uint64),
        ("cycle_count", ctypes.c_uint64),
        ("mem_used_bytes", ctypes.c_uint64),
        ("mem_quota_bytes", ctypes.c_uint64),
        ("cycle_actual_ns", ctypes.c_uint64),
        ("cycle_target_ns", ctypes.c_uint64),
        ("jitter_max_ns", ctypes.c_uint64),
        ("temp_celsius", ctypes.c_double),
        ("temp_gradient_c_per_s", ctypes.c_double),
        ("cpu_utilization_pct", ctypes.c_double),
        ("status_flags", ctypes.c_uint32),
        ("reserved_pad", ctypes.c_uint32),
    ]


class SovereignCellStress(ctypes.Structure):
    _fields_ = [
        ("norm", SovereignNormVector),
        ("weighted_linear_sum", ctypes.c_double),
        ("minkowski_lp_norm", ctypes.c_double),
        ("psi_k", ctypes.c_double),
        ("criticality_beta", ctypes.c_double),
        ("weighted_psi", ctypes.c_double),
        ("reserved_pad", ctypes.c_double),
    ]


class SovereignSafetyBounds(ctypes.Structure):
    _fields_ = [
        ("temp_base_celsius", ctypes.c_double),
        ("temp_max_celsius", ctypes.c_double),
        ("temp_hard_cutoff_celsius", ctypes.c_double),
        ("gamma_thermal_slope", ctypes.c_double),
        ("kp_min", ctypes.c_double),
        ("kp_max", ctypes.c_double),
        ("ki_min", ctypes.c_double),
        ("ki_max", ctypes.c_double),
        ("kd_min", ctypes.c_double),
        ("kd_max", ctypes.c_double),
        ("weight_min", ctypes.c_double),
        ("weight_max", ctypes.c_double),
        ("weight_sum_tolerance", ctypes.c_double),
        ("blend_alpha_min", ctypes.c_double),
        ("blend_alpha_max", ctypes.c_double),
        ("minkowski_p", ctypes.c_double),
        ("safe_hold_kp", ctypes.c_double),
        ("safe_hold_ki", ctypes.c_double),
        ("safe_hold_kd", ctypes.c_double),
        ("reserved_align", ctypes.c_double),
        ("control_period_min_ns", ctypes.c_uint64),
        ("control_period_max_ns", ctypes.c_uint64),
        ("cognitive_heartbeat_timeout_ns", ctypes.c_uint64),
        ("central_eval_period_ns", ctypes.c_uint64),
    ]


class SovereignControlPolicy(ctypes.Structure):
    _fields_ = [
        ("w_thermal", ctypes.c_double),
        ("w_memory", ctypes.c_double),
        ("w_cpu", ctypes.c_double),
        ("w_latency", ctypes.c_double),
        ("blend_alpha", ctypes.c_double),
        ("kp", ctypes.c_double),
        ("ki", ctypes.c_double),
        ("kd", ctypes.c_double),
        ("noncritical_poll_interval_ns", ctypes.c_uint64),
        ("applied_proposal_id", ctypes.c_uint64),
    ]


class SovereignPolicyProposal(ctypes.Structure):
    _fields_ = [
        ("proposal_id", ctypes.c_uint64),
        ("proposal_timestamp_ns", ctypes.c_uint64),
        ("w_thermal", ctypes.c_double),
        ("w_memory", ctypes.c_double),
        ("w_cpu", ctypes.c_double),
        ("w_latency", ctypes.c_double),
        ("blend_alpha", ctypes.c_double),
        ("kp", ctypes.c_double),
        ("ki", ctypes.c_double),
        ("kd", ctypes.c_double),
        ("predicted_psi_critical", ctypes.c_double),
        ("predicted_omega_global", ctypes.c_double),
        ("recommended_poll_interval_ns", ctypes.c_uint64),
        ("agent_stage_flags", ctypes.c_uint32),
        ("rollback_requested", ctypes.c_uint32),
    ]


class SovereignShmHeader(ctypes.Structure):
    """232-byte payload + 24-byte explicit tail pad matching C11 _Alignas(64) = 256 bytes."""

    _fields_ = [
        ("magic", ctypes.c_uint32),
        ("version", ctypes.c_uint32),
        ("struct_size", ctypes.c_uint64),
        ("cycles_per_sec", ctypes.c_uint64),
        ("boot_timestamp_ns", ctypes.c_uint64),
        ("fabric_initialized", ctypes.c_uint32),
        ("active_domain_id", ctypes.c_uint32),
        ("safety_bounds", SovereignSafetyBounds),
        ("_align64_pad", ctypes.c_uint8 * 24),
    ]


class SovereignCriticalPayload(ctypes.Structure):
    _fields_ = [
        ("telemetry", SovereignRawTelemetry),
        ("actuator_setpoint", ctypes.c_double),
        ("actuator_measured", ctypes.c_double),
        ("control_output", ctypes.c_double),
        ("tracking_error", ctypes.c_double),
    ]


class SovereignCriticalSlot(ctypes.Structure):
    """184-byte payload + 8-byte explicit tail pad matching C11 _Alignas(64) = 192 bytes."""

    _fields_ = [
        ("seq", ctypes.c_uint64),
        ("pad_seq", ctypes.c_uint64 * 7),
        ("data", SovereignCriticalPayload),
        ("_align64_pad", ctypes.c_uint8 * 8),
    ]


class SovereignGovernancePayload(ctypes.Structure):
    _fields_ = [
        ("central_telemetry", SovereignRawTelemetry),
        ("cells", SovereignCellStress * SOVEREIGN_MAX_CELLS),
        ("omega_global", ctypes.c_double),
        ("active_mode", ctypes.c_uint32),
        ("overrule_flags", ctypes.c_uint32),
        ("overrule_count", ctypes.c_uint64),
        ("evaluation_count", ctypes.c_uint64),
        ("last_eval_timestamp_ns", ctypes.c_uint64),
        ("approved_policy", SovereignControlPolicy),
    ]


class SovereignGovernanceSlot(ctypes.Structure):
    """64-byte seq cacheline + 448-byte payload = 512 bytes (exact multiple of 64)."""

    _fields_ = [
        ("seq", ctypes.c_uint64),
        ("pad_seq", ctypes.c_uint64 * 7),
        ("data", SovereignGovernancePayload),
    ]


class SovereignCognitivePayload(ctypes.Structure):
    _fields_ = [
        ("telemetry", SovereignRawTelemetry),
        ("proposal", SovereignPolicyProposal),
        ("heartbeat_ns", ctypes.c_uint64),
        ("heartbeat_counter", ctypes.c_uint64),
    ]


class SovereignCognitiveSlot(ctypes.Structure):
    """280-byte payload + 40-byte explicit tail pad matching C11 _Alignas(64) = 320 bytes."""

    _fields_ = [
        ("seq", ctypes.c_uint64),
        ("pad_seq", ctypes.c_uint64 * 7),
        ("data", SovereignCognitivePayload),
        ("_align64_pad", ctypes.c_uint8 * 40),
    ]


class SovereignShm(ctypes.Structure):
    """Complete 1280-byte lock-free POSIX Shared Memory map."""

    _fields_ = [
        ("header", SovereignShmHeader),
        ("critical_slot", SovereignCriticalSlot),
        ("governance_slot", SovereignGovernanceSlot),
        ("cognitive_slot", SovereignCognitiveSlot),
    ]


class QnxThreadRunmaskInherit(ctypes.Structure):
    """Matches QNX struct _thread_runmask layout for 1-word (32-core) runmask inheritance."""

    _fields_ = [
        ("size", ctypes.c_int),
        ("runmask", ctypes.c_uint32),
        ("inherit_mask", ctypes.c_uint32),
    ]


def verify_shm_abi_layout() -> None:
    """Assert exact byte-level parity with C11 common/include/sovereign_shm.h."""
    expected_sizes = (
        (SovereignNormVector, 32),
        (SovereignRawTelemetry, 88),
        (SovereignCellStress, 80),
        (SovereignSafetyBounds, 192),
        (SovereignControlPolicy, 80),
        (SovereignPolicyProposal, 112),
        (SovereignShmHeader, 256),
        (SovereignCriticalPayload, 120),
        (SovereignCriticalSlot, 192),
        (SovereignGovernancePayload, 448),
        (SovereignGovernanceSlot, 512),
        (SovereignCognitivePayload, 216),
        (SovereignCognitiveSlot, 320),
        (SovereignShm, 1280),
    )
    for struct_cls, expected in expected_sizes:
        actual = ctypes.sizeof(struct_cls)
        if actual != expected:
            fail_loud(
                "qnx_bridge",
                "verify_shm_abi_layout",
                errno.EINVAL,
                f"{struct_cls.__name__} sizeof={actual}, expected={expected}",
            )
            raise QnxBridgeError(f"ABI size mismatch on {struct_cls.__name__}: {actual} != {expected}")

    expected_offsets = (
        ("header", 0),
        ("critical_slot", 256),
        ("governance_slot", 448),
        ("cognitive_slot", 960),
    )
    for attr_name, exp_off in expected_offsets:
        actual_off = getattr(SovereignShm, attr_name).offset
        if actual_off != exp_off or (actual_off % SOVEREIGN_CACHELINE_BYTES) != 0:
            fail_loud(
                "qnx_bridge",
                "verify_shm_abi_offsets",
                errno.EINVAL,
                f"SovereignShm.{attr_name} offset={actual_off}, expected={exp_off}",
            )
            raise QnxBridgeError(f"ABI offset mismatch on {attr_name}: {actual_off} != {exp_off}")


verify_shm_abi_layout()


def is_qnx_platform() -> bool:
    """Return True when running natively on QNX Neutrino 8.0."""
    plat = sys.platform.lower()
    if "qnx" in plat or "nto" in plat:
        return True
    if hasattr(os, "uname"):
        sysname = os.uname().sysname.lower()
        return "qnx" in sysname or "nto" in sysname
    return False


class QnxSovereignBridge:
    """
    Zero-blocking ctypes bridge for Zone 2-3 Cognitive Cell:
      - Enforces Core 2-3 CPU polarization (0x0C), RLIMIT_AS quota, and low priority.
      - Maps /qnx_sovereign_shm with lock-free bounded seqlock reads and single-writer updates.
      - Registers and heartbeats with native QNX High Availability Manager (libham.so).
    """

    def __init__(
        self,
        raw_buffer: object,
        quota_bytes: int = POLARIZE_COGNITIVE_RLIMIT_BYTES,
        shm_fd: int = -1,
        libc_handle: Optional[ctypes.CDLL] = None,
    ) -> None:
        self._buffer = raw_buffer
        self._shm = SovereignShm.from_buffer(raw_buffer)  # type: ignore[arg-type]
        self._base_addr = ctypes.addressof(self._shm)
        self._shm_fd = shm_fd
        self._quota_bytes = quota_bytes
        self._libc = libc_handle
        self._libham: Optional[ctypes.CDLL] = None
        self._ham_entity: Optional[int] = None
        self.ham_registered: bool = False
        self._cycles_per_sec: int = int(self._shm.header.cycles_per_sec)
        self._heartbeat_counter: int = 0
        self._clock_offset_ns: int = 0
        self._clock_offset_synced: bool = False

    @classmethod
    def from_memory_buffer(
        cls,
        buf: Optional[bytearray] = None,
        quota_bytes: int = POLARIZE_COGNITIVE_RLIMIT_BYTES,
    ) -> "QnxSovereignBridge":
        """Construct an in-memory bridge over a bytearray for deterministic verification tests."""
        backing = buf if buf is not None else bytearray(ctypes.sizeof(SovereignShm))
        if len(backing) < ctypes.sizeof(SovereignShm):
            raise QnxBridgeError("Backing buffer smaller than SovereignShm")
        shm_view = SovereignShm.from_buffer(backing)
        if shm_view.header.magic == 0:
            shm_view.header.magic = SOVEREIGN_SHM_MAGIC
            shm_view.header.version = SOVEREIGN_SHM_VERSION
            shm_view.header.struct_size = ctypes.sizeof(SovereignShm)
            shm_view.header.cycles_per_sec = 1_000_000_000
            shm_view.header.fabric_initialized = 1
            b = shm_view.header.safety_bounds
            b.temp_base_celsius = 35.0
            b.temp_max_celsius = 80.0
            b.temp_hard_cutoff_celsius = 85.0
            b.gamma_thermal_slope = 0.08
            b.kp_min, b.kp_max = 0.10, 12.00
            b.ki_min, b.ki_max = 0.00, 5.00
            b.kd_min, b.kd_max = 0.00, 3.00
            b.weight_min, b.weight_max = 0.05, 0.70
            b.weight_sum_tolerance = 0.0001
            b.blend_alpha_min, b.blend_alpha_max = 0.10, 0.90
            b.minkowski_p = 4.0
            b.safe_hold_kp, b.safe_hold_ki, b.safe_hold_kd = 1.25, 0.15, 0.05
            b.control_period_min_ns = 500_000
            b.control_period_max_ns = 10_000_000
            b.cognitive_heartbeat_timeout_ns = 250_000_000
            b.central_eval_period_ns = 5_000_000
        return cls(raw_buffer=backing, quota_bytes=quota_bytes)

    @classmethod
    def connect_qnx(
        cls,
        quota_bytes: int = POLARIZE_COGNITIVE_RLIMIT_BYTES,
        require_ham: bool = False,
        entity_name: str = "cognitive_cell",
    ) -> "QnxSovereignBridge":
        """Enforce Zone 2-3 hardware polarization, map /qnx_sovereign_shm, and attach libham."""
        if not is_qnx_platform():
            fail_loud(
                "qnx_bridge",
                "connect_qnx",
                errno.ENOSYS,
                f"Native QNX 8.0 microkernel required (detected platform='{sys.platform}'); Law 1 forbids synthetic host fallback",
            )
            raise QnxBridgeError("Native QNX 8.0 runtime required")

        libc = cls._load_qnx_libc()
        cls._enforce_zone23_polarization(libc, quota_bytes)

        shm_fd, mm_obj = cls._open_and_mmap_shm(libc)
        bridge = cls(raw_buffer=mm_obj, quota_bytes=quota_bytes, shm_fd=shm_fd, libc_handle=libc)
        bridge._validate_mapped_header()
        bridge._normalize_torn_cognitive_seq()
        bridge._connect_qnx_ham(entity_name=entity_name, require_ham=require_ham)
        return bridge

    @staticmethod
    def _load_qnx_libc() -> ctypes.CDLL:
        for candidate in ("libc.so.6", "libc.so", "libc.so.5", None):
            try:
                handle = ctypes.CDLL(candidate, use_errno=True)
                return handle
            except OSError as exc:
                last_err = exc
        fail_loud("qnx_bridge", "dlopen(libc.so)", errno.ELIBACC, str(last_err))
        raise QnxBridgeError("Failed to load QNX libc.so")

    @staticmethod
    def _enforce_zone23_polarization(libc: ctypes.CDLL, quota_bytes: int) -> None:
        """Pin process/threads to Cores 2-3 (0x0C), cap RLIMIT_AS, and lower priority."""
        pinned = False
        if hasattr(libc, "ThreadCtl"):
            libc.ThreadCtl.argtypes = [ctypes.c_int, ctypes.c_void_p]
            libc.ThreadCtl.restype = ctypes.c_int

            effective_mask = POLARIZE_COREMASK_COGNITIVE
            ctypes.set_errno(0)
            rc = libc.ThreadCtl(NTO_TCTL_RUNMASK, ctypes.c_void_p(effective_mask))
            if rc == -1 and ctypes.get_errno() == errno.EINVAL:
                # QNX Neutrino 8.0 microkernel enforces single-CPU or all-CPU runmasks
                # (rejecting multi-core subset masks like 0x0C with EINVAL); pin strictly to Core 2 (0x04).
                effective_mask = POLARIZE_COREMASK_COGNITIVE_SINGLE_CORE
                ctypes.set_errno(0)
                rc = libc.ThreadCtl(NTO_TCTL_RUNMASK, ctypes.c_void_p(effective_mask))
            if rc == -1:
                err = ctypes.get_errno() or errno.EPERM
                fail_loud(
                    "qnx_bridge",
                    f"ThreadCtl(_NTO_TCTL_RUNMASK=0x{effective_mask:02X})",
                    err,
                    "Failed to pin Cognitive Cell to Zone 2-3 (Cores 2-3)",
                )
                raise QnxBridgeError("ThreadCtl(_NTO_TCTL_RUNMASK) failed")

            inherit_cfg = QnxThreadRunmaskInherit(
                size=1,
                runmask=effective_mask,
                inherit_mask=effective_mask,
            )
            ctypes.set_errno(0)
            rc_inh = libc.ThreadCtl(
                NTO_TCTL_RUNMASK_GET_AND_SET_INHERIT,
                ctypes.cast(ctypes.byref(inherit_cfg), ctypes.c_void_p),
            )
            if rc_inh == -1:
                err = ctypes.get_errno() or errno.EPERM
                fail_loud(
                    "qnx_bridge",
                    "ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET_INHERIT)",
                    err,
                    f"Inherit runmask optional on single-thread Python cell; primary 0x{effective_mask:02X} pin active",
                )
            pinned = True
        elif hasattr(os, "sched_setaffinity"):
            try:
                os.sched_setaffinity(0, {2, 3})
                pinned = True
            except OSError as exc:
                err = exc.errno or errno.EPERM
                fail_loud("qnx_bridge", "sched_setaffinity({2,3})", err, str(exc))
                raise QnxBridgeError("sched_setaffinity({2, 3}) failed") from exc

        if not pinned:
            fail_loud(
                "qnx_bridge",
                "core_pinning",
                errno.ENOSYS,
                "Neither ThreadCtl nor sched_setaffinity available",
            )
            raise QnxBridgeError("Unable to enforce Core 2-3 polarization")

        # Enforce strict virtual memory / heap ceiling via setrlimit(RLIMIT_AS)
        if not HAS_RESOURCE or resource is None:
            fail_loud("qnx_bridge", "setrlimit(RLIMIT_AS)", errno.ENOSYS, "Python resource module missing")
            raise QnxBridgeError("Python resource module unavailable")

        try:
            _, hard_lim = resource.getrlimit(resource.RLIMIT_AS)
            effective_hard = quota_bytes if (hard_lim == resource.RLIM_INFINITY or hard_lim > quota_bytes) else hard_lim
            effective_soft = min(quota_bytes, effective_hard)
            resource.setrlimit(resource.RLIMIT_AS, (effective_soft, effective_hard))
        except (ValueError, OSError) as exc:
            err = getattr(exc, "errno", None) or errno.EINVAL
            fail_loud(
                "qnx_bridge",
                "setrlimit(RLIMIT_AS)",
                err,
                f"Failed to cap Cognitive Cell address space at {quota_bytes} bytes: {exc}",
            )
            raise QnxBridgeError("RLIMIT_AS enforcement failed") from exc

        # Lower scheduling priority (SCHED_OTHER background priority)
        if hasattr(os, "nice"):
            try:
                os.nice(POLARIZE_COGNITIVE_NICE_DELTA)
            except OSError as exc:
                err = exc.errno or errno.EPERM
                fail_loud("qnx_bridge", "os.nice", err, f"Priority adjustment failed: {exc}")

    @staticmethod
    def _open_and_mmap_shm(libc: ctypes.CDLL) -> Tuple[int, mmap.mmap]:
        shm_size = ctypes.sizeof(SovereignShm)
        shm_fd = -1

        if hasattr(libc, "shm_open"):
            shm_open_fn = libc.shm_open
            shm_open_fn.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_uint]
            shm_open_fn.restype = ctypes.c_int
            ctypes.set_errno(0)
            shm_fd = shm_open_fn(SOVEREIGN_SHM_NAME.encode("ascii"), os.O_RDWR, 0o660)
            if shm_fd < 0:
                err = ctypes.get_errno() or errno.ENOENT
                fail_loud(
                    "qnx_bridge",
                    "shm_open(/qnx_sovereign_shm)",
                    err,
                    f"{SOVEREIGN_SHM_FS_PATH} not initialized; launch central_sovereign first",
                )
                raise QnxBridgeError("shm_open(/qnx_sovereign_shm) failed")
        else:
            try:
                shm_fd = os.open(SOVEREIGN_SHM_FS_PATH, os.O_RDWR)
            except OSError as exc:
                err = exc.errno or errno.ENOENT
                fail_loud("qnx_bridge", "open(/dev/shmem/qnx_sovereign_shm)", err, str(exc))
                raise QnxBridgeError("Failed to open /dev/shmem/qnx_sovereign_shm") from exc

        try:
            mm_obj = mmap.mmap(
                shm_fd,
                shm_size,
                mmap.MAP_SHARED,
                mmap.PROT_READ | mmap.PROT_WRITE,
            )
        except OSError as exc:
            os.close(shm_fd)
            err = exc.errno or errno.ENOMEM
            fail_loud("qnx_bridge", "mmap(/qnx_sovereign_shm)", err, str(exc))
            raise QnxBridgeError("mmap(/qnx_sovereign_shm) failed") from exc

        return shm_fd, mm_obj

    def _validate_mapped_header(self) -> None:
        hdr = self._shm.header
        if (
            hdr.fabric_initialized != 1
            or hdr.magic != SOVEREIGN_SHM_MAGIC
            or hdr.version != SOVEREIGN_SHM_VERSION
            or hdr.struct_size != ctypes.sizeof(SovereignShm)
        ):
            fail_loud(
                "qnx_bridge",
                "validate_shm_header",
                errno.EPROTO,
                f"init={hdr.fabric_initialized} magic=0x{hdr.magic:08X} ver=0x{hdr.version:08X} size={hdr.struct_size}",
            )
            self.close(mark_offline=False)
            raise QnxBridgeError("Invalid or uninitialized /qnx_sovereign_shm header")
        self._cycles_per_sec = int(hdr.cycles_per_sec)

    def _normalize_torn_cognitive_seq(self) -> None:
        """Self-heal odd sequence counter if previous Cognitive Cell suffered SIGKILL mid-write."""
        cog_seq_addr = self._base_addr + SovereignShm.cognitive_slot.offset
        seq_cell = ctypes.c_uint64.from_address(cog_seq_addr)
        if (seq_cell.value & 1) != 0:
            seq_cell.value = seq_cell.value + 1

    def _connect_qnx_ham(self, entity_name: str, require_ham: bool) -> None:
        """Attach process to native QNX High Availability Manager (libham.so) for crash hot-restart."""
        ham_lib: Optional[ctypes.CDLL] = None
        last_err = ""
        for soname in ("libham.so", "libham.so.2"):
            try:
                ham_lib = ctypes.CDLL(soname, use_errno=True)
                break
            except OSError as exc:
                last_err = str(exc)

        if ham_lib is None:
            fail_loud("qnx_bridge", "dlopen(libham.so)", errno.ELIBACC, last_err)
            if require_ham:
                raise QnxBridgeError("libham.so unavailable while --require-ham is active")
            return

        ham_lib.ham_connect.argtypes = [ctypes.c_uint]
        ham_lib.ham_connect.restype = ctypes.c_int

        ham_lib.ham_attach_self.argtypes = [
            ctypes.c_char_p,
            ctypes.c_uint64,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        ham_lib.ham_attach_self.restype = ctypes.c_void_p

        ham_lib.ham_heartbeat.argtypes = []
        ham_lib.ham_heartbeat.restype = ctypes.c_int

        ham_lib.ham_detach_self.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        ham_lib.ham_detach_self.restype = ctypes.c_int

        ham_lib.ham_disconnect.argtypes = [ctypes.c_uint]
        ham_lib.ham_disconnect.restype = ctypes.c_int

        ctypes.set_errno(0)
        if ham_lib.ham_connect(0) == -1:
            err = ctypes.get_errno() or errno.ENOENT
            fail_loud(
                "qnx_bridge",
                "ham_connect",
                err,
                "QNX hamd guardian not running on target image; continuing without HAM supervision",
            )
            if require_ham:
                raise QnxBridgeError("ham_connect failed while --require-ham is active")
            return

        ctypes.set_errno(0)
        ehdl = ham_lib.ham_attach_self(
            entity_name.encode("ascii"),
            COGNITIVE_HAM_PERIOD_NS,
            2,
            4,
            0,
        )
        if not ehdl:
            err = ctypes.get_errno() or errno.EEXIST
            fail_loud("qnx_bridge", f"ham_attach_self({entity_name})", err, "Entity attach failed")
            ham_lib.ham_disconnect(0)
            if require_ham:
                raise QnxBridgeError("ham_attach_self failed")
            return

        self._libham = ham_lib
        self._ham_entity = int(ehdl)
        self.ham_registered = True

    def pulse_ham_heartbeat(self) -> None:
        """Emit periodic watchdog heartbeat to QNX hamd."""
        if not self.ham_registered or self._libham is None:
            return
        ctypes.set_errno(0)
        if self._libham.ham_heartbeat() == -1:
            err = ctypes.get_errno() or errno.EIO
            fail_loud("qnx_bridge", "ham_heartbeat", err, "Failed to deliver heartbeat to hamd")

    def timestamp_ns(self) -> int:
        """Read hardware timestamp matching Zone 0's ClockCycles() / cycles_per_sec epoch."""
        if self._libc is not None and hasattr(self._libc, "ClockCycles") and self._cycles_per_sec > 0:
            clock_fn = self._libc.ClockCycles
            clock_fn.argtypes = []
            clock_fn.restype = ctypes.c_uint64
            cycles = int(clock_fn())
            sec = cycles // self._cycles_per_sec
            rem = cycles % self._cycles_per_sec
            return (sec * 1_000_000_000) + ((rem * 1_000_000_000) // self._cycles_per_sec)

        mono_ns = time.monotonic_ns()
        # On QNX 8.0, ClockCycles() is an inline CPU instruction (rdtsc/cntvct_el0) rather than
        # a libc export; synchronize Python's CLOCK_MONOTONIC to Zone 0's ClockCycles() epoch
        # published in SHM so heartbeat age comparisons remain exact even under QEMU TCG drift.
        if self._shm is not None:
            gov_ts = int(self._shm.governance_slot.data.last_eval_timestamp_ns)
            if gov_ts > 0:
                if (not self._clock_offset_synced) or abs((mono_ns + self._clock_offset_ns) - gov_ts) > 25_000_000:
                    self._clock_offset_ns = gov_ts - mono_ns
                    self._clock_offset_synced = True
                return mono_ns + self._clock_offset_ns
        return mono_ns

    def query_process_ram_bytes(self) -> int:
        """Measure real Python process resident/private memory footprint without fake numbers."""
        proc_as = "/proc/self/as"
        if os.path.exists(proc_as):
            try:
                st = os.stat(proc_as)
                if st.st_size > 0:
                    return int(st.st_size)
            except OSError as exc:
                fail_loud("qnx_bridge", "stat(/proc/self/as)", exc.errno or errno.EIO, str(exc))

        if HAS_RESOURCE and resource is not None:
            ru = resource.getrusage(resource.RUSAGE_SELF)
            if ru.ru_maxrss > 0:
                return int(ru.ru_maxrss) * 1024
        return 0

    def get_safety_bounds(self) -> SovereignSafetyBounds:
        """Return a detached copy of Central Core's physical safety envelope."""
        snap = SovereignSafetyBounds()
        ctypes.memmove(
            ctypes.addressof(snap),
            ctypes.addressof(self._shm.header.safety_bounds),
            ctypes.sizeof(snap),
        )
        return snap

    def read_critical_slot(self) -> Tuple[bool, int, Optional[SovereignCriticalPayload]]:
        """Bounded non-blocking seqlock snapshot read of Core 1 Critical Cell telemetry."""
        slot_offset = SovereignShm.critical_slot.offset
        seq_addr = self._base_addr + slot_offset
        data_addr = seq_addr + 64
        snap = SovereignCriticalPayload()
        snap_size = ctypes.sizeof(snap)

        for _ in range(SOVEREIGN_SEQLOCK_MAX_RETRIES):
            s1 = ctypes.c_uint64.from_address(seq_addr).value
            if (s1 & 1) != 0:
                continue
            ctypes.memmove(ctypes.addressof(snap), data_addr, snap_size)
            s2 = ctypes.c_uint64.from_address(seq_addr).value
            if s1 == s2:
                return True, int(s1), snap
        return False, 0, None

    def read_governance_slot(self) -> Tuple[bool, int, Optional[SovereignGovernancePayload]]:
        """Bounded non-blocking seqlock snapshot read of Core 0 Central Core governance state."""
        slot_offset = SovereignShm.governance_slot.offset
        seq_addr = self._base_addr + slot_offset
        data_addr = seq_addr + 64
        snap = SovereignGovernancePayload()
        snap_size = ctypes.sizeof(snap)

        for _ in range(SOVEREIGN_SEQLOCK_MAX_RETRIES):
            s1 = ctypes.c_uint64.from_address(seq_addr).value
            if (s1 & 1) != 0:
                continue
            ctypes.memmove(ctypes.addressof(snap), data_addr, snap_size)
            s2 = ctypes.c_uint64.from_address(seq_addr).value
            if s1 == s2:
                return True, int(s1), snap
        return False, 0, None

    def write_cognitive_slot(
        self,
        proposal: SovereignPolicyProposal,
        cycle_count: int,
        cycle_actual_ns: int,
        cycle_target_ns: int,
        cpu_utilization_pct: float,
        temp_celsius: float,
        temp_gradient_c_per_s: float,
        alive: bool = True,
    ) -> int:
        """
        Single-writer lock-free seqlock update of Zone 2-3 cognitive_slot.
        Increments seq to odd before payload copy and to even upon completion.
        """
        now_ns = self.timestamp_ns()
        self._heartbeat_counter += 1

        payload = SovereignCognitivePayload()
        payload.telemetry.timestamp_ns = now_ns
        payload.telemetry.cycle_count = cycle_count
        payload.telemetry.mem_used_bytes = self.query_process_ram_bytes()
        payload.telemetry.mem_quota_bytes = self._quota_bytes
        payload.telemetry.cycle_actual_ns = cycle_actual_ns
        payload.telemetry.cycle_target_ns = cycle_target_ns
        payload.telemetry.jitter_max_ns = max(cycle_target_ns // 2, 1_000_000)
        payload.telemetry.temp_celsius = temp_celsius
        payload.telemetry.temp_gradient_c_per_s = temp_gradient_c_per_s
        payload.telemetry.cpu_utilization_pct = cpu_utilization_pct
        flags = SOVEREIGN_FLAG_CELL_ALIVE if alive else SOVEREIGN_FLAG_NONE
        if self.ham_registered and alive:
            flags |= SOVEREIGN_FLAG_HAM_REGISTERED
        payload.telemetry.status_flags = flags
        payload.proposal = proposal
        payload.heartbeat_ns = now_ns
        payload.heartbeat_counter = self._heartbeat_counter

        slot_offset = SovereignShm.cognitive_slot.offset
        seq_addr = self._base_addr + slot_offset
        data_addr = seq_addr + 64

        seq_cell = ctypes.c_uint64.from_address(seq_addr)
        base_seq = seq_cell.value
        if (base_seq & 1) != 0:
            base_seq += 1

        odd_seq = base_seq + 1
        seq_cell.value = odd_seq
        ctypes.memmove(data_addr, ctypes.addressof(payload), ctypes.sizeof(payload))
        even_seq = odd_seq + 1
        seq_cell.value = even_seq
        return int(even_seq)

    def close(self, mark_offline: bool = True) -> None:
        """Cleanly mark Cognitive Cell offline, detach libham, and close mmap/SHM."""
        if mark_offline and self._shm is not None:
            empty_prop = SovereignPolicyProposal()
            self.write_cognitive_slot(
                proposal=empty_prop,
                cycle_count=0,
                cycle_actual_ns=0,
                cycle_target_ns=50_000_000,
                cpu_utilization_pct=0.0,
                temp_celsius=36.0,
                temp_gradient_c_per_s=0.0,
                alive=False,
            )

        if self.ham_registered and self._libham is not None:
            if self._ham_entity is not None:
                self._libham.ham_detach_self(ctypes.c_void_p(self._ham_entity), 0)
                self._ham_entity = None
            self._libham.ham_disconnect(0)
            self.ham_registered = False

        self._shm = None  # type: ignore[assignment]
        if isinstance(self._buffer, mmap.mmap):
            self._buffer.close()
        if self._shm_fd >= 0:
            try:
                os.close(self._shm_fd)
            except OSError as exc:
                fail_loud("qnx_bridge", "close(shm_fd)", exc.errno or errno.EIO, str(exc))
            self._shm_fd = -1
