<!-- docs/CODELAB.md -->
# QNX 8.0 Developer Codelab: Building a Hardware-Polarized Real-Time & Multi-Agent Safety Fabric

- **Level:** Intermediate to Advanced Embedded / Real-Time Systems
- **Estimated Completion Time:** 45 Minutes
- **Target Platform:** QNX Software Development Platform (SDP) 8.0 (*QNX Everywhere*) on 4-vCPU QEMU (`x86_64` / `aarch64`) or Raspberry Pi 5
- **Companion References:** [`docs/ARCHITECTURE_AND_METHODOLOGY.md`](./ARCHITECTURE_AND_METHODOLOGY.md) | [`docs/QNX_HACKATHON_OPERATIONAL_RULES.md`](./QNX_HACKATHON_OPERATIONAL_RULES.md) | [`docs/DEMO_SCRIPT_3MIN.md`](./DEMO_SCRIPT_3MIN.md)

---

## 1. Codelab Overview

When integrating Python-based AI agents alongside hard real-time control loops on **QNX OS 8.0**, engineers face three classic hazards:
1. **Scheduler & Cache Interference:** Python garbage collection or inference bursts contend with `1 ms` control loops if allowed to migrate across cores.
2. **Priority Inversion over IPC:** Synchronous message passing or shared mutexes between a `SCHED_FIFO` C control loop and a `SCHED_OTHER` Python advisor can stall critical actuation indefinitely.
3. **Single-Variable Blindness & Unchecked AI Outputs:** Simple threshold rules miss compound stress trajectories, while unvalidated AI gain proposals can destabilize physical actuators.

### What You Will Build
In this hands-on codelab, you will compile, deploy, inspect, and fault-test **QNX Sovereign Multi-Variable Fabric** across three hardware-polarized zones on a 4-vCPU QNX 8.0 target:
- **Zone 0 (`central_sovereign` on Core 0):** `SCHED_FIFO` priority `60`, RAM-locked via `mlockall()`, computing a `5 ms` 4-dimensional Minkowski $L_4$ continuity index ($\Psi_k$, $\Omega_{\text{global}}$), enforcing a **Post-AI Deterministic Overrule Interlock**, and serving `/dev/sovereign/fabric`.
- **Zone 1 (`critical_cell` on Core 1):** `SCHED_FIFO` priority `45`, bounded by `setrlimit(RLIMIT_AS)`, running a `1 ms` discrete-time PID + physical/thermal plant loop supervised by `libham`, and serving `/dev/sovereign/plant`.
- **Zone 2–3 (`run_cognitive_cell.py` on Cores 2–3):** `SCHED_OTHER`, capped at `128 MiB` via `RLIMIT_AS`, running three modular Python micro-agents (*Context Observer*, *Policy Synthesizer*, *Continuity Auditor*) over a 1280-byte lock-free C11 sequence-locked shared memory map (`/dev/shmem/qnx_sovereign_shm`).

### Duration Breakdown

| Module | Topic | Duration |
| :--- | :--- | :--- |
| **Step 1** | Environment Setup & Pre-Commit Smoke Gate | 5 mins |
| **Step 2** | Deep-Dive: Lock-Free C11 Seqlock & Python `ctypes` Binary Parity | 8 mins |
| **Step 3** | Deep-Dive: Enforcing QNX 8.0 Hardware Polarization (`ThreadCtl`, `mlockall`, `RLIMIT_AS`) | 7 mins |
| **Step 4** | Cross-Compiling Zone 0 & Zone 1 with QNX `qcc` | 5 mins |
| **Step 5** | Booting 4-vCPU QNX 8.0 QEMU & Deploying the Fabric | 8 mins |
| **Step 6** | Auditing Live Core Affinity with `pidin` & Querying `/dev/sovereign/*` | 5 mins |
| **Step 7** | Running Live Fault-Injection, Deterministic Overrule & `kill -9` HAM Recovery | 5 mins |
| **Step 8** | Authoring a Custom Domain Profile JSON | 2 mins |

---

## 2. Prerequisites

1. **QNX SDP 8.0 (*QNX Everywhere*):** Installed under `C:\QNX` via `C:\QNX\QNX Software Center\qnxsoftwarecenter.exe` on Windows (or standard SDP root on Linux), providing `qcc` (`gcc_ntox86_64` or `gcc_ntoaarch64le`).
2. **QEMU (`qemu-system-x86_64`):** Installed on host, along with a **QNX 8.0 Quick Start Target Image** (`C:\QNX\images\qnx-x86_64.qcow2` or `.img`) with `sshd` enabled.
3. **Python 3.10+:** Installed on your host machine (`python --version`), plus OpenSSH client (`ssh`, `scp`).

---

## 3. Step 1 — Verify the Workspace with the Zero-Camouflage Smoke Gate

Clone the repository and execute the automated pre-commit verification gate from the repository root:

```powershell
cd D:\qnx-project\engine
python scripts/smoke_gate.py
```

**What this verifies:**
- Presence of the MIT `LICENSE` and governance specifications inside `docs/`.
- Zero `rand()` / `random.` PRNG metric fabrication and zero silent error catches across all C11 and Python modules.
- Byte-for-byte ABI parity (`1280 bytes`, 64-byte cache-line offsets `0`, `256`, `448`, `960`) between `common/include/sovereign_shm.h` and `src/cognitive/qnx_bridge.py`.
- Full 4-act deterministic state-machine execution via `scripts/fault_injector.py --mode local-sim`.

---

## 4. Step 2 — Deep-Dive: Lock-Free Shared Memory Without Priority Inversion

Open `common/include/sovereign_shm.h` and inspect how data flows between `SCHED_FIFO` C loops and `SCHED_OTHER` Python agents without a single mutex:

1. **Single-Writer Cache-Line Isolation (`_Alignas(64)`):**
   - `critical_slot` (offset `256`, `192 B`): Written **only** by Core 1 (`critical_cell`).
   - `governance_slot` (offset `448`, `512 B`): Written **only** by Core 0 (`central_sovereign`).
   - `cognitive_slot` (offset `960`, `320 B`): Written **only** by Cores 2–3 (`run_cognitive_cell.py`).
2. **C11 `<stdatomic.h>` Sequence Locks (`sovereign_seqlock_read_bounded`):**
   - Before mutating its slot, the single writer increments `seq` to an **odd** integer with `memory_order_acq_rel` + release fence.
   - After writing the payload, the writer increments `seq` to an **even** integer with `memory_order_release`.
   - Real-time readers attempt at most `SOVEREIGN_SEQLOCK_MAX_RETRIES = 8` non-blocking copies. If Python on Cores 2–3 was preempted mid-write (`seq` is odd), Core 0 never waits—it immediately retains its last verified state or flags `SEQLOCK_CONTENDED`.

> [!IMPORTANT]
> When mapping C11 `_Alignas(64)` structs into Python `ctypes.Structure` (`src/cognitive/qnx_bridge.py`), remember that `ctypes` aligns structures only to 8 bytes by default. Explicit `_align64_pad` byte arrays (`24 B` on `SovereignShmHeader`, `8 B` on `SovereignCriticalSlot`, and `40 B` on `SovereignCognitiveSlot`) guarantee exact 1280-byte binary parity across both `x86_64` and `aarch64`.

---

## 5. Step 3 — Deep-Dive: Enforcing QNX 8.0 Hardware Polarization

Inspect `common/src/polarization.c` to see how each process locks itself into its hardware boundary at startup:

```c
/* 1. Pin calling thread and inherited children to assigned CPU cores */
ThreadCtl(_NTO_TCTL_RUNMASK, (void *)(uintptr_t)cpu_runmask);
ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET_INHERIT, &mask_cfg);

/* 2. Zone 0 locks all current & future pages into physical RAM */
mlockall(MCL_CURRENT | MCL_FUTURE);

/* 3. Zone 1 (64 MiB) and Zone 2-3 (128 MiB) cap virtual address space */
setrlimit(RLIMIT_AS, &rl);

/* 4. Configure QNX microkernel real-time scheduling priority */
pthread_setschedparam(pthread_self(), SCHED_FIFO, &param);
```

Notice how timing and memory metrics are gathered directly from QNX 8.0 kernel primitives:
- **Sub-Microsecond Cycle Timing:** `ClockCycles()` scaled via overflow-safe integer arithmetic by `SYSPAGE_ENTRY(qtime)->cycles_per_sec`.
- **Real Process RAM Telemetry:** `open("/proc/self/as", O_RDONLY)` queried via `devctl(fd, DCMD_PROC_PAGEDATA, ...)` (with fallback to `DCMD_PROC_MAPINFO`) summing writable private segments (`PROT_WRITE` and not `MAP_SHARED`).

---

## 6. Step 4 — Cross-Compile with QNX SDP 8.0 `qcc`

Run the PowerShell build script (`-SdpPath` defaults to `"C:\QNX"` and automatically detects `C:\QNX\qnxsdp-env.bat` or nested `C:\QNX\*\qnxsdp-env.bat`):

```powershell
.\scripts\build_qnx.ps1 -Arch x86_64 -SdpPath "C:\QNX" -Clean
```

Verify the generated QNX ELF binaries:
- `build/qnx/x86_64/central_sovereign`
- `build/qnx/x86_64/critical_cell`

*(To cross-compile for Raspberry Pi 5 or ARM64 QEMU, pass `-Arch aarch64`.)*

---

## 7. Step 5 — Boot 4-vCPU QNX 8.0 QEMU & Deploy the Fabric

1. **Launch QEMU with 4 vCPUs (`-smp cores=4`):**

   ```powershell
   .\scripts\run_qemu.ps1 -SdpPath "C:\QNX" -ImagePath "C:\QNX\images\qnx-x86_64.qcow2" -SmpCores 4 -SshPort 2222
   ```

2. **Deploy and start all three polarized zones from a second terminal:**

   ```powershell
   .\scripts\deploy_and_verify.ps1 -TargetHost 127.0.0.1 -SshPort 2222 -Profile profiles/robotics_medical.json
   ```

---

## 8. Step 6 — Audit Polarization with `pidin` & Query Resource Managers

SSH into the QNX 8.0 guest (`ssh -p 2222 root@127.0.0.1`) and run `pidin` to verify thread scheduling policies and CPU runmasks:

```sh
pidin -F "%a %b %N %p %J" | grep -E "PID|central_sovereign|critical_cell|python3"
```

Expected QNX 8.0 scheduling layout:
- `central_sovereign`: Thread 1 at **`60f`** (`SCHED_FIFO` prio 60, Core 0 `0x01`), Thread 2 at **`25f`** (`/dev/sovereign/fabric` ResMgr, Core 0 `0x01`).
- `critical_cell`: Thread 1 at **`45f`** (`SCHED_FIFO` prio 45, Core 1 `0x02`), Thread 2 at **`20f`** (`/dev/sovereign/plant` ResMgr, Core 1 `0x02`).
- `python3`: Running `SCHED_OTHER` (`o`) confined to Cores 2–3 (`0x0C`).

Now read both native QNX Resource Managers directly with `cat`:

```sh
cat /dev/sovereign/fabric
cat /dev/sovereign/plant
```

Notice that both `/dev/sovereign/fabric` (`prio 25`) and `/dev/sovereign/plant` (`prio 20`) run on lower-priority service threads reading lock-free seqlock snapshots—so even `while true; do cat /dev/sovereign/fabric >/dev/null; done` cannot delay the priority-`60` or priority-`45` real-time loops!

---

## 9. Step 7 — Fault-Injection Lab: Multi-Variable Stress, Overrule & `kill -9`

Run the interactive fault-injection experiments inside QNX 8.0 (or automatically from the host via `python scripts/fault_injector.py --mode qnx-ssh --port 2222`):

### Experiment A — Multi-Variable Minkowski Escalation
Inject a controlled thermal and mechanical load ramp into `/dev/sovereign/plant`:

```sh
echo "inject_thermal=62.0;inject_load=0.45" > /dev/sovereign/plant
sleep 2 && cat /dev/sovereign/fabric

echo "inject_thermal=82.5;inject_load=0.90" > /dev/sovereign/plant
sleep 2 && cat /dev/sovereign/fabric
```

**Observe:**
- `fault_test_marker` in `/dev/sovereign/plant` switches to `FAULT_INJECTION_TEST`.
- Even though memory ($I_M$), CPU ($I_C$), and jitter ($I_L$) remain low, the Minkowski $L_4$ norm elevates $\Psi_1$ and $\Omega_{\text{global}}$ cleanly from `SOVEREIGN_OPTIMAL` (`0`) -> `PREEMPTIVE_BALANCING` (`1`) -> `POLARITY_SHEDDING` (`2`), while Core 1 `max_jitter_ns` remains tightly bounded.

### Experiment B — Post-AI Deterministic Overrule
Reset the plant fault (`echo "clear_fault" > /dev/sovereign/plant`), then write an unsafe AI proposal ($K_p = 42.0 > 12.0$, $\sum w_i = 1.50 \ne 1.0$) into `cognitive_slot`.
**Observe:** Within a single `5 ms` cycle, `overrule_flags` asserts `0x00000018` (`GAIN_OUT_OF_BOUNDS | WEIGHT_INVALID`), `overrule_count` increments, `active_mode` locks into `DETERMINISTIC_SAFE_HOLD` (`3`), and `Kp` is clamped to the verified fallback `1.25`.

### Experiment C — `kill -9` AI Crash & `libham` Hot-Recovery
Terminate the Python Cognitive Cell abruptly:

```sh
slay -9 python3
cat /dev/sovereign/plant
```

**Observe:**
- Core 0 and Core 1 never miss a cycle (`MsgSend` to Python is never used).
- After `250 ms`, `Central Core` flags `0x00000002` (`AI_HEARTBEAT_STALE`) and holds `DETERMINISTIC_SAFE_HOLD` until `ham` (or supervisor relaunch) restores `run_cognitive_cell.py` and $\Omega_{\text{global}} < 0.60$.

---

## 10. Step 8 — Create & Switch to a Custom Domain Profile

Compare [`profiles/robotics_medical.json`](../profiles/robotics_medical.json) ($w_L = 0.40$, $J_{\max} = 50\text{ }\mu\text{s}$) against [`profiles/sdv_mobility.json`](../profiles/sdv_mobility.json) ($w_T = 0.35, w_M = 0.30$). To create a custom domain profile:

1. Copy `profiles/sdv_mobility.json` to `profiles/aerospace_actuator.json`.
2. Set `"_file_path": "profiles/aerospace_actuator.json"` as key 1 and adjust `"baseline_weights"` ensuring `w_thermal + w_memory + w_cpu + w_latency == 1.0` within `[0.06, 0.68]`.
3. Validate with `python scripts/smoke_gate.py` and launch `python3 src/cognitive/run_cognitive_cell.py --profile profiles/aerospace_actuator.json` without recompiling a single line of C!
