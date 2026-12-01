# src/cognitive/auditor_agent.py
"""
Micro-Agent 3 — Continuity Auditor Agent (Zone 2-3 Cognitive Cell).

Monitors post-adaptation telemetry after any synthesized policy is applied by
Central Core. If Omega_global or thermal slope degrades beyond domain profile
thresholds over the observation window, flags rollback_requested = True and
reverts immediately to the domain profile's verified baseline weights and gains.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

try:
    from .observer_agent import ContextObservation
    from .qnx_bridge import (
        SOVEREIGN_AGENT_AUDITOR_OK,
        SOVEREIGN_AGENT_OBSERVER_OK,
        SOVEREIGN_AGENT_SYNTHESIZER_OK,
        SovereignGovernancePayload,
        SovereignPolicyProposal,
        SovereignSafetyBounds,
    )
    from .synthesizer_agent import PolicySynthesizerAgent, SynthesizedPolicy
except ImportError:
    from observer_agent import ContextObservation  # type: ignore[no-redef]
    from qnx_bridge import (  # type: ignore[no-redef]
        SOVEREIGN_AGENT_AUDITOR_OK,
        SOVEREIGN_AGENT_OBSERVER_OK,
        SOVEREIGN_AGENT_SYNTHESIZER_OK,
        SovereignGovernancePayload,
        SovereignPolicyProposal,
        SovereignSafetyBounds,
    )
    from synthesizer_agent import PolicySynthesizerAgent, SynthesizedPolicy  # type: ignore[no-redef]


@dataclass
class ActiveAdaptationAnchor:
    proposal_id: int
    anchor_omega: float
    anchor_temp_slope: float
    cycles_observed: int


@dataclass(frozen=True)
class AuditDecision:
    proposal: SovereignPolicyProposal
    rollback_triggered: bool
    reason: str
    total_rollbacks: int
    verdict_summary: str = ""


class ContinuityAuditorAgent:
    """
    Micro-Agent 3: Post-adaptation stability auditor and automatic policy rollback gate.
    """

    def __init__(self, profile: Dict[str, Any]) -> None:
        cfg = profile.get("auditor_thresholds", {})
        self._obs_window_cycles = max(2, int(cfg.get("observation_window_cycles", 10)))
        self._max_omega_deg = float(cfg.get("max_omega_degradation", 0.10))
        self._max_slope_delta = float(cfg.get("max_thermal_slope_delta_c_per_s", 1.00))
        self._cooldown_max = max(1, int(cfg.get("rollback_cooldown_cycles", 12)))

        self._anchor: Optional[ActiveAdaptationAnchor] = None
        self._cooldown_remaining = 0
        self._rollback_count = 0

    @property
    def rollback_count(self) -> int:
        return self._rollback_count

    def audit(
        self,
        obs: ContextObservation,
        candidate: SynthesizedPolicy,
        synthesizer: PolicySynthesizerAgent,
        gov: SovereignGovernancePayload,
        bounds: SovereignSafetyBounds,
        now_ns: int,
    ) -> AuditDecision:
        """
        Evaluate post-adaptation continuity and emit a ctypes SovereignPolicyProposal
        ready for single-writer publication into cognitive_slot.
        """
        applied_id = int(gov.approved_policy.applied_proposal_id)

        # Track anchor whenever Central Core adopts a newly synthesized proposal
        if applied_id > 0:
            if self._anchor is None or self._anchor.proposal_id != applied_id:
                self._anchor = ActiveAdaptationAnchor(
                    proposal_id=applied_id,
                    anchor_omega=obs.omega_global,
                    anchor_temp_slope=obs.temp_slope_c_per_s,
                    cycles_observed=1,
                )
            else:
                self._anchor.cycles_observed += 1

        # Evaluate degradation over the observation window (unless external fault injection is active)
        degraded_reason = ""
        if (
            self._anchor is not None
            and self._anchor.cycles_observed >= self._obs_window_cycles
            and not obs.fault_injected
        ):
            omega_delta = obs.omega_global - self._anchor.anchor_omega
            slope_delta = obs.temp_slope_c_per_s - self._anchor.anchor_temp_slope

            if omega_delta > self._max_omega_deg:
                degraded_reason = (
                    f"post-adaptation omega_global rose by {omega_delta:+.4f} "
                    f"(limit {self._max_omega_deg:+.4f})"
                )
            elif slope_delta > self._max_slope_delta and obs.i_thermal >= 0.30:
                degraded_reason = (
                    f"post-adaptation thermal slope worsened by {slope_delta:+.3f} C/s "
                    f"(limit {self._max_slope_delta:+.3f} C/s)"
                )

        if degraded_reason:
            self._rollback_count += 1
            self._cooldown_remaining = self._cooldown_max
            self._anchor = None
            baseline = synthesizer.baseline_policy(bounds)
            prop = self._build_ctypes_proposal(
                policy=baseline,
                now_ns=now_ns,
                rollback_requested=True,
            )
            return AuditDecision(
                proposal=prop,
                rollback_triggered=True,
                reason=degraded_reason,
                total_rollbacks=self._rollback_count,
            )

        if self._cooldown_remaining > 0:
            self._cooldown_remaining -= 1
            baseline = synthesizer.baseline_policy(bounds)
            prop = self._build_ctypes_proposal(
                policy=baseline,
                now_ns=now_ns,
                rollback_requested=False,
            )
            return AuditDecision(
                proposal=prop,
                rollback_triggered=False,
                reason="ROLLBACK_COOLDOWN_BASELINE_HOLD",
                total_rollbacks=self._rollback_count,
            )

        prop = self._build_ctypes_proposal(
            policy=candidate,
            now_ns=now_ns,
            rollback_requested=False,
        )
        matched_cnt = len(candidate.triggered_rules)
        summary = (
            f"PASS ({matched_cnt} rules compliant, rollbacks={self._rollback_count}) | "
            f"Proposed Kp={prop.kp:.2f} Ki={prop.ki:.2f} Kd={prop.kd:.2f}"
        )
        return AuditDecision(
            proposal=prop,
            rollback_triggered=False,
            reason=f"VERIFIED_{candidate.source_tag}",
            total_rollbacks=self._rollback_count,
            verdict_summary=summary,
        )

    @staticmethod
    def _build_ctypes_proposal(
        policy: SynthesizedPolicy,
        now_ns: int,
        rollback_requested: bool,
    ) -> SovereignPolicyProposal:
        prop = SovereignPolicyProposal()
        prop.proposal_id = policy.proposal_id
        prop.proposal_timestamp_ns = now_ns
        prop.w_thermal = policy.w_thermal
        prop.w_memory = policy.w_memory
        prop.w_cpu = policy.w_cpu
        prop.w_latency = policy.w_latency
        prop.blend_alpha = policy.blend_alpha
        prop.kp = policy.kp
        prop.ki = policy.ki
        prop.kd = policy.kd
        prop.predicted_psi_critical = policy.predicted_psi_critical
        prop.predicted_omega_global = policy.predicted_omega_global
        prop.recommended_poll_interval_ns = policy.recommended_poll_interval_ns
        prop.agent_stage_flags = (
            SOVEREIGN_AGENT_OBSERVER_OK
            | SOVEREIGN_AGENT_SYNTHESIZER_OK
            | SOVEREIGN_AGENT_AUDITOR_OK
        )
        prop.rollback_requested = 1 if rollback_requested else 0
        return prop
