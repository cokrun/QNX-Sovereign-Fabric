# src/cognitive/observer_agent.py
"""
Micro-Agent 1 — Context Observer Agent (Zone 2-3 Cognitive Cell).

Maintains a bounded deterministic sliding window of normalized telemetry vectors
(I_T, I_M, I_C, I_L, Psi_1, Psi_2, Omega_global), computes ordinary least-squares
first-order regression slopes (dT/dt, dPsi/dt, dOmega/dt), and classifies operational
context into deterministic semantic regimes.
"""

from __future__ import annotations

import math
import statistics
from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, Optional, Sequence, Tuple

try:
    from .qnx_bridge import (
        DETERMINISTIC_SAFE_HOLD,
        HAS_NUMPY,
        SOVEREIGN_CELL_COGNITIVE,
        SOVEREIGN_CELL_CRITICAL,
        SOVEREIGN_FLAG_FAULT_INJECTION,
        SovereignCriticalPayload,
        SovereignGovernancePayload,
        np,
    )
except ImportError:
    from qnx_bridge import (  # type: ignore[no-redef]
        DETERMINISTIC_SAFE_HOLD,
        HAS_NUMPY,
        SOVEREIGN_CELL_COGNITIVE,
        SOVEREIGN_CELL_CRITICAL,
        SOVEREIGN_FLAG_FAULT_INJECTION,
        SovereignCriticalPayload,
        SovereignGovernancePayload,
        np,
    )


# Canonical Semantic Operational Regimes
CONTEXT_NOMINAL_STEADY = "NOMINAL_STEADY"
CONTEXT_THERMAL_DRIFT_WARNING = "THERMAL_DRIFT_WARNING"
CONTEXT_MEMORY_PRESSURE_RISING = "MEMORY_PRESSURE_RISING"
CONTEXT_JITTER_TURBULENCE = "JITTER_TURBULENCE"
CONTEXT_SAFE_HOLD_RECOVERY = "SAFE_HOLD_RECOVERY"


@dataclass(frozen=True)
class TelemetryWindowSample:
    timestamp_sec: float
    temp_celsius: float
    i_thermal: float
    i_memory: float
    i_cpu: float
    i_latency: float
    psi_critical: float
    psi_cognitive: float
    omega_global: float
    active_mode: int
    fault_injected: bool
    open_variables: Tuple[Tuple[str, float], ...] = ()
    reasoning: str = ""


@dataclass(frozen=True)
class ContextObservation:
    semantic_context: str
    sample_count: int
    i_thermal: float
    i_memory: float
    i_cpu: float
    i_latency: float
    temp_celsius: float
    psi_critical: float
    psi_cognitive: float
    omega_global: float
    temp_slope_c_per_s: float
    psi_slope_per_s: float
    omega_slope_per_s: float
    predicted_psi_critical: float
    predicted_omega_global: float
    active_mode: int
    fault_injected: bool
    open_variables: Tuple[Tuple[str, float], ...] = ()
    reasoning: str = ""


def _clamp01(value: float) -> float:
    if not math.isfinite(value):
        return 1.0
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return value


def compute_ols_slope(times_sec: Sequence[float], values: Sequence[float]) -> float:
    """
    Compute first-order linear regression slope dy/dt via numpy vectorization
    when available on QNX (oss.qnx.com port), or pure Python math/statistics baseline.
    """
    n = len(times_sec)
    if n < 2 or len(values) != n:
        return 0.0

    t_span = times_sec[-1] - times_sec[0]
    if t_span <= 1e-9:
        return 0.0

    if HAS_NUMPY and np is not None:
        t_arr = np.asarray(times_sec, dtype=np.float64)
        y_arr = np.asarray(values, dtype=np.float64)
        t_centered = t_arr - np.mean(t_arr)
        denom = float(np.dot(t_centered, t_centered))
        if denom <= 1e-12:
            return 0.0
        slope = float(np.dot(t_centered, y_arr - np.mean(y_arr)) / denom)
        return slope if math.isfinite(slope) else 0.0

    t_mean = statistics.fmean(times_sec)
    y_mean = statistics.fmean(values)
    num = 0.0
    den = 0.0
    for t_val, y_val in zip(times_sec, values):
        dt = t_val - t_mean
        num += dt * (y_val - y_mean)
        den += dt * dt
    if den <= 1e-12:
        return 0.0
    slope = num / den
    return slope if math.isfinite(slope) else 0.0


class ContextObserverAgent:
    """
    Micro-Agent 1: Bounded sliding-window trajectory observer and context classifier.
    """

    def __init__(
        self,
        window_size: int = 40,
        prediction_horizon_sec: float = 0.50,
        thermal_slope_warn_c_per_s: float = 1.20,
    ) -> None:
        if window_size < 4:
            raise ValueError("window_size must be >= 4")
        self._window: Deque[TelemetryWindowSample] = deque(maxlen=window_size)
        self._horizon_sec = prediction_horizon_sec
        self._thermal_slope_warn = thermal_slope_warn_c_per_s
        self._recent_safe_hold_cycles = 0

    @property
    def window_length(self) -> int:
        return len(self._window)

    def observe(
        self,
        gov: SovereignGovernancePayload,
        crit: Optional[SovereignCriticalPayload],
        now_ns: int,
        open_variables: Optional[Dict[str, float]] = None,
    ) -> ContextObservation:
        """Ingest non-blocking SHM snapshots, estimate trajectories, and classify context."""
        crit_stress = gov.cells[SOVEREIGN_CELL_CRITICAL]
        cog_stress = gov.cells[SOVEREIGN_CELL_COGNITIVE]

        # Fall back to Central Core's stress cell if Critical Cell has not attached yet
        use_crit = (crit is not None) and (crit.telemetry.timestamp_ns > 0)
        ref_stress = crit_stress if use_crit else gov.cells[0]

        i_t = float(ref_stress.norm.i_thermal)
        i_m = max(float(ref_stress.norm.i_memory), float(cog_stress.norm.i_memory))
        i_c = max(float(ref_stress.norm.i_cpu), float(cog_stress.norm.i_cpu))
        i_l = float(ref_stress.norm.i_latency)

        if use_crit and crit is not None:
            temp_c = float(crit.telemetry.temp_celsius)
            fault_inj = bool(crit.telemetry.status_flags & SOVEREIGN_FLAG_FAULT_INJECTION)
        else:
            temp_c = float(gov.central_telemetry.temp_celsius)
            fault_inj = bool(gov.central_telemetry.status_flags & SOVEREIGN_FLAG_FAULT_INJECTION)

        psi_1 = float(crit_stress.psi_k) if use_crit else float(gov.cells[0].psi_k)
        psi_2 = float(cog_stress.psi_k)
        omega = float(gov.omega_global)
        mode = int(gov.active_mode)

        sample = TelemetryWindowSample(
            timestamp_sec=float(now_ns) * 1e-9,
            temp_celsius=temp_c,
            i_thermal=i_t,
            i_memory=i_m,
            i_cpu=i_c,
            i_latency=i_l,
            psi_critical=psi_1,
            psi_cognitive=psi_2,
            omega_global=omega,
            active_mode=mode,
            fault_injected=fault_inj,
        )
        self._window.append(sample)

        times = [s.timestamp_sec for s in self._window]
        temps = [s.temp_celsius for s in self._window]
        psis = [s.psi_critical for s in self._window]
        omegas = [s.omega_global for s in self._window]

        dtemp_dt = compute_ols_slope(times, temps)
        dpsi_dt = compute_ols_slope(times, psis)
        domega_dt = compute_ols_slope(times, omegas)

        # Blend instantaneous plant thermal gradient when window has < 3 samples
        if len(self._window) < 3 and use_crit and crit is not None:
            dtemp_dt = float(crit.telemetry.temp_gradient_c_per_s)

        pred_psi = _clamp01(psi_1 + (dpsi_dt * self._horizon_sec))
        pred_omega = _clamp01(omega + (domega_dt * self._horizon_sec))

        if mode == DETERMINISTIC_SAFE_HOLD:
            self._recent_safe_hold_cycles = 10
        elif self._recent_safe_hold_cycles > 0:
            self._recent_safe_hold_cycles -= 1

        context = self._classify_context(
            mode=mode,
            i_t=i_t,
            i_m=i_m,
            i_l=i_l,
            dtemp_dt=dtemp_dt,
            dpsi_dt=dpsi_dt,
        )

        var_items: Tuple[Tuple[str, float], ...] = tuple(
            sorted((str(k), float(v)) for k, v in (open_variables or {}).items())
        )
        reg_strict = (open_variables or {}).get("regulation_strictness", 0.75)
        reasoning = (
            f"Regime={context} | T={temp_c:.1f}C (dT={dtemp_dt:+.2f}C/s) | "
            f"Omega={omega:.3f}->pred {pred_omega:.3f} | "
            f"SQLite vars={len(var_items)} (strictness={reg_strict:.2f})"
        )

        return ContextObservation(
            semantic_context=context,
            sample_count=len(self._window),
            i_thermal=i_t,
            i_memory=i_m,
            i_cpu=i_c,
            i_latency=i_l,
            temp_celsius=temp_c,
            psi_critical=psi_1,
            psi_cognitive=psi_2,
            omega_global=omega,
            temp_slope_c_per_s=dtemp_dt,
            psi_slope_per_s=dpsi_dt,
            omega_slope_per_s=domega_dt,
            predicted_psi_critical=pred_psi,
            predicted_omega_global=pred_omega,
            active_mode=mode,
            fault_injected=fault_inj,
            open_variables=var_items,
            reasoning=reasoning,
        )

    def _classify_context(
        self,
        mode: int,
        i_t: float,
        i_m: float,
        i_l: float,
        dtemp_dt: float,
        dpsi_dt: float,
    ) -> str:
        if mode == DETERMINISTIC_SAFE_HOLD or self._recent_safe_hold_cycles > 0:
            return CONTEXT_SAFE_HOLD_RECOVERY
        if i_t >= 0.42 or dtemp_dt >= self._thermal_slope_warn:
            return CONTEXT_THERMAL_DRIFT_WARNING
        if i_m >= 0.55:
            return CONTEXT_MEMORY_PRESSURE_RISING
        if i_l >= 0.35 or (i_l >= 0.20 and dpsi_dt >= 0.25):
            return CONTEXT_JITTER_TURBULENCE
        return CONTEXT_NOMINAL_STEADY
