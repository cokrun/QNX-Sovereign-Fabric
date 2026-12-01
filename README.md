<!-- README.md -->
# QNX Sovereign Multi-Variable Fabric (`qnx-sovereign-engine`)

**Hardware-Polarized Real-Time Sovereignty, Multi-Variable Minkowski Continuity Governance & Asynchronous Multi-Agent Safety Co-Pilot on QNX SDP 8.0**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Target OS: QNX SDP 8.0](https://img.shields.io/badge/OS-QNX%20SDP%208.0-red.svg)](docs/ARCHITECTURE_AND_METHODOLOGY.md)
[![Toolchain: qcc x86_64 | aarch64](https://img.shields.io/badge/Toolchain-qcc%20(x86__64%20%7C%20aarch64)-green.svg)](Makefile)

---

## 1. Executive Overview & Architectural Gap Addressed

Modern surgical robotics, autonomous medical actuators, and Software-Defined Vehicles (SDVs) demand **adaptive multi-agent intelligence** alongside **hard microsecond determinism**. On **QNX OS 8.0**, legacy *Adaptive Partitioning* (APS) and *Persistent Publish/Subscribe* (PPS) have been retired in favor of clean next-generation microkernel primitives—leaving CPU core affinity, physical memory locking, virtual heap quotas, thermal dynamics, and Python AI workloads as separate mechanisms that developers must coordinate safely.

**QNX Sovereign Multi-Variable Fabric** bridges this gap with the **Polarized Central-and-Cell Methodology**:

1. **Physical Hardware Polarization:** Strictly isolates real-time governance (`Zone 0` on Core 0), `1 ms` closed-loop actuation (`Zone 1` on Core 1), and Python multi-agent adaptation (`Zone 2–3` on Cores 2–3) using native QNX Neutrino runmasks, RAM page locking, and address-space quotas.
2. **Multi-Variable Continuity Evaluation (Zero Single-Variable Blindness):** Evaluates normalized 4D state vectors $(I_T, I_M, I_C, I_L)$ every `5 ms` via a blended linear + **Minkowski $L_4$ continuity stress index ($\Psi_k$)** so critical single-axis spikes are never masked by arithmetic averaging.
3. **Post-AI Deterministic Overrule Interlock:** Decouples Python micro-agents via cache-line aligned, lock-free C11 `<stdatomic.h>` sequence locks over `/dev/shmem/qnx_sovereign_shm`. Python can **never** block a `SCHED_FIFO` thread, and any out-of-bounds gain, unnormalized weight vector, or stalled AI heartbeat triggers a single-cycle transition to verified `DETERMINISTIC_SAFE_HOLD` parameters.

```mermaid
flowchart TD
    subgraph HW["QNX SDP 8.0 Microkernel — 4-Core Hardware Polarization (QEMU x86_64/aarch64 & Raspberry Pi 5)"]
        subgraph Z0["ZONE 0: CENTRAL CORE (Core 0 | SCHED_FIFO Prio 60 | mlockall)"]
            E1["5 ms 4D Normalization & Minkowski L4 Evaluator (Psi_k, Omega_global)"]
            E2["4-Mode Hysteresis & Post-AI Deterministic Overrule Interlock"]
            E3["Native QNX Resource Manager (/dev/sovereign/fabric)"]
        end

        subgraph Z1["ZONE 1: CRITICAL CELL (Core 1 | SCHED_FIFO Prio 45 | RLIMIT_AS 64 MiB)"]
            C1["1 ms Discrete-Time PID & Symplectic Actuator/Thermal Loop"]
            C2["Native QNX Resource Manager (/dev/sovereign/plant)"]
        end

        subgraph Z23["ZONE 2-3: COGNITIVE CELL (Cores 2-3 | SCHED_OTHER | RLIMIT_AS 128 MiB)"]
            A1["Micro-Agent 1: Context Observer (OLS Drift & Regime Classifier)"]
            A2["Micro-Agent 2: Policy Synthesizer (Simplex Weights & PID Adaptation)"]
            A3["Micro-Agent 3: Continuity Auditor (Post-Adaptation Rollback Gate)"]
        end
    end

    SHM[("Lock-Free C11 Seqlock Shared Memory\n/dev/shmem/qnx_sovereign_shm (1280 B)")]
    HAM["Native QNX High Availability Manager (ham / libham.so)"]

    C2 <-->|"Deterministic 1 ms I/O & Live Fault Write"| C1
    C1 <-->|"Lock-Free Seqlock Telemetry & Policy"| SHM
    E1 <-->|"Lock-Free 5 ms Governance"| SHM
    E2 --> E3
    A1 --> A2 --> A3
    A3 <-->|"ctypes Zero-Blocking Proposals"| SHM
    HAM -.->|"Self-Attached Heartbeat & Watchdog"| C1
    HAM -.->|"Crash Detection (kill -9) & Hot-Restart"| A1
```

---

## 2. Explicit Evidence of Native QNX SDP 8.0 Use

Every subsystem directly exercises authentic QNX Neutrino 8.0 kernel, process-manager, resource-manager, and high-availability APIs:

| QNX 8.0 Mechanism / Header | Native APIs Invoked | Implementation File & Function | Role in Sovereign Fabric |
| :--- | :--- | :--- | :--- |
| **CPU Core Runmask & Inheritance** (`<sys/neutrino.h>`) | `ThreadCtl(_NTO_TCTL_RUNMASK, ...)`, `ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET_INHERIT, ...)` | `common/src/polarization.c` (`polarize_bind_core_mask`), `src/cognitive/qnx_bridge.py` (`_enforce_zone23_polarization`) | Pins Zone 0 to Core 0 (`0x01`), Zone 1 to Core 1 (`0x02`), and Zone 2–3 Python agents + child threads to Cores 2–3 (`0x0C`). |
| **Hardware Cycle Determinism** (`<sys/neutrino.h>`, `<sys/syspage.h>`) | `ClockCycles()`, `SYSPAGE_ENTRY(qtime)->cycles_per_sec`, `clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, ...)` | `common/src/polarization.c` (`polarize_cycles_per_sec`, `polarize_measure_elapsed_ns`), `src/critical_cell/controller.c` | Overflow-safe nanosecond cycle period, peak jitter, RMS jitter, and active thread CPU accounting with zero `rand()` calls. |
| **Physical RAM Locking & Heap Quotas** (`<sys/mman.h>`, `<sys/resource.h>`) | `mlockall(MCL_CURRENT \| MCL_FUTURE)`, `setrlimit(RLIMIT_AS, ...)` | `common/src/polarization.c` (`polarize_lock_all_memory`, `polarize_limit_address_space`), `src/cognitive/qnx_bridge.py` | Eliminates page faults in Zone 0 while strictly capping Zone 1 (`64 MiB`) and Python Zone 2–3 (`128 MiB`) virtual memory. |
| **QNX `/proc` Address-Space Telemetry** (`<sys/procfs.h>`, `<devctl.h>`) | `open("/proc/self/as", ...)`, `devctl(..., DCMD_PROC_PAGEDATA / DCMD_PROC_MAPINFO, ...)`, `getrusage(RUSAGE_SELF, ...)` | `common/src/polarization.c` (`polarize_query_process_memory`) | Queries real writable private/heap/stack segment residency directly from `procnto` for $I_{M,k}$ calculation. |
| **Native QNX Resource Managers** (`<sys/iofunc.h>`, `<sys/dispatch.h>`) | `dispatch_create()`, `iofunc_func_init()`, `iofunc_attr_init()`, `resmgr_attach()`, `dispatch_block()`, `resmgr_msgread()`, `MsgReply()` | `src/central/main.c` (`/dev/sovereign/fabric`), `src/critical_cell/main.c` (`/dev/sovereign/plant`) | Exposes POSIX device nodes for live `cat` telemetry inspection and runtime `echo` fault injection without perturbing real-time threads. |
| **Lock-Free POSIX Shared Memory** (`<sys/mman.h>`, `<stdatomic.h>`) | `shm_open("/qnx_sovereign_shm", ...)`, `ftruncate()`, `mmap()`, `atomic_fetch_add_explicit()` | `common/include/sovereign_shm.h`, `src/central/main.c`, `src/critical_cell/main.c`, `src/cognitive/qnx_bridge.py` | 1280-byte, 64-byte cache-line aligned single-writer sequence lock fabric shared across C11 daemons and Python `ctypes`. |
| **High Availability Manager** (`<ha/ham.h>`, `libham.so`) | `ham_connect()`, `ham_attach_self()`, `ham_heartbeat()`, `ham_detach_self()`, `ham_disconnect()` | `src/critical_cell/main.c` (`register_with_qnx_ham`), `src/cognitive/qnx_bridge.py` (`_connect_qnx_ham`) | Native OS watchdog supervision and automatic hot-recovery of crashed (`kill -9`) cognitive processes. |

---

## 3. Multi-Variable Mathematical Governance Summary

Every `5 ms`, `Central Core` normalizes four real telemetry dimensions per cell $k \in \{\text{Central}, \text{Critical}, \text{Cognitive}\}$ into $[0, 1]$:
- **Thermal & Slope Index ($I_{T,k}$):** $\text{clamp}\left(\frac{T_k - T_{\text{base}}}{T_{\max} - T_{\text{base}}} + \gamma_T \max(0, \frac{dT_k}{dt}), 0, 1\right)$
- **Memory Pressure Index ($I_{M,k}$):** $\text{clamp}\left(\frac{M_{\text{used},k}}{M_{\text{quota},k}}, 0, 1\right)$
- **Polarized CPU Saturation ($I_{C,k}$):** $\text{clamp}\left(\frac{U_{\text{cpu},k}}{100\%}, 0, 1\right)$
- **Cycle Jitter Deviation ($I_{L,k}$):** $\text{clamp}\left(\frac{|\Delta t_{\text{actual},k} - \Delta t_{\text{target},k}|}{J_{\max,k}}, 0, 1\right)$

`Central Core` computes the **Non-Linear Continuity Stress Index ($\Psi_k$)** ($p = 4$) and **Global Health Score ($\Omega_{\text{global}}$)**:

$$\Psi_k = \alpha \sum_{i \in \{T,M,C,L\}} w_i I_{i,k} + (1 - \alpha) \left( \sum_{i \in \{T,M,C,L\}} I_{i,k}^4 \right)^{\frac{1}{4}}, \qquad \Omega_{\text{global}} = \max_k (\beta_k \cdot \Psi_k)$$

| $\Omega_{\text{global}}$ Range | Active Operating Mode | Autonomous Zone 0 & Zone 1 Action | Zone 2–3 Cognitive Cell Role |
| :--- | :--- | :--- | :--- |
| $0.00 \le \Omega < 0.45$ | `SOVEREIGN_OPTIMAL` (`0`) | `1 ms` control loop; accepts verified AI weight & PID proposals. | Full 3-agent context observation, synthesis & continuity audit. |
| $0.45 \le \Omega < 0.70$ | `PREEMPTIVE_BALANCING` (`1`) | Enforces minimum `5 ms` non-critical polling floor to flatten thermal/RAM slope. | Projects $\hat{\Psi}_1(t+\Delta t)$ and shifts Minkowski weights toward stressed axis. |
| $0.70 \le \Omega < 0.88$ | `POLARITY_SHEDDING` (`2`) | Rejects AI proposals; locks deterministic baseline gains to isolate Core 1. | Switches to ultra-lightweight baseline pass to shed CPU/RAM load. |
| $\Omega \ge 0.88$ *(or Overrule)* | `DETERMINISTIC_SAFE_HOLD` (`3`) | Single-cycle overrule to verified safe-hold PID gains; holds until $\Omega < 0.60$. | Enters passive standby; `hamd` supervises hot-recovery on stall/crash. |

---

## 4. Reproducible Build, QEMU Execution & Verification Guide

### Prerequisites
- **QNX Software Development Platform (SDP) 8.0** (*QNX Everywhere* license) with `qcc` (`gcc_ntox86_64` and/or `gcc_ntoaarch64le`).
- **QEMU 8.x+** (`qemu-system-x86_64`) with a **QNX 8.0 Quick Start Target Image** configured for SSH (`port 22`), or a **Raspberry Pi 5** running QNX 8.0 (`aarch64`).
- **Python 3.10+** on the development host (for `smoke_gate.py` and `fault_injector.py`) and optional `python3` on the QNX 8.0 guest image.

### Step 1 — Run Pre-Commit Smoke Gate & Offline 4-Act Verification
Verify all 7 Laws of the Zero-Camouflage Charter, `ctypes` 1280-byte binary ABI parity, and the 4-act fault-injection suite on the host:

```powershell
python scripts/smoke_gate.py
python scripts/fault_injector.py --mode local-sim
```

### Step 2 — Cross-Compile QNX SDP 8.0 Binaries (`qcc`)
On Windows PowerShell (`-SdpPath` defaults to `"C:\QNX"`, automatically locating `C:\QNX\qnxsdp-env.bat` or nested `C:\QNX\*\qnxsdp-env.bat` installed via `C:\QNX\QNX Software Center\qnxsoftwarecenter.exe`):

```powershell
.\scripts\build_qnx.ps1 -Arch x86_64 -SdpPath "C:\QNX"
# For Raspberry Pi 5 / ARM64 targets:
.\scripts\build_qnx.ps1 -Arch aarch64 -SdpPath "C:\QNX"
```

Or directly via GNU `make` on Linux/macOS/Windows after sourcing `qnxsdp-env.sh` / `qnxsdp-env.bat`:

```bash
make x86_64
make aarch64
```

Output ELF binaries are generated at `build/qnx/<arch>/central_sovereign` and `build/qnx/<arch>/critical_cell`.

### Step 3 — Launch 4-vCPU Polarized QNX 8.0 QEMU Target
Hardware polarization requires **4 vCPUs** (`Core 0`: Central, `Core 1`: Critical, `Cores 2–3`: Cognitive). When `-ImagePath` is omitted, `run_qemu.ps1` automatically discovers `.qcow2` / `.img` target images under `C:\QNX`:

```powershell
.\scripts\run_qemu.ps1 -SdpPath "C:\QNX" -SmpCores 4 -SshPort 2222
# Or with an explicit image path:
.\scripts\run_qemu.ps1 -ImagePath "C:\QNX\images\qnx-x86_64.qcow2" -SmpCores 4 -SshPort 2222
```

### Step 4 — Deploy to QNX 8.0 Guest & Inspect Live Resource Managers
In a second terminal, deploy binaries, cognitive micro-agents, and domain profiles to `/tmp/sovereign/` and inspect live telemetry:

```powershell
.\scripts\deploy_and_verify.ps1 -TargetHost 127.0.0.1 -SshPort 2222 -Profile profiles/robotics_medical.json
```

Inside the QNX 8.0 guest shell, operators and judges can interact directly with the POSIX Resource Managers:

```sh
# Inspect live Psi_k, Omega_global, active mode, overrule flags, and Core 0 jitter:
cat /dev/sovereign/fabric

# Inspect 1 ms actuator state, temperature T_1, dT/dt, and Core 1 max/RMS jitter:
cat /dev/sovereign/plant

# Inject live deterministic thermal & mechanical load stress (Zero-Camouflage Law 2):
echo "inject_thermal=82.5;inject_load=0.90" > /dev/sovereign/plant
cat /dev/sovereign/fabric

# Clear fault and observe hysteresis recovery (< 0.60):
echo "clear_fault" > /dev/sovereign/plant
```

### Step 5 — Execute Live Automated 4-Act Fault-Injection Suite Over SSH

```powershell
python scripts/fault_injector.py --mode qnx-ssh --host 127.0.0.1 --port 2222
```

### Step 6 — Launch Offline HTML5 Telemetry Visualizer & Comparative Benchmark Exporter

Run the zero-dependency HTML5/Canvas live dashboard (`http://127.0.0.1:8080`) either over the binary-exact in-memory `SovereignShm` twin (`--mode local-sim`) or directly against a live QNX 8.0 QEMU VM (`--mode qnx-ssh`), and regenerate quantitative comparative benchmark artifacts:

```powershell
# Self-contained offline HTML5/Canvas console (local simulation or live QNX SSH):
python scripts/telemetry_dashboard.py --mode local-sim --port 8080
python scripts/telemetry_dashboard.py --mode qnx-ssh --ssh-port 2222 --port 8080

# Generate cycle-by-cycle trace (docs/telemetry_trace.csv) & report (docs/BENCHMARK_EVIDENCE.md):
python scripts/benchmark_report.py --cycles 1000
```

---

## 5. Documentation & Codelab Index

- **[Step-by-Step Developer Codelab (`docs/CODELAB.md`)](docs/CODELAB.md)** — Complete hands-on tutorial covering QNX 8.0 hardware polarization, lock-free shared memory, Resource Managers, `libham` hot-recovery, and custom domain profiles.
- **[Quantitative Comparative Benchmark Report (`docs/BENCHMARK_EVIDENCE.md`)](docs/BENCHMARK_EVIDENCE.md)** — Reproducible benchmark comparing unpolarized single-variable control vs. Polarized Sovereign Fabric (`19.1x` peak jitter reduction, single-cycle Overrule, zero thermal cutoff breaches) backed by [`docs/telemetry_trace.csv`](docs/telemetry_trace.csv).
- **[Architecture & Mathematical Methodology (`docs/ARCHITECTURE_AND_METHODOLOGY.md`)](docs/ARCHITECTURE_AND_METHODOLOGY.md)** — Detailed mathematical formulation, seqlock topology, and module specifications.
- **[Operational Rules & Zero-Camouflage Charter (`docs/QNX_HACKATHON_OPERATIONAL_RULES.md`)](docs/QNX_HACKATHON_OPERATIONAL_RULES.md)** — Governance rules and the 7 non-negotiable engineering laws enforced by `scripts/smoke_gate.py`.
- **[3-Minute Live Demo Script (`docs/DEMO_SCRIPT_3MIN.md`)](docs/DEMO_SCRIPT_3MIN.md)** — Timed `2:45` split-screen terminal recording guide covering all 4 verification acts.

---

## 6. License

Released under the open-source [MIT License](LICENSE).
