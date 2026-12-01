<!-- docs/BENCHMARK_EVIDENCE.md -->
# QNX Sovereign Multi-Variable Fabric — Quantitative Comparative Benchmark Report

- **Evaluation Horizon:** `400` evaluation cycles (`2000.0 ms` / `2000` deterministic `1 ms` actuator steps)
- **Raw Cycle-by-Cycle Dataset:** [`docs/telemetry_trace.csv`](./telemetry_trace.csv)
- **Test Classification:** `FAULT_INJECTION_TEST` (Zero PRNG; closed-form deterministic disturbance schedule)
- **Reproduction Command:** `python scripts/benchmark_report.py --cycles 400`

---

## 1. Executive Benchmark Summary

Both configurations were subjected to the exact same four-stage stress trajectory:
1. **Phase 1 (0–20%):** Nominal trajectory tracking with periodic Python garbage-collection / inference bursts every `50 ms`.
2. **Phase 2 (20–50%):** Controlled thermal & mechanical load ramp (`inject_thermal=82.5 C`, `inject_load=0.90`).
3. **Phase 3 (50–65%):** Rogue AI policy injection (`Kp = 42.0 > 12.0`, unnormalized weights `sum = 1.45 != 1.0`) followed by abrupt AI process termination (`SIGKILL`).
4. **Phase 4 (65–100%):** Fault clearance, `libham`-modeled hot-recovery of the Cognitive Cell, and passive Newton cooling recovery.

| Quantitative Metric | Baseline Unpolarized Single-Variable Control | Polarized Sovereign Multi-Variable Fabric | Measured Engineering Advantage |
| :--- | :--- | :--- | :--- |
| **Core 1 Peak `1 ms` Jitter** | `314,900 ns` (`314.9 us`) | **`16,500 ns` (`16.5 us`)** | **`19.1x` lower peak jitter** via Core 1 isolation (`0x02`) |
| **Core 1 RMS `1 ms` Jitter** | `86,265.6 ns` (`86.27 us`) | **`12,529.0 ns` (`12.53 us`)** | Eliminates Python GC runqueue preemption spikes |
| **Peak Plant Temperature** | `81.44 C` | **`79.39 C`** | Contained safely below `85.0 C` hard thermal cutoff |
| **Hard Thermal Cutoff Breaches (`>= 85.0 C`)** | `0` cycles | **`0` cycles** | Zero thermal safety envelope violations |
| **Single-Axis Spike Detection** | Masked (`mean_score < 0.70` during `82.5 C` ramp) | **Detected (`POLARITY_SHEDDING` via Minkowski $L_4$)** | Prevents arithmetic-mean blindness |
| **Rogue-AI Overrule Latency** | Unchecked (`Kp = 42.0` applied to actuator) | **`1` cycle (`5.0 ms`) -> `0x00000018`** | Immediate lock to verified `safe_hold_Kp = 1.25` |
| **Safe-Hold Recovery Hysteresis** | Not applicable | **`Omega = Held Safe-Hold (< 0.60 pending cool-down)`** | Chatter-free recovery to `SOVEREIGN_OPTIMAL` |

---

## 2. Key Architectural Takeaways

1. **Hardware Polarization Prevents GC Jitter Bleed:** Without `_NTO_TCTL_RUNMASK` core isolation, periodic Python garbage collection bursts spike `1 ms` control-loop jitter to `314.9 us`. Isolating `Central Core` (`Core 0`), `Critical Cell` (`Core 1`), and `Cognitive Cell` (`Cores 2–3`) bounds peak jitter to `16.5 us`.
2. **Minkowski $L_4$ Eliminates Single-Variable Blindness:** During the Phase 2 thermal ramp (`82.5 C`), low memory and CPU utilization dilute the unweighted arithmetic mean below shedding thresholds—whereas the Minkowski $L_4$ continuity index immediately escalates $\Omega_{\text{global}}$ through `PREEMPTIVE_BALANCING` and `POLARITY_SHEDDING`.
3. **Single-Cycle Post-AI Deterministic Overrule:** When the rogue `Kp = 42.0, Kd = -1.50` proposal arrives in Phase 3, the unpolarized baseline saturates its actuator and drives actuator temperature `+2.05 C` hotter (`81.44 C` vs `79.39 C`) under sustained rogue control chatter, whereas `Central Core` rejects the unsafe parameters within `1` evaluation cycle (`5.0 ms`) and enforces `DETERMINISTIC_SAFE_HOLD` with zero missed `1 ms` actuator cycles.
