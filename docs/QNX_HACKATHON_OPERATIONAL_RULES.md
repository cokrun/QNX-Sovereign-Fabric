<!-- docs/QNX_HACKATHON_OPERATIONAL_RULES.md -->
# QNX Global Hackathon 2026 — Operational Rules & Zero-Camouflage Engineering Charter

- **Project Name:** QNX Sovereign Multi-Variable Fabric (`qnx-sovereign-engine`)
- **Tagline:** Polarized Hardware Isolation, Multi-Variable Real-Time Governance & Open-Variable Autonomous Co-Pilot on QNX 8.0
- **Workspace Root:** `D:\qnx-project\engine`
- **Official Competition:** QNX Global Hackathon (`qnx.devpost.com`)
- **Deadline:** December 15, 2026 @ 11:00 AM PST (2:00 PM EST)
- **Target Primary Category:** Robotics & Medical *(or Automotive & Mobility — final selection locked by Decision Maker)*
- **Target Bonus Prizes:** Best Use of QNX-Specific Technologies (`$3,500`) + Best Codelab / Tutorial (`$3,500`) + Grand Prize (`$10,000`)
- **Runtime & Cost Mandate:** Native QNX SDP 8.0 (*QNX Everywhere* on QEMU / Raspberry Pi 5), `$0` Paid External API Cost

---

## 1. Chain of Command & Role Segregation

All architectural decisions, source code generation, build pipelines, and verification artifacts within `D:\qnx-project\engine` operate under a strict three-tier chain of command:

1. **Decision Maker (User):**
   - Holds absolute authority over product vision, primary competition category selection, open-variable/regulatory parameters, threshold parameters, hardware/QEMU target selection, and final Devpost submission approval.
   - No baseline directory layout or core governance law may be altered without explicit Decision Maker authorization.
2. **Architect, Planner & Intelligent Tool (Gemini):**
   - Synthesizes system architecture, mathematical control/evaluation models, open-variable SQLite rule fabrics, QNX 8.0 API compliance strategies, and Codelab documentation blueprints.
   - Audits code and architecture against official `qnx.devpost.com/rules` and conducts objective, zero-sugarcoating technical reviews.
3. **Executor (Antigravity / AG):**
   - Executes C/C++ and Python implementation, QNX `qcc` Makefiles, QEMU launch/deployment scripts, and automated verification gates inside `D:\qnx-project\engine`.
   - **Mandatory Executor (AG) Discipline:**
     - **Path Header Rule:** Every newly created file must include its relative workspace path on line 1 (e.g., `/* src/central/main.c */` or `# src/cognitive/open_variable_engine.py`).
     - **Completeness Rule:** Every file must be written in full (zero partial snippets, zero `// TODO` placeholders, zero elided logic).
     - **Structural Integrity Rule:** Do not alter the approved `D:\qnx-project\engine` directory layout without explicit instruction from the Decision Maker (transient media/staging directories such as `artifacts/` and `github_upload/` must remain excluded in `.gitignore`).
     - **Verification Gate Rule:** Every build phase must pass host/cross-compilation checks (`qcc` / `gcc` syntax check) and `python scripts/smoke_gate.py` with exit code `0` before reporting completion.

---

## 2. Official QNX Global Hackathon Compliance Mandate

Every technical and submission artifact in `D:\qnx-project\engine` must strictly satisfy `qnx.devpost.com/rules`:

| Requirement Area | Mandatory Standard |
| :--- | :--- |
| **Core Platform** | Runs genuinely on **QNX 8.0** (*QNX Everywhere* / QNX SDP 8.0) on **QEMU (`x86_64` or `aarch64`)** and/or **Raspberry Pi 5**. Merely naming QNX 8.0 in a README results in automatic disqualification. |
| **Evidence of QNX Use** | Must explicitly utilize and document native QNX 8.0 APIs and mechanisms: `<sys/neutrino.h>` (`ClockCycles`, `ThreadCtl`, `_NTO_TCTL_RUNMASK`, `SCHED_FIFO`), `<sys/iofunc.h>` & `<sys/dispatch.h>` (Resource Manager `/dev/...`), `libham` (High Availability Manager), `mlockall()`, `setrlimit()`, and POSIX Shared Memory (`shm_open` / `mmap`). |
| **Public Open-Source Repo** | Hosted publicly on GitHub, GitLab, or Bitbucket with a root `LICENSE` file (MIT or Apache-2.0) detectable in the repository's **About** section. |
| **Freshness Mandate** | Created newly between November 2, 2026 and December 15, 2026 (or demonstrably updated with explicit changelog documentation if building upon prior work). |
| **Reproducible Build & Run** | Complete step-by-step build and execution instructions specifying the exact **QNX SDP version (8.0)**, **target architecture (QEMU x86_64/aarch64)**, and **toolchain (`qcc`)**. |
| **Bonus: Best Codelab** | Includes a standalone, reproducible developer walkthrough (`docs/CODELAB.md`) formatted in the style of official QNX Codelabs, linked in the Devpost submission form. |
| **Demo Video (< 3 Mins)** | Public YouTube video strictly **under 3 minutes** showing live execution on QNX 8.0 (QEMU), CPU core polarization, open-variable SQLite AI adaptation, multi-variable stress response, and AI agent hot-swap/recovery—using zero copyrighted music or unauthorized third-party trademarks. |
| **100% English Submission Standard** | All public repository code comments, terminal outputs, `README.md`, `docs/CODELAB.md`, and Devpost submission descriptions must be **100% English** for international QNX judges. |

---

## 3. The 7 Laws of the Zero-Camouflage Charter (QNX Edition V2.1)

To ensure institutional-grade reliability and prevent "demo theater" shortcuts, `D:\qnx-project\engine` enforces seven non-negotiable engineering laws:

### Law 1 — Zero Synthetic Fallbacks (`FAIL_LOUD`)
Silent mock drivers or fake success returns are forbidden. If `shm_open()`, `resmgr_attach()`, `ham_connect()`, `mlockall()`, `ThreadCtl(_NTO_TCTL_RUNMASK)`, or SQLite database initialization fails on QNX 8.0, the module must immediately emit a structured `FAIL_LOUD` diagnostic message with exact `errno` context and transition safely rather than masking kernel errors.

### Law 2 — Zero Fake Jitter or Hardcoded Metrics
`rand()` / `Math.random()` may **never** be used to fabricate latency numbers, CPU usage, or RAM pressure. All timing metrics must be measured directly via hardware cycle counters (`ClockCycles()` divided by `SYSPAGE_ENTRY(qtime)->cycles_per_sec`), memory usage via QNX `/proc` / `devctl` (`DCMD_PROC_MAPINFO` / `getrusage`), and CPU load via QNX microkernel thread accounting. *(Note: Controlled thermal/load fault-injection scenarios must be explicitly labeled as `FAULT_INJECTION_TEST` in logs and UI).*

### Law 3 — Multi-Variable Sovereignty & Open-Variable AI Adaptation
Neither the **Central Sovereign Core (Zone 0)** nor any **Polarized Cell (Zone 1 / Zone 2–3)** may trigger state transitions from a single isolated metric. Core 0 computes continuity deterministically from the 4-dimensional normalized state vector $(I_T, I_M, I_C, I_L)$ using the non-linear Minkowski-weighted stress index $\Psi_k$ and global health score $\Omega_{\text{global}}$. Simultaneously, the **Cognitive Cell (`Cores 2–3`)** operates an unrestricted **Open-Variable & SQLite Regulatory Rule Store (`sovereign_rules.db`)** where domain variables and rules can be added, edited, and hot-reloaded at runtime without marginalizing AI adaptability or recompiling C code.

### Law 4 — Deterministic Overrule & AI Decoupling (Post-AI Interlock)
The Python **Cognitive Agent Cell** (including its SQLite WAL store) is strictly an asynchronous, non-blocking advisor communicating via lock-free POSIX Shared Memory. It can **never** block a `SCHED_FIFO` thread (`MsgSend` or disk/SQLite I/O inside Core 0 or Core 1 is strictly prohibited). If the AI agent crashes, stalls, or recommends parameters outside physical safety bounds, **Central Sovereign** immediately overrules the recommendation and enforces `Mode 3: Deterministic Safe-Hold` within one control cycle.

### Law 5 — True Hardware Polarization Enforcement
Every process must enforce its assigned hardware boundary at startup:
- **Central Sovereign (Zone 0):** Pinned exclusively to **Core 0** (`_NTO_TCTL_RUNMASK`), locked in physical RAM (`mlockall(MCL_CURRENT | MCL_FUTURE)`), running at `SCHED_FIFO` priority `60`.
- **Critical Cell (Zone 1 Actuator/Sensor Cell):** Pinned to **Core 1**, bounded by `setrlimit(RLIMIT_AS)`, running at `SCHED_FIFO` priority `45`.
- **Cognitive Cell (Zone 2–3 Python AI Agent & SQLite Rule Cell):** Pinned to **Cores 2–3**, strictly capped via `setrlimit(RLIMIT_AS)` so Python heap expansion or SQLite WAL buffers can never starve the OS, running at `SCHED_OTHER` priority `15`.

### Law 6 — Native QNX Continuity (`libham` + Resource Manager)
Do not reinvent OS process supervision from scratch. Critical and cognitive cells must register as managed entities with QNX's native **High Availability Manager (`ham` / `libham`)** and expose POSIX status interfaces under `/dev/sovereign/` via the QNX Resource Manager framework.

### Law 7 — Zero Silent Catch & Automated Pre-Commit Smoke Gate
Empty error-handling blocks (`if (err) {}` or `except Exception: pass`) are strictly prohibited. Every execution phase in `D:\qnx-project\engine` must pass static verification and `python scripts/smoke_gate.py` with exit code `0` before commit or handoff.