# src/cognitive/synthesizer_agent.py
"""
Micro-Agent 2 — Policy Synthesizer Agent (Zone 2-3 Cognitive Cell).

Loads a domain profile (profiles/robotics_medical.json or profiles/sdv_mobility.json)
and synthesizes dynamic Minkowski priority weights (sum strictly = 1.0) and adaptive
PID gains tailored to the Observer's semantic context.

Operates 100% locally offline by default ($0 API cost). Includes an optional,
fully asynchronous Gemini REST API co-pilot hook activated only when GEMINI_API_KEY
is explicitly present in the environment, strictly validated against physical safety
bounds and with zero blocking impact on real-time zones.
"""

from __future__ import annotations

import errno
import json
import math
import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

try:
    from .observer_agent import (
        CONTEXT_NOMINAL_STEADY,
        ContextObservation,
    )
    from .open_variable_engine import RuleEvaluationResult, apply_rule_actions
    from .qnx_bridge import (
        SOVEREIGN_AGENT_OBSERVER_OK,
        SOVEREIGN_AGENT_SYNTHESIZER_OK,
        SovereignSafetyBounds,
        fail_loud,
    )
except ImportError:
    from observer_agent import (  # type: ignore[no-redef]
        CONTEXT_NOMINAL_STEADY,
        ContextObservation,
    )
    from open_variable_engine import RuleEvaluationResult, apply_rule_actions  # type: ignore[no-redef]
    from qnx_bridge import (  # type: ignore[no-redef]
        SOVEREIGN_AGENT_OBSERVER_OK,
        SOVEREIGN_AGENT_SYNTHESIZER_OK,
        SovereignSafetyBounds,
        fail_loud,
    )


GEMINI_MODEL_ENDPOINT = (
    "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
)
GEMINI_MIN_REFRESH_SEC = 5.0


@dataclass(frozen=True)
class SynthesizedPolicy:
    proposal_id: int
    w_thermal: float
    w_memory: float
    w_cpu: float
    w_latency: float
    blend_alpha: float
    kp: float
    ki: float
    kd: float
    recommended_poll_interval_ns: int
    predicted_psi_critical: float
    predicted_omega_global: float
    agent_stage_flags: int
    source_tag: str
    triggered_rules: Tuple[str, ...] = ()
    reasoning: str = ""


def _clamp(val: float, lo: float, hi: float) -> float:
    if not math.isfinite(val):
        return lo
    return max(lo, min(hi, val))


def normalize_bounded_weights(
    w_t: float,
    w_m: float,
    w_c: float,
    w_l: float,
    w_min: float = 0.06,
    w_max: float = 0.68,
) -> Tuple[float, float, float, float]:
    """
    Project (w_t, w_m, w_c, w_l) onto the bounded simplex:
      w_i in [w_min, w_max] and w_t + w_m + w_c + w_l == 1.0 (exact within IEEE-754 precision).
    """
    vec = [_clamp(w_t, w_min, w_max), _clamp(w_m, w_min, w_max), _clamp(w_c, w_min, w_max), _clamp(w_l, w_min, w_max)]
    total = sum(vec)
    if total <= 1e-9:
        return 0.25, 0.25, 0.25, 0.25

    vec = [v / total for v in vec]

    # Iterative water-filling projection onto box-constrained simplex [w_min, w_max]
    for _ in range(8):
        clamped = [_clamp(v, w_min, w_max) for v in vec]
        residual = 1.0 - sum(clamped)
        if abs(residual) <= 1e-12:
            vec = clamped
            break
        free_indices = [
            idx
            for idx, v in enumerate(clamped)
            if (residual > 0.0 and v < w_max - 1e-9) or (residual < 0.0 and v > w_min + 1e-9)
        ]
        if not free_indices:
            vec = clamped
            break
        share = residual / float(len(free_indices))
        for idx in free_indices:
            clamped[idx] = _clamp(clamped[idx] + share, w_min, w_max)
        vec = clamped

    w0 = round(vec[0], 6)
    w1 = round(vec[1], 6)
    w2 = round(vec[2], 6)
    w3 = round(1.0 - (w0 + w1 + w2), 6)
    return w0, w1, w2, w3


def load_domain_profile(profile_path: Path) -> Dict[str, Any]:
    """Load and strictly validate a domain profile JSON manifest."""
    if not profile_path.is_file():
        fail_loud("synthesizer_agent", "load_domain_profile", errno.ENOENT, str(profile_path))
        raise FileNotFoundError(f"Domain profile not found: {profile_path}")

    data = json.loads(profile_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Domain profile root must be a JSON object")

    bw = data.get("baseline_weights", {})
    w_sum = (
        float(bw["w_thermal"])
        + float(bw["w_memory"])
        + float(bw["w_cpu"])
        + float(bw["w_latency"])
    )
    if abs(w_sum - 1.0) > 1e-5:
        raise ValueError(f"Profile {profile_path} baseline_weights sum={w_sum} != 1.0")
    return data


class AsyncGeminiRestAdvisor:
    """
    Optional non-blocking REST co-pilot aligned with QNX AI REST Services pattern.
    Active ONLY when GEMINI_API_KEY is explicitly configured in os.environ.
    """

    def __init__(self, api_key: str, profile_id: str) -> None:
        self._api_key = api_key.strip()
        self._profile_id = profile_id
        self._lock = threading.Lock()
        self._cached_hint: Optional[Dict[str, float]] = None
        self._pending_obs: Optional[ContextObservation] = None
        self._stop_event = threading.Event()
        self._worker: Optional[threading.Thread] = None

        if self._api_key:
            self._worker = threading.Thread(
                target=self._background_loop,
                name="gemini_async_advisor",
                daemon=True,
            )
            self._worker.start()

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    def submit_observation(self, obs: ContextObservation) -> None:
        if not self._api_key:
            return
        with self._lock:
            self._pending_obs = obs

    def latest_validated_hint(self) -> Optional[Dict[str, float]]:
        if not self._api_key:
            return None
        with self._lock:
            return dict(self._cached_hint) if self._cached_hint is not None else None

    def stop(self) -> None:
        self._stop_event.set()
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=0.5)

    def _background_loop(self) -> None:
        last_call_ts = 0.0
        while not self._stop_event.is_set():
            now = time.monotonic()
            obs: Optional[ContextObservation] = None
            if (now - last_call_ts) >= GEMINI_MIN_REFRESH_SEC:
                with self._lock:
                    obs = self._pending_obs
                    self._pending_obs = None
            if obs is None:
                self._stop_event.wait(0.25)
                continue

            last_call_ts = now
            parsed = self._query_gemini_json(obs)
            if parsed is not None:
                with self._lock:
                    self._cached_hint = parsed

    def _query_gemini_json(self, obs: ContextObservation) -> Optional[Dict[str, float]]:
        prompt = (
            f"Domain={self._profile_id} Context={obs.semantic_context} "
            f"I_T={obs.i_thermal:.3f} I_M={obs.i_memory:.3f} I_C={obs.i_cpu:.3f} I_L={obs.i_latency:.3f} "
            f"Omega={obs.omega_global:.3f} dT_dt={obs.temp_slope_c_per_s:.2f}. "
            "Return JSON object with keys w_thermal, w_memory, w_cpu, w_latency (summing to 1.0 in [0.06, 0.68]) "
            "and kp_scale, ki_scale, kd_scale in [0.65, 1.25]."
        )
        body = json.dumps(
            {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.1,
                    "responseMimeType": "application/json",
                },
            }
        ).encode("utf-8")

        url = f"{GEMINI_MODEL_ENDPOINT}?key={self._api_key}"
        req = urllib.request.Request(
            url=url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                raw_resp = json.loads(resp.read().decode("utf-8"))
            text_part = (
                raw_resp["candidates"][0]["content"]["parts"][0]["text"]
            )
            candidate = json.loads(text_part)
            required_keys = (
                "w_thermal",
                "w_memory",
                "w_cpu",
                "w_latency",
                "kp_scale",
                "ki_scale",
                "kd_scale",
            )
            validated: Dict[str, float] = {}
            for k in required_keys:
                val = float(candidate[k])
                if not math.isfinite(val):
                    raise ValueError(f"Non-finite value for {k}")
                validated[k] = val
            return validated
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError, json.JSONDecodeError) as exc:
            fail_loud("synthesizer_agent", "gemini_rest_copilot", errno.EIO, str(exc))
            return None


class PolicySynthesizerAgent:
    """
    Micro-Agent 2: Synthesizes verified multi-variable priority weights & PID policies.
    """

    def __init__(self, profile_path: Path) -> None:
        self._profile_path = profile_path
        self._profile = load_domain_profile(profile_path)
        self._proposal_seq = 0
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        self._copilot = AsyncGeminiRestAdvisor(
            api_key=api_key,
            profile_id=str(self._profile.get("profile_id", "default")),
        )

    @property
    def profile(self) -> Dict[str, Any]:
        return self._profile

    @property
    def profile_id(self) -> str:
        return str(self._profile.get("profile_id", "unknown"))

    def baseline_policy(self, bounds: SovereignSafetyBounds) -> SynthesizedPolicy:
        """Return the domain profile's baseline weights and nominal PID gains."""
        bw = self._profile["baseline_weights"]
        nom = self._profile["nominal_pid_gains"]
        w_t, w_m, w_c, w_l = normalize_bounded_weights(
            float(bw["w_thermal"]),
            float(bw["w_memory"]),
            float(bw["w_cpu"]),
            float(bw["w_latency"]),
            w_min=max(0.06, float(bounds.weight_min) + 0.005),
            w_max=min(0.68, float(bounds.weight_max) - 0.005),
        )
        alpha = _clamp(
            float(self._profile.get("blend_alpha", 0.35)),
            float(bounds.blend_alpha_min),
            float(bounds.blend_alpha_max),
        )
        kp = _clamp(float(nom["kp"]), float(bounds.kp_min), float(bounds.kp_max))
        ki = _clamp(float(nom["ki"]), float(bounds.ki_min), float(bounds.ki_max))
        kd = _clamp(float(nom["kd"]), float(bounds.kd_min), float(bounds.kd_max))
        poll_ns = int(
            _clamp(
                float(self._profile.get("recommended_poll_interval_ns", 1_000_000)),
                float(bounds.control_period_min_ns),
                float(bounds.control_period_max_ns),
            )
        )
        self._proposal_seq += 1
        return SynthesizedPolicy(
            proposal_id=self._proposal_seq,
            w_thermal=w_t,
            w_memory=w_m,
            w_cpu=w_c,
            w_latency=w_l,
            blend_alpha=alpha,
            kp=kp,
            ki=ki,
            kd=kd,
            recommended_poll_interval_ns=poll_ns,
            predicted_psi_critical=0.0,
            predicted_omega_global=0.0,
            agent_stage_flags=SOVEREIGN_AGENT_OBSERVER_OK | SOVEREIGN_AGENT_SYNTHESIZER_OK,
            source_tag="PROFILE_BASELINE",
        )

    def synthesize(
        self,
        obs: ContextObservation,
        bounds: SovereignSafetyBounds,
        rule_eval: Optional[RuleEvaluationResult] = None,
    ) -> SynthesizedPolicy:
        """Synthesize next policy proposal from semantic context and domain profile."""
        bw = self._profile["baseline_weights"]
        nom = self._profile["nominal_pid_gains"]
        sh_bounds = self._profile["safe_hold_pid_bounds"]
        adapt_map = self._profile.get("context_adaptation", {})

        raw_wt = float(bw["w_thermal"])
        raw_wm = float(bw["w_memory"])
        raw_wc = float(bw["w_cpu"])
        raw_wl = float(bw["w_latency"])

        kp_scale = 1.0
        ki_scale = 1.0
        kd_scale = 1.0
        poll_ns = int(self._profile.get("recommended_poll_interval_ns", 1_000_000))
        source_tag = f"LOCAL_{obs.semantic_context}"

        if obs.semantic_context != CONTEXT_NOMINAL_STEADY and obs.semantic_context in adapt_map:
            rule = adapt_map[obs.semantic_context]
            raw_wt += float(rule.get("delta_w_thermal", 0.0))
            raw_wm += float(rule.get("delta_w_memory", 0.0))
            raw_wc += float(rule.get("delta_w_cpu", 0.0))
            raw_wl += float(rule.get("delta_w_latency", 0.0))
            kp_scale = float(rule.get("kp_scale", 1.0))
            ki_scale = float(rule.get("ki_scale", 1.0))
            kd_scale = float(rule.get("kd_scale", 1.0))
            poll_ns = int(rule.get("poll_interval_ns", poll_ns))

        # Feed async co-pilot non-blockingly and blend verified hints if available
        if self._copilot.enabled:
            self._copilot.submit_observation(obs)
            hint = self._copilot.latest_validated_hint()
            if hint is not None:
                raw_wt = 0.70 * raw_wt + 0.30 * hint["w_thermal"]
                raw_wm = 0.70 * raw_wm + 0.30 * hint["w_memory"]
                raw_wc = 0.70 * raw_wc + 0.30 * hint["w_cpu"]
                raw_wl = 0.70 * raw_wl + 0.30 * hint["w_latency"]
                kp_scale = 0.75 * kp_scale + 0.25 * _clamp(hint["kp_scale"], 0.65, 1.25)
                ki_scale = 0.75 * ki_scale + 0.25 * _clamp(hint["ki_scale"], 0.65, 1.25)
                kd_scale = 0.75 * kd_scale + 0.25 * _clamp(hint["kd_scale"], 0.65, 1.25)
                source_tag = f"HYBRID_GEMINI_{obs.semantic_context}"

        # Apply hot-reloaded SQLite open-variable rule actions (ADD/MULTIPLY/CLAMP_MAX/SET) before safety clamping
        triggered_rules: Tuple[str, ...] = ()
        base_params = {
            "kp": float(nom["kp"]) * kp_scale,
            "ki": float(nom["ki"]) * ki_scale,
            "kd": float(nom["kd"]) * kd_scale,
            "w_thermal": raw_wt,
            "w_memory": raw_wm,
            "w_cpu": raw_wc,
            "w_latency": raw_wl,
            "blend_alpha": float(self._profile.get("blend_alpha", 0.35)),
            "poll_interval_ns": float(poll_ns),
        }
        if rule_eval is not None and rule_eval.triggered_rule_ids:
            triggered_rules = rule_eval.triggered_rule_ids
            base_params = apply_rule_actions(base_params, rule_eval)
            source_tag = f"SQLITE_RULES_{obs.semantic_context}"

        w_min = max(0.06, float(bounds.weight_min) + 0.005)
        w_max = min(0.68, float(bounds.weight_max) - 0.005)
        w_t, w_m, w_c, w_l = normalize_bounded_weights(
            base_params["w_thermal"],
            base_params["w_memory"],
            base_params["w_cpu"],
            base_params["w_latency"],
            w_min=w_min,
            w_max=w_max,
        )

        kp_lo = max(float(bounds.kp_min), float(sh_bounds.get("kp_min_envelope", bounds.kp_min)))
        kp_hi = min(float(bounds.kp_max), float(sh_bounds.get("kp_max_envelope", bounds.kp_max)))
        ki_lo = max(float(bounds.ki_min), float(sh_bounds.get("ki_min_envelope", bounds.ki_min)))
        ki_hi = min(float(bounds.ki_max), float(sh_bounds.get("ki_max_envelope", bounds.ki_max)))
        kd_lo = max(float(bounds.kd_min), float(sh_bounds.get("kd_min_envelope", bounds.kd_min)))
        kd_hi = min(float(bounds.kd_max), float(sh_bounds.get("kd_max_envelope", bounds.kd_max)))

        kp = _clamp(base_params["kp"], kp_lo, kp_hi)
        ki = _clamp(base_params["ki"], ki_lo, ki_hi)
        kd = _clamp(base_params["kd"], kd_lo, kd_hi)

        alpha = _clamp(
            base_params["blend_alpha"],
            float(bounds.blend_alpha_min),
            float(bounds.blend_alpha_max),
        )
        bounded_poll_ns = int(
            _clamp(
                base_params["poll_interval_ns"],
                float(bounds.control_period_min_ns),
                float(bounds.control_period_max_ns),
            )
        )

        rule_summary = rule_eval.reasoning_summary if rule_eval is not None else "0 rules (profile only)"
        reasoning = (
            f"{rule_summary} -> PID=({kp:.2f},{ki:.2f},{kd:.2f}) | "
            f"W=({w_t:.2f},{w_m:.2f},{w_c:.2f},{w_l:.2f})"
        )

        self._proposal_seq += 1
        return SynthesizedPolicy(
            proposal_id=self._proposal_seq,
            w_thermal=w_t,
            w_memory=w_m,
            w_cpu=w_c,
            w_latency=w_l,
            blend_alpha=alpha,
            kp=kp,
            ki=ki,
            kd=kd,
            recommended_poll_interval_ns=bounded_poll_ns,
            predicted_psi_critical=obs.predicted_psi_critical,
            predicted_omega_global=obs.predicted_omega_global,
            agent_stage_flags=SOVEREIGN_AGENT_OBSERVER_OK | SOVEREIGN_AGENT_SYNTHESIZER_OK,
            source_tag=source_tag,
            triggered_rules=triggered_rules,
            reasoning=reasoning,
        )

    def shutdown(self) -> None:
        self._copilot.stop()
