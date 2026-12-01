<!-- docs/DEMO_SCRIPT_3MIN.md -->
# QNX Global Hackathon 2026 — Timed `2:45` Demo Video Recording Script

- **Maximum Allowed Length:** `< 3:00` (`180 seconds` strict Devpost limit)
- **Target Runtime:** **`2:45` (`165 seconds`)** — leaves a clean `15-second` safety buffer
- **Audio & Visual Compliance:** 100% English voiceover, zero background music (zero copyright risk), live 4-vCPU QNX SDP 8.0 QEMU terminal capture
- **Companion Guides:** [`README.md`](../README.md) | [`docs/CODELAB.md`](./CODELAB.md) | [`docs/ARCHITECTURE_AND_METHODOLOGY.md`](./ARCHITECTURE_AND_METHODOLOGY.md)

---

## Pre-Recording Split-Screen Terminal Layout (1920x1080 @ 60 fps)

Build and boot the target from `C:\QNX` (`.\scripts\build_qnx.ps1 -SdpPath "C:\QNX"`, `.\scripts\run_qemu.ps1 -SdpPath "C:\QNX"`, and `.\scripts\deploy_and_verify.ps1`), then set up a 3-pane terminal layout connected via SSH (`port 2222`) to the running 4-vCPU QNX 8.0 QEMU guest:

```text
+--------------------------------------+--------------------------------------+
| PANE A (Top-Left):                   | PANE B (Top-Right):                  |
| Live Zone 0 Governance Monitor       | Operator Command & pidin Shell       |
| while true; do clear;                | Interactive QNX 8.0 root shell for   |
|   cat /dev/sovereign/fabric;         | pidin, /dev/sovereign/plant,         |
|   sleep 0.5; done                    | fault injection, and slay -9         |
+--------------------------------------+--------------------------------------+
| PANE C (Bottom Full-Width):                                                 |
| Zone 2-3 Cognitive Multi-Agent Stream (Cores 2-3, RLIMIT_AS 128 MiB)        |
| tail -f /tmp/sovereign/cognitive.log                                        |
+-----------------------------------------------------------------------------+
```

---

## Timed Cue-by-Cue Script (`0:00` – `2:45`)

### Segment 0 — Hook & Native QNX 8.0 Hardware Polarization (`0:00` – `0:35` | 35s)

- **On-Screen Action (Pane B):**
  ```sh
  uname -a
  pidin -F "%a %b %N %p %J" | grep -E "PID|central_sovereign|critical_cell|python3"
  ```
- **Narration:**
  > *"Modern surgical robots and software-defined vehicles need adaptive Python AI agents alongside deterministic microsecond control—without priority inversion or scheduler interference. Running live on a 4-vCPU QNX SDP 8.0 microkernel, QNX Sovereign Multi-Variable Fabric enforces strict hardware polarization: `central_sovereign` is locked in physical RAM on Core 0 at `SCHED_FIFO` priority 60, `critical_cell` runs a 1-millisecond PID actuator loop on Core 1 at priority 45, and three Python cognitive agents are confined to Cores 2 and 3 under a hard `RLIMIT_AS` memory cap."*

---

### Act 1 — Baseline `SOVEREIGN_OPTIMAL` & Resource Managers (`0:35` – `1:05` | 30s)

- **On-Screen Action (Pane A & Pane B):**
  - Highlight Pane A showing `/dev/sovereign/fabric` in `SOVEREIGN_OPTIMAL (0)` with $\Omega_{\text{global}} < 0.20$.
  - Run in Pane B:
    ```sh
    cat /dev/sovereign/plant
    ```
- **Narration:**
  > *"Both C daemons expose native QNX Resource Managers—`/dev/sovereign/fabric` and `/dev/sovereign/plant`—serviced on lower-priority threads over lock-free C11 sequence-locked shared memory `/dev/shmem/qnx_sovereign_shm`. In Act 1 baseline, `Omega_global` sits in `SOVEREIGN_OPTIMAL`, Core 1's 1-millisecond control loop tracks its sinusoidal trajectory with microsecond-level RMS jitter measured via `ClockCycles()`, and the Python Observer, Synthesizer, and Auditor agents optimize domain weights at 20 Hertz."*

---

### Act 2 — Multi-Variable Thermal & Load Ramp (`1:05` – `1:45` | 40s)

- **On-Screen Action (Pane B & Pane C):**
  ```sh
  echo "inject_thermal=62.0;inject_load=0.45" > /dev/sovereign/plant
  sleep 2
  echo "inject_thermal=82.5;inject_load=0.90" > /dev/sovereign/plant
  cat /dev/sovereign/plant
  ```
- **Narration:**
  > *"In Act 2, we inject a live `FAULT_INJECTION_TEST` thermal and mechanical load ramp directly into `/dev/sovereign/plant`. Simple averaging would hide a single thermal spike behind low memory and CPU usage—but our Minkowski L4 stress evaluator immediately elevates `Psi_1` and `Omega_global` through `PREEMPTIVE_BALANCING` into `POLARITY_SHEDDING`. Notice in Pane C that the Context Observer detects `THERMAL_DRIFT_WARNING` and shifts priority weights, while Core 1's 1-millisecond jitter remains completely undisturbed."*

---

### Act 3 — Corrupt AI Proposal & Single-Cycle `Deterministic Overrule` (`1:45` – `2:15` | 30s)

- **On-Screen Action (Pane B):**
  ```sh
  echo "clear_fault" > /dev/sovereign/plant
  sleep 2
  python3 /tmp/sovereign/inject_bad_proposal.py
  ```
  *(Or run `python scripts/fault_injector.py --mode qnx-ssh --port 2222` Act 3 one-liner pushing `Kp = 42.0` and unnormalized weights `sum = 1.50`.)*
- **Narration:**
  > *"What if an AI agent hallucinates unsafe control gains? In Act 3, we inject a corrupt proposal with `Kp = 42.0` and unnormalized weights into shared memory. Within a single 5-millisecond evaluation cycle, Core 0 asserts `overrule_flags = 0x00000018`, rejects the unsafe gains, locks verified safe-hold PID parameters, and transitions immediately to `DETERMINISTIC_SAFE_HOLD`."*

---

### Act 4 — `kill -9` AI Crash, Zero Real-Time Impact & Hot-Recovery (`2:15` – `2:45` | 30s)

- **On-Screen Action (Pane B):**
  ```sh
  slay -9 python3
  cat /dev/sovereign/plant
  python3 /tmp/sovereign/cognitive/run_cognitive_cell.py --profile /tmp/sovereign/profiles/robotics_medical.json >> /tmp/sovereign/cognitive.log 2>&1 &
  ```
- **Narration:**
  > *"Finally, in Act 4, we `SIGKILL` the Python Cognitive Cell with `slay -9`. Because Core 0 and Core 1 never call blocking `MsgSend` to Python, the 1-millisecond actuator loop experiences zero missed cycles. Core 0 detects the stale heartbeat (`0x00000002`), holds deterministic safe parameters while `libham` supervision restores the cognitive cell, and smoothly recovers back to `SOVEREIGN_OPTIMAL` once `Omega_global` drops below the 0.60 hysteresis threshold. Thank you."*
