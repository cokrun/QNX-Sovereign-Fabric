# src/cognitive/run_cognitive_cell.py
"""
Zone 2-3 Polarized Cognitive Multi-Agent Orchestrator (Cores 2-3, SCHED_OTHER, 128 MiB cap).

Executes the asynchronous, non-blocking 3-agent pipeline at 20 Hz (50 ms):
  ContextObserverAgent -> PolicySynthesizerAgent -> ContinuityAuditorAgent

Usage on QNX SDP 8.0 target:
  python3 src/cognitive/run_cognitive_cell.py --profile profiles/robotics_medical.json
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import signal
import sys
import tempfile
import time
from pathlib import Path
from types import FrameType
from typing import Any, Dict, Optional

# Ensure local sibling imports resolve regardless of working directory
_COGNITIVE_DIR = Path(__file__).resolve().parent
if str(_COGNITIVE_DIR) not in sys.path:
    sys.path.insert(0, str(_COGNITIVE_DIR))

from auditor_agent import AuditDecision, ContinuityAuditorAgent  # noqa: E402
from observer_agent import ContextObservation, ContextObserverAgent  # noqa: E402
from open_variable_engine import (  # noqa: E402
    DEFAULT_QNX_DB_PATH,
    OpenVariableEngine,
    RuleEvaluationResult,
)
from qnx_bridge import (  # noqa: E402
    DETERMINISTIC_SAFE_HOLD,
    HAS_NUMPY,
    POLARITY_SHEDDING,
    QnxBridgeError,
    QnxSovereignBridge,
    fail_loud,
    is_qnx_platform,
    mode_name,
)
from synthesizer_agent import PolicySynthesizerAgent  # noqa: E402


DEFAULT_QNX_STATE_JSON = Path("/tmp/sovereign/cognitive_state.json")


class CognitiveCellSupervisor:
    """Orchestrates Observer -> Synthesizer -> Auditor pipeline over QnxSovereignBridge."""

    def __init__(
        self,
        bridge: QnxSovereignBridge,
        profile_path: Path,
        target_hz: float = 20.0,
        db_path: Optional[Path] = None,
        seed_path: Optional[Path] = None,
        state_json_path: Optional[Path] = None,
    ) -> None:
        if target_hz <= 0.0 or target_hz > 200.0:
            raise ValueError("target_hz must be in (0.0, 200.0]")

        self._bridge = bridge
        self._bounds = bridge.get_safety_bounds()
        self._synthesizer = PolicySynthesizerAgent(profile_path)
        thermal_env = self._synthesizer.profile.get("thermal_envelope", {})
        slope_warn = float(thermal_env.get("drift_slope_warning_c_per_s", 1.20))

        self._observer = ContextObserverAgent(
            window_size=40,
            prediction_horizon_sec=0.50,
            thermal_slope_warn_c_per_s=slope_warn,
        )
        self._auditor = ContinuityAuditorAgent(self._synthesizer.profile)

        resolved_db = (
            db_path
            if db_path is not None
            else (DEFAULT_QNX_DB_PATH if is_qnx_platform() else Path(tempfile.gettempdir()) / "sovereign_rules_local.db")
        )
        resolved_seed = seed_path if seed_path is not None else (profile_path.parent / "open_variables.json")
        self._open_engine = OpenVariableEngine(db_path=resolved_db, seed_path=resolved_seed)
        self._state_json_path: Optional[Path] = (
            state_json_path
            if state_json_path is not None
            else (DEFAULT_QNX_STATE_JSON if is_qnx_platform() else None)
        )
        self._last_pipeline_state: Dict[str, Any] = {}
        self._last_audit_signature: str = ""
        self._period_ns = int(1_000_000_000 / target_hz)
        self._cycle_count = 0
        self._shutdown_requested = False

    @property
    def open_engine(self) -> OpenVariableEngine:
        return self._open_engine

    @property
    def last_pipeline_state(self) -> Dict[str, Any]:
        return dict(self._last_pipeline_state)

    @property
    def period_ns(self) -> int:
        return self._period_ns

    @property
    def profile_id(self) -> str:
        return self._synthesizer.profile_id

    def request_shutdown(self) -> None:
        self._shutdown_requested = True

    def step_once(
        self,
        cycle_actual_ns: int,
        prev_compute_ns: int,
    ) -> Optional[ tuple[ContextObservation, AuditDecision, int] ]:
        """Execute one deterministic non-blocking pass of Observer -> Synthesizer -> Auditor."""
        now_ns = self._bridge.timestamp_ns()
        gov_ok, _, gov_snap = self._bridge.read_governance_slot()
        _, _, crit_snap = self._bridge.read_critical_slot()

        if not gov_ok or gov_snap is None:
            return None

        self._cycle_count += 1
        var_map = self._open_engine.get_variable_map()
        obs = self._observer.observe(
            gov=gov_snap,
            crit=crit_snap,
            now_ns=now_ns,
            open_variables=var_map,
        )

        crit_jitter_ns = (
            abs(int(crit_snap.telemetry.cycle_actual_ns) - int(crit_snap.telemetry.cycle_target_ns))
            if crit_snap is not None
            else 0
        )
        telemetry_env: Dict[str, float] = {
            "temp_c": obs.temp_celsius,
            "temp_celsius": obs.temp_celsius,
            "temp_slope_c_per_s": obs.temp_slope_c_per_s,
            "i_thermal": obs.i_thermal,
            "i_memory": obs.i_memory,
            "i_cpu": obs.i_cpu,
            "i_latency": obs.i_latency,
            "psi_1": obs.psi_critical,
            "psi_critical": obs.psi_critical,
            "psi_2": obs.psi_cognitive,
            "psi_cognitive": obs.psi_cognitive,
            "omega_global": obs.omega_global,
            "jitter_ns": float(crit_jitter_ns),
            "active_mode": float(obs.active_mode),
        }
        rule_eval: RuleEvaluationResult = self._open_engine.evaluate_rules(telemetry_env)

        # Synthesize rule-guided proposal; in POLARITY_SHEDDING / DETERMINISTIC_SAFE_HOLD
        # emit verified baseline while preserving rule evaluation telemetry for full observability.
        if obs.active_mode in (POLARITY_SHEDDING, DETERMINISTIC_SAFE_HOLD):
            synthesized_preview = self._synthesizer.synthesize(
                obs=obs,
                bounds=self._bounds,
                rule_eval=rule_eval,
            )
            candidate = self._synthesizer.baseline_policy(self._bounds)
            synth_reasoning = (
                f"Mode={mode_name(obs.active_mode)} standby | "
                f"Preview: {synthesized_preview.reasoning}"
            )
            proposed_kp_val = synthesized_preview.kp
            proposed_ki_val = synthesized_preview.ki
            proposed_kd_val = synthesized_preview.kd
        else:
            candidate = self._synthesizer.synthesize(
                obs=obs,
                bounds=self._bounds,
                rule_eval=rule_eval,
            )
            synth_reasoning = candidate.reasoning
            proposed_kp_val = candidate.kp
            proposed_ki_val = candidate.ki
            proposed_kd_val = candidate.kd

        decision = self._auditor.audit(
            obs=obs,
            candidate=candidate,
            synthesizer=self._synthesizer,
            gov=gov_snap,
            bounds=self._bounds,
            now_ns=now_ns,
        )

        approved_kp = float(gov_snap.approved_policy.kp)
        approved_ki = float(gov_snap.approved_policy.ki)
        approved_kd = float(gov_snap.approved_policy.kd)
        overrule_flags = int(gov_snap.overrule_flags)
        gate_verdict = (
            "OVERRULED_SAFE_HOLD"
            if (obs.active_mode == DETERMINISTIC_SAFE_HOLD or overrule_flags != 0)
            else ("APPROVED_WITH_RULES" if rule_eval.triggered_rule_ids else "APPROVED_BASELINE")
        )

        auditor_verdict = "ROLLBACK" if decision.rollback_triggered else "STABLE (PASS)"
        audit_sig = f"{obs.semantic_context}|{','.join(rule_eval.triggered_rule_ids)}|{gate_verdict}|{proposed_kp_val:.2f}|{approved_kp:.2f}"
        if audit_sig != self._last_audit_signature or (self._cycle_count % 20 == 1):
            self._open_engine.record_audit_event(
                proposal_id=int(decision.proposal.proposal_id),
                semantic_context=obs.semantic_context,
                active_rules_count=rule_eval.evaluated_rule_count,
                triggered_rules=rule_eval.triggered_rule_ids,
                proposed_kp=proposed_kp_val,
                approved_kp=approved_kp,
                omega_global=obs.omega_global,
                verdict=gate_verdict,
                auditor_verdict=auditor_verdict,
                timestamp_ns=now_ns,
            )
            self._last_audit_signature = audit_sig

        self._last_pipeline_state = {
            "cycle_count": self._cycle_count,
            "timestamp_utc": round(time.time(), 3),
            "profile_id": self.profile_id,
            "observer": {
                "semantic_context": obs.semantic_context,
                "temp_celsius": round(obs.temp_celsius, 3),
                "temp_slope_c_per_s": round(obs.temp_slope_c_per_s, 3),
                "omega_global": round(obs.omega_global, 4),
                "predicted_omega_global": round(obs.predicted_omega_global, 4),
                "active_variable_count": rule_eval.active_variable_count,
                "reasoning": obs.reasoning,
            },
            "synthesizer": {
                "proposal_id": int(decision.proposal.proposal_id),
                "triggered_rules": list(rule_eval.triggered_rule_ids),
                "evaluated_rule_count": rule_eval.evaluated_rule_count,
                "proposed_kp": round(proposed_kp_val, 4),
                "proposed_ki": round(proposed_ki_val, 4),
                "proposed_kd": round(proposed_kd_val, 4),
                "reasoning": synth_reasoning,
            },
            "auditor": {
                "rollback_triggered": decision.rollback_triggered,
                "total_rollbacks": decision.total_rollbacks,
                "reason": decision.reason,
                "verdict_summary": decision.verdict_summary or decision.reason,
            },
            "gatekeeper": {
                "active_mode": mode_name(obs.active_mode),
                "approved_kp": round(approved_kp, 4),
                "approved_ki": round(approved_ki, 4),
                "approved_kd": round(approved_kd, 4),
                "overrule_flags_hex": f"0x{overrule_flags:08X}",
                "verdict": gate_verdict,
            },
        }
        if self._state_json_path is not None and (self._cycle_count % 4 == 1 or self._cycle_count <= 2):
            self._publish_state_json()

        cpu_pct = min(100.0, (100.0 * float(prev_compute_ns)) / float(max(1, self._period_ns)))
        even_seq = self._bridge.write_cognitive_slot(
            proposal=decision.proposal,
            cycle_count=self._cycle_count,
            cycle_actual_ns=cycle_actual_ns,
            cycle_target_ns=self._period_ns,
            cpu_utilization_pct=cpu_pct,
            temp_celsius=obs.temp_celsius,
            temp_gradient_c_per_s=obs.temp_slope_c_per_s,
            alive=True,
        )
        self._bridge.pulse_ham_heartbeat()
        return obs, decision, even_seq

    def _publish_state_json(self) -> None:
        if self._state_json_path is None:
            return
        try:
            payload = {
                "pipeline": self._last_pipeline_state,
                "sqlite": self._open_engine.export_snapshot(audit_limit=12),
            }
            self._state_json_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._state_json_path.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp_path, self._state_json_path)
        except OSError as exc:
            fail_loud("run_cognitive_cell", "publish_state_json", exc.errno or errno.EIO, str(exc))

    def run_loop(self, max_cycles: int = 0, log_every: int = 20) -> int:
        """Run periodic 20 Hz cognitive loop until SIGINT/SIGTERM or max_cycles."""
        sys.stdout.write(
            f"[COGNITIVE_CELL] Polarized on Cores 2-3 (0x0C) | profile={self.profile_id} | "
            f"numpy={'ACTIVE' if HAS_NUMPY else 'PURE_PYTHON_STDLIB'} | "
            f"HAM={'REGISTERED' if self._bridge.ham_registered else 'STANDALONE'} | "
            f"period_ms={self._period_ns / 1e6:.1f}\n"
        )
        sys.stdout.flush()

        prev_wakeup_ns = time.monotonic_ns()
        next_deadline_ns = prev_wakeup_ns
        prev_compute_ns = 0

        try:
            while not self._shutdown_requested:
                loop_start_ns = time.monotonic_ns()
                cycle_actual_ns = (
                    (loop_start_ns - prev_wakeup_ns)
                    if self._cycle_count > 0
                    else self._period_ns
                )
                prev_wakeup_ns = loop_start_ns

                result = self.step_once(
                    cycle_actual_ns=cycle_actual_ns,
                    prev_compute_ns=prev_compute_ns,
                )

                if result is not None and log_every > 0 and (self._cycle_count % log_every == 0):
                    obs, dec, seq_val = result
                    prop = dec.proposal
                    sys.stdout.write(
                        f"[COGNITIVE_CELL] cycle={self._cycle_count} seq={seq_val} "
                        f"mode={mode_name(obs.active_mode)} ctx={obs.semantic_context} "
                        f"omega={obs.omega_global:.4f} pred_omega={obs.predicted_omega_global:.4f} "
                        f"weights=({prop.w_thermal:.2f},{prop.w_memory:.2f},{prop.w_cpu:.2f},{prop.w_latency:.2f}) "
                        f"PID=({prop.kp:.2f},{prop.ki:.2f},{prop.kd:.2f}) "
                        f"audit={dec.reason}\n"
                    )
                    sys.stdout.flush()

                work_end_ns = time.monotonic_ns()
                prev_compute_ns = max(0, work_end_ns - loop_start_ns)

                if max_cycles > 0 and self._cycle_count >= max_cycles:
                    break

                next_deadline_ns += self._period_ns
                sleep_ns = next_deadline_ns - time.monotonic_ns()
                if sleep_ns > 0:
                    time.sleep(float(sleep_ns) * 1e-9)
                else:
                    # Resynchronize deadline if preempted on Cores 2-3
                    next_deadline_ns = time.monotonic_ns()
        finally:
            self.close()

        sys.stdout.write(
            f"[COGNITIVE_CELL] Clean shutdown after {self._cycle_count} cycles "
            f"(auditor_rollbacks={self._auditor.rollback_count})\n"
        )
        sys.stdout.flush()
        return 0

    def close(self) -> None:
        self._synthesizer.shutdown()
        self._open_engine.close()
        self._bridge.close(mark_offline=True)


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="QNX 8.0 Zone 2-3 Polarized Cognitive Multi-Agent Cell"
    )
    parser.add_argument(
        "--profile",
        type=Path,
        required=True,
        help="Path to domain profile JSON (e.g. profiles/robotics_medical.json)",
    )
    parser.add_argument(
        "--hz",
        type=float,
        default=20.0,
        help="Cognitive pipeline execution frequency in Hz (default: 20.0 Hz / 50 ms)",
    )
    parser.add_argument(
        "--quota-mb",
        type=int,
        default=128,
        help="Strict virtual address-space quota RLIMIT_AS in MiB (default: 128 MiB)",
    )
    parser.add_argument(
        "--max-cycles",
        type=int,
        default=0,
        help="Optional cycle limit before clean exit (0 = continuous)",
    )
    parser.add_argument(
        "--log-every",
        type=int,
        default=20,
        help="Emit structured stdout telemetry summary every N cycles (default: 20)",
    )
    parser.add_argument(
        "--require-ham",
        action="store_true",
        help="Fail startup if QNX High Availability Manager (hamd) is not running",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="SQLite WAL open-variable database path (default: /tmp/sovereign/sovereign_rules.db on QNX)",
    )
    parser.add_argument(
        "--seed-path",
        type=Path,
        default=None,
        help="Open-variable JSON seed path (default: <profile_dir>/open_variables.json)",
    )
    parser.add_argument(
        "--state-json",
        type=Path,
        default=None,
        help="Structured cognitive telemetry JSON export path (default: /tmp/sovereign/cognitive_state.json on QNX)",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    quota_bytes = max(32, int(args.quota_mb)) * 1024 * 1024

    try:
        bridge = QnxSovereignBridge.connect_qnx(
            quota_bytes=quota_bytes,
            require_ham=bool(args.require_ham),
            entity_name="cognitive_cell",
        )
        supervisor = CognitiveCellSupervisor(
            bridge=bridge,
            profile_path=args.profile.resolve(),
            target_hz=float(args.hz),
            db_path=args.db_path,
            seed_path=args.seed_path,
            state_json_path=args.state_json,
        )
    except (QnxBridgeError, FileNotFoundError, ValueError) as exc:
        fail_loud("run_cognitive_cell", "startup", errno.EINVAL, str(exc))
        return 1

    def _sig_handler(_signo: int, _frame: Optional[FrameType]) -> None:
        supervisor.request_shutdown()

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    return supervisor.run_loop(
        max_cycles=int(args.max_cycles),
        log_every=int(args.log_every),
    )


if __name__ == "__main__":
    sys.exit(main())
