<!-- docs/ARCHITECTURE_AND_METHODOLOGY.md -->
# QNX Sovereign Multi-Variable Fabric — Architecture & Polarized Methodology

* **Application Name:** QNX Sovereign Multi-Variable Fabric (`qnx-sovereign-engine`)

* **Tagline:** Hardware-Polarized Real-Time Sovereignty & Open-Variable Autonomous Co-Pilot on QNX 8.0

* **Execution Platform:** QNX SDP 8.0 (*QNX Everywhere* on QEMU `x86_64` / `aarch64` & Raspberry Pi 5)

* **Workspace Root:** `D:\qnx-project\engine`

## 1. Executive Architectural Overview

Modern autonomous systems (robotics, medical devices, smart infrastructure gates, and software-defined vehicles) require **open-schema, context-unbound AI agents** capable of adapting to newly added variables, rules, and regulations on the fly—yet **QNX OS 8.0** intentionally removes legacy *Adaptive Partitioning* (APS) and *PPS*, leaving CPU clustering, RAM limits, thermal throttling (`dvfsmgr`), and Python prototyping as separate, uncoordinated mechanisms.

**QNX Sovereign Multi-Variable Fabric** solves this architectural gap through a **Polarized Central-and-Cell Methodology** combined with an **Open-Variable & SQLite Rule Fabric**:

```mermaid
flowchart TD
    subgraph HW["QNX 8.0 Microkernel Hardware Polarization (4 vCPU QEMU / Pi 5)"]
        subgraph CORE0["ZONE 0: CENTRAL SOVEREIGN (Core 0 | SCHED_FIFO Prio 60 | mlockall)"]
            S1["Multi-Variable Evaluator (Psi_k & Omega_global)"]
            S2["Deterministic Overrule & Policy Interlock"]
            S3["QNX Resource Manager (/dev/sovereign/fabric)"]
        end

        subgraph CORE1["ZONE 1: CRITICAL CELL (Core 1 | SCHED_FIFO Prio 45 | RLIMIT_AS)"]
            C1["Deterministic Actuator & Control Loop (1 ms)"]
            C2["Virtual/Hardware Plant & Thermal Sensor Interface (/dev/sovereign/plant)"]
        end

        subgraph CORE23["ZONE 2-3: COGNITIVE CELL (Cores 2-3 | SCHED_OTHER Prio 15 | Capped RAM)"]
            OVE["Open-Variable & SQLite Rule Engine (sovereign_rules.db WAL)"]
            A1["Context Observer Agent (Python)"]
            A2["Policy Synthesizer Agent (Python)"]
            A3["Continuity Auditor Agent (Python)"]
        end
    end

    SHM[("Lock-Free POSIX Shared Memory\n/dev/shmem/qnx_sovereign_shm")]
    HAM["Native QNX High Availability Manager (hamd / libham)"]

    C2 <-->|"1 ms Deterministic I/O"| C1
    C1 <-->|"Zero-Blocking Telemetry & Control"| SHM
    S1 <-->|"5 ms Multi-Variable Evaluation"| SHM
    S2 --> S3
    OVE <-->|"Hot-Reloadable Variables & Rules"| A1
    A1 --> A2 --> A3
    A3 <-->|"Async Policy Proposals & Predictions"| SHM
    HAM -.->|"Native OS Watchdog & Multistage Restart"| C1
    HAM -.->|"Native OS Watchdog & Hot-Recovery"| A1
```

## 2. Core Architectural Pillars

### Pillar 1 — Hardware Polarization Engine (`common/src/polarization.c`)

Enforces physical hardware separation across all processes using native QNX 8.0 kernel calls:

* **CPU Core Pinning:** Uses `ThreadCtl(_NTO_TCTL_RUNMASK, ...)` so Core 0 (`Central Sovereign`) and Core 1 (`Critical Cell`) experience zero scheduler interference from Python garbage collection, SQLite WAL commits, or AI inference bursts on Cores 2–3.

* **Memory Determinism & Containment:** Locks `Central Sovereign` pages into physical RAM via `mlockall(MCL_CURRENT | MCL_FUTURE)` to eliminate page faults, while bounding every `Cell` with `setrlimit(RLIMIT_AS)` so runaway heap growth is contained within its cell.

### Pillar 2 — Multi-Variable Sovereign Evaluator (`src/central/evaluator.c`)

`Central Sovereign` refuses single-variable triggers. Every `5 ms`, it normalizes four live telemetry dimensions per cell $k$ into $[0, 1]$:

1. **Thermal & Gradient Index (**$I_{T,k}$**):**

   $$
   I_{T,k} = \text{clamp}\left(\frac{T_k - T_{\text{base}}}{T_{\max} - T_{\text{base}}} + \gamma_T \cdot \max\left(0, \frac{dT_k}{dt}\right),\; 0,\; 1\right)
   $$

2. **RAM Pressure Index (**$I_{M,k}$**):**

   $$
   I_{M,k} = \frac{M_{\text{used}, k}}{M_{\text{quota}, k}}
   $$

3. **Polarized CPU Saturation Index (**$I_{C,k}$**):**

   $$
   I_{C,k} = \frac{U_{\text{cpu}, k}}{100\%}
   $$

4. **Cycle Jitter / Latency Deviation Index (**$I_{L,k}$**):**

   $$
   I_{L,k} = \text{clamp}\left(\frac{\vert{}\Delta t_{\text{actual}, k} - \Delta t_{\text{target}, k}\vert{}}{J_{\max, k}},\; 0,\; 1\right)
   $$

To prevent arithmetic averaging from masking a single critical spike (e.g., $I_T = 0.98$ while $I_M = I_C = I_L = 0.10$), `Central Sovereign` computes the **Non-Linear Continuity Stress Index (**$\Psi_k$**)** combining weighted sum and Minkowski $L_p$ norm ($p = 4$):

$$
\Psi_k = \alpha \left(w_T I_{T,k} + w_M I_{M,k} + w_C I_{C,k} + w_L I_{L,k}\right) + (1 - \alpha) \left( \sum_{i \in \{T,M,C,L\}} (I_{i,k})^p \right)^{\frac{1}{p}}
$$

Global machine health is governed by the criticality-weighted upper bound across all active cells:

$$
\Omega_{\text{global}} = \max_{k} \left( \beta_k \cdot \Psi_k \right)
$$

### Pillar 3 — Continuous Adaptive Operating Modes (`src/central/policy_interlock.c`)

`Central Sovereign` transitions smoothly across **4 Continuous Operating Modes** without restarting critical loops:

| Global Health ($\Omega_{\text{global}}$) | Operating Mode | Autonomous Central Action | Cognitive AI Agent Role |
| ----- | ----- | ----- | ----- |
| $0.00 \le \Omega < 0.45$ | **Mode 0: `SOVEREIGN_OPTIMAL`** | Full cycle frequency (`1 ms`); full AI policy proposals accepted within safety envelope. | Multi-aspect optimization of control gains & open-variable rules. |
| $0.45 \le \Omega < 0.70$ | **Mode 1: `PREEMPTIVE_BALANCING`** | Throttles non-critical polling intervals to flatten thermal/RAM slope. | Predicts $\hat{\Psi}_k(t+\Delta t)$ and recommends weight shifts ($w_i$). |
| $0.70 \le \Omega < 0.88$ | **Mode 2: `POLARITY_SHEDDING`** | Restricts Cognitive Cell execution budget; isolates critical control loop. | Switches to ultra-lightweight heuristic model to cut RAM/CPU load. |
| $\Omega \ge 0.88$ | **Mode 3: `DETERMINISTIC_SAFE_HOLD`** | Overrules AI inputs; locks Core 0 & Core 1 to verified deterministic fallback parameters. | Enters passive standby until $\Omega_{\text{global}} < 0.60$. |

### Pillar 4 — Open-Variable & SQLite Adaptive AI Engine (`src/cognitive/`)

A zero-dependency `ctypes` wrapper (`qnx_bridge.py`) connects Python 3.13 on QNX 8.0 directly to `libc.so` (`shm_open`, `mmap`, `ThreadCtl`) and `libham.so` (`ham_connect`, `ham_attach`, `ham_heartbeat`), paired with an **Open-Variable & Persistent SQLite Rule Engine (`open_variable_engine.py`)**:

* **Unrestricted Open-Variable & Regulation Registry (`sovereign_rules.db` in SQLite WAL Mode):**
  * **Table `open_variables`:** Stores arbitrary user-defined and domain-specific runtime variables (`var_key`, `var_value`, `var_type`, `domain_tag`, `min_bound`, `max_bound`, `updated_at`), such as `regulation_strictness`, `ambient_safety_margin`, `actuator_precision_bias`, `traffic_gate_quota`, or any newly added variable without recompiling C binaries.
  * **Table `adaptive_rules`:** Stores hot-reloadable regulatory expressions (`rule_id`, `rule_name`, `condition_expr`, `target_param`, `adjustment_delta`, `priority`, `enabled`) that can be inserted, edited, or toggled live at runtime via UI, REST API, or SQL.
  * **Table `adaptation_audit_log`:** Records mutual negotiation verdicts across `Observer -> Synthesizer -> Auditor -> Core 0 Gatekeeper` (`proposal_id`, `active_rules_count`, `proposed_kp`, `approved_kp`, `verdict`).
* **Three Mutual Micro-Agents on Cores 2–3:**
  * **Context Observer (`observer_agent.py`):** Ingests live SHM telemetry alongside the active SQLite `open_variables` vector to classify operational and regulatory regimes.
  * **Policy Synthesizer (`synthesizer_agent.py`):** Evaluates all active `adaptive_rules` against current variables and synthesizes updated PID gains ($K_p, K_i, K_d$), Minkowski stress weights ($w_T, w_M, w_C, w_L$), and polling intervals.
  * **Continuity Auditor (`auditor_agent.py`):** Cross-checks rule compliance and post-adaptation stability, rolling back proposals if jitter or thermal slope degrades before Core 0 projects them onto physical actuation.

## 3. Approved Workspace Directory Structure (`D:\qnx-project\engine`)

Antigravity (AG) must strictly adhere to this exact directory hierarchy:

```
D:\qnx-project\engine\
├── LICENSE                                  # Open-source MIT License (detectable by Devpost)
├── README.md                                # Complete architecture, QNX API evidence, build & run guide
├── Makefile                                 # Root QNX qcc cross-compilation & host verification Makefile
├── common/
│   ├── include/
│   │   ├── sovereign_shm.h                  # Lock-free Shared Memory layout, Psi/Omega structs & atomics
│   │   └── polarization.h                   # CPU runmask, RLIMIT_AS, mlockall & ClockCycles helpers
│   └── src/
│       └── polarization.c                   # Native QNX 8.0 hardware polarization implementation
├── src/
│   ├── central/
│   │   ├── Makefile                         # Builds binary: build/qnx/central_sovereign
│   │   ├── main.c                           # Core 0 Sovereign daemon & /dev/sovereign/fabric ResMgr
│   │   ├── evaluator.c                      # 4-variable normalization & Minkowski Psi/Omega engine
│   │   └── policy_interlock.c               # 4-mode state machine & Deterministic Overrule interlock
│   ├── critical_cell/
│   │   ├── Makefile                         # Builds binary: build/qnx/critical_cell
│   │   ├── main.c                           # Core 1 SCHED_FIFO 1 ms control loop & /dev/sovereign/plant
│   │   └── controller.c                     # Adaptive PID + deterministic safe-hold fallback controller
│   └── cognitive/
│       ├── qnx_bridge.py                    # ctypes binding to QNX libc (SHM/ThreadCtl) & libham
│       ├── open_variable_engine.py          # SQLite WAL open-variable & dynamic regulation store
│       ├── observer_agent.py                # Micro-Agent 1: Multi-variable & open-rule trend observer
│       ├── synthesizer_agent.py             # Micro-Agent 2: Dynamic policy & weight synthesizer
│       ├── auditor_agent.py                 # Micro-Agent 3: Continuity auditor & policy rollback
│       └── run_cognitive_cell.py            # Polarized Core 2-3 supervisor launching micro-agents
├── profiles/
│   ├── open_variables.json                  # Seed schema for SQLite open variables & regulatory rules
│   ├── robotics_medical.json                # Domain profile 1: Ultra-low jitter surgical/robotic actuator
│   └── sdv_mobility.json                    # Domain profile 2: Software-Defined Vehicle thermal/load balance
├── scripts/
│   ├── smoke_gate.py                        # Automated Pre-Commit Verification Gate (7 Laws check)
│   ├── build_qnx.ps1                        # Windows PowerShell build script invoking QNX SDP 8.0 qcc
│   ├── run_qemu.ps1                         # Launches QNX 8.0 4-vCPU QEMU VM with port forwarding
│   ├── deploy_and_verify.ps1                # Deploys binaries & Python agents to QEMU and runs fault tests
│   ├── fault_injector.py                    # Controlled thermal/RAM/AI-kill test harness for demo video
│   └── telemetry_dashboard.py               # Live HTML5 telemetry, fault-injection & SQLite rule console
└── docs/
    ├── QNX_HACKATHON_OPERATIONAL_RULES.md   # Governance charter, chain of command & 7 Laws
    ├── ARCHITECTURE_AND_METHODOLOGY.md      # Mathematical model, polarization & open-variable architecture
    ├── CODELAB.md                           # Step-by-step tutorial targeting Best Codelab ($3,500)
    ├── BENCHMARK_EVIDENCE.md                # Measured QNX 8.0 latency, jitter & determinism benchmarks
    └── DEMO_SCRIPT_3MIN.md                  # Timed (< 3 min) YouTube demo script & terminal cues
```